"""Seat accounting and waitlist ordering for an RSVP list.

This module is the whole state machine, and it is pure: no storage, no sockets,
no clock of its own. Every question is answered from three inputs -- the
reservations, the capacity and "now" -- so the interesting behaviour can be
tested without a database or a server.

Four states
-----------
``pending``
    Holding a seat, but must claim it before ``hold_until``. This is what a
    seat looks like in the minutes after someone reserves, so an abandoned
    reservation does not block the list all night.
``confirmed``
    Holding a seat for good.
``waitlisted``
    No seat yet, queued in reservation order (lowest ``seq`` first).
``cancelled``
    Gave the seat up. ``reason`` says who did it: ``"guest"`` when the guest
    cancelled, ``"hold_expired"`` when the hold ran out.

Two rules decide everything
---------------------------
1. A seat is taken by a ``confirmed`` reservation, or by a ``pending`` one
   whose hold has not run out yet.
2. Free seats go to the waitlist strictly in reservation order, and whoever
   takes one gets a fresh hold.

``reconcile`` applies both rules in that order and returns the resulting plan.
Because expiry is settled *before* seats are handed out, a hold that has just
run out can never be counted as occupied, and a guest promoted in the same pass
always gets a full window rather than the remains of someone else's.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

__all__ = [
    "CANCELLED",
    "CONFIRMED",
    "MAX_CAPACITY",
    "MAX_EMAIL",
    "MAX_EVENT_NAME",
    "MAX_HOLD_MINUTES",
    "MAX_NAME",
    "PENDING",
    "REASON_EXPIRED",
    "REASON_GUEST",
    "RsvpError",
    "WAITLISTED",
    "change_report",
    "clean_event_name",
    "display_name",
    "format_instant",
    "normalise_email",
    "parse_instant",
    "reconcile",
    "seat_summary",
    "validate_capacity",
    "validate_hold_minutes",
    "waitlist_positions",
]

#: Statuses a reservation can be in.
PENDING = "pending"
CONFIRMED = "confirmed"
WAITLISTED = "waitlisted"
CANCELLED = "cancelled"

#: Why a reservation was cancelled.
REASON_GUEST = "guest"
REASON_EXPIRED = "hold_expired"

MAX_EMAIL = 254
MAX_NAME = 80
MAX_EVENT_NAME = 80
MAX_CAPACITY = 5000
MAX_HOLD_MINUTES = 10080  # a week

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$")


class RsvpError(ValueError):
    """Raised for input the engine refuses."""


# ---------------------------------------------------------------------------
# Input cleaning
# ---------------------------------------------------------------------------


def normalise_email(raw: object) -> str:
    """Return a canonical e-mail address, or raise :class:`RsvpError`.

    Identity is case-insensitive and whitespace-insensitive: ``" Priya@X.in "``
    and ``"priya@x.in"`` are the same guest, so one person cannot hold two
    tickets by capitalising their address differently.
    """
    if not isinstance(raw, str):
        raise RsvpError("email must be a string")
    email = raw.strip().lower()
    if not email:
        raise RsvpError("email must not be blank")
    if len(email) > MAX_EMAIL:
        raise RsvpError(f"email must be at most {MAX_EMAIL} characters")
    if not _EMAIL_RE.match(email):
        raise RsvpError(f"{raw.strip()!r} does not look like an e-mail address")
    return email


def display_name(name: object, email: str) -> str:
    """Return a printable guest name, falling back to the local part."""
    fallback = email.split("@", 1)[0]
    if name is None:
        return fallback
    if not isinstance(name, str):
        raise RsvpError("name must be a string")
    cleaned = " ".join(name.split())
    if not cleaned:
        return fallback
    if len(cleaned) > MAX_NAME:
        raise RsvpError(f"name must be at most {MAX_NAME} characters")
    return cleaned


def clean_event_name(name: object) -> str:
    """Return a trimmed event name of 1..80 characters."""
    if not isinstance(name, str):
        raise RsvpError("name must be a string")
    cleaned = " ".join(name.split())
    if not cleaned:
        raise RsvpError("event name must not be blank")
    if len(cleaned) > MAX_EVENT_NAME:
        raise RsvpError(f"event name must be at most {MAX_EVENT_NAME} characters")
    return cleaned


def _as_int(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise RsvpError(f"{label} must be a whole number")
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            raise RsvpError(f"{label} must be a whole number") from None
    if not isinstance(value, int):
        raise RsvpError(f"{label} must be a whole number")
    return value


def validate_capacity(value: object) -> int:
    """Seats on offer: 1..5000. Zero seats is a bug, not a small event."""
    seats = _as_int(value, "capacity")
    if not 1 <= seats <= MAX_CAPACITY:
        raise RsvpError(f"capacity must be between 1 and {MAX_CAPACITY}")
    return seats


def validate_hold_minutes(value: object) -> int:
    """How long a seat is held before claiming: 1..10080 minutes."""
    minutes = _as_int(value, "hold_minutes")
    if not 1 <= minutes <= MAX_HOLD_MINUTES:
        raise RsvpError(f"hold_minutes must be between 1 and {MAX_HOLD_MINUTES}")
    return minutes


# ---------------------------------------------------------------------------
# Instants
# ---------------------------------------------------------------------------


def parse_instant(value: object, where: str = "instant") -> datetime:
    """Parse an ISO 8601 timestamp into an aware UTC ``datetime``.

    Naive input is read as UTC rather than local time: two people in two time
    zones must never disagree about whether a hold has run out.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise RsvpError(f"{where}: expected an ISO 8601 timestamp")
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            raise RsvpError(f"{where}: {value!r} is not an ISO 8601 timestamp") from None
    else:
        raise RsvpError(f"{where}: expected an ISO 8601 timestamp")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def format_instant(value: object) -> str:
    """Format an instant as ``2026-12-11T15:39:04Z`` (second precision)."""
    return parse_instant(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def hold_deadline(now: object, hold_minutes: int) -> str:
    """The instant a hold taken at ``now`` runs out."""
    moment = parse_instant(now)
    return format_instant(moment + timedelta(minutes=hold_minutes))


# ---------------------------------------------------------------------------
# Seat accounting
# ---------------------------------------------------------------------------


def _is_holding(entry: dict, now: datetime) -> bool:
    """Whether this entry is occupying a seat right now."""
    if entry.get("status") == CONFIRMED:
        return True
    if entry.get("status") != PENDING:
        return False
    deadline = entry.get("hold_until")
    if not deadline:
        # A pending reservation with no deadline would hold a seat forever.
        return False
    return parse_instant(deadline) > now


def seat_summary(entries: Iterable[dict], capacity: int) -> dict:
    """Count the seats a (reconciled) list occupies.

    ``seats_left`` never goes below zero: when a capacity is lowered under the
    number of seats already held, the holders keep their seats and the list
    reports ``overbooked`` instead of a negative number of free seats.
    """
    counts = {PENDING: 0, CONFIRMED: 0, WAITLISTED: 0, CANCELLED: 0}
    for entry in entries:
        status = entry.get("status")
        if status in counts:
            counts[status] += 1
    taken = counts[PENDING] + counts[CONFIRMED]
    return {
        "capacity": capacity,
        "confirmed": counts[CONFIRMED],
        "pending": counts[PENDING],
        "waitlisted": counts[WAITLISTED],
        "cancelled": counts[CANCELLED],
        "taken": taken,
        "seats_left": max(0, capacity - taken),
        "overbooked": max(0, taken - capacity),
    }


def waitlist_positions(entries: Iterable[dict]) -> dict:
    """Map each waitlisted e-mail to its 1-based place in the queue."""
    queued = sorted(
        (entry for entry in entries if entry.get("status") == WAITLISTED),
        key=lambda entry: (entry["seq"], entry["email"]),
    )
    return {entry["email"]: index for index, entry in enumerate(queued, start=1)}


# ---------------------------------------------------------------------------
# The one interesting function
# ---------------------------------------------------------------------------


def reconcile(
    entries: Iterable[dict],
    capacity: int,
    now: object,
    hold_minutes: int,
) -> list[dict]:
    """Return the list as it should be at ``now``, in reservation order.

    Expired holds are cancelled, then free seats are handed to the waitlist in
    ``seq`` order with a fresh hold each. Entries are copied, so the input is
    never mutated -- callers decide what to write back.
    """
    moment = parse_instant(now)
    deadline = hold_deadline(moment, hold_minutes)
    plan = [dict(entry) for entry in sorted(
        entries, key=lambda entry: (entry["seq"], entry["email"])
    )]

    # 1. A hold that has run out is not a seat.
    for entry in plan:
        if entry.get("status") != PENDING:
            continue
        until = entry.get("hold_until")
        if not until or parse_instant(until) <= moment:
            entry["status"] = CANCELLED
            entry["hold_until"] = None
            entry["reason"] = REASON_EXPIRED

    # 2. Free seats go to the front of the queue.
    taken = sum(1 for entry in plan if _is_holding(entry, moment))
    for entry in plan:
        if taken >= capacity:
            break
        if entry.get("status") == WAITLISTED:
            entry["status"] = PENDING
            entry["hold_until"] = deadline
            entry["reason"] = None
            taken += 1

    return plan


def change_report(before: Iterable[dict], after: Iterable[dict]) -> dict:
    """Describe what ``reconcile`` changed, for the caller to show the user."""
    previous = {entry["email"]: entry for entry in before}
    expired: list[str] = []
    promoted: list[str] = []
    for entry in after:
        old = previous.get(entry["email"])
        if old is None or old.get("status") == entry.get("status"):
            continue
        if entry.get("status") == PENDING and old.get("status") == WAITLISTED:
            promoted.append(entry["email"])
        elif entry.get("status") == CANCELLED and entry.get("reason") == REASON_EXPIRED:
            expired.append(entry["email"])
    return {"expired": expired, "promoted": promoted}


def next_seq(entries: Iterable[dict]) -> int:
    """One past the highest ticket number seen, so the queue keeps its order."""
    highest: Optional[int] = None
    for entry in entries:
        seq = entry.get("seq")
        if isinstance(seq, int) and (highest is None or seq > highest):
            highest = seq
    return (highest or 0) + 1

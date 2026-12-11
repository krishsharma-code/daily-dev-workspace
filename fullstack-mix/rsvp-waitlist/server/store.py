"""SQLite storage for events and their reservations.

Two tables, no ORM. ``events`` holds the seats on offer and how long a hold
lasts; ``reservations`` is keyed by ``(event_id, email)``, which is the whole
idempotency story -- reserving twice with the same address is one ticket, not
two, and the unique ``(event_id, seq)`` index keeps ticket numbers dense and
ordered.

Every write settles the seat plan first (see :func:`rsvp.reconcile`), so the
state on disk is never "pending until someone looks at it": a cancelled seat is
handed on in the same transaction that freed it.

Use ``":memory:"`` for tests and demos, or a file path to keep events across
restarts.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Optional

from rsvp import (
    CANCELLED,
    CONFIRMED,
    PENDING,
    REASON_GUEST,
    WAITLISTED,
    RsvpError,
    change_report,
    clean_event_name,
    display_name,
    format_instant,
    next_seq,
    normalise_email,
    parse_instant,
    reconcile,
    seat_summary,
    validate_capacity,
    validate_hold_minutes,
    waitlist_positions,
)

__all__ = [
    "EventStore",
    "NotFound",
    "StoreError",
    "slugify",
]

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    capacity      INTEGER NOT NULL,
    hold_minutes  INTEGER NOT NULL,
    starts_at     TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservations (
    event_id    TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    email       TEXT NOT NULL,
    name        TEXT NOT NULL,
    seq         INTEGER NOT NULL,
    status      TEXT NOT NULL,
    hold_until  TEXT,
    reason      TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (event_id, email)
);

CREATE UNIQUE INDEX IF NOT EXISTS reservations_by_ticket
    ON reservations(event_id, seq);
"""


class StoreError(ValueError):
    """Raised for input the store refuses (bad fields, impossible actions)."""


class NotFound(StoreError):
    """Raised when an event does not exist."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _moment(now: Optional[object]) -> datetime:
    return parse_instant(now) if now is not None else _now()


def slugify(text: str) -> str:
    """Turn an event name into a stable, URL-safe id."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:64].strip("-")
    if not slug:
        raise StoreError("event name must contain at least one letter or digit")
    return slug


class EventStore:
    """Events and their reservations, backed by a single SQLite connection."""

    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "EventStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- events ------------------------------------------------------------

    def create_event(
        self,
        name: object,
        capacity: object,
        hold_minutes: object = 15,
        starts_at: object = None,
        event_id: object = None,
        now: Optional[object] = None,
    ) -> dict:
        """Create an event. The id is a slug of the name unless one is given."""
        try:
            clean_name = clean_event_name(name)
            seats = validate_capacity(capacity)
            hold = validate_hold_minutes(hold_minutes)
        except RsvpError as exc:
            raise StoreError(str(exc)) from exc
        start = None
        if starts_at not in (None, ""):
            if not isinstance(starts_at, str):
                raise StoreError("starts_at must be an ISO 8601 string")
            start = format_instant(starts_at)
        identifier = event_id if event_id is not None else slugify(clean_name)
        if not isinstance(identifier, str) or not _ID_RE.match(identifier):
            raise StoreError("event id must be lowercase letters, digits and dashes")
        stamp = format_instant(_moment(now))

        with self._lock:
            if self._conn.execute(
                "SELECT 1 FROM events WHERE id = ?", (identifier,)
            ).fetchone():
                raise StoreError(f"an event called {identifier!r} already exists")
            self._conn.execute(
                "INSERT INTO events (id, name, capacity, hold_minutes, starts_at,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (identifier, clean_name, seats, hold, start, stamp),
            )
            self._conn.commit()
        return self.event_view(identifier, now=now)

    def list_events(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY created_at, id"
            ).fetchall()
        return [_event_row(row) for row in rows]

    def get_event(self, event_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM events WHERE id = ?", (event_id,)
            ).fetchone()
        return _event_row(row) if row else None

    def delete_event(self, event_id: str) -> bool:
        """Delete an event and, by cascade, every reservation on it."""
        with self._lock:
            cursor = self._conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def set_capacity(
        self, event_id: str, capacity: object, now: Optional[object] = None
    ) -> dict:
        """Change the seats on offer, then settle the queue.

        Raising the capacity promotes the waitlist immediately; lowering it
        below the seats already held never evicts anyone -- the event simply
        reports itself as overbooked until it is back under the limit.
        """
        try:
            seats = validate_capacity(capacity)
        except RsvpError as exc:
            raise StoreError(str(exc)) from exc
        event = self._require(event_id)
        moment = _moment(now)
        with self._lock:
            self._conn.execute(
                "UPDATE events SET capacity = ? WHERE id = ?", (seats, event_id)
            )
            self._conn.commit()
        return self.event_view(event["id"], now=moment)

    # -- reservations ------------------------------------------------------

    def reserve(
        self,
        event_id: str,
        email: object,
        name: object = None,
        now: Optional[object] = None,
    ) -> dict:
        """Take a ticket: a held seat if one is free, otherwise a place in line.

        Reserving again with the same address is not an error and does not move
        anyone in the queue; it returns the existing ticket with
        ``created: False``. A cancelled guest who comes back gets a *new*
        ticket number, so they join the back of the line rather than reclaiming
        the seat they gave up.
        """
        event = self._require(event_id)
        clean_email = self._email(email)
        clean_name = self._name(name, clean_email)
        moment = _moment(now)
        stamp = format_instant(moment)

        with self._lock:
            existing = self._entry_locked(event_id, clean_email)
            created = False
            if existing is None:
                self._conn.execute(
                    "INSERT INTO reservations (event_id, email, name, seq, status,"
                    " hold_until, reason, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                    (
                        event_id,
                        clean_email,
                        clean_name,
                        next_seq(self._entries_locked(event_id)),
                        WAITLISTED,
                        stamp,
                        stamp,
                    ),
                )
                created = True
            elif existing["status"] == CANCELLED:
                self._conn.execute(
                    "UPDATE reservations SET name = ?, seq = ?, status = ?,"
                    " hold_until = NULL, reason = NULL, updated_at = ?"
                    " WHERE event_id = ? AND email = ?",
                    (
                        clean_name,
                        next_seq(self._entries_locked(event_id)),
                        WAITLISTED,
                        stamp,
                        event_id,
                        clean_email,
                    ),
                )
                created = True
            elif clean_name != existing["name"]:
                self._conn.execute(
                    "UPDATE reservations SET name = ?, updated_at = ?"
                    " WHERE event_id = ? AND email = ?",
                    (clean_name, stamp, event_id, clean_email),
                )
            self._conn.commit()
            changes = self._settle_locked(event, moment)
            entry = self._entry_locked(event_id, clean_email)
        return {
            "created": created,
            "reservation": self._decorate(entry, self._positions(event_id)),
            "changes": changes,
        }

    def claim(
        self, event_id: str, email: object, now: Optional[object] = None
    ) -> dict:
        """Turn a held seat into a confirmed one.

        Claiming twice is a no-op (``claimed: False``), because a guest who
        double-taps a button should not get an error.
        """
        event = self._require(event_id)
        clean_email = self._email(email)
        moment = _moment(now)

        with self._lock:
            self._settle_locked(event, moment)
            entry = self._entry_locked(event_id, clean_email)
            if entry is None:
                raise StoreError(f"{clean_email} has no reservation on {event_id!r}")
            if entry["status"] == CONFIRMED:
                claimed = False
            elif entry["status"] == PENDING:
                self._conn.execute(
                    "UPDATE reservations SET status = ?, hold_until = NULL,"
                    " updated_at = ? WHERE event_id = ? AND email = ?",
                    (CONFIRMED, format_instant(moment), event_id, clean_email),
                )
                self._conn.commit()
                claimed = True
            elif entry["status"] == WAITLISTED:
                raise StoreError("still on the waitlist -- claim when a seat is offered")
            else:
                raise StoreError(
                    "this reservation was cancelled -- reserve again to rejoin"
                )
            entry = self._entry_locked(event_id, clean_email)
            positions = self._positions(event_id)
        return {
            "claimed": claimed,
            "reservation": self._decorate(entry, positions),
        }

    def cancel(
        self, event_id: str, email: object, now: Optional[object] = None
    ) -> dict:
        """Give a seat or a place in line up, and pass the seat on."""
        event = self._require(event_id)
        clean_email = self._email(email)
        moment = _moment(now)

        with self._lock:
            self._settle_locked(event, moment)
            entry = self._entry_locked(event_id, clean_email)
            if entry is None:
                raise StoreError(f"{clean_email} has no reservation on {event_id!r}")
            cancelled = entry["status"] != CANCELLED
            if cancelled:
                self._conn.execute(
                    "UPDATE reservations SET status = ?, hold_until = NULL,"
                    " reason = ?, updated_at = ? WHERE event_id = ? AND email = ?",
                    (CANCELLED, REASON_GUEST, format_instant(moment), event_id, clean_email),
                )
                self._conn.commit()
            changes = self._settle_locked(event, moment)
            entry = self._entry_locked(event_id, clean_email)
            positions = self._positions(event_id)
        return {
            "cancelled": cancelled,
            "reservation": self._decorate(entry, positions),
            "changes": changes,
        }

    def tick(self, event_id: str, now: Optional[object] = None) -> dict:
        """Settle expired holds now. Returns who lost and who gained a seat."""
        event = self._require(event_id)
        moment = _moment(now)
        with self._lock:
            changes = self._settle_locked(event, moment)
        return {**changes, "at": format_instant(moment)}

    # -- views -------------------------------------------------------------

    def event_view(self, event_id: str, now: Optional[object] = None) -> dict:
        """The event, its seats and every reservation -- what the API returns.

        Reading settles the list, so the numbers are true as of ``now`` rather
        than as of the last write.
        """
        event = self._require(event_id)
        moment = _moment(now)
        with self._lock:
            self._settle_locked(event, moment)
            entries = self._entries_locked(event["id"])
            positions = waitlist_positions(entries)
        return _view(event, entries, positions, moment)

    def board(self, now: Optional[object] = None) -> dict:
        """Every event with its seats -- the payload the client renders."""
        moment = _moment(now)
        events = [self.event_view(event["id"], now=moment) for event in self.list_events()]
        return {
            "now": format_instant(moment),
            "events": events,
            "counts": {
                "events": len(events),
                "seats": sum(item["seats"]["capacity"] for item in events),
                "confirmed": sum(item["seats"]["confirmed"] for item in events),
                "waitlisted": sum(item["seats"]["waitlisted"] for item in events),
            },
        }

    # -- internals ---------------------------------------------------------

    def _require(self, event_id: str) -> dict:
        event = self.get_event(event_id)
        if event is None:
            raise NotFound(f"unknown event {event_id!r}")
        return event

    @staticmethod
    def _email(email: object) -> str:
        try:
            return normalise_email(email)
        except RsvpError as exc:
            raise StoreError(str(exc)) from exc

    @staticmethod
    def _name(name: object, email: str) -> str:
        try:
            return display_name(name, email)
        except RsvpError as exc:
            raise StoreError(str(exc)) from exc

    def _entries_locked(self, event_id: str) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM reservations WHERE event_id = ? ORDER BY seq",
            (event_id,),
        ).fetchall()
        return [_entry_row(row) for row in rows]

    def _entry_locked(self, event_id: str, email: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT * FROM reservations WHERE event_id = ? AND email = ?",
            (event_id, email),
        ).fetchone()
        return _entry_row(row) if row else None

    def _positions(self, event_id: str) -> dict:
        return waitlist_positions(self._entries_locked(event_id))

    def _settle_locked(self, event: dict, moment: datetime) -> dict:
        """Reconcile the list and write back only what actually changed."""
        before = self._entries_locked(event["id"])
        plan = reconcile(before, event["capacity"], moment, event["hold_minutes"])
        report = change_report(before, plan)
        previous = {entry["email"]: entry for entry in before}
        stamp = format_instant(moment)
        for entry in plan:
            old = previous[entry["email"]]
            if (
                old["status"] == entry["status"]
                and old["hold_until"] == entry["hold_until"]
                and old["reason"] == entry["reason"]
            ):
                continue
            self._conn.execute(
                "UPDATE reservations SET status = ?, hold_until = ?, reason = ?,"
                " updated_at = ? WHERE event_id = ? AND email = ?",
                (
                    entry["status"],
                    entry["hold_until"],
                    entry["reason"],
                    stamp,
                    event["id"],
                    entry["email"],
                ),
            )
        self._conn.commit()
        return report

    @staticmethod
    def _decorate(entry: dict, positions: dict) -> dict:
        return {**entry, "waitlist_position": positions.get(entry["email"])}


# ---------------------------------------------------------------------------
# Row helpers
# ---------------------------------------------------------------------------


def _event_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "capacity": row["capacity"],
        "hold_minutes": row["hold_minutes"],
        "starts_at": row["starts_at"],
        "created_at": row["created_at"],
    }


def _entry_row(row: sqlite3.Row) -> dict:
    return {
        "email": row["email"],
        "name": row["name"],
        "seq": row["seq"],
        "status": row["status"],
        "hold_until": row["hold_until"],
        "reason": row["reason"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _view(
    event: dict, entries: list[dict], positions: dict, moment: datetime
) -> dict:
    return {
        "event": event,
        "seats": seat_summary(entries, event["capacity"]),
        "as_of": format_instant(moment),
        "reservations": [
            {**entry, "waitlist_position": positions.get(entry["email"])}
            for entry in entries
        ],
    }

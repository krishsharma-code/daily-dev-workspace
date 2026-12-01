"""The pantry engine: quantities, expiry buckets and first-expired-first-out.

Everything here is a pure function over plain dicts and dates -- no database, no
clock, no I/O -- so the rules that matter (which batch gets eaten first, what
counts as "expiring soon", how much was wasted) are testable in isolation.

Two rules shape the whole module:

* **Expiry is a day, not a timestamp.** Stock is stored as ``YYYY-MM-DD``, so
  "expires today" and "expired yesterday" can never depend on the hour a request
  arrives.
* **Expired stock is never eaten.** :func:`fefo_plan` only allocates batches
  that are still good; anything past its date has to be discarded explicitly,
  which is what makes the waste figure honest instead of invisible.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Iterable, Optional

__all__ = [
    "DEFAULT_WARN_DAYS",
    "MAX_NAME",
    "PantryError",
    "UNITS",
    "days_until",
    "expiry_bucket",
    "fefo_plan",
    "format_day",
    "normalise_quantity",
    "normalise_unit",
    "normalise_warn_days",
    "parse_day",
    "slugify",
    "summarise",
    "waste_summary",
]

#: How many days before its date a batch starts counting as "expiring soon".
DEFAULT_WARN_DAYS = 7

#: Longest accepted item name, in characters.
MAX_NAME = 80

#: Units are opaque labels -- nothing is converted between them. One item has
#: one unit for its whole life, which keeps every total exact.
UNITS = ("pcs", "g", "ml", "pack")

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


class PantryError(ValueError):
    """Raised when a value cannot be accepted as pantry data."""


# ---------------------------------------------------------------------------
# Days and dates
# ---------------------------------------------------------------------------


def parse_day(value: object) -> date:
    """Parse ``YYYY-MM-DD`` (or a :class:`date`) into a plain day."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise PantryError("expected a date as YYYY-MM-DD")
    text = value.strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise PantryError(f"{text!r} is not a date in YYYY-MM-DD form") from exc


def format_day(day: date) -> str:
    """Render a day the way the store keeps it."""
    return day.isoformat()


def days_until(expires_on: object, today: object) -> Optional[int]:
    """Days from ``today`` until ``expires_on``; ``None`` when stock never expires.

    Zero means it expires today, negative means it is already past.
    """
    if expires_on in (None, ""):
        return None
    return (parse_day(expires_on) - parse_day(today)).days


def expiry_bucket(
    expires_on: object,
    today: object,
    warn_days: int = DEFAULT_WARN_DAYS,
) -> str:
    """Classify a batch as ``expired``, ``soon``, ``fresh`` or ``none``."""
    warn_days = normalise_warn_days(warn_days)
    left = days_until(expires_on, today)
    if left is None:
        return "none"
    if left < 0:
        return "expired"
    if left <= warn_days:
        return "soon"
    return "fresh"


def normalise_warn_days(value: object) -> int:
    """A non-negative whole number of days for the "soon" window."""
    if value is None:
        return DEFAULT_WARN_DAYS
    if isinstance(value, bool) or not isinstance(value, int):
        raise PantryError("warn_days must be a whole number of days")
    if value < 0:
        raise PantryError("warn_days cannot be negative")
    return value


# ---------------------------------------------------------------------------
# Names, units and quantities
# ---------------------------------------------------------------------------


def slugify(text: object) -> str:
    """Turn a name into a stable, URL-safe id (``"Basmati Rice"`` -> ``basmati-rice``)."""
    if not isinstance(text, str):
        raise PantryError("name must be text")
    slug = _NOT_SLUG.sub("-", text.strip().lower()).strip("-")[:64].strip("-")
    if not slug or not _SLUG_RE.match(slug):
        raise PantryError(f"{text!r} does not produce a usable id")
    return slug


def normalise_unit(value: object) -> str:
    """One of :data:`UNITS`, lower-cased."""
    if not isinstance(value, str):
        raise PantryError("unit must be text")
    unit = value.strip().lower()
    if unit not in UNITS:
        raise PantryError(f"unit must be one of {', '.join(UNITS)}")
    return unit


def normalise_quantity(value: object, field: str = "quantity") -> int:
    """A positive whole number of units.

    Floats and numeric strings are refused rather than coerced: half a gram or a
    ``"200"`` that silently becomes a different unit are both worse than an
    error at the door.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise PantryError(f"{field} must be a whole number")
    if value <= 0:
        raise PantryError(f"{field} must be greater than zero")
    return value


# ---------------------------------------------------------------------------
# First-expired-first-out
# ---------------------------------------------------------------------------


def _batch_key(batch: dict) -> tuple:
    """Sort key: soonest expiry first, then oldest arrival, then id.

    Batches with no expiry sort last -- they are the fallback, not the
    preference -- and the trailing id keeps the order stable when two batches
    share a date and an arrival stamp.
    """
    expires = batch.get("expires_on")
    return (
        expires in (None, ""),
        expires or "",
        batch.get("added_at") or "",
        batch.get("id") or "",
    )


def _remaining(batch: dict) -> int:
    value = batch.get("remaining", batch.get("quantity", 0))
    return value if isinstance(value, int) and value > 0 else 0


def fefo_plan(batches: Iterable[dict], want: object, today: object) -> dict:
    """Plan which batches a consumption of ``want`` units should come from.

    Only unexpired stock with something left is considered, and the plan is
    all-or-nothing: if the good stock cannot cover ``want``, the caller gets
    ``complete: False`` with a ``shortfall`` and should apply nothing.

    Returns a dict with ``allocations`` (batch id, quantity, expiry, in the order
    they will be used), ``taken``, ``shortfall``, ``complete``, ``available`` and
    ``expired`` (what is sitting past its date, so the caller can suggest
    discarding it instead of eating it).
    """
    want = normalise_quantity(want)
    today = parse_day(today)

    usable: list[dict] = []
    expired = 0
    available = 0
    for batch in batches:
        left = _remaining(batch)
        if not left:
            continue
        available += left
        if expiry_bucket(batch.get("expires_on"), today) == "expired":
            expired += left
        else:
            usable.append(batch)

    allocations: list[dict] = []
    outstanding = want
    for batch in sorted(usable, key=_batch_key):
        if outstanding <= 0:
            break
        take = min(_remaining(batch), outstanding)
        allocations.append(
            {
                "batch_id": batch.get("id"),
                "quantity": take,
                "expires_on": batch.get("expires_on") or None,
            }
        )
        outstanding -= take

    taken = want - outstanding
    return {
        "want": want,
        "allocations": allocations,
        "taken": taken,
        "shortfall": outstanding,
        "complete": outstanding == 0,
        "available": available - expired,
        "expired": expired,
    }


def discard_plan(batches: Iterable[dict], want: object, today: object) -> dict:
    """Plan a discard. Expired stock goes first; good stock only fills the gap.

    Throwing away food that is still edible is allowed but is counted as waste
    either way, so the order only decides *which* batch the record points at.
    """
    want = normalise_quantity(want)
    today = parse_day(today)

    expired_batches: list[dict] = []
    fresh_batches: list[dict] = []
    for batch in batches:
        if not _remaining(batch):
            continue
        if expiry_bucket(batch.get("expires_on"), today) == "expired":
            expired_batches.append(batch)
        else:
            fresh_batches.append(batch)

    allocations: list[dict] = []
    outstanding = want
    for batch in sorted(expired_batches, key=_batch_key) + sorted(
        fresh_batches, key=_batch_key
    ):
        if outstanding <= 0:
            break
        take = min(_remaining(batch), outstanding)
        allocations.append(
            {
                "batch_id": batch.get("id"),
                "quantity": take,
                "expires_on": batch.get("expires_on") or None,
            }
        )
        outstanding -= take

    return {
        "want": want,
        "allocations": allocations,
        "taken": want - outstanding,
        "shortfall": outstanding,
        "complete": outstanding == 0,
    }


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------


def summarise(
    batches: Iterable[dict],
    today: object,
    warn_days: int = DEFAULT_WARN_DAYS,
) -> dict:
    """Totals for one item's live stock, split by expiry bucket.

    Only batches with something left count, and a batch is counted once, under
    the bucket its own expiry falls into -- so ``total`` is always the sum of
    the four buckets.
    """
    warn_days = normalise_warn_days(warn_days)
    today = parse_day(today)

    buckets = {"expired": 0, "soon": 0, "fresh": 0, "no_expiry": 0}
    next_expiry: Optional[str] = None
    live = 0

    for batch in batches:
        left = _remaining(batch)
        if not left:
            continue
        live += 1
        bucket = expiry_bucket(batch.get("expires_on"), today, warn_days)
        buckets["no_expiry" if bucket == "none" else bucket] += left
        expires = batch.get("expires_on") or None
        if expires and (next_expiry is None or expires < next_expiry):
            next_expiry = expires

    total = sum(buckets.values())
    return {
        "total": total,
        "batches": live,
        "next_expiry": next_expiry,
        "days_left": days_until(next_expiry, today),
        **buckets,
    }


def waste_summary(
    events: Iterable[dict],
    today: object,
    days: int = 30,
) -> dict:
    """Consumed versus discarded over the last ``days`` days, inclusive of today.

    ``percent`` is the share of everything that left the shelf which was thrown
    away, rounded to one decimal -- the single number that tells you whether the
    pantry is being bought well.
    """
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise PantryError("days must be a positive whole number")
    end = parse_day(today)
    start = end.fromordinal(end.toordinal() - days + 1)

    consumed = 0
    discarded = 0
    for event in events:
        kind = event.get("kind")
        if kind not in ("consume", "discard"):
            continue
        try:
            day = parse_day(event.get("day"))
        except PantryError:
            continue
        if not start <= day <= end:
            continue
        quantity = event.get("quantity") or 0
        if kind == "consume":
            consumed += quantity
        else:
            discarded += quantity

    gone = consumed + discarded
    return {
        "window": {"start": format_day(start), "end": format_day(end), "days": days},
        "consumed": consumed,
        "discarded": discarded,
        "percent": round(discarded * 100.0 / gone, 1) if gone else 0.0,
    }

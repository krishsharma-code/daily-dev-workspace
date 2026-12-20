"""The leave engine: dated credit lots, earliest-expiry-first draws, capped carry.

A leave balance is not one number that goes up and down. It is a pile of
**credit lots**, each with the day it was credited and the day it expires:

* the monthly accrual credits a lot on the 1st of the month, expiring on
  31 December of that leave year;
* a year-end carry-forward credits one more lot in January, expiring a few
  months later (31 March by default);
* a manual grant credits whatever HR decides to hand out.

A request draws from those lots **earliest expiry first**, so the days that are
about to lapse are the days that get used -- the standard rule, and the one that
stops people losing leave they had already earned. A lot that expires with days
still on it lapses and is recorded; it is never silently rolled into next year.

Everything here is a pure function over plain values (no sockets, no SQLite, no
clock), which is what makes the awkward parts -- pro-rata accrual for a mid-month
joiner, a half day, a carry-forward cap -- cheap to test.

Amounts are floats rounded to two decimals: half days are 0.5 and a pro-rata
month is something like 1.02. All comparisons use :data:`EPS` so a sum of
rounded values never fails an equality check by one float bit.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable, Optional, Sequence

__all__ = [
    "APPROVED",
    "CANCELLED",
    "DEFAULT_CARRY_CAP",
    "DEFAULT_CARRY_MONTHS",
    "DEFAULT_MONTHLY_ACCRUAL",
    "DEFAULT_WEEKEND",
    "EPS",
    "HALF",
    "PENDING",
    "PORTIONS",
    "REJECTED",
    "SOURCE_ACCRUAL",
    "SOURCE_CARRY",
    "SOURCE_GRANT",
    "STATUSES",
    "FULL",
    "Draw",
    "Lot",
    "LeaveError",
    "accrual_for_month",
    "add_months",
    "available",
    "carry_expiry",
    "draw",
    "format_date",
    "leave_year",
    "month_end",
    "month_start",
    "months_between",
    "overlaps",
    "parse_date",
    "request_days",
    "round_days",
    "rollover_plan",
    "working_days",
    "year_end",
]

#: Request states. Only ``pending`` and ``approved`` block another request.
PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
CANCELLED = "cancelled"
STATUSES = (PENDING, APPROVED, REJECTED, CANCELLED)

#: A request is either a full day (or range) or a single half day.
FULL = "full"
HALF = "half"
PORTIONS = (FULL, HALF)

SOURCE_ACCRUAL = "accrual"
SOURCE_CARRY = "carry"
SOURCE_GRANT = "grant"

#: Saturday and Sunday, as :meth:`datetime.date.weekday` numbers.
DEFAULT_WEEKEND = frozenset({5, 6})

DEFAULT_MONTHLY_ACCRUAL = 1.5
DEFAULT_CARRY_CAP = 30.0
DEFAULT_CARRY_MONTHS = 3

#: Tolerance for comparing day counts that went through ``round(..., 2)``.
EPS = 1e-9

HALF_DAY = 0.5


class LeaveError(ValueError):
    """Raised for input the engine refuses."""


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def parse_date(value: object, *, where: str = "date") -> date:
    """Parse an ISO date (``YYYY-MM-DD``) or a full ISO timestamp's date part."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None or value == "":
        raise LeaveError(f"{where} is required")
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise LeaveError(f"{where} must be an ISO date like 2026-12-31, got {text!r}") from exc


def format_date(value: date) -> str:
    """The wire format: ``YYYY-MM-DD``."""
    return value.isoformat()


def month_start(value: date) -> date:
    return value.replace(day=1)


def month_end(value: date) -> date:
    """The last day of ``value``'s month."""
    return date(value.year, value.month, calendar.monthrange(value.year, value.month)[1])


def add_months(value: date, months: int) -> date:
    """Shift by whole months, clamping the day to the target month's length."""
    index = value.month - 1 + months
    year = value.year + index // 12
    month = index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def leave_year(value: date) -> int:
    """Leave years are calendar years here (see the README for the trade-off)."""
    return value.year


def year_end(year: int) -> date:
    return date(year, 12, 31)


def carry_expiry(year: int, carry_months: int) -> date:
    """When a carry-forward lot credited in January of ``year + 1`` runs out."""
    months = max(int(carry_months), 1)
    return month_end(add_months(date(year + 1, 1, 1), months - 1))


def months_between(start: date, end: date) -> list[date]:
    """Every month start from ``start``'s month through ``end``'s month."""
    if end < start:
        return []
    out: list[date] = []
    cursor = month_start(start)
    last = month_start(end)
    while cursor <= last:
        out.append(cursor)
        cursor = add_months(cursor, 1)
    return out


def round_days(value: float) -> float:
    """Two decimals, half-up, with ``-0.0`` folded to ``0.0``."""
    rounded = round(float(value) + 0.0, 2)
    return 0.0 if rounded == 0 else rounded


def _is_working(day: date, holidays: frozenset[date], weekend: frozenset[int]) -> bool:
    return day.weekday() not in weekend and day not in holidays


def working_days(
    start: date,
    end: date,
    holidays: Iterable[date] = (),
    weekend: frozenset[int] = DEFAULT_WEEKEND,
) -> int:
    """Count days from ``start`` to ``end`` inclusive, skipping weekends and holidays."""
    if end < start:
        raise LeaveError("the end date cannot be before the start date")
    closed = frozenset(holidays)
    return sum(
        1
        for offset in range((end - start).days + 1)
        if _is_working(start + timedelta(days=offset), closed, weekend)
    )


def overlaps(
    start: date, end: date, other_start: date, other_end: date
) -> bool:
    """Two inclusive date ranges share at least one day."""
    return start <= other_end and other_start <= end


# ---------------------------------------------------------------------------
# Accrual
# ---------------------------------------------------------------------------


def accrual_for_month(
    month: date,
    joined_on: date,
    monthly_accrual: float,
    holidays: Iterable[date] = (),
    weekend: frozenset[int] = DEFAULT_WEEKEND,
) -> float:
    """The credit for one month, pro-rated by working days for a mid-month joiner.

    Someone who joins on the 15th earns the share of the month they could
    actually have worked -- measured in working days, so a joiner on the 30th of
    a month with two holidays and a weekend gets nothing, which is right.
    """
    if monthly_accrual <= 0:
        return 0.0
    first = month_start(month)
    last = month_end(month)
    if joined_on > last:
        return 0.0
    closed = frozenset(holidays)
    if joined_on <= first:
        return round_days(monthly_accrual)
    total = working_days(first, last, closed, weekend)
    if total == 0:
        return 0.0
    served = working_days(joined_on, last, closed, weekend)
    if served == 0:
        return 0.0
    return round_days(monthly_accrual * served / total)


# ---------------------------------------------------------------------------
# Lots
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Lot:
    """One dated credit: ``remaining`` of ``days`` left, valid until ``expires_on``."""

    id: int
    days: float
    remaining: float
    credited_on: date
    expires_on: date
    source: str = SOURCE_ACCRUAL

    def live_at(self, as_of: date) -> bool:
        """Usable on ``as_of``: already credited, not yet expired, days left."""
        return (
            self.credited_on <= as_of <= self.expires_on
            and self.remaining > EPS
        )

    def as_dict(self, as_of: Optional[date] = None) -> dict:
        payload = {
            "id": self.id,
            "days": round_days(self.days),
            "remaining": round_days(self.remaining),
            "credited_on": format_date(self.credited_on),
            "expires_on": format_date(self.expires_on),
            "source": self.source,
        }
        if as_of is not None:
            payload["live"] = self.live_at(as_of)
            payload["expired"] = as_of > self.expires_on
        return payload


@dataclass(frozen=True)
class Draw:
    """How much of a request came out of one lot."""

    lot_id: int
    days: float
    expires_on: date


def available(lots: Iterable[Lot], as_of: date) -> float:
    """Days that could be taken on ``as_of`` without overdrawing."""
    return round_days(sum(lot.remaining for lot in lots if lot.live_at(as_of)))


def _draw_order(lot: Lot) -> tuple[date, date, int]:
    # Earliest expiry first; ties settle on credit date, then id, so the order
    # is total and a test can pin it down.
    return (lot.expires_on, lot.credited_on, lot.id)


def draw(lots: Sequence[Lot], need: float, as_of: date) -> tuple[list[Draw], float]:
    """Spend ``need`` days from the soonest-to-expire lots first.

    Returns the draws and whatever could not be covered (``0.0`` when the
    balance was enough). It does not raise on a shortfall -- the caller decides
    whether a negative balance is allowed, and by how much.
    """
    if need <= EPS:
        raise LeaveError("a leave request must take at least half a day")
    ordered = sorted((lot for lot in lots if lot.live_at(as_of)), key=_draw_order)
    left = round_days(need)
    draws: list[Draw] = []
    for lot in ordered:
        if left <= EPS:
            break
        take = round_days(min(lot.remaining, left))
        if take <= EPS:
            continue
        draws.append(Draw(lot_id=lot.id, days=take, expires_on=lot.expires_on))
        left = round_days(left - take)
    return draws, round_days(max(left, 0.0))


def apply_draws(lots: Iterable[Lot], draws: Iterable[Draw]) -> list[Lot]:
    """A copy of ``lots`` with each draw subtracted from its lot."""
    taken: dict[int, float] = {}
    for entry in draws:
        taken[entry.lot_id] = round_days(taken.get(entry.lot_id, 0.0) + entry.days)
    out: list[Lot] = []
    for lot in lots:
        spent = taken.get(lot.id, 0.0)
        if spent <= EPS:
            out.append(lot)
        else:
            out.append(
                Lot(
                    id=lot.id,
                    days=lot.days,
                    remaining=round_days(max(lot.remaining - spent, 0.0)),
                    credited_on=lot.credited_on,
                    expires_on=lot.expires_on,
                    source=lot.source,
                )
            )
    return out


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def request_days(
    start: date,
    end: date,
    portion: str = FULL,
    holidays: Iterable[date] = (),
    weekend: frozenset[int] = DEFAULT_WEEKEND,
) -> float:
    """How many days a request actually costs, weekends and holidays excluded."""
    if portion not in PORTIONS:
        raise LeaveError(f"portion must be one of {', '.join(PORTIONS)}")
    if end < start:
        raise LeaveError("the end date cannot be before the start date")
    closed = frozenset(holidays)
    if portion == HALF:
        if start != end:
            raise LeaveError("a half day has to be a single date")
        if not _is_working(start, closed, weekend):
            raise LeaveError("a half day has to fall on a working day")
        return HALF_DAY
    days = working_days(start, end, closed, weekend)
    if days == 0:
        raise LeaveError("that range has no working days in it")
    return float(days)


# ---------------------------------------------------------------------------
# Year end
# ---------------------------------------------------------------------------


def rollover_plan(
    lots: Sequence[Lot],
    year: int,
    carry_cap: float = DEFAULT_CARRY_CAP,
    carry_months: int = DEFAULT_CARRY_MONTHS,
) -> dict:
    """What happens to the lots standing at the end of ``year``.

    Lots expiring exactly on 31 December are pooled: up to ``carry_cap`` days
    move into one carry lot that expires after ``carry_months`` months, and the
    rest lapses. Lots that expired earlier in the year are reported separately
    as ``stale`` -- those days were already lost, and a year-end run must not
    resurrect them.
    """
    cutoff = year_end(year)
    ending = [
        lot for lot in lots if lot.expires_on == cutoff and lot.remaining > EPS
    ]
    stale = [
        lot for lot in lots if lot.expires_on < cutoff and lot.remaining > EPS
    ]
    leftover = round_days(sum(lot.remaining for lot in ending))
    cap = max(float(carry_cap), 0.0)
    carried = round_days(min(leftover, cap))
    return {
        "year": year,
        "leftover": leftover,
        "carried": carried,
        "lapsed": round_days(leftover - carried),
        "stale": round_days(sum(lot.remaining for lot in stale)),
        "stale_lots": [lot.id for lot in stale],
        "carry_lots": [lot.id for lot in ending],
        "credits_on": format_date(date(year + 1, 1, 1)),
        "expires_on": format_date(carry_expiry(year, carry_months)),
    }

"""Fair on-call / shift rota planning for small teams.

Pure standard library, no I/O. Feed the engine a list of people and a date
range; get back a deterministic roster plus a fairness report.

The scheduler is greedy but balanced:

1. Every slot goes to the eligible person with the fewest shifts so far.
2. Ties go to whoever was assigned longest ago (never-assigned people first),
   which produces a clean round-robin instead of a blocked one.
3. A person is skipped when they are marked unavailable that day, or when they
   have already hit their ``max_shifts`` cap.
4. Nobody takes two slots on the same day unless there is no other option;
   a slot is left unfilled only when no eligible person is left.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "MAX_SPAN_DAYS",
    "RotaError",
    "RotaPerson",
    "WEEKDAY_NAMES",
    "build_roster",
    "coerce_max_shifts",
    "format_day",
    "normalise_people",
    "normalise_weekdays",
    "parse_day",
]

#: Longest range the planner will accept, in calendar days.
MAX_SPAN_DAYS = 366

#: Slots per day is capped so a typo cannot ask for a thousand rows.
MAX_SLOTS_PER_DAY = 24

#: Monday first, matching ``datetime.date.weekday()``.
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_ALL_DAYS = tuple(range(7))


class RotaError(ValueError):
    """Raised when a roster request cannot be honoured."""


@dataclass(frozen=True)
class RotaPerson:
    """A normalised roster participant."""

    index: int
    id: str
    name: str
    max_shifts: int | None
    unavailable: frozenset[date]


def parse_day(value: str | date) -> date:
    """Parse an ISO date (``YYYY-MM-DD``) or pass a :class:`date` through."""
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise RotaError(f"expected an ISO date (YYYY-MM-DD), got {value!r}") from exc


def format_day(day: date) -> str:
    """Render a date as ``YYYY-MM-DD``."""
    return day.isoformat()


def coerce_max_shifts(value: Any, label: str = "max_shifts") -> int | None:
    """Validate a shift cap: ``None`` (unlimited) or a whole number >= 0."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise RotaError(f"{label} must be a whole number or null")
    if value < 0:
        raise RotaError(f"{label} must be zero or more")
    return value


def normalise_weekdays(value: Any = None) -> tuple[int, ...]:
    """Return the allowed weekdays as sorted numbers (0 = Monday).

    Accepts ``None`` (every day), ``"daily"``/``"*"``, names in any case
    (``"mon,wed,fri"``), numbers (``"0,2,4"``), or a list mixing both.
    """
    if value is None:
        return _ALL_DAYS

    if isinstance(value, str):
        text = value.strip().lower()
        if not text or text in {"daily", "all", "everyday", "every-day", "*"}:
            return _ALL_DAYS
        parts: list[Any] = [part for part in re.split(r"[,\s]+", text) if part]
    elif isinstance(value, (list, tuple, set, frozenset)):
        parts = list(value)
    else:
        raise RotaError("weekdays must be a list of day names or numbers")

    days: set[int] = set()
    for part in parts:
        if isinstance(part, bool):
            raise RotaError(f"unknown weekday {part!r}")
        if isinstance(part, int):
            if not 0 <= part <= 6:
                raise RotaError(f"weekday numbers must be 0-6, got {part}")
            days.add(part)
            continue
        token = str(part).strip().lower()
        if not token:
            continue
        if token.isdigit():
            number = int(token)
            if not 0 <= number <= 6:
                raise RotaError(f"weekday numbers must be 0-6, got {token!r}")
            days.add(number)
            continue
        key = token[:3]
        if key not in WEEKDAY_NAMES:
            raise RotaError(f"unknown weekday {part!r}")
        days.add(WEEKDAY_NAMES.index(key))

    if not days:
        raise RotaError("weekdays must name at least one day")
    return tuple(sorted(days))


def normalise_people(people: Iterable[Mapping[str, Any]] | None) -> list[RotaPerson]:
    """Validate and freeze the participant list.

    Each person needs a non-empty ``id`` and may carry ``name``,
    ``max_shifts`` and ``unavailable`` (a list of ISO dates).
    """
    if people is None:
        raise RotaError("at least one person is required")

    result: list[RotaPerson] = []
    seen: set[str] = set()
    for index, raw in enumerate(people):
        if not isinstance(raw, Mapping):
            raise RotaError(f"person #{index + 1} must be an object")

        person_id = raw.get("id")
        if not isinstance(person_id, str) or not person_id.strip():
            raise RotaError(f"person #{index + 1} needs a non-empty id")
        person_id = person_id.strip()
        if person_id in seen:
            raise RotaError(f"duplicate person id {person_id!r}")
        seen.add(person_id)

        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            name = person_id

        max_shifts = coerce_max_shifts(raw.get("max_shifts"), f"max_shifts for {person_id!r}")

        unavailable_raw = raw.get("unavailable") or ()
        if isinstance(unavailable_raw, (str, date)):
            unavailable_raw = [unavailable_raw]
        if not isinstance(unavailable_raw, (list, tuple, set, frozenset)):
            raise RotaError(f"unavailable for {person_id!r} must be a list of dates")
        unavailable = {parse_day(day) for day in unavailable_raw}

        result.append(
            RotaPerson(
                index=index,
                id=person_id,
                name=name.strip(),
                max_shifts=max_shifts,
                unavailable=frozenset(unavailable),
            )
        )

    if not result:
        raise RotaError("at least one person is required")
    return result


def _positive_int(value: Any, label: str, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RotaError(f"{label} must be a whole number")
    if value < 1:
        raise RotaError(f"{label} must be one or more")
    if maximum is not None and value > maximum:
        raise RotaError(f"{label} must be {maximum} or less")
    return value


def _eligible(person: RotaPerson, day: date, counts: dict[str, int]) -> bool:
    if day in person.unavailable:
        return False
    if person.max_shifts is not None and counts[person.id] >= person.max_shifts:
        return False
    return True


def _shortfall_reason(people: Sequence[RotaPerson], day: date, counts: dict[str, int]) -> str:
    away = [p for p in people if day in p.unavailable]
    at_cap = [
        p for p in people if p.max_shifts is not None and counts[p.id] >= p.max_shifts
    ]
    if len(away) == len(people):
        return "everyone is unavailable on this day"
    if len(at_cap) == len(people):
        return "every shift limit has been reached"
    return "everyone left is either away or at their shift limit"


def _pick(
    people: Sequence[RotaPerson],
    day: date,
    counts: dict[str, int],
    last_index: dict[str, int | None],
    today: set[str],
) -> tuple[RotaPerson | None, str | None]:
    candidates = [p for p in people if _eligible(p, day, counts) and p.id not in today]
    if not candidates:
        # Relax the one-shift-a-day preference before leaving a slot empty.
        candidates = [p for p in people if _eligible(p, day, counts)]
    if not candidates:
        return None, _shortfall_reason(people, day, counts)

    def sort_key(person: RotaPerson) -> tuple[int, int, int]:
        previous = last_index[person.id]
        return (counts[person.id], -1 if previous is None else previous, person.index)

    return min(candidates, key=sort_key), None


def build_roster(
    people: Iterable[Mapping[str, Any]] | None,
    start: str | date,
    end: str | date,
    slots_per_day: int = 1,
    weekdays: Any = None,
) -> dict[str, Any]:
    """Assign every slot in ``[start, end]`` and report how fair it was.

    Returns a dict with ``days`` (one entry per scheduled day, each holding
    its slots), a flat ``assignments`` list, and a ``report`` describing the
    load per person and any slots that could not be filled.
    """
    roster_people = normalise_people(people)
    first = parse_day(start)
    last = parse_day(end)
    if first > last:
        raise RotaError("start must be on or before end")
    span = (last - first).days + 1
    if span > MAX_SPAN_DAYS:
        raise RotaError(f"range is {span} days; the planner handles {MAX_SPAN_DAYS} at most")

    slots = _positive_int(slots_per_day, "slots_per_day", MAX_SLOTS_PER_DAY)
    allowed = set(normalise_weekdays(weekdays))

    counts: dict[str, int] = {person.id: 0 for person in roster_people}
    last_index: dict[str, int | None] = {person.id: None for person in roster_people}

    days: list[dict[str, Any]] = []
    assignments: list[dict[str, Any]] = []
    total_slots = 0
    filled = 0
    cursor = first
    index = 0
    while cursor <= last:
        if cursor.weekday() in allowed:
            day_slots: list[dict[str, Any]] = []
            today: set[str] = set()
            for slot in range(1, slots + 1):
                total_slots += 1
                person, reason = _pick(roster_people, cursor, counts, last_index, today)
                if person is None:
                    day_slots.append(
                        {"slot": slot, "person_id": None, "person": None, "reason": reason}
                    )
                    continue
                filled += 1
                counts[person.id] += 1
                last_index[person.id] = index
                today.add(person.id)
                day_slots.append(
                    {"slot": slot, "person_id": person.id, "person": person.name}
                )
                assignments.append(
                    {
                        "day": format_day(cursor),
                        "weekday": WEEKDAY_NAMES[cursor.weekday()],
                        "slot": slot,
                        "person_id": person.id,
                        "person": person.name,
                    }
                )
            days.append(
                {
                    "day": format_day(cursor),
                    "weekday": WEEKDAY_NAMES[cursor.weekday()],
                    "slots": day_slots,
                }
            )
        index += 1
        cursor += timedelta(days=1)

    per_person: list[dict[str, Any]] = []
    for person in roster_people:
        shifts = counts[person.id]
        per_person.append(
            {
                "id": person.id,
                "name": person.name,
                "shifts": shifts,
                "max_shifts": person.max_shifts,
                "remaining": None
                if person.max_shifts is None
                else max(0, person.max_shifts - shifts),
                "share": round(shifts * 100 / filled, 1) if filled else 0.0,
            }
        )

    shift_counts = [entry["shifts"] for entry in per_person]
    unfilled = total_slots - filled

    warnings: list[str] = []
    for day in days:
        missing = [slot for slot in day["slots"] if slot["person_id"] is None]
        if not missing:
            continue
        slots_text = ", ".join(str(slot["slot"]) for slot in missing)
        reasons = "; ".join(sorted({str(slot["reason"]) for slot in missing}))
        warnings.append(f"{day['day']}: slot(s) {slots_text} unfilled — {reasons}")
    if len(warnings) > 20:
        extra = len(warnings) - 20
        warnings = warnings[:20] + [f"...and {extra} more day(s) with unfilled slots"]

    return {
        "start": format_day(first),
        "end": format_day(last),
        "slots_per_day": slots,
        "weekdays": [WEEKDAY_NAMES[day] for day in sorted(allowed)],
        "days": days,
        "assignments": assignments,
        "report": {
            "people": len(roster_people),
            "days": len(days),
            "total_slots": total_slots,
            "filled": filled,
            "unfilled": unfilled,
            "spread": (max(shift_counts) - min(shift_counts)) if shift_counts else 0,
            "per_person": per_person,
            "warnings": warnings,
        },
    }

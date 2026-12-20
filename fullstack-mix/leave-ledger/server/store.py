"""SQLite storage for people, their leave lots, requests and lapses.

Six tables, no ORM:

* ``employees``  -- who is on the books and the policy that applies to them;
* ``lots``       -- every credit, with what is left of it and when it expires;
* ``requests``   -- what someone asked for, and what it cost;
* ``allocations``-- which lot paid for which request (so a cancellation can put
  the days back exactly where they came from);
* ``lapses``     -- days that expired unused, kept as an audit trail rather than
  quietly deleted;
* ``rollovers``  -- which leave years have already been carried forward, so a
  second press of the button cannot credit the same days twice.

The engine in :mod:`leave` owns every rule; this module owns durability. It also
does the one thing the engine cannot: **settle** lots whose expiry has passed,
zeroing the remaining days and recording the lapse in the same transaction.

Use ``":memory:"`` for tests and demos, or a file path to keep a ledger between
restarts.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from datetime import date, datetime, timezone
from typing import Iterable, Optional

from leave import (
    APPROVED,
    CANCELLED,
    DEFAULT_CARRY_CAP,
    DEFAULT_CARRY_MONTHS,
    DEFAULT_MONTHLY_ACCRUAL,
    EPS,
    FULL,
    PENDING,
    PORTIONS,
    REJECTED,
    SOURCE_ACCRUAL,
    SOURCE_CARRY,
    SOURCE_GRANT,
    Lot,
    LeaveError,
    accrual_for_month,
    available,
    carry_expiry,
    draw,
    format_date,
    leave_year,
    months_between,
    overlaps,
    parse_date,
    request_days,
    round_days,
    rollover_plan,
    year_end,
)

__all__ = ["LeaveStore", "NotFound", "StoreError", "slugify"]

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    code            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    joined_on       TEXT NOT NULL,
    monthly_accrual REAL NOT NULL,
    carry_cap       REAL NOT NULL,
    carry_months    INTEGER NOT NULL,
    max_negative    REAL NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    days        REAL NOT NULL,
    remaining   REAL NOT NULL,
    credited_on TEXT NOT NULL,
    expires_on  TEXT NOT NULL,
    source      TEXT NOT NULL,
    note        TEXT,
    UNIQUE (employee_id, credited_on, source)
);

CREATE TABLE IF NOT EXISTS requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    start_on    TEXT NOT NULL,
    end_on      TEXT NOT NULL,
    portion     TEXT NOT NULL,
    days        REAL NOT NULL,
    status      TEXT NOT NULL,
    reason      TEXT,
    uncovered   REAL NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    decided_at  TEXT
);

CREATE TABLE IF NOT EXISTS allocations (
    request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
    lot_id     INTEGER NOT NULL REFERENCES lots(id) ON DELETE CASCADE,
    days       REAL NOT NULL,
    PRIMARY KEY (request_id, lot_id)
);

CREATE TABLE IF NOT EXISTS lapses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    days        REAL NOT NULL,
    lapsed_on   TEXT NOT NULL,
    reason      TEXT NOT NULL,
    ref         TEXT NOT NULL,
    UNIQUE (employee_id, ref)
);

CREATE TABLE IF NOT EXISTS rollovers (
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    year        INTEGER NOT NULL,
    leftover    REAL NOT NULL,
    carried     REAL NOT NULL,
    lapsed      REAL NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (employee_id, year)
);

CREATE TABLE IF NOT EXISTS holidays (
    on_date TEXT PRIMARY KEY,
    name    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS requests_by_employee
    ON requests(employee_id, status);
CREATE INDEX IF NOT EXISTS lots_by_employee
    ON lots(employee_id, expires_on);
"""


class StoreError(ValueError):
    """Raised for input the store refuses (bad fields, impossible actions)."""


class NotFound(StoreError):
    """Raised when an employee or request does not exist."""


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _date(value: object, *, where: str = "date") -> date:
    """Parse a date, re-raising the engine's error as one the store owns."""
    try:
        return parse_date(value, where=where)
    except LeaveError as exc:
        raise StoreError(str(exc)) from exc


def _day(value: Optional[object]) -> date:
    return _today() if value is None else _date(value, where="as_of")


def _stamp() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def slugify(text: str) -> str:
    """Turn a name into a stable, URL-safe employee code."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:48].strip("-")
    if not slug:
        raise StoreError("employee code must contain at least one letter or digit")
    if not _ID_RE.match(slug):
        raise StoreError(f"invalid employee code {slug!r}")
    return slug


def _number(value: object, field: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise StoreError(f"{field} must be a number") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise StoreError(f"{field} must be a finite number")
    if number < low - EPS or number > high + EPS:
        raise StoreError(f"{field} must be between {low:g} and {high:g}")
    return round_days(number)


class LeaveStore:
    """Employees, leave lots and requests, backed by one SQLite connection."""

    def __init__(self, path: str = ":memory:") -> None:
        # Re-entrant: helpers that take the lock are also called from
        # inside locked sections (a write settles lots, then reads a balance).
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "LeaveStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- people ------------------------------------------------------------

    def add_employee(
        self,
        code: object,
        name: object,
        joined_on: object,
        monthly_accrual: object = DEFAULT_MONTHLY_ACCRUAL,
        carry_cap: object = DEFAULT_CARRY_CAP,
        carry_months: object = DEFAULT_CARRY_MONTHS,
        max_negative: object = 0,
    ) -> dict:
        """Add a person and the policy that governs their leave."""
        clean_code = slugify(code)
        clean_name = str(name or "").strip()
        if not clean_name:
            raise StoreError("name is required")
        if len(clean_name) > 80:
            raise StoreError("name must be 80 characters or fewer")
        joined = _date(joined_on, where="joined_on")
        if joined.year < 1990 or joined.year > 2100:
            raise StoreError("joined_on must be between 1990 and 2100")

        with self._lock:
            try:
                cursor = self._conn.execute(
                    "INSERT INTO employees (code, name, joined_on, monthly_accrual,"
                    " carry_cap, carry_months, max_negative, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        clean_code,
                        clean_name,
                        format_date(joined),
                        _number(monthly_accrual, "monthly_accrual", 0, 31),
                        _number(carry_cap, "carry_cap", 0, 365),
                        int(_number(carry_months, "carry_months", 0, 12)),
                        _number(max_negative, "max_negative", 0, 60),
                        _stamp(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise StoreError(f"employee code {clean_code!r} is already taken") from exc
            self._conn.commit()
            return self._employee_row(cursor.lastrowid)

    def list_employees(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM employees ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        return [self._employee_row(row["id"]) for row in rows]

    def get_employee(self, identifier: object) -> Optional[dict]:
        row = self._find_employee(identifier)
        return self._employee_row(row["id"]) if row else None

    def delete_employee(self, identifier: object) -> bool:
        row = self._find_employee(identifier)
        if row is None:
            return False
        with self._lock:
            self._conn.execute("DELETE FROM employees WHERE id = ?", (row["id"],))
            self._conn.commit()
        return True

    # -- calendar ----------------------------------------------------------

    def set_holidays(self, days: Iterable[object]) -> list[dict]:
        """Replace the holiday calendar. Each entry is a date or ``{on, name}``."""
        parsed: list[tuple[str, str]] = []
        for entry in days:
            if isinstance(entry, dict):
                on = _date(entry.get("on"), where="holiday date")
                label = str(entry.get("name") or "Holiday").strip()[:80] or "Holiday"
            else:
                on = _date(entry, where="holiday date")
                label = "Holiday"
            parsed.append((format_date(on), label))
        with self._lock:
            self._conn.execute("DELETE FROM holidays")
            self._conn.executemany(
                "INSERT OR REPLACE INTO holidays (on_date, name) VALUES (?, ?)", parsed
            )
            self._conn.commit()
        return self.list_holidays()

    def add_holiday(self, on: object, name: object = "Holiday") -> dict:
        day = _date(on, where="holiday date")
        label = str(name or "Holiday").strip()[:80] or "Holiday"
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO holidays (on_date, name) VALUES (?, ?)",
                (format_date(day), label),
            )
            self._conn.commit()
        return {"on": format_date(day), "name": label}

    def list_holidays(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM holidays ORDER BY on_date"
            ).fetchall()
        return [{"on": row["on_date"], "name": row["name"]} for row in rows]

    # -- accrual -----------------------------------------------------------

    def accrue(self, identifier: object, as_of: object = None) -> dict:
        """Credit every missing monthly lot from the joining month to ``as_of``.

        Idempotent: the ``(employee_id, credited_on, source)`` unique index means
        a second run on the same day adds nothing.
        """
        row = self._require(identifier)
        moment = _day(as_of)
        holidays = self._holidays()
        joined = _date(row["joined_on"])

        created: list[dict] = []
        credited = 0.0
        with self._lock:
            self._settle_locked(row["id"], moment)
            for month in months_between(joined, moment):
                days = accrual_for_month(
                    month, joined, row["monthly_accrual"], holidays
                )
                if days <= EPS:
                    continue
                expires = year_end(leave_year(month))
                cursor = self._conn.execute(
                    "INSERT OR IGNORE INTO lots (employee_id, days, remaining,"
                    " credited_on, expires_on, source, note)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        row["id"],
                        days,
                        days,
                        format_date(month),
                        format_date(expires),
                        SOURCE_ACCRUAL,
                        f"accrual {month:%b %Y}",
                    ),
                )
                if cursor.rowcount:
                    credited = round_days(credited + days)
                    created.append(
                        {
                            "credited_on": format_date(month),
                            "expires_on": format_date(expires),
                            "days": days,
                        }
                    )
            # A backfilled month whose lot has already expired lapses at once,
            # rather than appearing as spendable leave.
            self._settle_locked(row["id"], moment)
            self._conn.commit()

        return {
            "employee": self._employee_row(row["id"]),
            "as_of": format_date(moment),
            "created": len(created),
            "days": credited,
            "lots": created,
            "balance": self.balance(row["id"], moment),
        }

    def grant(
        self,
        identifier: object,
        days: object,
        expires_on: object = None,
        note: object = None,
    ) -> dict:
        """Hand out days that no rule produced (comp-off, an adjustment, a bonus)."""
        row = self._require(identifier)
        amount = _number(days, "days", 0.5, 60)
        today = _today()
        expires = (
            _date(expires_on, where="expires_on")
            if expires_on
            else year_end(leave_year(today))
        )
        if expires < today:
            raise StoreError("expires_on cannot be in the past")
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO lots (employee_id, days, remaining, credited_on,"
                " expires_on, source, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    amount,
                    amount,
                    format_date(today),
                    format_date(expires),
                    SOURCE_GRANT,
                    str(note or "grant")[:120],
                ),
            )
            self._conn.commit()
            lot_id = cursor.lastrowid
        return {"lot": self._lot_row(lot_id), "balance": self.balance(row["id"], today)}

    # -- year end ----------------------------------------------------------

    def rollover(self, identifier: object, year: object = None, as_of: object = None) -> dict:
        """Carry a leave year forward once: cap what moves, lapse the rest."""
        row = self._require(identifier)
        moment = _day(as_of)
        target = int(year) if year is not None else moment.year
        if target < 1990 or target > 2100:
            raise StoreError("year must be between 1990 and 2100")

        with self._lock:
            done = self._conn.execute(
                "SELECT * FROM rollovers WHERE employee_id = ? AND year = ?",
                (row["id"], target),
            ).fetchone()
            if done is not None:
                return {
                    "employee": self._employee_row(row["id"]),
                    "year": target,
                    "already": True,
                    "leftover": round_days(done["leftover"]),
                    "carried": round_days(done["carried"]),
                    "lapsed": round_days(done["lapsed"]),
                    "expires_on": format_date(
                        carry_expiry(target, row["carry_months"])
                    ),
                    "balance": self.balance(row["id"], moment),
                }

            # Settle only what had already expired *before* the year end: the
            # lots expiring on 31 December are the ones being carried, and
            # settling them here would lapse the very days we mean to keep.
            self._settle_locked(row["id"], year_end(target))
            plan = rollover_plan(
                self._lots_locked(row["id"]),
                target,
                row["carry_cap"],
                row["carry_months"],
            )

            # Lots that expired earlier in the year are already lost; record the
            # loss at the date it happened.
            for lot_id in plan["stale_lots"]:
                lot = self._lot_locked(lot_id)
                self._lapse_locked(
                    row["id"], lot["remaining"], lot["expires_on"],
                    "expired", f"lot:{lot_id}",
                )
                self._conn.execute(
                    "UPDATE lots SET remaining = 0 WHERE id = ?", (lot_id,)
                )

            if plan["lapsed"] > EPS:
                self._lapse_locked(
                    row["id"],
                    plan["lapsed"],
                    format_date(year_end(target)),
                    "carry cap",
                    f"carry:{target}",
                )

            if plan["carried"] > EPS:
                self._conn.execute(
                    "INSERT INTO lots (employee_id, days, remaining, credited_on,"
                    " expires_on, source, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        row["id"],
                        plan["carried"],
                        plan["carried"],
                        plan["credits_on"],
                        plan["expires_on"],
                        SOURCE_CARRY,
                        f"carried forward from {target}",
                    ),
                )

            # Everything that ended in that year is now either carried or lapsed.
            self._conn.execute(
                "UPDATE lots SET remaining = 0 WHERE employee_id = ? AND expires_on = ?",
                (row["id"], format_date(year_end(target))),
            )
            self._conn.execute(
                "INSERT INTO rollovers (employee_id, year, leftover, carried, lapsed,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    target,
                    plan["leftover"],
                    plan["carried"],
                    plan["lapsed"],
                    _stamp(),
                ),
            )
            self._conn.commit()

        return {
            "employee": self._employee_row(row["id"]),
            "year": target,
            "already": False,
            "leftover": plan["leftover"],
            "carried": plan["carried"],
            "lapsed": plan["lapsed"],
            "stale": plan["stale"],
            "expires_on": plan["expires_on"],
            "balance": self.balance(row["id"], moment),
        }

    # -- requests ----------------------------------------------------------

    def request(
        self,
        identifier: object,
        start_on: object,
        end_on: object = None,
        portion: object = FULL,
        reason: object = None,
        as_of: object = None,
    ) -> dict:
        """Book leave as ``pending``. Nothing is drawn until it is approved."""
        row = self._require(identifier)
        moment = _day(as_of)
        start = _date(start_on, where="start_on")
        end = _date(end_on, where="end_on") if end_on else start
        portion = str(portion or FULL).strip().lower()
        if portion not in PORTIONS:
            raise StoreError(f"portion must be one of {', '.join(PORTIONS)}")

        holidays = self._holidays()
        try:
            days = request_days(start, end, portion, holidays)
        except LeaveError as exc:
            raise StoreError(str(exc)) from exc

        with self._lock:
            self._settle_locked(row["id"], moment)
            for other in self._requests_locked(row["id"]):
                if other["status"] not in (PENDING, APPROVED):
                    continue
                if overlaps(
                    start,
                    end,
                    _date(other["start_on"]),
                    _date(other["end_on"]),
                ):
                    raise StoreError(
                        f"that range overlaps request #{other['id']}"
                        f" ({other['start_on']} to {other['end_on']}, {other['status']})"
                    )

            totals = self._totals_locked(row["id"], moment)
            headroom = round_days(totals["free"] + row["max_negative"])
            if days > headroom + EPS:
                raise StoreError(
                    f"{row['name']} has {totals['free']:g} day(s) free"
                    f" (and may go {row['max_negative']:g} into the negative),"
                    f" so {days:g} cannot be booked"
                )

            cursor = self._conn.execute(
                "INSERT INTO requests (employee_id, start_on, end_on, portion, days,"
                " status, reason, uncovered, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    row["id"],
                    format_date(start),
                    format_date(end),
                    portion,
                    days,
                    PENDING,
                    str(reason or "").strip()[:200] or None,
                    _stamp(),
                ),
            )
            self._conn.commit()
            request_id = cursor.lastrowid

        return {
            "request": self._request_row(request_id),
            "balance": self.balance(row["id"], moment),
        }

    def approve(self, request_id: object, as_of: object = None) -> dict:
        """Approve a pending request, drawing the days from the soonest-expiring lots."""
        moment = _day(as_of)
        with self._lock:
            request = self._require_request(request_id)
            if request["status"] != PENDING:
                raise StoreError(
                    f"request #{request['id']} is {request['status']}, not pending"
                )
            employee = self._require(request["employee_id"])
            self._settle_locked(employee["id"], moment)

            lots = self._lots_locked(employee["id"])
            draws, uncovered = draw(lots, request["days"], moment)
            if uncovered > employee["max_negative"] + EPS:
                raise StoreError(
                    f"only {round_days(request['days'] - uncovered):g} day(s) are"
                    f" available, {uncovered:g} short of {request['days']:g};"
                    f" {employee['name']} may not go negative"
                )

            for entry in draws:
                self._conn.execute(
                    "UPDATE lots SET remaining = MAX(remaining - ?, 0) WHERE id = ?",
                    (entry.days, entry.lot_id),
                )
                self._conn.execute(
                    "INSERT INTO allocations (request_id, lot_id, days) VALUES (?, ?, ?)"
                    " ON CONFLICT(request_id, lot_id)"
                    " DO UPDATE SET days = days + excluded.days",
                    (request["id"], entry.lot_id, entry.days),
                )
            self._conn.execute(
                "UPDATE requests SET status = ?, uncovered = ?, decided_at = ?"
                " WHERE id = ?",
                (APPROVED, uncovered, _stamp(), request["id"]),
            )
            self._conn.commit()

        return {
            "request": self._request_row(request["id"]),
            "draws": [
                {
                    "lot_id": entry.lot_id,
                    "days": entry.days,
                    "expires_on": format_date(entry.expires_on),
                }
                for entry in draws
            ],
            "balance": self.balance(employee["id"], moment),
        }

    def reject(self, request_id: object, reason: object = None) -> dict:
        """Turn a pending request down. No days move."""
        with self._lock:
            request = self._require_request(request_id)
            if request["status"] != PENDING:
                raise StoreError(
                    f"request #{request['id']} is {request['status']}, not pending"
                )
            note = str(reason or "").strip()[:200]
            self._conn.execute(
                "UPDATE requests SET status = ?, reason = COALESCE(?, reason),"
                " decided_at = ? WHERE id = ?",
                (REJECTED, note or None, _stamp(), request["id"]),
            )
            self._conn.commit()
        return {"request": self._request_row(request["id"])}

    def cancel(self, request_id: object) -> dict:
        """Cancel a request and put approved days back into the lots they came from."""
        with self._lock:
            request = self._require_request(request_id)
            if request["status"] not in (PENDING, APPROVED):
                raise StoreError(
                    f"request #{request['id']} is {request['status']},"
                    " so there is nothing to cancel"
                )
            if request["status"] == APPROVED:
                for allocation in self._allocations_locked(request["id"]):
                    self._conn.execute(
                        "UPDATE lots SET remaining = MIN(remaining + ?, days) WHERE id = ?",
                        (allocation["days"], allocation["lot_id"]),
                    )
                self._conn.execute(
                    "DELETE FROM allocations WHERE request_id = ?", (request["id"],)
                )
            self._conn.execute(
                "UPDATE requests SET status = ?, uncovered = 0, decided_at = ? WHERE id = ?",
                (CANCELLED, _stamp(), request["id"]),
            )
            self._conn.commit()
        return {
            "request": self._request_row(request["id"]),
            "balance": self.balance(request["employee_id"], _today()),
        }

    # -- reads -------------------------------------------------------------

    def balance(self, identifier: object, as_of: object = None) -> dict:
        """Everything about one person's leave on one date."""
        employee = self._require(identifier)
        moment = _day(as_of)
        with self._lock:
            lots = self._lots_locked(employee["id"])
            requests = self._requests_locked(employee["id"])
            lapses = self._lapses_locked(employee["id"])
            rollovers = self._rollovers_locked(employee["id"])

        live = [lot for lot in lots if lot.live_at(moment)]
        settled = {row["ref"] for row in lapses}
        recorded = round_days(sum(row["days"] for row in lapses))
        unsettled = round_days(
            sum(
                lot.remaining
                for lot in lots
                if lot.expires_on < moment
                and lot.remaining > EPS
                and f"lot:{lot.id}" not in settled
            )
        )

        available_days = available(lots, moment)
        pending = round_days(
            sum(item["days"] for item in requests if item["status"] == PENDING)
        )
        approved = round_days(
            sum(item["days"] for item in requests if item["status"] == APPROVED)
        )
        overdraft = round_days(
            sum(item["uncovered"] for item in requests if item["status"] == APPROVED)
        )
        free = round_days(available_days - pending - overdraft)

        upcoming = sorted(live, key=lambda lot: (lot.expires_on, lot.credited_on))
        return {
            "employee": employee,
            "as_of": format_date(moment),
            "available": available_days,
            "pending": pending,
            "approved": approved,
            "overdraft": overdraft,
            "free": free,
            "lapsed": round_days(recorded + unsettled),
            "next_expiry": (
                {
                    "on": format_date(upcoming[0].expires_on),
                    "days": round_days(
                        sum(
                            lot.remaining
                            for lot in upcoming
                            if lot.expires_on == upcoming[0].expires_on
                        )
                    ),
                }
                if upcoming
                else None
            ),
            "lots": [lot.as_dict(moment) for lot in lots],
            "requests": requests,
            "lapses": lapses,
            "rollovers": rollovers,
        }

    def list_requests(self, status: object = None) -> list[dict]:
        sql = "SELECT * FROM requests"
        params: list[object] = []
        if status:
            sql += " WHERE status = ?"
            params.append(str(status))
        sql += " ORDER BY start_on, id"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._request_row(row["id"]) for row in rows]

    def board(self, as_of: object = None) -> dict:
        """Every person's balance plus the calendar -- the payload the client draws."""
        moment = _day(as_of)
        people = [self.balance(row["id"], moment) for row in self.list_employees()]
        return {
            "as_of": format_date(moment),
            "employees": people,
            "holidays": self.list_holidays(),
            "counts": {
                "employees": len(people),
                "available": round_days(sum(p["available"] for p in people)),
                "pending": round_days(sum(p["pending"] for p in people)),
                "approved": round_days(sum(p["approved"] for p in people)),
                "lapsed": round_days(sum(p["lapsed"] for p in people)),
            },
        }

    # -- internals ---------------------------------------------------------

    def _holidays(self) -> frozenset[date]:
        return frozenset(
            _date(entry["on"]) for entry in self.list_holidays()
        )

    def _find_employee(self, identifier: object) -> Optional[sqlite3.Row]:
        if identifier is None or identifier == "":
            return None
        text = str(identifier).strip()
        with self._lock:
            if text.isdigit():
                row = self._conn.execute(
                    "SELECT * FROM employees WHERE id = ?", (int(text),)
                ).fetchone()
                if row is not None:
                    return row
            return self._conn.execute(
                "SELECT * FROM employees WHERE code = ?", (text.lower(),)
            ).fetchone()

    def _require(self, identifier: object) -> dict:
        employee = self.get_employee(identifier)
        if employee is None:
            raise NotFound(f"unknown employee {identifier!r}")
        return employee

    def _require_request(self, request_id: object) -> dict:
        try:
            key = int(request_id)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise StoreError("request id must be a whole number") from exc
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM requests WHERE id = ?", (key,)
            ).fetchone()
        if row is None:
            raise NotFound(f"unknown request #{key}")
        return self._request_row(key)

    def _employee_row(self, employee_id: int) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM employees WHERE id = ?", (employee_id,)
            ).fetchone()
        if row is None:
            raise NotFound(f"unknown employee #{employee_id}")
        return {
            "id": row["id"],
            "code": row["code"],
            "name": row["name"],
            "joined_on": row["joined_on"],
            "monthly_accrual": round_days(row["monthly_accrual"]),
            "carry_cap": round_days(row["carry_cap"]),
            "carry_months": int(row["carry_months"]),
            "max_negative": round_days(row["max_negative"]),
            "created_at": row["created_at"],
        }

    def _lot_row(self, lot_id: int) -> dict:
        lot = self._lot_locked(lot_id)
        return {
            "id": lot["id"],
            "days": round_days(lot["days"]),
            "remaining": round_days(lot["remaining"]),
            "credited_on": lot["credited_on"],
            "expires_on": lot["expires_on"],
            "source": lot["source"],
            "note": lot["note"],
        }

    def _lot_locked(self, lot_id: int) -> dict:
        row = self._conn.execute(
            "SELECT * FROM lots WHERE id = ?", (lot_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"unknown lot #{lot_id}")
        return {
            "id": row["id"],
            "employee_id": row["employee_id"],
            "days": row["days"],
            "remaining": row["remaining"],
            "credited_on": row["credited_on"],
            "expires_on": row["expires_on"],
            "source": row["source"],
            "note": row["note"],
        }

    def _lots_locked(self, employee_id: int) -> list[Lot]:
        rows = self._conn.execute(
            "SELECT * FROM lots WHERE employee_id = ? ORDER BY expires_on, credited_on, id",
            (employee_id,),
        ).fetchall()
        return [
            Lot(
                id=row["id"],
                days=row["days"],
                remaining=row["remaining"],
                credited_on=_date(row["credited_on"]),
                expires_on=_date(row["expires_on"]),
                source=row["source"],
            )
            for row in rows
        ]

    def _request_row(self, request_id: int) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM requests WHERE id = ?", (request_id,)
            ).fetchone()
        if row is None:
            raise NotFound(f"unknown request #{request_id}")
        return {
            "id": row["id"],
            "employee_id": row["employee_id"],
            "start_on": row["start_on"],
            "end_on": row["end_on"],
            "portion": row["portion"],
            "days": round_days(row["days"]),
            "status": row["status"],
            "reason": row["reason"],
            "uncovered": round_days(row["uncovered"]),
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    def _requests_locked(self, employee_id: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT id FROM requests WHERE employee_id = ? ORDER BY start_on, id",
            (employee_id,),
        ).fetchall()
        return [self._request_row(row["id"]) for row in rows]

    def _allocations_locked(self, request_id: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM allocations WHERE request_id = ? ORDER BY lot_id",
            (request_id,),
        ).fetchall()
        return [{"lot_id": row["lot_id"], "days": round_days(row["days"])} for row in rows]

    def _lapses_locked(self, employee_id: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM lapses WHERE employee_id = ? ORDER BY lapsed_on, id",
            (employee_id,),
        ).fetchall()
        return [
            {
                "days": round_days(row["days"]),
                "lapsed_on": row["lapsed_on"],
                "reason": row["reason"],
                "ref": row["ref"],
            }
            for row in rows
        ]

    def _rollovers_locked(self, employee_id: int) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM rollovers WHERE employee_id = ? ORDER BY year",
            (employee_id,),
        ).fetchall()
        return [
            {
                "year": row["year"],
                "leftover": round_days(row["leftover"]),
                "carried": round_days(row["carried"]),
                "lapsed": round_days(row["lapsed"]),
            }
            for row in rows
        ]

    def _totals_locked(self, employee_id: int, moment: date) -> dict:
        lots = self._lots_locked(employee_id)
        requests = self._requests_locked(employee_id)
        available_days = available(lots, moment)
        pending = round_days(
            sum(item["days"] for item in requests if item["status"] == PENDING)
        )
        overdraft = round_days(
            sum(item["uncovered"] for item in requests if item["status"] == APPROVED)
        )
        return {
            "available": available_days,
            "pending": pending,
            "overdraft": overdraft,
            "free": round_days(available_days - pending - overdraft),
        }

    def _lapse_locked(
        self, employee_id: int, days: float, lapsed_on: object, reason: str, ref: str
    ) -> None:
        if days <= EPS:
            return
        stamp = (
            lapsed_on if isinstance(lapsed_on, str) else format_date(_date(lapsed_on))
        )
        self._conn.execute(
            "INSERT OR IGNORE INTO lapses (employee_id, days, lapsed_on, reason, ref)"
            " VALUES (?, ?, ?, ?, ?)",
            (employee_id, round_days(days), stamp, reason, ref),
        )

    def _settle_locked(self, employee_id: int, moment: date) -> float:
        """Zero out expired lots and record what was lost. Returns the days lost."""
        lost = 0.0
        rows = self._conn.execute(
            "SELECT * FROM lots WHERE employee_id = ? AND remaining > 0"
            " AND expires_on < ?",
            (employee_id, format_date(moment)),
        ).fetchall()
        for row in rows:
            self._lapse_locked(
                employee_id, row["remaining"], row["expires_on"], "expired",
                f"lot:{row['id']}",
            )
            self._conn.execute(
                "UPDATE lots SET remaining = 0 WHERE id = ?", (row["id"],)
            )
            lost = round_days(lost + row["remaining"])
        return lost

"""SQLite persistence for the rota planner: the team and their days away."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from rota import RotaError, build_roster, coerce_max_shifts, format_day, parse_day

__all__ = ["Conflict", "NotFound", "RotaStore", "StoreError"]


class StoreError(ValueError):
    """Invalid input for the store."""


class Conflict(StoreError):
    """The request clashes with existing data (e.g. a duplicate name)."""


class NotFound(LookupError):
    """The requested person does not exist."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    name_key    TEXT NOT NULL UNIQUE,
    max_shifts  INTEGER,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS unavailability (
    person_id  TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    day        TEXT NOT NULL,
    PRIMARY KEY (person_id, day)
);
"""

_NAME_LIMIT = 80


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:48] or "person"


def _name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


class RotaStore:
    """Thin SQLite wrapper; every public method validates its own input."""

    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "RotaStore":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- people ------------------------------------------------------------

    def add_person(self, name: Any, max_shifts: Any = None) -> dict[str, Any]:
        if not isinstance(name, str):
            raise StoreError("name must be a string")
        clean = " ".join(name.split())
        if not clean:
            raise StoreError("name is required")
        if len(clean) > _NAME_LIMIT:
            raise StoreError(f"name must be {_NAME_LIMIT} characters or less")

        cap = coerce_max_shifts(max_shifts)

        key = _name_key(clean)
        existing = self.conn.execute(
            "SELECT id FROM people WHERE name_key = ?", (key,)
        ).fetchone()
        if existing is not None:
            raise Conflict(f"{clean!r} is already on the team")

        base = _slugify(clean)
        person_id = base
        suffix = 2
        while self.conn.execute(
            "SELECT 1 FROM people WHERE id = ?", (person_id,)
        ).fetchone():
            person_id = f"{base}-{suffix}"
            suffix += 1

        self.conn.execute(
            "INSERT INTO people (id, name, name_key, max_shifts, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                person_id,
                clean,
                key,
                cap,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )
        self.conn.commit()
        return self.get_person(person_id)

    def list_people(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, name, max_shifts, created_at FROM people"
            " ORDER BY rowid"
        ).fetchall()
        return [self._person_payload(row) for row in rows]

    def get_person(self, person_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT id, name, max_shifts, created_at FROM people WHERE id = ?",
            (person_id,),
        ).fetchone()
        if row is None:
            raise NotFound(f"no person with id {person_id!r}")
        return self._person_payload(row)

    def delete_person(self, person_id: str) -> dict[str, Any]:
        person = self.get_person(person_id)
        self.conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
        self.conn.commit()
        return person

    def _person_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        days = self.conn.execute(
            "SELECT day FROM unavailability WHERE person_id = ? ORDER BY day",
            (row["id"],),
        ).fetchall()
        unavailable = [entry["day"] for entry in days]
        return {
            "id": row["id"],
            "name": row["name"],
            "max_shifts": row["max_shifts"],
            "unavailable": unavailable,
            "unavailable_count": len(unavailable),
            "created_at": row["created_at"],
        }

    # -- unavailability ----------------------------------------------------

    def add_unavailable(self, person_id: str, day: Any) -> dict[str, Any]:
        self.get_person(person_id)
        when = format_day(parse_day(day))
        cursor = self.conn.execute(
            "INSERT OR IGNORE INTO unavailability (person_id, day) VALUES (?, ?)",
            (person_id, when),
        )
        self.conn.commit()
        return {"created": cursor.rowcount > 0, "person": self.get_person(person_id)}

    def remove_unavailable(self, person_id: str, day: Any) -> dict[str, Any]:
        self.get_person(person_id)
        when = format_day(parse_day(day))
        cursor = self.conn.execute(
            "DELETE FROM unavailability WHERE person_id = ? AND day = ?",
            (person_id, when),
        )
        self.conn.commit()
        return {"removed": cursor.rowcount > 0, "person": self.get_person(person_id)}

    # -- roster ------------------------------------------------------------

    def roster(
        self,
        start: Any,
        end: Any,
        slots_per_day: int = 1,
        weekdays: Any = None,
    ) -> dict[str, Any]:
        people = self.list_people()
        if not people:
            raise RotaError("add at least one person before planning a roster")
        return build_roster(
            people,
            start,
            end,
            slots_per_day=slots_per_day,
            weekdays=weekdays,
        )

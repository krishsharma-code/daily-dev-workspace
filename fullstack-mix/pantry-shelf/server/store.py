"""SQLite storage for pantry items, their batches and the ledger of what left.

Three tables, no ORM:

* ``items`` -- one row per product (name, unit). One item, one unit, forever, so
  every total it reports is exact.
* ``batches`` -- one row per restock, carrying ``quantity`` (what came in) and
  ``remaining`` (what is left). Expiry belongs to the batch, not the item: the
  bag you bought last month expires before the one you bought yesterday.
* ``events`` -- an append-only ledger of every consumption and discard, which is
  what makes the waste figure computable at all.

Consumption is atomic: the plan is built from the live batches first, and if the
good stock cannot cover the request, nothing is written. A half-applied
consumption would leave the shelf and the ledger disagreeing.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from pantry import (
    DEFAULT_WARN_DAYS,
    MAX_NAME,
    PantryError,
    discard_plan,
    expiry_bucket,
    fefo_plan,
    format_day,
    normalise_quantity,
    normalise_unit,
    normalise_warn_days,
    parse_day,
    slugify,
    summarise,
    waste_summary,
)

__all__ = [
    "MAX_NOTE",
    "PantryStore",
    "StockShortfall",
    "StoreError",
]

MAX_NOTE = 280

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    unit        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id          TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    quantity    INTEGER NOT NULL,
    remaining   INTEGER NOT NULL,
    expires_on  TEXT,
    added_at    TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS batches_by_item ON batches(item_id, expires_on);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    batch_id    TEXT,
    kind        TEXT NOT NULL,
    quantity    INTEGER NOT NULL,
    day         TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS events_by_item ON events(item_id, id);
"""


class StoreError(Exception):
    """Raised for anything the store refuses: bad input or an unknown item."""


class StockShortfall(StoreError):
    """Not enough unexpired stock to satisfy a request. Nothing was written.

    ``details`` carries the numbers the caller needs to explain the refusal
    (wanted, available, how much is sitting expired), so the API can hand them
    straight back to the client.
    """

    def __init__(self, message: str, details: Optional[dict] = None) -> None:
        super().__init__(message)
        self.details = details or {}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_name(name: object) -> str:
    if not isinstance(name, str):
        raise StoreError("name must be text")
    text = " ".join(name.split())
    if not text:
        raise StoreError("name cannot be blank")
    if len(text) > MAX_NAME:
        raise StoreError(f"name cannot be longer than {MAX_NAME} characters")
    return text


def _clean_note(note: object) -> str:
    if note is None:
        return ""
    if not isinstance(note, str):
        raise StoreError("note must be text")
    text = note.strip()
    if len(text) > MAX_NOTE:
        raise StoreError(f"note cannot be longer than {MAX_NOTE} characters")
    return text


def _clean_day(day: object, today: date) -> date:
    """A ledger day: defaults to today, never in the future."""
    parsed = today if day in (None, "") else parse_day(day)
    if parsed > today:
        raise StoreError(f"day {format_day(parsed)} is in the future")
    return parsed


class PantryStore:
    """The pantry, backed by SQLite (``":memory:"`` for tests and demos)."""

    def __init__(self, path: str = ":memory:") -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        self._db.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self) -> "PantryStore":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- items -------------------------------------------------------------

    def create_item(self, name: object, unit: object = "pcs") -> dict:
        """Create an item. Its id is the slug of its name, so names are unique."""
        clean_name = _clean_name(name)
        clean_unit = normalise_unit(unit)
        try:
            item_id = slugify(clean_name)
        except PantryError as exc:
            raise StoreError(str(exc)) from exc

        with self._lock:
            if self.get_item(item_id) is not None:
                raise StoreError(f"an item with id {item_id!r} already exists")
            self._db.execute(
                "INSERT INTO items (id, name, unit, created_at) VALUES (?, ?, ?, ?)",
                (item_id, clean_name, clean_unit, _now()),
            )
            self._db.commit()
            item = self.get_item(item_id)
        assert item is not None
        return item

    def list_items(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM items ORDER BY name COLLATE NOCASE"
            ).fetchall()
        return [_item_row(row) for row in rows]

    def get_item(self, item_id: object) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM items WHERE id = ?", (str(item_id),)
            ).fetchone()
        return _item_row(row) if row else None

    def delete_item(self, item_id: object) -> bool:
        """Delete an item, its batches and its ledger (cascade)."""
        with self._lock:
            cursor = self._db.execute("DELETE FROM items WHERE id = ?", (str(item_id),))
            self._db.commit()
        return cursor.rowcount > 0

    # -- stock -------------------------------------------------------------

    def add_batch(
        self,
        item_id: object,
        quantity: object,
        expires_on: object = None,
        note: object = "",
    ) -> dict:
        """Restock: add a batch of ``quantity`` with an optional expiry day."""
        item = self.get_item(item_id)
        if item is None:
            raise StoreError(f"unknown item {item_id!r}")
        try:
            amount = normalise_quantity(quantity)
        except PantryError as exc:
            raise StoreError(str(exc)) from exc
        expiry: Optional[str]
        if expires_on in (None, ""):
            expiry = None
        else:
            try:
                expiry = format_day(parse_day(expires_on))
            except PantryError as exc:
                raise StoreError(str(exc)) from exc
        clean_note = _clean_note(note)

        batch_id = f"b{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._db.execute(
                "INSERT INTO batches "
                "(id, item_id, quantity, remaining, expires_on, added_at, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (batch_id, item["id"], amount, amount, expiry, _now(), clean_note),
            )
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM batches WHERE id = ?", (batch_id,)
            ).fetchone()
        assert row is not None
        return _batch_row(row)

    def batches(self, item_id: object) -> list[dict]:
        """Live batches, in the order they will be used (FEFO)."""
        if self.get_item(item_id) is None:
            raise StoreError(f"unknown item {item_id!r}")
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM batches WHERE item_id = ? AND remaining > 0 "
                "ORDER BY expires_on IS NULL, expires_on, added_at, id",
                (str(item_id),),
            ).fetchall()
        return [_batch_row(row) for row in rows]

    def all_batches(self, item_id: object) -> list[dict]:
        """Every batch ever added, used up ones included (for the history view)."""
        if self.get_item(item_id) is None:
            raise StoreError(f"unknown item {item_id!r}")
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM batches WHERE item_id = ? "
                "ORDER BY added_at DESC, id DESC",
                (str(item_id),),
            ).fetchall()
        return [_batch_row(row) for row in rows]

    def consume(
        self,
        item_id: object,
        quantity: object,
        day: object = None,
        today: object = None,
        note: object = "",
    ) -> dict:
        """Take stock out, oldest expiry first. All-or-nothing."""
        return self._withdraw(item_id, quantity, "consume", day, today, note)

    def discard(
        self,
        item_id: object,
        quantity: object,
        day: object = None,
        today: object = None,
        note: object = "",
    ) -> dict:
        """Throw stock away (expired first) and record it as waste."""
        return self._withdraw(item_id, quantity, "discard", day, today, note)

    def _withdraw(
        self,
        item_id: object,
        quantity: object,
        kind: str,
        day: object,
        today: object,
        note: object,
    ) -> dict:
        item = self.get_item(item_id)
        if item is None:
            raise StoreError(f"unknown item {item_id!r}")
        try:
            amount = normalise_quantity(quantity)
        except PantryError as exc:
            raise StoreError(str(exc)) from exc
        clean_note = _clean_note(note)
        reference = date.today() if today in (None, "") else parse_day(today)
        ledger_day = _clean_day(day, reference)

        with self._lock:
            live = self.batches(item["id"])
            if kind == "consume":
                plan = fefo_plan(live, amount, reference)
                if not plan["complete"]:
                    details = {
                        "wanted": amount,
                        "available": plan["available"],
                        "shortfall": plan["shortfall"],
                        "expired": plan["expired"],
                    }
                    message = (
                        f"only {plan['available']} {item['unit']} of unexpired stock "
                        f"is left; {amount} was asked for"
                    )
                    if plan["expired"]:
                        message += (
                            f" ({plan['expired']} {item['unit']} is expired -- "
                            "discard it rather than consuming it)"
                        )
                    raise StockShortfall(message, details)
            else:
                plan = discard_plan(live, amount, reference)
                if not plan["complete"]:
                    details = {"wanted": amount, "available": plan["taken"]}
                    raise StockShortfall(
                        f"only {plan['taken']} {item['unit']} of stock is left; "
                        f"{amount} was asked for",
                        details,
                    )

            for allocation in plan["allocations"]:
                self._db.execute(
                    "UPDATE batches SET remaining = remaining - ? WHERE id = ?",
                    (allocation["quantity"], allocation["batch_id"]),
                )
            self._db.execute(
                "INSERT INTO events "
                "(item_id, batch_id, kind, quantity, day, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    item["id"],
                    plan["allocations"][0]["batch_id"],
                    kind,
                    amount,
                    format_day(ledger_day),
                    clean_note,
                    _now(),
                ),
            )
            self._db.commit()
            stock = self.stock(item["id"], reference)

        return {
            "item_id": item["id"],
            "kind": kind,
            "quantity": amount,
            "day": format_day(ledger_day),
            "allocations": plan["allocations"],
            "batches_touched": len(plan["allocations"]),
            "stock": stock,
        }

    def stock(self, item_id: object, today: object = None, warn_days: int = DEFAULT_WARN_DAYS) -> dict:
        """Expiry-bucketed totals for one item's live stock."""
        reference = date.today() if today in (None, "") else parse_day(today)
        return summarise(self.batches(item_id), reference, normalise_warn_days(warn_days))

    def events(self, item_id: object, limit: int = 50) -> list[dict]:
        """The item's ledger, newest first."""
        if self.get_item(item_id) is None:
            raise StoreError(f"unknown item {item_id!r}")
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM events WHERE item_id = ? ORDER BY id DESC LIMIT ?",
                (str(item_id), int(limit)),
            ).fetchall()
        return [_event_row(row) for row in rows]

    def all_events(self, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [_event_row(row) for row in rows]

    # -- views -------------------------------------------------------------

    def item_view(
        self,
        item: dict,
        today: object = None,
        warn_days: int = DEFAULT_WARN_DAYS,
    ) -> dict:
        """One item with its batches, its stock summary and its recent ledger."""
        reference = date.today() if today in (None, "") else parse_day(today)
        warn = normalise_warn_days(warn_days)
        batches = self.batches(item["id"])
        stock = summarise(batches, reference, warn)
        return {
            **item,
            "stock": stock,
            "status": _status(stock),
            "batches": [
                {
                    **batch,
                    "days_left": _days_left(batch["expires_on"], reference),
                    "bucket": expiry_bucket(batch["expires_on"], reference, warn),
                }
                for batch in batches
            ],
            "events": self.events(item["id"], limit=20),
        }

    def board(
        self,
        today: object = None,
        warn_days: int = DEFAULT_WARN_DAYS,
        waste_days: int = 30,
    ) -> dict:
        """The whole shelf: every item, what expires soon, and the waste figure."""
        reference = date.today() if today in (None, "") else parse_day(today)
        warn = normalise_warn_days(warn_days)
        items = [self.item_view(item, reference, warn) for item in self.list_items()]

        expiring: list[dict] = []
        expired_units = 0
        soon_units = 0
        total_units = 0
        for view in items:
            total_units += view["stock"]["total"]
            expired_units += view["stock"]["expired"]
            soon_units += view["stock"]["soon"]
            for batch in view["batches"]:
                if batch["bucket"] in ("expired", "soon"):
                    expiring.append(
                        {
                            "item_id": view["id"],
                            "name": view["name"],
                            "unit": view["unit"],
                            "batch_id": batch["id"],
                            "remaining": batch["remaining"],
                            "expires_on": batch["expires_on"],
                            "days_left": batch["days_left"],
                            "bucket": batch["bucket"],
                        }
                    )
        expiring.sort(key=lambda row: (row["expires_on"] or "", row["name"]))

        return {
            "today": format_day(reference),
            "warn_days": warn,
            "counts": {
                "items": len(items),
                "empty": sum(1 for view in items if view["status"] == "empty"),
                "expired": sum(1 for view in items if view["stock"]["expired"]),
                "soon": sum(1 for view in items if view["stock"]["soon"]),
                "units": total_units,
            },
            "totals": {"expired": expired_units, "soon": soon_units, "units": total_units},
            "expiring": expiring,
            "waste": waste_summary(self.all_events(), reference, waste_days),
            "items": items,
        }

    # kept as a thin alias so both /api/items and /api/board answer the same way
    overview = board


# ---------------------------------------------------------------------------
# Row mapping
# ---------------------------------------------------------------------------


def _item_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "unit": row["unit"],
        "created_at": row["created_at"],
    }


def _batch_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "quantity": row["quantity"],
        "remaining": row["remaining"],
        "expires_on": row["expires_on"],
        "added_at": row["added_at"],
        "note": row["note"],
    }


def _event_row(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "batch_id": row["batch_id"],
        "kind": row["kind"],
        "quantity": row["quantity"],
        "day": row["day"],
        "note": row["note"],
        "created_at": row["created_at"],
    }


def _days_left(expires_on: Optional[str], today: date) -> Optional[int]:
    if not expires_on:
        return None
    return (parse_day(expires_on) - today).days


def _status(stock: dict) -> str:
    """One word for the card: the worst thing on it wins."""
    if not stock["total"]:
        return "empty"
    if stock["expired"]:
        return "expired"
    if stock["soon"]:
        return "soon"
    if stock["fresh"]:
        return "fresh"
    return "no_expiry"

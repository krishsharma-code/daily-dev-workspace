"""SQLite persistence for lots and bids.

The engine in :mod:`auction` is pure; this module is the only thing that knows
about rows. Two tables, one connection, and a lock so the demo server can be
threaded without a lost update between reading a lot and writing a bid.

The store never decides a rule -- it loads a :class:`auction.Lot`, hands it to
the engine, and writes back whatever the engine changed (a new bid, or a new
close time after an extension).
"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Any, Optional

from auction import (
    AuctionError,
    Bid,
    Lot,
    format_instant,
    parse_instant,
    place_bid as engine_place_bid,
    snapshot,
)

__all__ = ["NotFound", "Store", "StoreError"]


class StoreError(ValueError):
    """Input the store refuses."""


class NotFound(StoreError):
    """No lot with that id."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS lots (
    lot_id                   TEXT PRIMARY KEY,
    title                    TEXT    NOT NULL,
    starting_price           INTEGER NOT NULL,
    increment                INTEGER NOT NULL,
    reserve_price            INTEGER,
    closes_at                TEXT    NOT NULL,
    extension_seconds        INTEGER NOT NULL,
    extension_window_seconds INTEGER NOT NULL,
    max_extensions           INTEGER NOT NULL,
    extensions_used          INTEGER NOT NULL DEFAULT 0,
    created_at               TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS bids (
    row_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id     TEXT    NOT NULL REFERENCES lots(lot_id) ON DELETE CASCADE,
    bidder     TEXT    NOT NULL,
    max_amount INTEGER NOT NULL,
    placed_at  TEXT    NOT NULL,
    seq        INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS bids_by_lot ON bids (lot_id, seq);
"""


def _positive_int(value: Any, field_name: str, default: Optional[int] = None) -> int:
    if value is None and default is not None:
        return default
    if isinstance(value, bool):
        raise StoreError(f"{field_name} must be a whole number")
    try:
        number = int(str(value).strip()) if not isinstance(value, int) else value
    except (TypeError, ValueError) as exc:
        raise StoreError(f"{field_name} must be a whole number") from exc
    if number <= 0:
        raise StoreError(f"{field_name} must be positive")
    return number


class Store:
    """Lots and bids in one SQLite file (or in memory)."""

    def __init__(self, path: str = ":memory:") -> None:
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        if path != ":memory:":
            self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    # -- lifecycle --------------------------------------------------------

    def close(self) -> None:
        self._db.close()

    def count(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) AS n FROM lots").fetchone()
        return int(row["n"])

    # -- reads ------------------------------------------------------------

    def board(self, now: datetime) -> list[dict[str, Any]]:
        """Every lot, settled as of ``now``, newest close time last."""
        with self._lock:
            ids = [
                row["lot_id"]
                for row in self._db.execute(
                    "SELECT lot_id FROM lots ORDER BY closes_at, created_at"
                )
            ]
        return [self.lot_view(lot_id, now) for lot_id in ids]

    def lot_view(self, lot_id: str, now: datetime) -> dict[str, Any]:
        with self._lock:
            lot = self._load(lot_id)
        return snapshot(lot, now)

    # -- writes -----------------------------------------------------------

    def create_lot(
        self,
        *,
        title: Any,
        starting_price: Any,
        closes_at: Any,
        increment: Any = 50,
        reserve_price: Any = None,
        extension_seconds: Any = 60,
        extension_window_seconds: Any = 120,
        max_extensions: Any = 3,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            raise StoreError("title is required")
        price = _positive_int(starting_price, "starting_price")
        step = _positive_int(increment, "increment")
        reserve = None
        if reserve_price not in (None, "", 0):
            reserve = _positive_int(reserve_price, "reserve_price")
            if reserve < price:
                raise StoreError("reserve_price cannot be below starting_price")
        try:
            close = parse_instant(closes_at, where="closes_at")
        except AuctionError as exc:
            raise StoreError(str(exc)) from exc
        extension = _positive_int(extension_seconds, "extension_seconds")
        window = _positive_int(extension_window_seconds, "extension_window_seconds")
        cap = _positive_int(max_extensions, "max_extensions")

        lot_id = f"lot_{uuid.uuid4().hex[:8]}"
        created = now or close
        with self._lock:
            self._db.execute(
                "INSERT INTO lots (lot_id, title, starting_price, increment,"
                " reserve_price, closes_at, extension_seconds,"
                " extension_window_seconds, max_extensions, extensions_used,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    lot_id,
                    title.strip(),
                    price,
                    step,
                    reserve,
                    format_instant(close),
                    extension,
                    window,
                    cap,
                    format_instant(created),
                ),
            )
            self._db.commit()
        return self.lot_view(lot_id, created)

    def place_bid(
        self,
        lot_id: str,
        *,
        bidder: Any,
        max_amount: Any,
        now: datetime,
    ) -> dict[str, Any]:
        """Record a ceiling. Returns the settled lot plus what the bid changed."""
        with self._lock:
            lot = self._load(lot_id)
            try:
                change = engine_place_bid(lot, bidder, max_amount, now)
            except AuctionError as exc:
                raise StoreError(str(exc)) from exc
            self._db.execute(
                "INSERT INTO bids (lot_id, bidder, max_amount, placed_at, seq)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    lot_id,
                    change["bidder"],
                    change["max_amount"],
                    change["placed_at"],
                    len(lot.bids) - 1,
                ),
            )
            self._db.execute(
                "UPDATE lots SET closes_at = ?, extensions_used = ? WHERE lot_id = ?",
                (change["closes_at"], lot.extensions_used, lot_id),
            )
            self._db.commit()
        return {"lot": snapshot(lot, now), "bid": change}

    def delete_lot(self, lot_id: str) -> None:
        with self._lock:
            self._load(lot_id)
            self._db.execute("DELETE FROM bids WHERE lot_id = ?", (lot_id,))
            self._db.execute("DELETE FROM lots WHERE lot_id = ?", (lot_id,))
            self._db.commit()

    # -- internals --------------------------------------------------------

    def _load(self, lot_id: str) -> Lot:
        row = self._db.execute(
            "SELECT * FROM lots WHERE lot_id = ?", (lot_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"no lot {lot_id!r}")
        bids = [
            Bid(
                bidder=bid["bidder"],
                max_amount=int(bid["max_amount"]),
                placed_at=parse_instant(bid["placed_at"]),
                seq=int(bid["seq"]),
            )
            for bid in self._db.execute(
                "SELECT bidder, max_amount, placed_at, seq FROM bids"
                " WHERE lot_id = ? ORDER BY seq",
                (lot_id,),
            )
        ]
        return Lot(
            lot_id=row["lot_id"],
            title=row["title"],
            starting_price=int(row["starting_price"]),
            closes_at=parse_instant(row["closes_at"]),
            increment=int(row["increment"]),
            reserve_price=(
                int(row["reserve_price"]) if row["reserve_price"] is not None else None
            ),
            extension_seconds=int(row["extension_seconds"]),
            extension_window_seconds=int(row["extension_window_seconds"]),
            max_extensions=int(row["max_extensions"]),
            extensions_used=int(row["extensions_used"]),
            bids=bids,
        )


def open_store(path: Optional[str] = None) -> Store:
    """Build a store from ``BID_BOX_DB`` (default: in memory)."""
    return Store(path or os.environ.get("BID_BOX_DB", ":memory:"))

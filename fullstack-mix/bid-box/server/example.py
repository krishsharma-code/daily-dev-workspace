"""A runnable tour of the bidding engine with a frozen clock -- no server, no sockets.

Run it from this folder::

    python server/example.py

It walks through the three rules the engine is built on: a ceiling is not a
price, a bid that cannot take the lead is refused, and a late bid extends the
close.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auction import AuctionError, Lot, inr, place_bid, snapshot  # noqa: E402


def line(text: str = "") -> None:
    print(text)


def show(lot: Lot, now: datetime) -> None:
    view = snapshot(lot, now)
    leader = view["leader"] or "-"
    tail = ""
    if view["status"] == "sold":
        tail = f"  sold to {view['winner']} for {view['final_price_label']}"
    elif view["status"] == "unsold":
        tail = "  unsold (reserve not met)"
    line(
        f"  {view['status']:<6} price {view['current_price_label']:<9}"
        f" leader {leader:<14}{tail}"
    )


def main() -> None:
    start = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
    lot = Lot(
        lot_id="lot_demo",
        title="Vintage film camera",
        starting_price=2500,
        increment=100,
        reserve_price=3200,
        closes_at=start + timedelta(minutes=10),
        extension_seconds=60,
        extension_window_seconds=120,
        max_extensions=2,
    )

    line(f"{lot.title} -- opens at {inr(lot.starting_price)}, step {inr(lot.increment)}")
    line(f"reserve {inr(lot.reserve_price or 0)}, closes in 10 minutes")
    line()
    show(lot, start)

    line()
    line("1. Aisha types a ceiling of 5,000. Alone, she pays the reserve, not her ceiling.")
    change = place_bid(lot, "aisha@example.in", 5000, start + timedelta(minutes=1))
    line(f"   leads: {change['leads']}")
    show(lot, start + timedelta(minutes=1))

    line()
    line("2. Rahul tries 4,000. That cannot take the lead, so it is refused.")
    try:
        place_bid(lot, "rahul@example.in", 4000, start + timedelta(minutes=2))
    except AuctionError as exc:
        line(f"   refused: {exc}")

    line()
    line("3. Rahul bids 6,000 instead. Aisha is outbid; the price is her ceiling + 100.")
    change = place_bid(lot, "rahul@example.in", 6000, start + timedelta(minutes=2))
    line(f"   outbid: {change['outbid']}, leads: {change['leads']}")
    show(lot, start + timedelta(minutes=2))

    line()
    line("4. Aisha raises her own ceiling to 9,000. She leads again -- price moves to 6,100.")
    place_bid(lot, "aisha@example.in", 9000, start + timedelta(minutes=3))
    show(lot, start + timedelta(minutes=3))

    line()
    line("5. A bid in the last two minutes extends the close by a minute.")
    late = lot.closes_at - timedelta(seconds=30)
    change = place_bid(lot, "sam@example.in", 9500, late)
    line(
        f"   extended: {change['extended']}, closes at {change['closes_at']},"
        f" extensions used {lot.extensions_used}/{lot.max_extensions}"
    )
    show(lot, late)

    line()
    line("6. Once the clock passes the close, the lot settles at the price the rules give.")
    show(lot, lot.closes_at + timedelta(seconds=1))

    line()
    line("7. Bidding after the close is refused.")
    try:
        place_bid(lot, "vikram@example.in", 20000, lot.closes_at + timedelta(seconds=5))
    except AuctionError as exc:
        line(f"   refused: {exc}")


if __name__ == "__main__":
    main()

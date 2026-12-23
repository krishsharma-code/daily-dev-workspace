"""The bidding engine: proxy bids, a second-price rule, and a closing clock.

A silent auction where nobody types a price, they type a *ceiling*. Each bidder
names the most they are willing to pay; the engine keeps that number private and
quotes a public price that only moves when someone is actually outbid.

Three rules decide everything:

1. **The ceiling is the bid.** A bid of ₹5,000 against a ₹3,000 leader means the
   price becomes ₹3,050, not ₹5,000 -- the leader's ceiling, or the newcomer's
   ceiling, whichever is lower, plus one increment.
2. **A bid that cannot take the lead is refused.** If the leader's ceiling is
   ₹5,000, a ₹4,000 bid changes nothing and only exposes a losing ceiling, so it
   is rejected outright. Raising your *own* ceiling is fine and leaves the price
   where it is.
3. **A bid in the last moments extends the close.** Bidding at the death keeps
   the lot open, so a sniped auction cannot end on someone who was not looking.

Everything is a pure function over a :class:`Lot`, so the engine is cheap to
test and the store only has to persist the rows. Times are always passed in as
``now``; nothing here reads the wall clock.

All amounts are whole rupees.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

__all__ = [
    "AuctionError",
    "Bid",
    "Lot",
    "format_instant",
    "inr",
    "next_minimum",
    "parse_instant",
    "place_bid",
    "snapshot",
]


class AuctionError(ValueError):
    """A bid or a lot the rules refuse."""


# ---------------------------------------------------------------------------
# Instants and money
# ---------------------------------------------------------------------------


def parse_instant(value: Any, where: str = "time") -> datetime:
    """Read an ISO 8601 instant into an aware UTC datetime, seconds precision.

    A value without an offset is taken to be UTC rather than local time, so the
    same string means the same moment on every machine.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError as exc:
            raise AuctionError(f"{where} must be an ISO 8601 instant") from exc
    else:
        raise AuctionError(f"{where} must be an ISO 8601 instant")

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def format_instant(moment: datetime) -> str:
    """Render an instant the way the API always writes it: ``...Z``."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def inr(amount: int) -> str:
    """Format whole rupees with Indian digit grouping: ``1234567`` -> ₹12,34,567."""
    amount = int(amount)
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount))
    if len(digits) <= 3:
        return f"{sign}\u20b9{digits}"
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return f"{sign}\u20b9{','.join(groups)},{tail}"


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


@dataclass
class Bid:
    """One private ceiling, and when it was placed."""

    bidder: str
    max_amount: int
    placed_at: datetime
    seq: int = 0


@dataclass
class Lot:
    """One item on the block."""

    lot_id: str
    title: str
    starting_price: int
    closes_at: datetime
    increment: int = 50
    reserve_price: Optional[int] = None
    extension_seconds: int = 60
    extension_window_seconds: int = 120
    max_extensions: int = 3
    extensions_used: int = 0
    bids: list[Bid] = field(default_factory=list)

    # -- derived state ----------------------------------------------------

    def closed_at(self, now: datetime) -> bool:
        return now >= self.closes_at

    def best_ceilings(self) -> dict[str, int]:
        """Each bidder's highest ceiling. Several bids by one person are one bid."""
        best: dict[str, int] = {}
        for bid in self.bids:
            if bid.max_amount > best.get(bid.bidder, -1):
                best[bid.bidder] = bid.max_amount
        return best

    def leader(self) -> Optional[str]:
        """The bidder holding the top ceiling; ties go to whoever got there first."""
        best = self.best_ceilings()
        if not best:
            return None
        top = max(best.values())
        contenders = [bidder for bidder, amount in best.items() if amount == top]
        if len(contenders) == 1:
            return contenders[0]
        first = {}
        for bid in self.bids:
            first.setdefault(bid.bidder, (bid.placed_at, bid.seq))
        return min(contenders, key=lambda bidder: first[bidder])

    def price(self) -> int:
        """What the lot would fetch if it closed right now.

        The runner-up's ceiling, plus one step, capped by the leader's own
        ceiling. A reserve behaves like a hidden competing bid at the reserve
        amount, so a lone winner pays the reserve rather than the opening price.
        """
        best = self.best_ceilings()
        if not best:
            return 0
        ordered = sorted(best.values(), reverse=True)
        top = ordered[0]
        base = self.starting_price
        if self.reserve_price is not None:
            base = max(base, self.reserve_price)
        if len(ordered) == 1:
            candidate = base
        else:
            candidate = max(ordered[1] + self.increment, base)
        return min(top, candidate)

    def reserve_met(self) -> bool:
        if self.reserve_price is None:
            return bool(self.bids)
        best = self.best_ceilings()
        return bool(best) and max(best.values()) >= self.reserve_price


def next_minimum(lot: Lot, bidder: str) -> int:
    """The smallest ceiling ``bidder`` could place right now and still matter."""
    best = lot.best_ceilings()
    if not best:
        return lot.starting_price
    top = max(best.values())
    if lot.leader() == bidder:
        # Raising your own ceiling never moves the price, so one increment is
        # enough to be a real raise.
        return top + lot.increment
    # To take the lead you must clear the price *and* the leader's ceiling.
    return max(lot.price() + lot.increment, top + 1)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def place_bid(
    lot: Lot, bidder: str, max_amount: Any, now: datetime
) -> dict[str, Any]:
    """Record a ceiling on ``lot``. Mutates the lot; returns what changed.

    Raises :class:`AuctionError` for anything the rules refuse, including a bid
    after the close.
    """
    if not isinstance(bidder, str) or not bidder.strip():
        raise AuctionError("bidder is required")
    handle = bidder.strip().lower()

    if isinstance(max_amount, bool) or not isinstance(max_amount, int):
        try:
            max_amount = int(str(max_amount).strip())
        except (TypeError, ValueError) as exc:
            raise AuctionError("max_amount must be a whole number of rupees") from exc
    if max_amount <= 0:
        raise AuctionError("max_amount must be positive")

    if lot.closed_at(now):
        raise AuctionError(f"bidding closed at {format_instant(lot.closes_at)}")

    floor = next_minimum(lot, handle)
    if max_amount < floor:
        raise AuctionError(
            f"minimum for {handle} is {inr(floor)} -- a lower ceiling cannot take the lead"
        )

    was_leader = lot.leader()
    lot.bids.append(
        Bid(
            bidder=handle,
            max_amount=max_amount,
            placed_at=now,
            seq=len(lot.bids),
        )
    )

    extended = False
    remaining = (lot.closes_at - now).total_seconds()
    if (
        remaining <= lot.extension_window_seconds
        and lot.extensions_used < lot.max_extensions
    ):
        lot.closes_at = now + timedelta(seconds=lot.extension_seconds)
        lot.extensions_used += 1
        extended = True

    return {
        "bidder": handle,
        "max_amount": max_amount,
        "placed_at": format_instant(now),
        "leads": lot.leader() == handle,
        "outbid": was_leader if was_leader and was_leader != handle else None,
        "extended": extended,
        "closes_at": format_instant(lot.closes_at),
    }


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def snapshot(lot: Lot, now: datetime) -> dict[str, Any]:
    """The lot as the client should see it, settled as of ``now``.

    A lot is ``open`` until its close, then ``sold`` or ``unsold``. The winner's
    ceiling is never published -- only the price the rules produced.
    """
    best = lot.best_ceilings()
    leader = lot.leader()
    price = lot.price()
    closed = lot.closed_at(now)
    reserve_ok = lot.reserve_met()

    if not closed:
        status = "open"
    elif leader and reserve_ok:
        status = "sold"
    else:
        status = "unsold"

    sold = status == "sold"
    next_min = next_minimum(lot, "") if best else lot.starting_price

    history = sorted(lot.bids, key=lambda bid: (bid.placed_at, bid.seq), reverse=True)
    return {
        "lot_id": lot.lot_id,
        "title": lot.title,
        "status": status,
        "starting_price": lot.starting_price,
        "starting_price_label": inr(lot.starting_price),
        "increment": lot.increment,
        "increment_label": inr(lot.increment),
        "reserve_price": lot.reserve_price,
        "reserve_price_label": inr(lot.reserve_price) if lot.reserve_price else None,
        "reserve_met": reserve_ok,
        "closes_at": format_instant(lot.closes_at),
        "seconds_left": max(0, int((lot.closes_at - now).total_seconds())),
        "extensions_used": lot.extensions_used,
        "extensions_left": max(0, lot.max_extensions - lot.extensions_used),
        "extension_seconds": lot.extension_seconds,
        "extension_window_seconds": lot.extension_window_seconds,
        "current_price": price,
        "current_price_label": inr(price),
        "leader": leader,
        "bid_count": len(lot.bids),
        "bidder_count": len(best),
        "next_minimum": next_min,
        "next_minimum_label": inr(next_min),
        "winner": leader if sold else None,
        "final_price": price if sold else None,
        "final_price_label": inr(price) if sold else None,
        "bids": [
            {
                "bidder": bid.bidder,
                "max_amount": bid.max_amount,
                "placed_at": format_instant(bid.placed_at),
                "leads": bid.bidder == leader,
            }
            for bid in history
        ],
    }

"""The engine on its own: prices, refusals, ties, reserves and extensions."""

from datetime import datetime, timedelta, timezone

import pytest

from auction import (
    AuctionError,
    Bid,
    Lot,
    format_instant,
    inr,
    next_minimum,
    parse_instant,
    place_bid,
    snapshot,
)

START = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)


def make_lot(**overrides) -> Lot:
    defaults = dict(
        lot_id="lot_test",
        title="Ceramic mugs",
        starting_price=1000,
        increment=100,
        closes_at=START + timedelta(minutes=10),
        extension_seconds=60,
        extension_window_seconds=120,
        max_extensions=2,
    )
    defaults.update(overrides)
    return Lot(**defaults)


# -- formatting --------------------------------------------------------------


@pytest.mark.parametrize(
    "amount, expected",
    [
        (0, "\u20b90"),
        (7, "\u20b97"),
        (999, "\u20b9999"),
        (1000, "\u20b91,000"),
        (99999, "\u20b999,999"),
        (100000, "\u20b91,00,000"),
        (1234567, "\u20b912,34,567"),
        (10000000, "\u20b91,00,00,000"),
    ],
)
def test_inr_uses_indian_grouping(amount, expected):
    assert inr(amount) == expected


def test_inr_keeps_the_sign():
    assert inr(-1234567) == "-\u20b912,34,567"


def test_instant_round_trip_handles_z_and_naive_values():
    assert parse_instant("2026-12-23T15:00:00Z") == START
    assert parse_instant("2026-12-23T15:00:00") == START
    assert parse_instant("2026-12-23T20:30:00+05:30") == START
    assert format_instant(START) == "2026-12-23T15:00:00Z"
    assert format_instant(parse_instant("2026-12-23T20:30:00+05:30")) == (
        "2026-12-23T15:00:00Z"
    )


def test_bad_instants_are_refused():
    with pytest.raises(AuctionError):
        parse_instant("not a time")
    with pytest.raises(AuctionError):
        parse_instant("")


# -- prices ------------------------------------------------------------------


def test_a_lot_with_no_bids_quotes_nothing_and_opens_at_the_starting_price():
    lot = make_lot()
    view = snapshot(lot, START)
    assert view["current_price"] == 0
    assert view["status"] == "open"
    assert view["leader"] is None
    assert view["next_minimum"] == 1000
    assert view["final_price"] is None


def test_one_bidder_pays_the_starting_price_whatever_their_ceiling():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    view = snapshot(lot, START)
    assert view["current_price"] == 1000
    assert view["leader"] == "aisha@example.in"


def test_the_price_is_the_second_ceiling_plus_one_step():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    place_bid(lot, "rahul@example.in", 6000, START + timedelta(minutes=1))
    view = snapshot(lot, START + timedelta(minutes=1))
    assert view["leader"] == "rahul@example.in"
    assert view["current_price"] == 5100


def test_the_price_never_exceeds_the_leaders_own_ceiling():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    place_bid(lot, "rahul@example.in", 5050, START + timedelta(minutes=1))
    view = snapshot(lot, START + timedelta(minutes=1))
    assert view["leader"] == "rahul@example.in"
    assert view["current_price"] == 5050  # 5,000 + 100 would be over the ceiling


def test_the_price_never_drops_below_the_starting_price():
    lot = make_lot(starting_price=2500, increment=100)
    lot.bids = [
        Bid("aisha@example.in", 9000, START, 0),
        Bid("rahul@example.in", 2500, START, 1),
    ]
    assert lot.price() == 2600  # second ceiling + step, above the floor
    lot.bids[1].max_amount = 1000
    assert lot.price() == 2500  # 1,000 + 100 is below the floor, so the floor holds


def test_the_reserve_behaves_like_a_hidden_competing_bid():
    lot = make_lot(reserve_price=4000)
    place_bid(lot, "aisha@example.in", 5000, START)
    assert lot.price() == 4000


def test_the_price_is_capped_by_the_leaders_ceiling():
    lot = make_lot(increment=100)
    lot.bids = [
        Bid("aisha@example.in", 5000, START, 0),
        Bid("rahul@example.in", 4990, START, 1),
    ]
    assert lot.price() == 5000  # 4,990 + 100 would be 5,090


def test_an_exact_tie_goes_to_whoever_placed_the_earliest_bid():
    lot = make_lot()
    lot.bids = [
        Bid("aisha@example.in", 5000, START, 0),
        Bid("rahul@example.in", 5000, START + timedelta(minutes=1), 1),
    ]
    view = snapshot(lot, START + timedelta(minutes=1))
    assert view["leader"] == "aisha@example.in"
    assert view["current_price"] == 5000


def test_several_bids_by_one_person_are_one_bidder():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 2000, START)
    place_bid(lot, "aisha@example.in", 4000, START + timedelta(seconds=30))
    view = snapshot(lot, START + timedelta(seconds=30))
    assert view["bid_count"] == 2
    assert view["bidder_count"] == 1
    assert view["current_price"] == 1000


# -- refusals ----------------------------------------------------------------


def test_a_bid_that_cannot_take_the_lead_is_refused():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    with pytest.raises(AuctionError, match="minimum"):
        place_bid(lot, "rahul@example.in", 4000, START + timedelta(minutes=1))
    assert len(lot.bids) == 1


def test_the_minimum_for_a_new_bidder_clears_the_leaders_ceiling():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    assert next_minimum(lot, "rahul@example.in") == 5001
    assert snapshot(lot, START)["next_minimum"] == 5001


def test_the_leader_may_raise_their_own_ceiling_without_moving_the_price():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    change = place_bid(lot, "aisha@example.in", 6000, START + timedelta(minutes=1))
    assert change["leads"] is True
    assert change["outbid"] is None
    assert lot.price() == 1000
    assert next_minimum(lot, "aisha@example.in") == 6100


def test_the_leader_cannot_lower_their_ceiling():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    with pytest.raises(AuctionError):
        place_bid(lot, "aisha@example.in", 4000, START + timedelta(minutes=1))


def test_bidding_after_the_close_is_refused():
    lot = make_lot()
    with pytest.raises(AuctionError, match="closed"):
        place_bid(lot, "aisha@example.in", 5000, lot.closes_at)


@pytest.mark.parametrize("amount", [0, -5, "abc", None, True])
def test_nonsense_amounts_are_refused(amount):
    lot = make_lot()
    with pytest.raises(AuctionError):
        place_bid(lot, "aisha@example.in", amount, START)


@pytest.mark.parametrize("bidder", ["", "   ", None])
def test_a_bid_needs_a_bidder(bidder):
    lot = make_lot()
    with pytest.raises(AuctionError, match="bidder"):
        place_bid(lot, bidder, 5000, START)


def test_bidder_handles_are_compared_case_insensitively():
    lot = make_lot()
    place_bid(lot, "Aisha@Example.IN", 5000, START)
    place_bid(lot, "aisha@example.in", 6000, START + timedelta(minutes=1))
    assert lot.best_ceilings() == {"aisha@example.in": 6000}
    assert lot.price() == 1000


# -- reserve -----------------------------------------------------------------


def test_a_lot_closes_unsold_when_the_reserve_is_not_met():
    lot = make_lot(reserve_price=4000)
    place_bid(lot, "aisha@example.in", 3000, START)
    view = snapshot(lot, lot.closes_at + timedelta(seconds=1))
    assert view["status"] == "unsold"
    assert view["reserve_met"] is False
    assert view["winner"] is None
    assert view["final_price"] is None


def test_a_lot_sells_once_the_reserve_is_met():
    lot = make_lot(reserve_price=4000)
    place_bid(lot, "aisha@example.in", 4000, START)
    view = snapshot(lot, lot.closes_at + timedelta(seconds=1))
    assert view["status"] == "sold"
    assert view["winner"] == "aisha@example.in"
    assert view["final_price"] == 4000
    assert view["final_price_label"] == "\u20b94,000"


def test_a_lot_with_no_bids_closes_unsold():
    lot = make_lot()
    view = snapshot(lot, lot.closes_at)
    assert view["status"] == "unsold"


# -- extensions --------------------------------------------------------------


def test_a_late_bid_extends_the_close():
    lot = make_lot()
    late = lot.closes_at - timedelta(seconds=30)
    change = place_bid(lot, "aisha@example.in", 5000, late)
    assert change["extended"] is True
    assert lot.closes_at == late + timedelta(seconds=60)
    assert lot.extensions_used == 1
    assert change["closes_at"] == format_instant(late + timedelta(seconds=60))


def test_an_early_bid_does_not_extend_the_close():
    lot = make_lot()
    change = place_bid(lot, "aisha@example.in", 5000, START)
    assert change["extended"] is False
    assert lot.closes_at == START + timedelta(minutes=10)


def test_extensions_stop_at_the_cap():
    lot = make_lot(max_extensions=1)
    first = lot.closes_at - timedelta(seconds=30)
    place_bid(lot, "aisha@example.in", 5000, first)
    assert lot.extensions_used == 1
    second = lot.closes_at - timedelta(seconds=10)
    change = place_bid(lot, "rahul@example.in", 6000, second)
    assert change["extended"] is False
    assert lot.extensions_used == 1
    assert snapshot(lot, second)["extensions_left"] == 0


# -- view --------------------------------------------------------------------


def test_the_snapshot_never_publishes_the_leaders_ceiling():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    view = snapshot(lot, START)
    assert view["current_price"] == 1000
    assert view["bids"][0]["max_amount"] == 5000
    assert "leader_max" not in view


def test_history_is_newest_first_and_flags_the_leader():
    lot = make_lot()
    place_bid(lot, "aisha@example.in", 5000, START)
    place_bid(lot, "rahul@example.in", 6000, START + timedelta(minutes=1))
    bids = snapshot(lot, START + timedelta(minutes=1))["bids"]
    assert [bid["bidder"] for bid in bids] == [
        "rahul@example.in",
        "aisha@example.in",
    ]
    assert [bid["leads"] for bid in bids] == [True, False]


def test_seconds_left_counts_down_and_stops_at_zero():
    lot = make_lot()
    assert snapshot(lot, START)["seconds_left"] == 600
    assert snapshot(lot, lot.closes_at - timedelta(seconds=5))["seconds_left"] == 5
    assert snapshot(lot, lot.closes_at + timedelta(minutes=3))["seconds_left"] == 0


def test_the_clock_is_exclusive_at_the_close():
    lot = make_lot()
    assert snapshot(lot, lot.closes_at - timedelta(seconds=1))["status"] == "open"
    assert snapshot(lot, lot.closes_at)["status"] == "unsold"

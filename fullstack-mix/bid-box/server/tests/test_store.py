"""The SQLite layer: validation, persistence, and what a restart keeps."""

import os
from datetime import datetime, timedelta, timezone

import pytest

from store import NotFound, Store, StoreError

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
CLOSES = NOW + timedelta(minutes=10)


@pytest.fixture()
def store():
    box = Store()
    yield box
    box.close()


def make_lot(store: Store, **overrides):
    spec = dict(
        title="Vintage film camera",
        starting_price=2500,
        increment=100,
        reserve_price=None,
        closes_at=CLOSES,
        now=NOW,
    )
    spec.update(overrides)
    return store.create_lot(**spec)


# -- validation --------------------------------------------------------------


@pytest.mark.parametrize("title", ["", "   ", None, 42])
def test_a_lot_needs_a_title(store, title):
    with pytest.raises(StoreError, match="title"):
        make_lot(store, title=title)


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("starting_price", 0, "starting_price"),
        ("starting_price", -1, "starting_price"),
        ("starting_price", "abc", "starting_price"),
        ("increment", 0, "increment"),
        ("extension_seconds", 0, "extension_seconds"),
        ("max_extensions", 0, "max_extensions"),
    ],
)
def test_numbers_must_be_positive(store, field, value, message):
    with pytest.raises(StoreError, match=message):
        make_lot(store, **{field: value})


def test_the_reserve_cannot_sit_below_the_opening_price(store):
    with pytest.raises(StoreError, match="reserve_price"):
        make_lot(store, reserve_price=2000)


def test_a_lot_needs_a_real_close_time(store):
    with pytest.raises(StoreError, match="closes_at"):
        make_lot(store, closes_at="next tuesday")


def test_creating_a_lot_returns_its_view(store):
    view = make_lot(store)
    assert view["lot_id"].startswith("lot_")
    assert view["status"] == "open"
    assert view["current_price"] == 0
    assert view["next_minimum"] == 2500
    assert view["closes_at"] == "2026-12-23T15:10:00Z"


# -- bidding -----------------------------------------------------------------


def test_a_bid_is_persisted_and_repriced(store):
    lot = make_lot(store)
    result = store.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=NOW)
    assert result["bid"]["leads"] is True
    assert result["lot"]["current_price"] == 2500

    view = store.lot_view(lot["lot_id"], NOW)
    assert view["leader"] == "aisha@example.in"
    assert view["bid_count"] == 1


def test_a_refused_bid_writes_nothing(store):
    lot = make_lot(store)
    store.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=NOW)
    with pytest.raises(StoreError, match="minimum"):
        store.place_bid(
            lot["lot_id"], bidder="rahul@example.in", max_amount=4000, now=NOW
        )
    assert store.lot_view(lot["lot_id"], NOW)["bid_count"] == 1


def test_a_bid_on_an_unknown_lot_is_not_found(store):
    with pytest.raises(NotFound):
        store.place_bid("lot_nope", bidder="aisha@example.in", max_amount=5000, now=NOW)


def test_an_extension_is_written_back(store):
    lot = make_lot(store, extension_window_seconds=120, extension_seconds=60)
    late = CLOSES - timedelta(seconds=30)
    result = store.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=late)
    assert result["bid"]["extended"] is True
    view = store.lot_view(lot["lot_id"], late)
    assert view["closes_at"] == "2026-12-23T15:10:30Z"  # 15:09:30 + 60s
    assert view["extensions_used"] == 1


def test_a_lot_settles_by_the_clock_not_by_a_write(store):
    lot = make_lot(store)
    store.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=NOW)
    assert store.lot_view(lot["lot_id"], NOW)["status"] == "open"
    closed = store.lot_view(lot["lot_id"], CLOSES + timedelta(seconds=1))
    assert closed["status"] == "sold"
    assert closed["winner"] == "aisha@example.in"


# -- listing, deleting, persistence -----------------------------------------


def test_the_board_lists_lots_by_close_time(store):
    late = make_lot(store, title="Late lot", closes_at=NOW + timedelta(hours=2))
    early = make_lot(store, title="Early lot", closes_at=NOW + timedelta(minutes=5))
    board = store.board(NOW)
    assert [lot["lot_id"] for lot in board] == [early["lot_id"], late["lot_id"]]


def test_deleting_a_lot_takes_its_bids_with_it(store):
    lot = make_lot(store)
    store.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=NOW)
    store.delete_lot(lot["lot_id"])
    assert store.count() == 0
    assert store.board(NOW) == []
    with pytest.raises(NotFound):
        store.lot_view(lot["lot_id"], NOW)


def test_deleting_twice_is_not_found(store):
    lot = make_lot(store)
    store.delete_lot(lot["lot_id"])
    with pytest.raises(NotFound):
        store.delete_lot(lot["lot_id"])


def test_a_file_store_survives_a_restart(tmp_path):
    path = str(tmp_path / "bid-box.db")
    first = Store(path)
    lot = make_lot(first)
    first.place_bid(lot["lot_id"], bidder="aisha@example.in", max_amount=5000, now=NOW)
    first.close()
    assert os.path.getsize(path) > 0

    second = Store(path)
    try:
        view = second.lot_view(lot["lot_id"], NOW)
        assert view["title"] == "Vintage film camera"
        assert view["leader"] == "aisha@example.in"
        assert view["bid_count"] == 1
        # Bidding continues against the reloaded lot, sequence included.
        result = second.place_bid(
            lot["lot_id"],
            bidder="rahul@example.in",
            max_amount=6000,
            now=NOW + timedelta(minutes=1),
        )
        assert result["lot"]["current_price"] == 5100
        assert result["lot"]["bid_count"] == 2
    finally:
        second.close()


def test_an_in_memory_store_starts_empty(store):
    assert store.count() == 0
    assert store.board(NOW) == []

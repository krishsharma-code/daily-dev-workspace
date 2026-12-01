"""Tests for the SQLite store: validation, FEFO withdrawals, ledger, persistence."""

import os
from datetime import date

import pytest

from pantry import PantryError
from store import PantryStore, StockShortfall, StoreError

TODAY = date(2026, 11, 25)


@pytest.fixture()
def store():
    with PantryStore(":memory:") as opened:
        yield opened


def stocked(store, name="Rice", unit="g", quantity=1000, expires_on=None):
    item = store.create_item(name, unit)
    store.add_batch(item["id"], quantity, expires_on)
    return item


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


def test_create_item_slugifies_the_name(store):
    item = store.create_item("Basmati Rice", "g")
    assert item["id"] == "basmati-rice"
    assert item["name"] == "Basmati Rice"
    assert item["unit"] == "g"


def test_create_item_defaults_to_pieces(store):
    assert store.create_item("Eggs")["unit"] == "pcs"


def test_create_item_normalises_whitespace(store):
    assert store.create_item("  Rolled   Oats ")["name"] == "Rolled Oats"


def test_duplicate_names_collide_on_the_slug(store):
    store.create_item("Basmati Rice", "g")
    with pytest.raises(StoreError, match="already exists"):
        store.create_item("basmati rice", "g")


@pytest.mark.parametrize("name", ["", "   ", None, 42])
def test_create_item_rejects_a_bad_name(store, name):
    with pytest.raises(StoreError):
        store.create_item(name, "g")


def test_create_item_rejects_a_long_name(store):
    with pytest.raises(StoreError, match="80"):
        store.create_item("x" * 81, "g")


def test_create_item_rejects_an_unknown_unit(store):
    with pytest.raises(PantryError):
        store.create_item("Milk", "litres")


def test_items_are_listed_alphabetically(store):
    store.create_item("Yoghurt", "g")
    store.create_item("Atta", "g")
    assert [item["id"] for item in store.list_items()] == ["atta", "yoghurt"]


def test_get_unknown_item_is_none(store):
    assert store.get_item("ghost") is None


def test_delete_item_removes_its_batches_and_ledger(store):
    item = stocked(store)
    store.consume(item["id"], 100, today=TODAY)
    assert store.delete_item(item["id"]) is True
    assert store.delete_item(item["id"]) is False
    assert store.get_item(item["id"]) is None
    assert store.all_events() == []


# ---------------------------------------------------------------------------
# Batches
# ---------------------------------------------------------------------------


def test_add_batch_records_quantity_and_expiry(store):
    item = store.create_item("Milk", "ml")
    batch = store.add_batch(item["id"], 500, "2026-11-30", "tetra pack")
    assert batch["quantity"] == 500
    assert batch["remaining"] == 500
    assert batch["expires_on"] == "2026-11-30"
    assert batch["note"] == "tetra pack"


def test_add_batch_without_an_expiry(store):
    item = store.create_item("Salt", "g")
    assert store.add_batch(item["id"], 500)["expires_on"] is None


def test_add_batch_rejects_a_malformed_expiry(store):
    item = store.create_item("Milk", "ml")
    with pytest.raises(StoreError, match="YYYY-MM-DD"):
        store.add_batch(item["id"], 500, "30-11-2026")


def test_add_batch_rejects_a_bad_quantity(store):
    item = store.create_item("Milk", "ml")
    with pytest.raises(StoreError):
        store.add_batch(item["id"], 0)


def test_add_batch_to_an_unknown_item(store):
    with pytest.raises(StoreError, match="unknown item"):
        store.add_batch("ghost", 10)


def test_live_batches_are_listed_in_fefo_order(store):
    item = store.create_item("Milk", "ml")
    store.add_batch(item["id"], 100, "2026-12-20")
    store.add_batch(item["id"], 100, "2026-11-27")
    store.add_batch(item["id"], 100, None)
    assert [batch["expires_on"] for batch in store.batches(item["id"])] == [
        "2026-11-27",
        "2026-12-20",
        None,
    ]


def test_all_batches_keeps_spent_ones(store):
    item = stocked(store, quantity=100)
    store.consume(item["id"], 100, today=TODAY)
    assert store.batches(item["id"]) == []
    assert len(store.all_batches(item["id"])) == 1


# ---------------------------------------------------------------------------
# Consuming
# ---------------------------------------------------------------------------


def test_consume_takes_from_the_soonest_expiry(store):
    item = store.create_item("Milk", "ml")
    store.add_batch(item["id"], 200, "2026-12-20")
    store.add_batch(item["id"], 300, "2026-11-27")
    result = store.consume(item["id"], 400, today=TODAY)
    assert [(a["expires_on"], a["quantity"]) for a in result["allocations"]] == [
        ("2026-11-27", 300),
        ("2026-12-20", 100),
    ]
    assert result["stock"]["total"] == 100
    assert result["stock"]["fresh"] == 100


def test_consume_reduces_the_batch_remaining(store):
    item = stocked(store, quantity=1000)
    store.consume(item["id"], 250, today=TODAY)
    assert store.batches(item["id"])[0]["remaining"] == 750


def test_consume_writes_a_ledger_entry(store):
    item = stocked(store)
    store.consume(item["id"], 200, today=TODAY, note="dinner")
    [event] = store.events(item["id"])
    assert event["kind"] == "consume"
    assert event["quantity"] == 200
    assert event["day"] == "2026-11-25"
    assert event["note"] == "dinner"


def test_consume_is_all_or_nothing(store):
    item = stocked(store, quantity=100)
    with pytest.raises(StockShortfall) as caught:
        store.consume(item["id"], 150, today=TODAY)
    assert caught.value.details == {
        "wanted": 150,
        "available": 100,
        "shortfall": 50,
        "expired": 0,
    }
    assert store.batches(item["id"])[0]["remaining"] == 100
    assert store.events(item["id"]) == []


def test_consume_refuses_expired_stock_and_says_so(store):
    item = store.create_item("Paneer", "g")
    store.add_batch(item["id"], 200, "2026-11-20")
    with pytest.raises(StockShortfall) as caught:
        store.consume(item["id"], 100, today=TODAY)
    message = str(caught.value)
    assert "expired" in message
    assert caught.value.details["expired"] == 200


def test_consume_can_empty_a_batch(store):
    item = stocked(store, quantity=100)
    result = store.consume(item["id"], 100, today=TODAY)
    assert result["stock"]["total"] == 0
    assert result["stock"]["batches"] == 0


def test_consume_accepts_a_past_ledger_day(store):
    item = stocked(store)
    result = store.consume(item["id"], 10, day="2026-11-20", today=TODAY)
    assert result["day"] == "2026-11-20"


def test_consume_rejects_a_future_day(store):
    item = stocked(store)
    with pytest.raises(StoreError, match="future"):
        store.consume(item["id"], 10, day="2026-11-26", today=TODAY)


def test_consume_on_an_unknown_item(store):
    with pytest.raises(StoreError, match="unknown item"):
        store.consume("ghost", 10, today=TODAY)


def test_consume_rejects_a_bad_quantity(store):
    item = stocked(store)
    with pytest.raises(StoreError):
        store.consume(item["id"], -5, today=TODAY)


# ---------------------------------------------------------------------------
# Discarding
# ---------------------------------------------------------------------------


def test_discard_clears_expired_stock_first(store):
    item = store.create_item("Paneer", "g")
    store.add_batch(item["id"], 200, "2026-11-20")
    store.add_batch(item["id"], 200, "2026-12-10")
    result = store.discard(item["id"], 200, today=TODAY)
    assert result["allocations"][0]["expires_on"] == "2026-11-20"
    assert result["stock"]["expired"] == 0
    assert result["stock"]["fresh"] == 200


def test_discard_is_recorded_as_waste_not_consumption(store):
    item = stocked(store, quantity=100)
    store.discard(item["id"], 40, today=TODAY, note="mouldy")
    [event] = store.events(item["id"])
    assert event["kind"] == "discard"
    assert event["quantity"] == 40


def test_discard_beyond_stock_is_refused(store):
    item = stocked(store, quantity=100)
    with pytest.raises(StockShortfall):
        store.discard(item["id"], 200, today=TODAY)
    assert store.batches(item["id"])[0]["remaining"] == 100


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def test_item_view_reports_the_worst_status(store):
    item = store.create_item("Paneer", "g")
    store.add_batch(item["id"], 200, "2026-11-20")
    store.add_batch(item["id"], 200, "2026-12-10")
    view = store.item_view(item, TODAY)
    assert view["status"] == "expired"
    assert [batch["bucket"] for batch in view["batches"]] == ["expired", "fresh"]
    assert view["batches"][0]["days_left"] == -5


def test_item_view_of_an_empty_item(store):
    view = store.item_view(store.create_item("Salt", "g"), TODAY)
    assert view["status"] == "empty"
    assert view["stock"]["total"] == 0
    assert view["batches"] == []


def test_item_view_status_soon_when_nothing_is_expired(store):
    item = stocked(store, quantity=100, expires_on="2026-11-28")
    assert store.item_view(item, TODAY)["status"] == "soon"


def test_board_counts_and_expiring_list(store):
    paneer = store.create_item("Paneer", "g")
    store.add_batch(paneer["id"], 200, "2026-11-20")
    milk = store.create_item("Milk", "ml")
    store.add_batch(milk["id"], 500, "2026-11-27")
    store.create_item("Salt", "g")

    board = store.board(TODAY)
    assert board["today"] == "2026-11-25"
    assert board["counts"]["items"] == 3
    assert board["counts"]["empty"] == 1
    assert board["counts"]["expired"] == 1
    assert board["counts"]["soon"] == 1
    assert [row["item_id"] for row in board["expiring"]] == ["paneer", "milk"]
    assert board["totals"] == {"expired": 200, "soon": 500, "units": 700}


def test_board_waste_figure_tracks_the_ledger(store):
    item = stocked(store, quantity=1000)
    store.consume(item["id"], 300, today=TODAY)
    store.discard(item["id"], 100, today=TODAY)
    board = store.board(TODAY)
    assert board["waste"]["consumed"] == 300
    assert board["waste"]["discarded"] == 100
    assert board["waste"]["percent"] == 25.0


def test_board_honours_a_custom_warn_window(store):
    # Expires in 5 days: inside a 7-day window, outside a 3-day one.
    item = stocked(store, quantity=100, expires_on="2026-11-30")
    assert store.board(TODAY, warn_days=7)["counts"]["soon"] == 1
    assert store.board(TODAY, warn_days=3)["counts"]["soon"] == 0


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_the_shelf_survives_a_reopen(tmp_path):
    path = str(tmp_path / "pantry.db")
    with PantryStore(path) as first:
        item = first.create_item("Rice", "g")
        first.add_batch(item["id"], 900, "2027-03-01")
        first.consume(item["id"], 400, today=TODAY)
    with PantryStore(path) as second:
        assert second.stock("rice", TODAY)["total"] == 500
        assert len(second.events("rice")) == 1
    assert os.path.exists(path)


def test_notes_are_length_checked(store):
    item = stocked(store)
    with pytest.raises(StoreError, match="280"):
        store.consume(item["id"], 10, today=TODAY, note="x" * 281)

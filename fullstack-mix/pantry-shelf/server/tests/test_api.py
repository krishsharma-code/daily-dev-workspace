"""Tests for the HTTP layer: routing in-process, then a real socket round trip."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import app as server_app
from store import PantryStore

TODAY = "2026-11-25"


@pytest.fixture()
def store():
    with PantryStore(":memory:") as opened:
        yield opened


def call(store, method, path, payload=None, query=None):
    body = b"" if payload is None else json.dumps(payload).encode("utf-8")
    return server_app.route_request(store, method, path, query or {}, body)


def make_item(store, name="Rice", unit="g", quantity=1000, expires_on=None):
    call(store, "POST", "/api/items", {"name": name, "unit": unit})
    item_id = name.lower().replace(" ", "-")
    if quantity:
        call(
            store,
            "POST",
            f"/api/items/{item_id}/batches",
            {"quantity": quantity, "expires_on": expires_on},
        )
    return item_id


# ---------------------------------------------------------------------------
# Basics
# ---------------------------------------------------------------------------


def test_health(store):
    status, _, payload = call(store, "GET", "/api/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert payload["items"] == 0


def test_health_rejects_other_methods(store):
    status, headers, _ = call(store, "POST", "/api/health")
    assert status == 405
    assert headers["Allow"] == "GET"


def test_unknown_paths_are_404(store):
    assert call(store, "GET", "/api/ghosts")[0] == 404
    assert call(store, "GET", "/not-api")[0] == 404
    assert call(store, "GET", "/api/items/rice/ghosts")[0] == 404


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


def test_create_item(store):
    status, headers, payload = call(
        store, "POST", "/api/items", {"name": "Basmati Rice", "unit": "g"}
    )
    assert status == 201
    assert headers["Location"] == "/api/items/basmati-rice"
    assert payload["id"] == "basmati-rice"
    assert payload["status"] == "empty"


def test_create_item_without_a_unit_defaults_to_pieces(store):
    status, _, payload = call(store, "POST", "/api/items", {"name": "Eggs"})
    assert status == 201
    assert payload["unit"] == "pcs"


def test_create_item_rejects_a_blank_name(store):
    status, _, payload = call(store, "POST", "/api/items", {"name": "  "})
    assert status == 422
    assert "blank" in payload["error"]


def test_create_item_rejects_an_unknown_unit(store):
    status, _, payload = call(
        store, "POST", "/api/items", {"name": "Milk", "unit": "litres"}
    )
    assert status == 422
    assert "unit" in payload["error"]


def test_create_item_rejects_a_duplicate(store):
    call(store, "POST", "/api/items", {"name": "Rice", "unit": "g"})
    status, _, payload = call(store, "POST", "/api/items", {"name": "Rice", "unit": "g"})
    assert status == 422
    assert "already exists" in payload["error"]


def test_create_item_rejects_a_non_object_body(store):
    status, _, _ = call(store, "POST", "/api/items", [1, 2, 3])
    assert status == 400


def test_create_item_rejects_broken_json(store):
    status, _, payload = server_app.route_request(
        store, "POST", "/api/items", {}, b"{not json"
    )
    assert status == 400
    assert "JSON" in payload["error"]


def test_list_items_returns_the_board(store):
    make_item(store, "Rice", "g", 1000, "2027-01-01")
    status, _, payload = call(store, "GET", "/api/items", query={"today": [TODAY]})
    assert status == 200
    assert payload["today"] == TODAY
    assert payload["counts"]["items"] == 1
    assert payload["items"][0]["stock"]["total"] == 1000


def test_board_and_overview_agree(store):
    make_item(store, "Rice", "g", 1000, "2027-01-01")
    board = call(store, "GET", "/api/board", query={"today": [TODAY]})[2]
    overview = call(store, "GET", "/api/overview", query={"today": [TODAY]})[2]
    listed = call(store, "GET", "/api/items", query={"today": [TODAY]})[2]
    assert board == overview == listed


def test_get_one_item(store):
    make_item(store, "Rice", "g", 1000, "2026-11-27")
    status, _, payload = call(
        store, "GET", "/api/items/rice", query={"today": [TODAY]}
    )
    assert status == 200
    assert payload["name"] == "Rice"
    assert payload["status"] == "soon"
    assert payload["batches"][0]["days_left"] == 2


def test_get_unknown_item_is_404(store):
    status, _, payload = call(store, "GET", "/api/items/ghost")
    assert status == 404
    assert "ghost" in payload["error"]


def test_item_method_not_allowed(store):
    make_item(store, "Rice", quantity=0)
    status, headers, _ = call(store, "PUT", "/api/items/rice")
    assert status == 405
    assert headers["Allow"] == "GET, DELETE"


def test_delete_item(store):
    make_item(store, "Rice")
    status, _, payload = call(store, "DELETE", "/api/items/rice")
    assert status == 200
    assert payload["deleted"] == "rice"
    assert call(store, "DELETE", "/api/items/rice")[0] == 404


# ---------------------------------------------------------------------------
# Batches
# ---------------------------------------------------------------------------


def test_restock_adds_a_batch(store):
    make_item(store, "Milk", "ml", quantity=0)
    status, _, payload = call(
        store,
        "POST",
        "/api/items/milk/batches",
        {"quantity": 500, "expires_on": "2026-11-30", "note": "tetra"},
        {"today": [TODAY]},
    )
    assert status == 201
    assert payload["batch"]["remaining"] == 500
    assert payload["item"]["stock"]["soon"] == 500


def test_restock_rejects_a_bad_quantity(store):
    make_item(store, "Milk", "ml", quantity=0)
    status, _, _ = call(store, "POST", "/api/items/milk/batches", {"quantity": 1.5})
    assert status == 422


def test_restock_rejects_a_bad_expiry(store):
    make_item(store, "Milk", "ml", quantity=0)
    status, _, _ = call(
        store, "POST", "/api/items/milk/batches", {"quantity": 1, "expires_on": "soon"}
    )
    assert status == 422


def test_restock_on_an_unknown_item_is_404(store):
    status, _, _ = call(store, "POST", "/api/items/ghost/batches", {"quantity": 5})
    assert status == 404


def test_list_batches(store):
    item_id = make_item(store, "Milk", "ml", quantity=200, expires_on="2026-12-01")
    call(store, "POST", f"/api/items/{item_id}/batches", {"quantity": 100})
    status, _, payload = call(store, "GET", f"/api/items/{item_id}/batches")
    assert status == 200
    assert sorted(batch["remaining"] for batch in payload["batches"]) == [100, 200]


def test_batches_of_an_unknown_item_is_404(store):
    assert call(store, "GET", "/api/items/ghost/batches")[0] == 404


# ---------------------------------------------------------------------------
# Consume and discard
# ---------------------------------------------------------------------------


def test_consume_takes_the_oldest_stock(store):
    make_item(store, "Milk", "ml", quantity=200, expires_on="2026-12-20")
    call(store, "POST", "/api/items/milk/batches", {"quantity": 300, "expires_on": "2026-11-27"})
    status, _, payload = call(
        store,
        "POST",
        "/api/items/milk/consume",
        {"quantity": 400},
        {"today": [TODAY]},
    )
    assert status == 200
    assert payload["kind"] == "consume"
    assert [a["expires_on"] for a in payload["allocations"]] == ["2026-11-27", "2026-12-20"]
    assert payload["item"]["stock"]["total"] == 100


def test_consume_beyond_stock_is_409_and_changes_nothing(store):
    make_item(store, "Milk", "ml", quantity=100, expires_on="2026-12-20")
    status, _, payload = call(
        store, "POST", "/api/items/milk/consume", {"quantity": 150}, {"today": [TODAY]}
    )
    assert status == 409
    assert payload["available"] == 100
    assert payload["shortfall"] == 50
    after = call(store, "GET", "/api/items/milk", query={"today": [TODAY]})[2]
    assert after["stock"]["total"] == 100


def test_consume_explains_that_stock_is_expired(store):
    make_item(store, "Paneer", "g", quantity=200, expires_on="2026-11-20")
    status, _, payload = call(
        store, "POST", "/api/items/paneer/consume", {"quantity": 100}, {"today": [TODAY]}
    )
    assert status == 409
    assert payload["expired"] == 200
    assert "discard" in payload["error"]


def test_consume_rejects_a_future_day(store):
    make_item(store, "Milk", "ml", quantity=100)
    status, _, payload = call(
        store,
        "POST",
        "/api/items/milk/consume",
        {"quantity": 10, "day": "2026-11-26"},
        {"today": [TODAY]},
    )
    assert status == 422
    assert "future" in payload["error"]


def test_consume_on_an_unknown_item_is_404(store):
    status, _, _ = call(store, "POST", "/api/items/ghost/consume", {"quantity": 1})
    assert status == 404


def test_consume_rejects_get(store):
    make_item(store, "Milk", "ml", quantity=100)
    status, headers, _ = call(store, "GET", "/api/items/milk/consume")
    assert status == 405
    assert headers["Allow"] == "POST"


def test_discard_clears_expired_stock_and_counts_as_waste(store):
    make_item(store, "Paneer", "g", quantity=200, expires_on="2026-11-20")
    status, _, payload = call(
        store,
        "POST",
        "/api/items/paneer/discard",
        {"quantity": 200, "note": "mouldy"},
        {"today": [TODAY]},
    )
    assert status == 200
    assert payload["item"]["stock"]["total"] == 0
    board = call(store, "GET", "/api/board", query={"today": [TODAY]})[2]
    assert board["waste"]["discarded"] == 200
    assert board["waste"]["percent"] == 100.0


def test_discard_beyond_stock_is_409(store):
    make_item(store, "Paneer", "g", quantity=50)
    status, _, _ = call(
        store, "POST", "/api/items/paneer/discard", {"quantity": 100}, {"today": [TODAY]}
    )
    assert status == 409


# ---------------------------------------------------------------------------
# Ledger and parameters
# ---------------------------------------------------------------------------


def test_events_are_listed_newest_first(store):
    make_item(store, "Rice", "g", quantity=1000)
    for quantity in (100, 200):
        call(
            store,
            "POST",
            "/api/items/rice/consume",
            {"quantity": quantity},
            {"today": [TODAY]},
        )
    status, _, payload = call(store, "GET", "/api/items/rice/events")
    assert status == 200
    assert [event["quantity"] for event in payload["events"]] == [200, 100]


def test_events_of_an_unknown_item_is_404(store):
    assert call(store, "GET", "/api/items/ghost/events")[0] == 404


def test_a_bad_today_parameter_is_422(store):
    assert call(store, "GET", "/api/items", query={"today": ["yesterday"]})[0] == 422


def test_a_bad_warn_days_parameter_is_422(store):
    assert call(store, "GET", "/api/items", query={"warn_days": ["soon"]})[0] == 422
    assert call(store, "GET", "/api/items", query={"warn_days": ["-1"]})[0] == 422


def test_warn_days_widens_the_soon_window(store):
    make_item(store, "Rice", "g", quantity=100, expires_on="2026-12-05")
    narrow = call(store, "GET", "/api/items", query={"today": [TODAY], "warn_days": ["3"]})[2]
    wide = call(store, "GET", "/api/items", query={"today": [TODAY], "warn_days": ["14"]})[2]
    assert narrow["counts"]["soon"] == 0
    assert wide["counts"]["soon"] == 1


# ---------------------------------------------------------------------------
# End to end over a real socket
# ---------------------------------------------------------------------------


@pytest.fixture()
def live_server(store):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_app.make_handler(store))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _request(url, method="GET", payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_live_api_round_trip(live_server):
    status, _, body = _request(f"{live_server}/api/health")
    assert status == 200
    assert json.loads(body)["status"] == "ok"

    status, _, body = _request(
        f"{live_server}/api/items", "POST", {"name": "Basmati Rice", "unit": "g"}
    )
    assert status == 201
    assert json.loads(body)["id"] == "basmati-rice"

    status, _, body = _request(
        f"{live_server}/api/items/basmati-rice/batches",
        "POST",
        {"quantity": 1000, "expires_on": "2027-03-01"},
    )
    assert status == 201
    assert json.loads(body)["batch"]["remaining"] == 1000

    status, _, body = _request(
        f"{live_server}/api/items/basmati-rice/consume?today={TODAY}",
        "POST",
        {"quantity": 250},
    )
    assert status == 200
    assert json.loads(body)["item"]["stock"]["total"] == 750


def test_live_shortfall_is_409(live_server):
    _request(f"{live_server}/api/items", "POST", {"name": "Milk", "unit": "ml"})
    _request(f"{live_server}/api/items/milk/batches", "POST", {"quantity": 100})
    status, _, body = _request(
        f"{live_server}/api/items/milk/consume", "POST", {"quantity": 500}
    )
    assert status == 409
    assert json.loads(body)["available"] == 100


def test_live_cors_preflight(live_server):
    request = urllib.request.Request(f"{live_server}/api/items", method="OPTIONS")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 204
        assert response.headers["Access-Control-Allow-Origin"] == "*"
        assert "POST" in response.headers["Access-Control-Allow-Methods"]


def test_live_static_index(live_server):
    status, headers, body = _request(f"{live_server}/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"Pantry Shelf" in body


def test_live_static_traversal_is_refused(live_server):
    status, _, _ = _request(f"{live_server}/../server/app.py")
    assert status in (403, 404)


def test_live_unknown_api_path_is_404(live_server):
    status, _, _ = _request(f"{live_server}/api/ghosts")
    assert status == 404

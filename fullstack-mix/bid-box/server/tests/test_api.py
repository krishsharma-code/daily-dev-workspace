"""The HTTP layer: routing, status codes, a pinned clock, and static files."""

import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import pytest

import app as app_module
from app import EXAMPLE_LOTS, make_handler, route_request
from store import Store

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
CLOSES = NOW + timedelta(minutes=10)
PINNED = "2026-12-23T15:00:00Z"


@pytest.fixture()
def store():
    box = Store()
    yield box
    box.close()


def call(store, method, path, query=None, body=None, now=NOW):
    raw = b"" if body is None else json.dumps(body).encode("utf-8")
    return route_request(store, method, path, query or {}, raw, now)


def new_lot(store, **overrides):
    body = {
        "title": "Vintage film camera",
        "starting_price": 2500,
        "increment": 100,
        "closes_at": "2026-12-23T15:10:00Z",
    }
    body.update(overrides)
    status, payload = call(store, "POST", "/api/lots", body=body)
    assert status == 201, payload
    return payload


# -- health and board --------------------------------------------------------


def test_health_reports_the_pinned_clock(store):
    status, payload = call(store, "GET", "/api/health")
    assert status == 200
    assert payload["ok"] is True
    assert payload["lots"] == 0
    assert payload["now"] == PINNED


def test_the_board_is_empty_before_anything_is_listed(store):
    status, payload = call(store, "GET", "/api/board")
    assert status == 200
    assert payload == {"now": PINNED, "lots": []}


def test_a_lot_can_be_created_and_read_back(store):
    lot = new_lot(store)
    status, payload = call(store, "GET", f"/api/lots/{lot['lot_id']}")
    assert status == 200
    assert payload["title"] == "Vintage film camera"
    assert payload["status"] == "open"
    assert payload["next_minimum"] == 2500


def test_an_unknown_lot_is_a_404(store):
    status, payload = call(store, "GET", "/api/lots/lot_nope")
    assert status == 404
    assert "lot_nope" in payload["error"]


def test_an_unknown_route_is_a_404(store):
    assert call(store, "GET", "/api/nothing")[0] == 404
    assert call(store, "GET", "/nope")[0] == 404


def test_a_wrong_method_names_what_is_allowed(store):
    status, payload = call(store, "PATCH", "/api/board")
    assert status == 405
    assert payload["allowed"] == ["GET"]


def test_a_broken_body_is_a_400(store):
    status, payload = route_request(
        store, "POST", "/api/lots", {}, b"{not json", NOW
    )
    assert status == 400
    assert payload["error"] == "body must be valid JSON"


def test_a_body_that_is_not_an_object_is_a_400(store):
    status, payload = route_request(store, "POST", "/api/lots", {}, b"[1, 2]", NOW)
    assert status == 400
    assert "JSON object" in payload["error"]


def test_a_lot_without_a_close_time_is_a_400(store):
    status, payload = call(
        store, "POST", "/api/lots", body={"title": "Mystery box", "starting_price": 100}
    )
    assert status == 400
    assert "closes_at" in payload["error"]


def test_a_reserve_below_the_opening_price_is_a_400(store):
    status, payload = call(
        store,
        "POST",
        "/api/lots",
        body={
            "title": "Mugs",
            "starting_price": 900,
            "reserve_price": 500,
            "closes_at": "2026-12-23T15:10:00Z",
        },
    )
    assert status == 400
    assert "reserve_price" in payload["error"]


# -- bids --------------------------------------------------------------------


def test_a_bid_returns_the_lot_and_what_changed(store):
    lot = new_lot(store)
    status, payload = call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        body={"bidder": "aisha@example.in", "max_amount": 5000},
    )
    assert status == 201
    assert payload["bid"]["leads"] is True
    assert payload["bid"]["extended"] is False
    assert payload["lot"]["leader"] == "aisha@example.in"
    assert payload["lot"]["current_price"] == 2500


def test_a_bid_below_the_minimum_is_a_400(store):
    lot = new_lot(store)
    call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        body={"bidder": "aisha@example.in", "max_amount": 5000},
    )
    status, payload = call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        body={"bidder": "rahul@example.in", "max_amount": 4000},
    )
    assert status == 400
    assert "minimum" in payload["error"]


def test_a_bid_without_an_amount_is_a_400(store):
    lot = new_lot(store)
    status, payload = call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        body={"bidder": "aisha@example.in"},
    )
    assert status == 400


def test_the_query_string_pins_the_clock_over_the_default(store):
    lot = new_lot(store)
    # A bid sent with an explicit `now` in the query string, after the close.
    status, payload = call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        query={"now": ["2026-12-23T15:10:00Z"]},
        body={"bidder": "aisha@example.in", "max_amount": 5000},
        now=NOW,
    )
    assert status == 400
    assert "closed" in payload["error"]


def test_the_body_can_pin_the_clock_too(store):
    lot = new_lot(store)
    status, payload = call(
        store,
        "POST",
        f"/api/lots/{lot['lot_id']}/bids",
        body={
            "bidder": "aisha@example.in",
            "max_amount": 5000,
            "now": "2026-12-23T15:09:40Z",
        },
        now=NOW,
    )
    assert status == 201
    assert payload["bid"]["extended"] is True
    assert payload["lot"]["closes_at"] == "2026-12-23T15:10:40Z"


def test_an_unreadable_now_is_a_400(store):
    status, payload = call(store, "GET", "/api/board", query={"now": ["yesterday"]})
    assert status == 400
    assert "ISO 8601" in payload["error"]


# -- example and delete ------------------------------------------------------


def test_the_example_seeds_three_lots(store):
    status, payload = call(store, "POST", "/api/example")
    assert status == 201
    assert len(payload["lots"]) == len(EXAMPLE_LOTS)
    assert store.count() == len(EXAMPLE_LOTS)
    assert all(lot["status"] == "open" for lot in payload["lots"])


def test_deleting_a_lot_removes_it_from_the_board(store):
    lot = new_lot(store)
    status, payload = call(store, "DELETE", f"/api/lots/{lot['lot_id']}")
    assert status == 200
    assert payload["deleted"] == lot["lot_id"]
    assert call(store, "GET", "/api/board")[1]["lots"] == []


# -- sockets -----------------------------------------------------------------


@pytest.fixture()
def server():
    box = Store()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(box))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base, box
    finally:
        httpd.shutdown()
        httpd.server_close()
        box.close()


def test_the_front_end_is_served_from_the_same_origin(server):
    base, _ = server
    with urllib.request.urlopen(f"{base}/", timeout=5) as response:
        body = response.read().decode("utf-8")
        assert response.headers["Content-Type"].startswith("text/html")
    assert "Bid Box" in body


def test_the_api_answers_over_a_socket(server):
    base, _ = server
    request = urllib.request.Request(
        f"{base}/api/health", headers={"Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.loads(response.read())
    assert payload["ok"] is True


def test_a_missing_static_file_is_a_404(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(f"{base}/no-such-file.js", timeout=5)
    assert caught.value.code == 404


def test_a_path_escape_is_refused(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.urlopen(f"{base}/../server/app.py", timeout=5)
    assert caught.value.code == 404


def test_the_client_dir_points_at_the_front_end():
    assert app_module.CLIENT_DIR.endswith("client")

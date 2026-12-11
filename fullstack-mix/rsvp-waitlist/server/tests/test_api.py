"""Tests for the HTTP layer: routing, status codes and static serving."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import app as server_app
from store import EventStore

NOW = "2026-12-11T12:00:00Z"


@pytest.fixture()
def store():
    with EventStore(":memory:") as event_store:
        yield event_store


def call(store, method, path, body=None, query=None):
    if body is None:
        raw = b""
    elif isinstance(body, bytes):
        raw = body
    else:
        raw = json.dumps(body).encode("utf-8")
    status, headers, payload = server_app.route_request(
        store, method, path, query or {}, raw
    )
    return status, headers, payload


def make_event(store, capacity=2):
    status, _, payload = call(
        store,
        "POST",
        "/api/events",
        {"name": "Rooftop Session", "capacity": capacity, "hold_minutes": 10, "now": NOW},
    )
    assert status == 201
    return payload


# ---------------------------------------------------------------------------
# Basics
# ---------------------------------------------------------------------------


def test_health(store):
    status, _, payload = call(store, "GET", "/api/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert payload["events"] == 0


def test_health_rejects_post(store):
    status, headers, _ = call(store, "POST", "/api/health", {})
    assert status == 405
    assert headers["Allow"] == "GET"


def test_unknown_resource_is_404(store):
    assert call(store, "GET", "/api/nope")[0] == 404
    assert call(store, "GET", "/not-api")[0] == 404
    assert call(store, "GET", "/api/events/x/y/z/w")[0] == 404


def test_bad_json_is_400(store):
    status, _, payload = call(store, "POST", "/api/events", b"{oops")
    assert status == 400
    assert "JSON" in payload["error"]


def test_example_payload_is_offered(store):
    status, _, payload = call(store, "GET", "/api/example")
    assert status == 200
    assert payload["event"]["capacity"] == 3
    assert len(payload["event"]["guests"]) == 5


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_create_event_returns_201_and_a_view(store):
    payload = make_event(store)
    assert payload["event"]["id"] == "rooftop-session"
    assert payload["seats"]["seats_left"] == 2
    assert payload["as_of"] == NOW


def test_create_event_reports_validation_errors(store):
    status, _, payload = call(
        store, "POST", "/api/events", {"name": "", "capacity": 2}
    )
    assert status == 400
    assert "blank" in payload["error"]
    assert call(store, "POST", "/api/events", {"name": "Gig", "capacity": 0})[0] == 400


def test_duplicate_event_is_400(store):
    make_event(store)
    assert call(store, "POST", "/api/events", {"name": "Rooftop Session", "capacity": 2})[0] == 400


def test_get_event(store):
    make_event(store)
    status, _, payload = call(store, "GET", "/api/events/rooftop-session", query={"now": [NOW]})
    assert status == 200
    assert payload["event"]["name"] == "Rooftop Session"


def test_get_unknown_event_is_404(store):
    status, _, payload = call(store, "GET", "/api/events/ghost")
    assert status == 404
    assert "unknown event" in payload["error"]


def test_patch_capacity(store):
    make_event(store, capacity=1)
    status, _, payload = call(
        store, "PATCH", "/api/events/rooftop-session", {"capacity": 4, "now": NOW}
    )
    assert status == 200
    assert payload["seats"]["seats_left"] == 4


def test_patch_without_capacity_is_400(store):
    make_event(store)
    assert call(store, "PATCH", "/api/events/rooftop-session", {})[0] == 400


def test_delete_event(store):
    make_event(store)
    status, _, payload = call(store, "DELETE", "/api/events/rooftop-session")
    assert status == 200
    assert payload["deleted"] == "rooftop-session"
    assert call(store, "DELETE", "/api/events/rooftop-session")[0] == 404


def test_event_actions_reject_the_wrong_method(store):
    make_event(store)
    status, headers, _ = call(store, "PUT", "/api/events/rooftop-session/claim", {})
    assert status == 405
    assert headers["Allow"] == "POST"


# ---------------------------------------------------------------------------
# Reservations
# ---------------------------------------------------------------------------


def test_reserve_claim_and_cancel_over_http(store):
    make_event(store)
    status, _, payload = call(
        store,
        "POST",
        "/api/events/rooftop-session/reservations",
        {"email": "Priya@Example.in", "name": "Priya Nair", "now": NOW},
    )
    assert status == 200
    assert payload["created"] is True
    assert payload["reservation"]["status"] == "pending"

    status, _, payload = call(
        store, "POST", "/api/events/rooftop-session/claim", {"email": "priya@example.in", "now": NOW}
    )
    assert status == 200
    assert payload["reservation"]["status"] == "confirmed"

    status, _, payload = call(
        store, "POST", "/api/events/rooftop-session/cancel", {"email": "priya@example.in", "now": NOW}
    )
    assert status == 200
    assert payload["reservation"]["status"] == "cancelled"


def test_reserve_requires_an_email(store):
    make_event(store)
    status, _, payload = call(store, "POST", "/api/events/rooftop-session/reservations", {})
    assert status == 400
    assert "email" in payload["error"]


def test_a_bad_email_is_400(store):
    make_event(store)
    status, _, payload = call(
        store, "POST", "/api/events/rooftop-session/reservations", {"email": "nope"}
    )
    assert status == 400
    assert "e-mail" in payload["error"]


def test_claiming_a_waitlisted_guest_is_400(store):
    make_event(store, capacity=1)
    for email in ("a@example.in", "b@example.in"):
        call(store, "POST", "/api/events/rooftop-session/reservations", {"email": email, "now": NOW})
    status, _, payload = call(
        store, "POST", "/api/events/rooftop-session/claim", {"email": "b@example.in", "now": NOW}
    )
    assert status == 400
    assert "waitlist" in payload["error"]


def test_tick_settles_expired_holds_via_the_query_string(store):
    make_event(store, capacity=1)
    for email in ("a@example.in", "b@example.in"):
        call(store, "POST", "/api/events/rooftop-session/reservations", {"email": email, "now": NOW})
    status, _, payload = call(
        store,
        "POST",
        "/api/events/rooftop-session/tick",
        query={"now": ["2026-12-11T12:11:00Z"]},
    )
    assert status == 200
    assert payload["expired"] == ["a@example.in"]
    assert payload["promoted"] == ["b@example.in"]
    assert payload["at"] == "2026-12-11T12:11:00Z"


def test_board_lists_events(store):
    make_event(store)
    status, _, payload = call(store, "GET", "/api/board", query={"now": [NOW]})
    assert status == 200
    assert payload["counts"]["events"] == 1
    assert payload["now"] == NOW


def test_a_pinned_clock_must_be_valid(store):
    make_event(store)
    status, _, payload = call(
        store, "GET", "/api/events/rooftop-session", query={"now": ["soon"]}
    )
    assert status == 400
    assert "ISO 8601" in payload["error"]


# ---------------------------------------------------------------------------
# Live server
# ---------------------------------------------------------------------------


def test_server_serves_the_client_and_the_api(store):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_app.make_handler(store))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/") as response:
            page = response.read().decode("utf-8")
        assert response.status == 200
        assert "RSVP" in page

        request = urllib.request.Request(
            f"{base}/api/events",
            data=json.dumps({"name": "Gig", "capacity": 2}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            payload = json.loads(response.read().decode("utf-8"))
        assert response.status == 201
        assert payload["event"]["id"] == "gig"

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(f"{base}/api/events/ghost")
        assert excinfo.value.code == 404

        # Static serving stays inside client/: a traversal attempt is refused.
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(f"{base}/../server/app.py")
        assert excinfo.value.code in {403, 404}
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

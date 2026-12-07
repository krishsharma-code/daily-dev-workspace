"""Tests for the HTTP layer: routing, status codes and static serving."""

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import app as server_app
from store import RotaStore


@pytest.fixture()
def store():
    with RotaStore(":memory:") as rota_store:
        yield rota_store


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


def test_health_reports_the_team_size(store):
    status, _, payload = call(store, "GET", "/api/health")
    assert status == 200
    assert payload == {"status": "ok", "service": "rota-planner", "people": 0}


def test_health_rejects_post(store):
    status, headers, _ = call(store, "POST", "/api/health", {})
    assert status == 405
    assert headers["Allow"] == "GET"


def test_unknown_routes_are_404(store):
    assert call(store, "GET", "/api/nope")[0] == 404
    assert call(store, "GET", "/not-api")[0] == 404
    assert call(store, "GET", "/api/people/asha/unavailable/2026-12-09")[0] == 405


def test_create_person(store):
    status, headers, payload = call(
        store, "POST", "/api/people", {"name": "Asha Rao", "max_shifts": 3}
    )
    assert status == 201
    assert headers["Location"] == "/api/people/asha-rao"
    assert payload["id"] == "asha-rao"
    assert payload["max_shifts"] == 3


def test_create_person_without_a_name_is_422(store):
    status, _, payload = call(store, "POST", "/api/people", {})
    assert status == 422
    assert "name" in payload["error"]


def test_duplicate_person_is_409(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(store, "POST", "/api/people", {"name": "asha"})
    assert status == 409
    assert "already on the team" in payload["error"]


def test_malformed_json_is_400(store):
    status, _, payload = call(store, "POST", "/api/people", b"{not json")
    assert status == 400
    assert "JSON" in payload["error"]


def test_non_object_body_is_400(store):
    status, _, payload = call(store, "POST", "/api/people", b'["Asha"]')
    assert status == 400
    assert "object" in payload["error"]


def test_list_people(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    call(store, "POST", "/api/people", {"name": "Bharat"})
    status, _, payload = call(store, "GET", "/api/people")
    assert status == 200
    assert payload["count"] == 2
    assert [p["name"] for p in payload["people"]] == ["Asha", "Bharat"]


def test_people_collection_rejects_delete(store):
    status, headers, _ = call(store, "DELETE", "/api/people")
    assert status == 405
    assert headers["Allow"] == "GET, POST"


def test_get_one_person_and_404(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    assert call(store, "GET", "/api/people/asha")[2]["name"] == "Asha"
    assert call(store, "GET", "/api/people/ghost")[0] == 404


def test_delete_person(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(store, "DELETE", "/api/people/asha")
    assert status == 200
    assert payload == {"deleted": "asha", "name": "Asha"}
    assert call(store, "GET", "/api/people")[2]["count"] == 0


def test_person_item_rejects_post(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, headers, _ = call(store, "POST", "/api/people/asha", {})
    assert status == 405
    assert headers["Allow"] == "GET, DELETE"


def test_add_and_remove_unavailable(store):
    call(store, "POST", "/api/people", {"name": "Asha"})

    status, _, payload = call(
        store, "POST", "/api/people/asha/unavailable", {"day": "2026-12-09"}
    )
    assert status == 200
    assert payload["created"] is True
    assert payload["person"]["unavailable"] == ["2026-12-09"]

    status, _, payload = call(store, "DELETE", "/api/people/asha/unavailable/2026-12-09")
    assert status == 200
    assert payload["removed"] is True
    assert payload["person"]["unavailable"] == []


def test_unavailable_requires_a_day(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(store, "POST", "/api/people/asha/unavailable", {})
    assert status == 422
    assert "day" in payload["error"]


def test_unavailable_rejects_a_bad_day(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(
        store, "POST", "/api/people/asha/unavailable", {"day": "09/12/2026"}
    )
    assert status == 422
    assert "ISO date" in payload["error"]


def test_unavailable_for_unknown_person_is_404(store):
    status, _, _ = call(store, "POST", "/api/people/ghost/unavailable", {"day": "2026-12-09"})
    assert status == 404


def test_unavailable_rejects_delete_on_collection(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, headers, _ = call(store, "DELETE", "/api/people/asha/unavailable")
    assert status == 405
    assert headers["Allow"] == "POST"


def test_roster_via_post(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    call(store, "POST", "/api/people", {"name": "Bharat"})

    status, _, payload = call(
        store,
        "POST",
        "/api/roster",
        {"start": "2026-12-07", "end": "2026-12-08", "slots_per_day": 1},
    )
    assert status == 200
    assert payload["report"]["filled"] == 2
    assert [a["person_id"] for a in payload["assignments"]] == ["asha", "bharat"]


def test_roster_via_query_string(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(
        store,
        "GET",
        "/api/roster",
        query={
            "start": ["2026-12-07"],
            "end": ["2026-12-11"],
            "weekdays": ["mon,tue,wed,thu,fri"],
            "slots_per_day": ["2"],
        },
    )
    assert status == 200
    assert payload["slots_per_day"] == 2
    assert payload["report"]["total_slots"] == 10
    assert payload["report"]["filled"] == 10


def test_roster_requires_a_range(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, payload = call(store, "POST", "/api/roster", {})
    assert status == 422
    assert "start and end" in payload["error"]


def test_roster_rejects_backwards_range(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    status, _, _ = call(
        store, "POST", "/api/roster", {"start": "2026-12-09", "end": "2026-12-07"}
    )
    assert status == 422


def test_roster_without_a_team_is_422(store):
    status, _, payload = call(
        store, "POST", "/api/roster", {"start": "2026-12-07", "end": "2026-12-08"}
    )
    assert status == 422
    assert "at least one person" in payload["error"]


def test_roster_rejects_delete(store):
    status, headers, _ = call(store, "DELETE", "/api/roster")
    assert status == 405
    assert headers["Allow"] == "GET, POST"


def test_person_id_is_url_decoded(store):
    call(store, "POST", "/api/people", {"name": "Asha"})
    assert call(store, "GET", "/api/people/asha%20")[0] == 404  # trailing space, no match


# -- live server -----------------------------------------------------------


@pytest.fixture()
def live_server(store):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server_app.make_handler(store))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def fetch(url, method="GET", payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_live_server_serves_the_client(live_server):
    status, body = fetch(live_server + "/")
    assert status == 200
    assert b"Rota Planner" in body


def test_live_server_serves_static_assets(live_server):
    status, body = fetch(live_server + "/app.js")
    assert status == 200
    assert b"/api/roster" in body


def test_live_server_round_trip(live_server):
    status, body = fetch(live_server + "/api/people", "POST", {"name": "Asha"})
    assert status == 201
    assert json.loads(body)["id"] == "asha"

    status, body = fetch(live_server + "/api/roster?start=2026-12-07&end=2026-12-08")
    assert status == 200
    assert json.loads(body)["assignments"][0]["person"] == "Asha"


def test_live_server_blocks_path_traversal(live_server):
    status, _ = fetch(live_server + "/../server/store.py")
    assert status in {403, 404}


def test_live_server_rejects_writes_to_static_paths(live_server):
    status, _ = fetch(live_server + "/", "POST", {})
    assert status == 405

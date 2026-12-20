"""Tests for the HTTP layer: routing, status codes and error mapping.

``route_request`` takes no sockets, so these tests exercise the API directly.
One test does open a real port to prove the plumbing in :func:`app.make_handler`
works end to end.
"""

import json
import threading
import urllib.error
import urllib.request

import pytest

import app
from store import LeaveStore

AS_OF = "2026-12-20"


@pytest.fixture()
def store():
    ledger = LeaveStore()
    ledger.set_holidays([{"on": "2026-12-25", "name": "Christmas"}])
    ledger.add_employee("priya-nair", "Priya Nair", "2026-01-01", 1.5, 12, 3, 0)
    ledger.accrue("priya-nair", AS_OF)
    yield ledger
    ledger.close()


def call(store, method, path, query=None, body=None):
    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    return app.route_request(store, method, path, query or {}, payload)


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def test_health_reports_the_service(store):
    status, headers, payload = call(store, "GET", "/api/health")
    assert status == 200
    assert payload["service"] == "leave-ledger"
    assert payload["employees"] == 1
    assert headers == {}


def test_board_returns_everyone_and_the_calendar(store):
    status, _, payload = call(store, "GET", "/api/board", {"as_of": [AS_OF]})
    assert status == 200
    assert payload["as_of"] == AS_OF
    assert payload["counts"]["employees"] == 1
    assert payload["counts"]["available"] == 18.0
    assert payload["holidays"] == [{"on": "2026-12-25", "name": "Christmas"}]


def test_board_rejects_a_bad_as_of(store):
    status, _, payload = call(store, "GET", "/api/board", {"as_of": ["yesterday"]})
    assert status == 400
    assert "as_of" in payload["error"]


def test_employee_reads_a_balance(store):
    status, _, payload = call(store, "GET", "/api/employees/priya-nair", {"as_of": [AS_OF]})
    assert status == 200
    assert payload["employee"]["name"] == "Priya Nair"
    assert payload["available"] == 18.0


def test_unknown_employee_is_a_404(store):
    status, _, payload = call(store, "GET", "/api/employees/nobody")
    assert status == 404
    assert "unknown employee" in payload["error"]


def test_unknown_path_is_a_404(store):
    for path in ("/api/nope", "/api", "/api/employees/priya-nair/accrue/deeper"):
        status, _, payload = call(store, "GET", path)
        assert status == 404
        assert payload == {"error": "not found"}


def test_wrong_method_returns_405_with_an_allow_header(store):
    status, headers, payload = call(store, "DELETE", "/api/board")
    assert status == 405
    assert headers == {"Allow": "GET"}
    assert payload == {"error": "method not allowed"}


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def test_create_employee(store):
    status, _, payload = call(
        store,
        "POST",
        "/api/employees",
        body={
            "code": "rahul-verma",
            "name": "Rahul Verma",
            "joined_on": "2026-08-17",
            "max_negative": 2,
        },
    )
    assert status == 201
    assert payload["code"] == "rahul-verma"
    assert payload["max_negative"] == 2.0


def test_create_employee_needs_a_code_and_name(store):
    status, _, payload = call(store, "POST", "/api/employees", body={"name": "X"})
    assert status == 400
    assert "code and name" in payload["error"]


def test_duplicate_employee_is_a_400(store):
    status, _, payload = call(
        store,
        "POST",
        "/api/employees",
        body={"code": "priya-nair", "name": "Priya Again", "joined_on": "2026-01-01"},
    )
    assert status == 400
    assert "already taken" in payload["error"]


def test_accrue_endpoint_credits_and_is_idempotent(store):
    status, _, payload = call(
        store, "POST", "/api/employees/priya-nair/accrue", body={"as_of": AS_OF}
    )
    assert status == 200
    assert payload["created"] == 0  # the fixture already accrued it
    assert payload["balance"]["available"] == 18.0


def test_request_and_approve_round_trip(store):
    status, _, created = call(
        store,
        "POST",
        "/api/requests",
        body={
            "employee": "priya-nair",
            "start_on": "2026-12-21",
            "end_on": "2026-12-23",
            "reason": "family",
            "as_of": AS_OF,
        },
    )
    assert status == 201
    request_id = created["request"]["id"]
    assert created["request"]["days"] == 3.0

    status, _, approved = call(
        store, "POST", f"/api/requests/{request_id}/approve", body={"as_of": AS_OF}
    )
    assert status == 200
    assert approved["request"]["status"] == "approved"
    assert approved["balance"]["available"] == 15.0

    status, _, cancelled = call(store, "POST", f"/api/requests/{request_id}/cancel")
    assert status == 200
    assert cancelled["request"]["status"] == "cancelled"
    assert cancelled["balance"]["available"] == 18.0


def test_request_needs_an_employee_and_a_start(store):
    status, _, payload = call(store, "POST", "/api/requests", body={"start_on": "2026-12-21"})
    assert status == 400
    assert "employee is required" in payload["error"]

    status, _, payload = call(store, "POST", "/api/requests", body={"employee": "priya-nair"})
    assert status == 400
    assert "start_on is required" in payload["error"]


def test_overlapping_request_is_a_400_with_a_reason(store):
    call(
        store,
        "POST",
        "/api/requests",
        body={"employee": "priya-nair", "start_on": "2026-12-21", "as_of": AS_OF},
    )
    status, _, payload = call(
        store,
        "POST",
        "/api/requests",
        body={"employee": "priya-nair", "start_on": "2026-12-21", "as_of": AS_OF},
    )
    assert status == 400
    assert "overlaps request" in payload["error"]


def test_unknown_request_id_is_a_404(store):
    status, _, payload = call(store, "POST", "/api/requests/999/approve")
    assert status == 404
    assert "unknown request" in payload["error"]


def test_unknown_request_action_is_a_404(store):
    status, _, payload = call(store, "POST", "/api/requests/1/teleport")
    assert status == 404


def test_rollover_endpoint_carries_the_year(store):
    status, _, payload = call(
        store,
        "POST",
        "/api/employees/priya-nair/rollover",
        body={"year": 2026, "as_of": "2027-01-02"},
    )
    assert status == 200
    assert payload["carried"] == 12.0
    assert payload["lapsed"] == 6.0
    assert payload["balance"]["available"] == 12.0


def test_grant_endpoint_adds_days(store):
    status, _, payload = call(
        store,
        "POST",
        "/api/employees/priya-nair/grant",
        body={"days": 1, "expires_on": "2026-12-31", "note": "comp-off"},
    )
    assert status == 201
    assert payload["lot"]["source"] == "grant"
    assert payload["balance"]["available"] == 19.0


def test_grant_needs_days(store):
    status, _, payload = call(store, "POST", "/api/employees/priya-nair/grant", body={})
    assert status == 400
    assert "days is required" in payload["error"]


def test_holidays_can_be_listed_added_and_replaced(store):
    status, _, payload = call(store, "GET", "/api/holidays")
    assert status == 200
    assert len(payload["holidays"]) == 1

    status, _, payload = call(
        store, "POST", "/api/holidays", body={"on": "2027-01-01", "name": "New Year"}
    )
    assert status == 201
    assert payload == {"on": "2027-01-01", "name": "New Year"}

    status, _, payload = call(
        store, "POST", "/api/holidays", body={"holidays": [{"on": "2027-03-04", "name": "Holi"}]}
    )
    assert status == 200
    assert payload["holidays"] == [{"on": "2027-03-04", "name": "Holi"}]


def test_holiday_without_a_date_is_a_400(store):
    status, _, payload = call(store, "POST", "/api/holidays", body={"name": "Nothing"})
    assert status == 400
    assert "on is required" in payload["error"]


def test_delete_employee(store):
    status, _, payload = call(store, "DELETE", "/api/employees/priya-nair")
    assert status == 200
    assert payload == {"deleted": "priya-nair"}
    status, _, payload = call(store, "DELETE", "/api/employees/priya-nair")
    assert status == 404


def test_example_endpoint_previews_then_loads(store):
    status, _, preview = call(store, "GET", "/api/example")
    assert status == 200
    assert len(preview["team"]) == 4

    status, _, loaded = call(store, "POST", "/api/example", body={"as_of": AS_OF})
    assert status == 201
    assert loaded["as_of"] == AS_OF
    assert len(loaded["employees"]) == 4

    # Pressing it twice adds nobody new and credits nothing twice.
    status, _, again = call(store, "POST", "/api/example", body={"as_of": AS_OF})
    assert status == 201
    assert again["added"] == []


# ---------------------------------------------------------------------------
# Bodies
# ---------------------------------------------------------------------------


def test_malformed_json_is_a_400(store):
    status, _, payload = app.route_request(store, "POST", "/api/employees", {}, b"{oops")
    assert status == 400
    assert payload == {"error": "body must be valid JSON"}


def test_a_json_array_body_is_a_400(store):
    status, _, payload = app.route_request(store, "POST", "/api/employees", {}, b"[1, 2]")
    assert status == 400
    assert payload == {"error": "body must be a JSON object"}


def test_an_empty_body_is_treated_as_an_empty_object(store):
    status, _, payload = call(store, "POST", "/api/employees", body=None)
    assert status == 400
    assert "code and name" in payload["error"]


# ---------------------------------------------------------------------------
# Over a real socket
# ---------------------------------------------------------------------------


def test_the_server_answers_over_http(store):
    httpd = app.serve(port=0, store=store)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/api/health", timeout=5) as response:
            assert response.status == 200
            assert json.loads(response.read())["service"] == "leave-ledger"

        with urllib.request.urlopen(f"{base}/", timeout=5) as response:
            page = response.read().decode("utf-8")
            assert response.status == 200
            assert "Leave Ledger" in page

        with pytest.raises(urllib.error.HTTPError) as excinfo:
            urllib.request.urlopen(f"{base}/api/employees/nobody", timeout=5)
        assert excinfo.value.code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

"""Leave Ledger HTTP server.

A small, dependency-free service that keeps leave balances honest: every credit
is a dated lot, a request draws the soonest-expiring days first, a cancellation
puts them back where they came from, and a year-end rollover carries only what
the cap allows and records the rest as lapsed.

* ``route_request`` is a pure function over a store (no sockets), so the API is
  cheap to test.
* ``serve`` wires it into :mod:`http.server` and also serves ``client/``, so the
  whole app runs from a single origin.

Every call accepts an optional ``as_of`` (query string or body) so a balance can
be reproduced on any date without touching the clock.

Run it with::

    python server/app.py                      # http://127.0.0.1:8017
    python server/app.py --db leave.db        # keep the ledger across restarts
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

# Allow running this file directly (``python server/app.py``).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from example import HOLIDAYS, TEAM, load_example  # noqa: E402
from leave import LeaveError, format_date, parse_date  # noqa: E402
from store import LeaveStore, NotFound, StoreError  # noqa: E402

__all__ = ["CLIENT_DIR", "make_handler", "route_request", "serve"]

CLIENT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "client")
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------


def _json_object(body: bytes) -> tuple[Optional[dict], Optional[dict]]:
    """Parse a JSON object body. Returns ``(data, error_payload)``."""
    if not body.strip():
        return {}, None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, {"error": "body must be valid JSON"}
    if not isinstance(data, dict):
        return None, {"error": "body must be a JSON object"}
    return data, None


def _as_of(query: dict, body: Optional[dict] = None) -> Optional[str]:
    """An optional pinned calendar date, so a test can say exactly when it is."""
    for source in (query.get("as_of", [None])[0], (body or {}).get("as_of")):
        if source:
            return format_date(parse_date(source, where="as_of"))
    return None


def _segments(path: str) -> list[str]:
    return [unquote(part) for part in path.strip("/").split("/") if part]


def _method_not_allowed(allowed: str) -> tuple[int, dict, Any]:
    return 405, {"Allow": allowed}, {"error": "method not allowed"}


def _fail(exc: Exception) -> tuple[int, dict, Any]:
    status = 404 if isinstance(exc, NotFound) else 400
    return status, {}, {"error": str(exc)}


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def route_request(
    store: LeaveStore,
    method: str,
    path: str,
    query: Optional[dict] = None,
    body: bytes = b"",
) -> tuple[int, dict, Any]:
    """Handle one API call. Returns ``(status, headers, payload)``."""
    query = query or {}
    parts = _segments(path)
    if not parts or parts[0] != "api":
        return 404, {}, {"error": "not found"}

    resource = parts[1] if len(parts) > 1 else ""

    try:
        if resource == "health":
            if method != "GET":
                return _method_not_allowed("GET")
            return 200, {}, {
                "status": "ok",
                "service": "leave-ledger",
                "employees": len(store.list_employees()),
                "today": format_date(date.today()),
            }

        if resource == "example":
            if method == "GET":
                return 200, {}, {
                    "as_of": _as_of(query) or format_date(date.today()),
                    "team": TEAM,
                    "holidays": HOLIDAYS,
                }
            if method == "POST":
                data, error = _json_object(body)
                if error:
                    return 400, {}, error
                return 201, {}, load_example(store, _as_of(query, data))
            return _method_not_allowed("GET, POST")

        if resource == "board":
            if method != "GET":
                return _method_not_allowed("GET")
            return 200, {}, store.board(as_of=_as_of(query))

        if resource == "holidays":
            if method == "GET":
                return 200, {}, {"holidays": store.list_holidays()}
            if method == "POST":
                data, error = _json_object(body)
                if error:
                    return 400, {}, error
                if isinstance(data.get("holidays"), list):
                    return 200, {}, {"holidays": store.set_holidays(data["holidays"])}
                if not data.get("on"):
                    return 400, {}, {"error": "on is required"}
                return 201, {}, store.add_holiday(data["on"], data.get("name"))
            return _method_not_allowed("GET, POST")

        if resource == "requests":
            data, error = _json_object(body)
            if error:
                return 400, {}, error
            pinned = _as_of(query, data)

            # /api/requests
            if len(parts) == 2:
                if method == "GET":
                    return 200, {}, {
                        "requests": store.list_requests(query.get("status", [None])[0])
                    }
                if method == "POST":
                    employee = data.get("employee") or data.get("employee_id")
                    if not employee:
                        return 400, {}, {"error": "employee is required"}
                    if not data.get("start_on"):
                        return 400, {}, {"error": "start_on is required"}
                    return 201, {}, store.request(
                        employee,
                        data["start_on"],
                        data.get("end_on"),
                        data.get("portion", "full"),
                        data.get("reason"),
                        as_of=pinned,
                    )
                return _method_not_allowed("GET, POST")

            # /api/requests/<id>/<decision>
            if len(parts) != 4:
                return 404, {}, {"error": "not found"}
            if method != "POST":
                return _method_not_allowed("POST")
            request_id, action = parts[2], parts[3]
            if action == "approve":
                return 200, {}, store.approve(request_id, as_of=pinned)
            if action == "reject":
                return 200, {}, store.reject(request_id, data.get("reason"))
            if action == "cancel":
                return 200, {}, store.cancel(request_id)
            return 404, {}, {"error": "not found"}

        if resource != "employees":
            return 404, {}, {"error": "not found"}

        data, error = _json_object(body)
        if error:
            return 400, {}, error
        pinned = _as_of(query, data)

        # /api/employees
        if len(parts) == 2:
            if method == "GET":
                return 200, {}, store.board(as_of=pinned)
            if method == "POST":
                if not data.get("code") or not data.get("name"):
                    return 400, {}, {"error": "code and name are required"}
                if not data.get("joined_on"):
                    return 400, {}, {"error": "joined_on is required"}
                return 201, {}, store.add_employee(
                    data["code"],
                    data["name"],
                    data["joined_on"],
                    data.get("monthly_accrual", 1.5),
                    data.get("carry_cap", 30),
                    data.get("carry_months", 3),
                    data.get("max_negative", 0),
                )
            return _method_not_allowed("GET, POST")

        employee = parts[2]

        # /api/employees/<code>
        if len(parts) == 3:
            if method == "GET":
                return 200, {}, store.balance(employee, as_of=pinned)
            if method == "DELETE":
                if not store.delete_employee(employee):
                    raise NotFound(f"unknown employee {employee!r}")
                return 200, {}, {"deleted": employee}
            return _method_not_allowed("GET, DELETE")

        # /api/employees/<code>/<action>
        if len(parts) != 4:
            return 404, {}, {"error": "not found"}
        action = parts[3]

        if action == "accrue":
            if method != "POST":
                return _method_not_allowed("POST")
            return 200, {}, store.accrue(employee, as_of=pinned)

        if action == "rollover":
            if method != "POST":
                return _method_not_allowed("POST")
            return 200, {}, store.rollover(
                employee, data.get("year"), as_of=pinned
            )

        if action == "grant":
            if method != "POST":
                return _method_not_allowed("POST")
            if not data.get("days"):
                return 400, {}, {"error": "days is required"}
            return 201, {}, store.grant(
                employee, data["days"], data.get("expires_on"), data.get("note")
            )

        return 404, {}, {"error": "not found"}

    except NotFound as exc:
        return _fail(exc)
    except (StoreError, LeaveError) as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# HTTP plumbing
# ---------------------------------------------------------------------------


def make_handler(store: LeaveStore):
    """Build a request handler bound to ``store`` and the routes above."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "LeaveLedger/1.0"

        def log_message(self, fmt, *args):  # noqa: A003 - stdlib signature
            pass

        def _read_body(self) -> bytes:
            length = self.headers.get("Content-Length") or "0"
            try:
                size = int(length)
            except ValueError:
                return b""
            if size <= 0:
                return b""
            return self.rfile.read(size)

        def _send_json(self, status: int, payload: object, headers: dict) -> None:
            encoded = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(encoded)

        def _serve_static(self, path: str) -> None:
            relative = path.strip("/") or "index.html"
            target = os.path.abspath(os.path.join(CLIENT_DIR, relative))
            if not target.startswith(CLIENT_DIR + os.sep) and target != CLIENT_DIR:
                self._send_json(403, {"error": "forbidden"}, {})
                return
            if os.path.isdir(target):
                target = os.path.join(target, "index.html")
            if not os.path.isfile(target):
                self._send_json(404, {"error": "not found"}, {})
                return
            with open(target, "rb") as handle:
                payload = handle.read()
            self.send_response(200)
            extension = os.path.splitext(target)[1].lower()
            self.send_header(
                "Content-Type", _CONTENT_TYPES.get(extension, "application/octet-stream")
            )
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _dispatch(self, method: str) -> None:
            parsed = urlparse(self.path)
            body = self._read_body() if method in {"POST", "PUT", "PATCH"} else b""
            if parsed.path.startswith("/api/"):
                query = parse_qs(parsed.query)
                status, headers, payload = route_request(
                    store, method, parsed.path, query, body
                )
                if payload is None:
                    self.send_response(status)
                    for key, value in headers.items():
                        self.send_header(key, value)
                    self.end_headers()
                    return
                self._send_json(status, payload, headers)
                return
            if method in {"GET", "HEAD"}:
                self._serve_static(parsed.path)
                return
            self._send_json(405, {"error": "method not allowed"}, {})

        def do_GET(self):  # noqa: N802 - stdlib naming
            self._dispatch("GET")

        def do_HEAD(self):  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def do_DELETE(self):  # noqa: N802
            self._dispatch("DELETE")

        def do_OPTIONS(self):  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

    return Handler


def serve(
    host: str = "127.0.0.1",
    port: int = 8017,
    db: str = ":memory:",
    store: Optional[LeaveStore] = None,
) -> ThreadingHTTPServer:
    """Start the server and return it (already bound)."""
    active = store if store is not None else LeaveStore(db)
    httpd = ThreadingHTTPServer((host, port), make_handler(active))
    print(f"Leave Ledger on http://{host}:{port}  (Ctrl-C to stop)", flush=True)
    return httpd


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Leave balances as dated credit lots.")
    parser.add_argument("--host", default=os.environ.get("LEAVE_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("LEAVE_PORT", "8017"))
    )
    parser.add_argument("--db", default=os.environ.get("LEAVE_DB", ":memory:"))
    args = parser.parse_args(argv)

    httpd = serve(args.host, args.port, args.db)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()

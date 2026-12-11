"""RSVP & Waitlist HTTP server.

A small, dependency-free service for an event with limited seats: guests take a
ticket, a free seat is *held* for them until they claim it, and everyone past
the capacity waits in line in reservation order. When a seat frees up -- a
cancellation or a hold that ran out -- the next guest in line is offered it.

* ``route_request`` is a pure function over a store (no sockets), so the API is
  cheap to test.
* ``serve`` wires it into :mod:`http.server` and also serves ``client/``, so the
  whole app runs from a single origin.

Every call accepts an optional ``now`` (ISO 8601, query string or body) so a
response can be reproduced without touching the clock.

Run it with::

    python server/app.py                     # http://127.0.0.1:8015
    python server/app.py --db rsvp.db        # keep events across restarts
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

# Allow running this file directly (``python server/app.py``).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rsvp import RsvpError, format_instant, parse_instant  # noqa: E402
from store import EventStore, NotFound, StoreError  # noqa: E402

__all__ = ["CLIENT_DIR", "EXAMPLE_EVENT", "make_handler", "route_request", "serve"]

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

#: What the client's "load example" button creates.
EXAMPLE_EVENT = {
    "name": "Rooftop Listening Session",
    "capacity": 3,
    "hold_minutes": 10,
    "starts_at": "2026-12-18T19:30:00+05:30",
    "guests": [
        {"name": "Priya Nair", "email": "priya@example.in"},
        {"name": "Rahul Verma", "email": "rahul@example.in"},
        {"name": "Sam Fernandes", "email": "sam@example.in"},
        {"name": "Aisha Khan", "email": "aisha@example.in"},
        {"name": "Vikram Rao", "email": "vikram@example.in"},
    ],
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


def _now(query: dict, body: Optional[dict] = None) -> Optional[str]:
    """An optional pinned clock, so a test can say exactly when it is."""
    for source in (query.get("now", [None])[0], (body or {}).get("now")):
        if source:
            return format_instant(parse_instant(source, where="now"))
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
    store: EventStore,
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
                "service": "rsvp-waitlist",
                "events": len(store.list_events()),
                "now": format_instant(datetime.now(timezone.utc)),
            }

        if resource == "example":
            if method != "GET":
                return _method_not_allowed("GET")
            return 200, {}, {"event": EXAMPLE_EVENT}

        if resource == "board":
            if method != "GET":
                return _method_not_allowed("GET")
            return 200, {}, store.board(now=_now(query))

        if resource != "events":
            return 404, {}, {"error": "not found"}

        data, error = _json_object(body)
        if error:
            return 400, {}, error
        pinned = _now(query, data)

        # /api/events
        if len(parts) == 2:
            if method == "GET":
                return 200, {}, store.board(now=pinned)
            if method == "POST":
                view = store.create_event(
                    name=data.get("name"),
                    capacity=data.get("capacity"),
                    hold_minutes=data.get("hold_minutes", 15),
                    starts_at=data.get("starts_at"),
                    now=pinned,
                )
                return 201, {}, view
            return _method_not_allowed("GET, POST")

        event_id = parts[2]

        # /api/events/<id>
        if len(parts) == 3:
            if method == "GET":
                return 200, {}, store.event_view(event_id, now=pinned)
            if method == "PATCH":
                if "capacity" not in data:
                    return 400, {}, {"error": "capacity is required"}
                return 200, {}, store.set_capacity(
                    event_id, data["capacity"], now=pinned
                )
            if method == "DELETE":
                if not store.delete_event(event_id):
                    raise NotFound(f"unknown event {event_id!r}")
                return 200, {}, {"deleted": event_id}
            return _method_not_allowed("GET, PATCH, DELETE")

        # /api/events/<id>/<action>
        action = parts[3] if len(parts) == 4 else ""
        if len(parts) != 4:
            return 404, {}, {"error": "not found"}

        if action == "reservations":
            if method != "POST":
                return _method_not_allowed("POST")
            if not data.get("email"):
                return 400, {}, {"error": "email is required"}
            return 200, {}, store.reserve(
                event_id, data["email"], data.get("name"), now=pinned
            )

        if action == "claim":
            if method != "POST":
                return _method_not_allowed("POST")
            if not data.get("email"):
                return 400, {}, {"error": "email is required"}
            return 200, {}, store.claim(event_id, data["email"], now=pinned)

        if action == "cancel":
            if method != "POST":
                return _method_not_allowed("POST")
            if not data.get("email"):
                return 400, {}, {"error": "email is required"}
            return 200, {}, store.cancel(event_id, data["email"], now=pinned)

        if action == "tick":
            if method != "POST":
                return _method_not_allowed("POST")
            return 200, {}, store.tick(event_id, now=pinned)

        return 404, {}, {"error": "not found"}

    except NotFound as exc:
        return _fail(exc)
    except (StoreError, RsvpError) as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# HTTP plumbing
# ---------------------------------------------------------------------------


def make_handler(store: EventStore):
    """Build a request handler bound to ``store`` and the routes above."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "RsvpWaitlist/1.0"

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
                status, headers, payload = route_request(
                    store, method, parsed.path, parse_qs(parsed.query), body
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

        def do_PATCH(self):  # noqa: N802
            self._dispatch("PATCH")

        def do_DELETE(self):  # noqa: N802
            self._dispatch("DELETE")

        def do_OPTIONS(self):  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

    return Handler


def serve(
    host: str = "127.0.0.1",
    port: int = 8015,
    db: str = ":memory:",
    store: Optional[EventStore] = None,
) -> ThreadingHTTPServer:
    """Start the server and return it (already bound)."""
    active = store if store is not None else EventStore(db)
    httpd = ThreadingHTTPServer((host, port), make_handler(active))
    print(f"RSVP & Waitlist on http://{host}:{port}  (Ctrl-C to stop)", flush=True)
    return httpd


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Limited-seat RSVP with a waitlist.")
    parser.add_argument("--host", default=os.environ.get("RSVP_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("RSVP_PORT", "8015"))
    )
    parser.add_argument("--db", default=os.environ.get("RSVP_DB", ":memory:"))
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

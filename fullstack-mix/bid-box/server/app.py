"""Bid Box HTTP server: a silent auction on the Python standard library.

* :func:`route_request` is a pure function over a store -- no sockets -- so the
  whole API is cheap to test.
* :func:`serve` wires it into :mod:`http.server` and serves ``client/`` from the
  same origin, so the front end talks to ``/api`` with no build step and no CORS.

Every call accepts an optional ``now`` (ISO 8601, query string or body field) to
pin the clock. That is what the tests use, and it is how the client can show you
what a lot will settle at without waiting for it.

Run it with::

    python server/app.py                    # http://127.0.0.1:8016
    BID_BOX_DB=bid-box.db python server/app.py   # keep lots across restarts
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from auction import AuctionError, format_instant, parse_instant  # noqa: E402
from store import NotFound, Store, StoreError, open_store  # noqa: E402

__all__ = ["CLIENT_DIR", "EXAMPLE_LOTS", "make_handler", "route_request", "serve"]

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

#: What the client's "Load example" button puts on the block, relative to now.
EXAMPLE_LOTS = [
    {
        "title": "Vintage film camera (working)",
        "starting_price": 2500,
        "increment": 100,
        "reserve_price": 3200,
        "closes_in_minutes": 12,
        "extension_seconds": 60,
        "extension_window_seconds": 120,
        "max_extensions": 3,
    },
    {
        "title": "Hand-bound notebook, 200 pages",
        "starting_price": 400,
        "increment": 25,
        "reserve_price": None,
        "closes_in_minutes": 4,
        "extension_seconds": 30,
        "extension_window_seconds": 60,
        "max_extensions": 2,
    },
    {
        "title": "Set of 4 ceramic mugs",
        "starting_price": 900,
        "increment": 50,
        "reserve_price": 1200,
        "closes_in_minutes": 25,
        "extension_seconds": 60,
        "extension_window_seconds": 120,
        "max_extensions": 3,
    },
]


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------


def _json_object(body: bytes) -> tuple[Optional[dict], Optional[dict]]:
    if not body.strip():
        return {}, None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, {"error": "body must be valid JSON"}
    if not isinstance(data, dict):
        return None, {"error": "body must be a JSON object"}
    return data, None


def _clock(query: dict, body: Optional[dict], now: Optional[datetime]) -> datetime:
    """The pinned clock if there is one, otherwise the wall clock."""
    for source in (query.get("now", [None])[0], (body or {}).get("now")):
        if source:
            return parse_instant(source, where="now")
    if now is not None:
        return parse_instant(now, where="now")
    return datetime.now(timezone.utc).replace(microsecond=0)


def _segments(path: str) -> list[str]:
    return [unquote(part) for part in path.strip("/").split("/") if part]


def _method_not_allowed(allowed: list[str]) -> tuple[int, dict[str, Any]]:
    return 405, {"error": "method not allowed", "allowed": allowed}


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def route_request(
    store: Store,
    method: str,
    path: str,
    query: Optional[dict] = None,
    body: bytes = b"",
    now: Optional[datetime] = None,
) -> tuple[int, dict[str, Any]]:
    """Answer one request. Returns ``(status, payload)``."""
    query = query or {}
    method = method.upper()
    parts = _segments(path)

    if not parts or parts[0] != "api":
        return 404, {"error": "not found"}

    try:
        clock = _clock(query, None, now)
    except AuctionError as exc:
        return 400, {"error": str(exc)}

    data: dict[str, Any] = {}
    if method in ("POST", "PATCH", "PUT"):
        parsed, error = _json_object(body)
        if error:
            return 400, error
        data = parsed or {}
        try:
            clock = _clock(query, data, now)
        except AuctionError as exc:
            return 400, {"error": str(exc)}

    try:
        # GET /api/health
        if parts[1:] == ["health"]:
            if method != "GET":
                return _method_not_allowed(["GET"])
            return 200, {
                "ok": True,
                "service": "bid-box",
                "lots": store.count(),
                "now": format_instant(clock),
            }

        # GET /api/board
        if parts[1:] == ["board"]:
            if method != "GET":
                return _method_not_allowed(["GET"])
            return 200, {"now": format_instant(clock), "lots": store.board(clock)}

        # POST /api/example
        if parts[1:] == ["example"]:
            if method != "POST":
                return _method_not_allowed(["POST"])
            for spec in EXAMPLE_LOTS:
                store.create_lot(
                    title=spec["title"],
                    starting_price=spec["starting_price"],
                    increment=spec["increment"],
                    reserve_price=spec["reserve_price"],
                    closes_at=clock + timedelta(minutes=spec["closes_in_minutes"]),
                    extension_seconds=spec["extension_seconds"],
                    extension_window_seconds=spec["extension_window_seconds"],
                    max_extensions=spec["max_extensions"],
                    now=clock,
                )
            return 201, {"now": format_instant(clock), "lots": store.board(clock)}

        # /api/lots ...
        if len(parts) >= 2 and parts[1] == "lots":
            if len(parts) == 2:
                if method == "GET":
                    return 200, {"now": format_instant(clock), "lots": store.board(clock)}
                if method == "POST":
                    lot = store.create_lot(
                        title=data.get("title"),
                        starting_price=data.get("starting_price"),
                        increment=data.get("increment", 50),
                        reserve_price=data.get("reserve_price"),
                        closes_at=data.get("closes_at"),
                        extension_seconds=data.get("extension_seconds", 60),
                        extension_window_seconds=data.get(
                            "extension_window_seconds", 120
                        ),
                        max_extensions=data.get("max_extensions", 3),
                        now=clock,
                    )
                    return 201, lot
                return _method_not_allowed(["GET", "POST"])

            lot_id = parts[2]
            if len(parts) == 3:
                if method == "GET":
                    return 200, store.lot_view(lot_id, clock)
                if method == "DELETE":
                    store.delete_lot(lot_id)
                    return 200, {"deleted": lot_id}
                return _method_not_allowed(["GET", "DELETE"])

            if len(parts) == 4 and parts[3] == "bids":
                if method != "POST":
                    return _method_not_allowed(["POST"])
                return 201, store.place_bid(
                    lot_id,
                    bidder=data.get("bidder"),
                    max_amount=data.get("max_amount"),
                    now=clock,
                )

        return 404, {"error": "not found"}
    except NotFound as exc:
        return 404, {"error": str(exc)}
    except (StoreError, AuctionError) as exc:
        return 400, {"error": str(exc)}


# ---------------------------------------------------------------------------
# HTTP glue
# ---------------------------------------------------------------------------


def make_handler(store: Store, client_dir: str = CLIENT_DIR):
    """Build a request handler bound to one store."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "BidBox/1.0"

        def _send(self, status: int, payload: Any, content_type: str) -> None:
            if isinstance(payload, (dict, list)):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                content_type = "application/json; charset=utf-8"
            elif isinstance(payload, str):
                raw = payload.encode("utf-8")
            else:
                raw = payload
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api"):
                return self._static(parsed.path)
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            status, payload = route_request(
                store,
                method,
                parsed.path,
                parse_qs(parsed.query),
                body,
            )
            self._send(status, payload, "application/json; charset=utf-8")

        def _static(self, path: str) -> None:
            rel = unquote(path).lstrip("/") or "index.html"
            target = os.path.abspath(os.path.join(client_dir, rel))
            if not target.startswith(client_dir + os.sep) and target != client_dir:
                return self._send(404, {"error": "not found"}, "application/json")
            if os.path.isdir(target):
                target = os.path.join(target, "index.html")
            if not os.path.isfile(target):
                return self._send(404, {"error": "not found"}, "application/json")
            ext = os.path.splitext(target)[1].lower()
            with open(target, "rb") as handle:
                raw = handle.read()
            self._send(
                200,
                raw,
                _CONTENT_TYPES.get(ext, "application/octet-stream"),
            )

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def do_DELETE(self) -> None:  # noqa: N802
            self._handle("DELETE")

        def log_message(self, fmt: str, *args: Any) -> None:  # quieter default
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    return Handler


def serve(
    host: str = "127.0.0.1",
    port: int = 8016,
    store: Optional[Store] = None,
) -> None:
    store = store or open_store()
    httpd = ThreadingHTTPServer((host, port), make_handler(store))
    print(f"Bid Box on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
        store.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bid Box silent auction demo")
    parser.add_argument("--host", default=os.environ.get("BID_BOX_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("BID_BOX_PORT", "8016"))
    )
    parser.add_argument("--db", default=os.environ.get("BID_BOX_DB", ":memory:"))
    args = parser.parse_args(argv)
    serve(args.host, args.port, Store(args.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Pantry Shelf HTTP server.

A small, dependency-free service for keeping a kitchen shelf honest: create an
item, restock it in batches with expiry dates, consume the oldest-expiring stock
first, and see what is about to go off and how much has been thrown away.

* ``route_request`` is a pure function (no sockets), so the API is cheap to test.
* ``serve`` wires it into :mod:`http.server` and also serves ``client/``, so the
  whole app runs from a single origin.

Run it with::

    python server/app.py                    # http://127.0.0.1:8013
    python server/app.py --db pantry.db     # keep the shelf across restarts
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

from pantry import (  # noqa: E402
    DEFAULT_WARN_DAYS,
    PantryError,
    format_day,
    normalise_warn_days,
    parse_day,
)
from store import PantryStore, StockShortfall, StoreError  # noqa: E402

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


def _today(query: dict, body: Optional[dict] = None) -> date:
    """The reference day for expiry.

    Defaults to the server's local date. Tests (and anyone debugging around
    midnight) can pin it with ``?today=YYYY-MM-DD`` or a ``today`` body field, so
    a response is reproducible without touching the clock.
    """
    for source in (query.get("today", [None])[0], (body or {}).get("today")):
        if source:
            return parse_day(source)
    return date.today()


def _int_param(query: dict, name: str, default: int) -> int:
    """Read a whole-number query parameter, refusing anything else."""
    raw = query.get(name, [None])[0]
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise PantryError(f"{name} must be a whole number") from exc


def _warn_days(query: dict) -> int:
    return normalise_warn_days(_int_param(query, "warn_days", DEFAULT_WARN_DAYS))


def _segments(path: str) -> list[str]:
    return [unquote(part) for part in path.strip("/").split("/") if part]


def _method_not_allowed(allowed: str) -> tuple[int, dict, Any]:
    return 405, {"Allow": allowed}, {"error": "method not allowed"}


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def route_request(
    store: PantryStore,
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
                "items": len(store.list_items()),
                "today": format_day(date.today()),
            }

        if resource in ("board", "overview"):
            if method != "GET":
                return _method_not_allowed("GET")
            return 200, {}, store.board(
                _today(query),
                _warn_days(query),
                _int_param(query, "waste_days", 30),
            )

        if resource != "items":
            return 404, {}, {"error": "not found"}

        # /api/items
        if len(parts) == 2:
            if method == "GET":
                return 200, {}, store.board(
                    _today(query),
                    _warn_days(query),
                    _int_param(query, "waste_days", 30),
                )
            if method == "POST":
                data, error = _json_object(body)
                if error:
                    return 400, {}, error
                try:
                    item = store.create_item(data.get("name"), data.get("unit", "pcs"))
                except StoreError as exc:
                    return 422, {}, {"error": str(exc)}
                view = store.item_view(item, _today(query, data), _warn_days(query))
                return 201, {"Location": f"/api/items/{item['id']}"}, view
            return _method_not_allowed("GET, POST")

        item_id = parts[2]

        # /api/items/{id}
        if len(parts) == 3:
            if method == "GET":
                item = store.get_item(item_id)
                if item is None:
                    return 404, {}, {"error": f"unknown item {item_id!r}"}
                return 200, {}, store.item_view(
                    item, _today(query), _warn_days(query)
                )
            if method == "DELETE":
                if not store.delete_item(item_id):
                    return 404, {}, {"error": f"unknown item {item_id!r}"}
                return 200, {}, {"deleted": item_id}
            return _method_not_allowed("GET, DELETE")

        section = parts[3] if len(parts) > 3 else ""

        # /api/items/{id}/batches
        if section == "batches":
            if len(parts) != 4:
                return 404, {}, {"error": "not found"}
            if method == "GET":
                try:
                    batches = store.all_batches(item_id)
                except StoreError as exc:
                    return 404, {}, {"error": str(exc)}
                return 200, {}, {"item_id": item_id, "batches": batches}
            if method == "POST":
                data, error = _json_object(body)
                if error:
                    return 400, {}, error
                try:
                    batch = store.add_batch(
                        item_id,
                        data.get("quantity"),
                        data.get("expires_on"),
                        data.get("note", ""),
                    )
                except StoreError as exc:
                    status = 404 if "unknown item" in str(exc) else 422
                    return status, {}, {"error": str(exc)}
                item = store.get_item(item_id)
                assert item is not None
                return 201, {}, {
                    "batch": batch,
                    "item": store.item_view(item, _today(query, data), _warn_days(query)),
                }
            return _method_not_allowed("GET, POST")

        # /api/items/{id}/events
        if section == "events":
            if len(parts) != 4:
                return 404, {}, {"error": "not found"}
            if method != "GET":
                return _method_not_allowed("GET")
            try:
                events = store.events(item_id, _int_param(query, "limit", 50))
            except StoreError as exc:
                return 404, {}, {"error": str(exc)}
            return 200, {}, {"item_id": item_id, "events": events}

        # /api/items/{id}/consume and /api/items/{id}/discard
        if section in ("consume", "discard"):
            if len(parts) != 4:
                return 404, {}, {"error": "not found"}
            if method != "POST":
                return _method_not_allowed("POST")
            data, error = _json_object(body)
            if error:
                return 400, {}, error
            today = _today(query, data)
            try:
                withdraw = store.consume if section == "consume" else store.discard
                result = withdraw(
                    item_id,
                    data.get("quantity"),
                    data.get("day"),
                    today=today,
                    note=data.get("note", ""),
                )
            except StockShortfall as exc:
                return 409, {}, {"error": str(exc), **exc.details}
            except StoreError as exc:
                status = 404 if "unknown item" in str(exc) else 422
                return status, {}, {"error": str(exc)}
            item = store.get_item(item_id)
            assert item is not None
            return 200, {}, {
                **result,
                "item": store.item_view(item, today, _warn_days(query)),
            }

        return 404, {}, {"error": "not found"}

    except PantryError as exc:
        return 422, {}, {"error": str(exc)}


# ---------------------------------------------------------------------------
# HTTP plumbing
# ---------------------------------------------------------------------------


def make_handler(store: PantryStore):
    """Build a :class:`BaseHTTPRequestHandler` bound to ``store``."""

    class PantryShelfHandler(BaseHTTPRequestHandler):
        server_version = "PantryShelf/1.0"

        def log_message(self, fmt, *args):  # noqa: A003 - stdlib signature
            if os.environ.get("PANTRY_SHELF_LOG"):
                super().log_message(fmt, *args)

        def _dispatch(self, method: str) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/"):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                status, headers, payload = route_request(
                    store, method, parsed.path, parse_qs(parsed.query), raw
                )
                self._send_json(status, payload, headers)
            elif method in ("GET", "HEAD"):
                self._serve_static(parsed.path)
            else:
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
            self.send_header(
                "Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS"
            )
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_json(self, status: int, payload: object, headers: dict) -> None:
            body = b"" if payload is None else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)

        def _serve_static(self, path: str) -> None:
            relative = unquote(path).lstrip("/") or "index.html"
            target = os.path.abspath(os.path.join(CLIENT_DIR, relative))
            if not (target == CLIENT_DIR or target.startswith(CLIENT_DIR + os.sep)):
                self._send_json(403, {"error": "forbidden"}, {})
                return
            if os.path.isdir(target):
                target = os.path.join(target, "index.html")
            if not os.path.isfile(target):
                self._send_json(404, {"error": "not found"}, {})
                return
            extension = os.path.splitext(target)[1].lower()
            with open(target, "rb") as handle:
                body = handle.read()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                _CONTENT_TYPES.get(extension, "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return PantryShelfHandler


def serve(
    host: str = "127.0.0.1",
    port: int = 8013,
    db_path: str = ":memory:",
) -> None:
    """Start the server and block until interrupted."""
    store = PantryStore(db_path)
    handler = make_handler(store)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"Pantry Shelf serving on http://{host}:{port}  (Ctrl+C to stop)")
    print(f"  api:     http://{host}:{port}/api/items")
    print(f"  browse:  http://{host}:{port}/")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()
        store.close()


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Pantry Shelf server.")
    parser.add_argument(
        "--host", default=os.environ.get("PANTRY_SHELF_HOST", "127.0.0.1")
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PANTRY_SHELF_PORT", "8013")),
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("PANTRY_SHELF_DB", ":memory:"),
        help="SQLite file path; defaults to an in-memory database",
    )
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, db_path=args.db)


if __name__ == "__main__":
    main()

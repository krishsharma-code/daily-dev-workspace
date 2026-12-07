"""Rota Planner HTTP server: JSON API plus the static client, stdlib only.

Run it:

    python server/app.py                 # http://127.0.0.1:8014, in-memory db
    python server/app.py --db rota.db    # keep the team between runs

Endpoints
---------
GET    /api/health
GET    /api/people
POST   /api/people                          {"name": "...", "max_shifts": 2}
GET    /api/people/{id}
DELETE /api/people/{id}
POST   /api/people/{id}/unavailable         {"day": "2026-12-25"}
DELETE /api/people/{id}/unavailable/{day}
GET    /api/roster?start=&end=&slots_per_day=&weekdays=mon,tue
POST   /api/roster                          {"start": "...", "end": "..."}
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rota import RotaError  # noqa: E402
from store import Conflict, NotFound, RotaStore, StoreError  # noqa: E402

__all__ = ["make_handler", "route_request", "serve"]

CLIENT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "client")
)

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
}

Response = tuple[int, dict[str, str], Any]


def _json(status: int, payload: Any, headers: Optional[dict[str, str]] = None) -> Response:
    return status, dict(headers or {}), payload


def _method_not_allowed(allowed: str) -> Response:
    return _json(405, {"error": "method not allowed"}, {"Allow": allowed})


def _parse_body(raw: bytes) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _BadRequest("request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise _BadRequest("request body must be a JSON object")
    return payload


class _BadRequest(ValueError):
    """Malformed request body (400, not 422)."""


def _query_value(query: dict[str, list[str]], key: str, default: Any = None) -> Any:
    values = query.get(key)
    if not values:
        return default
    return values[-1]


def _roster_params(payload: dict[str, Any], query: dict[str, list[str]]) -> dict[str, Any]:
    """Merge query-string defaults with a JSON body (body wins)."""
    start = payload.get("start", _query_value(query, "start"))
    end = payload.get("end", _query_value(query, "end"))
    if start is None or end is None:
        raise RotaError("start and end are required")

    slots = payload.get("slots_per_day", _query_value(query, "slots_per_day", 1))
    if isinstance(slots, str) and slots.strip().isdigit():
        slots = int(slots.strip())

    weekdays = payload.get("weekdays")
    if weekdays is None:
        weekdays = query.get("weekdays")
        if weekdays and len(weekdays) == 1:
            weekdays = weekdays[0]

    return {
        "start": start,
        "end": end,
        "slots_per_day": slots,
        "weekdays": weekdays,
    }


def route_request(
    store: RotaStore,
    method: str,
    path: str,
    query: Optional[dict[str, list[str]]] = None,
    body: bytes = b"",
) -> Response:
    """Dispatch one request. Returns ``(status, headers, payload)``."""
    try:
        return _dispatch(store, method.upper(), path, query or {}, body)
    except _BadRequest as exc:
        return _json(400, {"error": str(exc)})
    except NotFound as exc:
        return _json(404, {"error": str(exc)})
    except Conflict as exc:
        return _json(409, {"error": str(exc)})
    except (RotaError, StoreError) as exc:
        return _json(422, {"error": str(exc)})
    except Exception:  # pragma: no cover - defensive
        traceback.print_exc()
        return _json(500, {"error": "internal server error"})


def _dispatch(
    store: RotaStore,
    method: str,
    path: str,
    query: dict[str, list[str]],
    body: bytes,
) -> Response:
    parts = [part for part in path.split("/") if part]

    if not parts or parts[0] != "api":
        return _json(404, {"error": "not found"})
    parts = parts[1:]

    if not parts:
        return _json(404, {"error": "not found"})

    if parts == ["health"]:
        if method != "GET":
            return _method_not_allowed("GET")
        return _json(200, {"status": "ok", "service": "rota-planner", "people": len(store.list_people())})

    if parts == ["people"]:
        if method == "GET":
            people = store.list_people()
            return _json(200, {"people": people, "count": len(people)})
        if method == "POST":
            payload = _parse_body(body)
            person = store.add_person(payload.get("name"), payload.get("max_shifts"))
            return _json(201, person, {"Location": f"/api/people/{person['id']}"})
        return _method_not_allowed("GET, POST")

    if parts == ["roster"]:
        if method == "GET":
            params = _roster_params({}, query)
            return _json(200, store.roster(**params))
        if method == "POST":
            payload = _parse_body(body)
            params = _roster_params(payload, query)
            return _json(200, store.roster(**params))
        return _method_not_allowed("GET, POST")

    if parts[0] == "people" and len(parts) >= 2:
        person_id = unquote(parts[1])

        if len(parts) == 2:
            if method == "GET":
                return _json(200, store.get_person(person_id))
            if method == "DELETE":
                person = store.delete_person(person_id)
                return _json(200, {"deleted": person["id"], "name": person["name"]})
            return _method_not_allowed("GET, DELETE")

        if len(parts) == 3 and parts[2] == "unavailable":
            if method == "POST":
                payload = _parse_body(body)
                if "day" not in payload:
                    raise RotaError("day is required")
                result = store.add_unavailable(person_id, payload["day"])
                return _json(200, result)
            return _method_not_allowed("POST")

        if len(parts) == 4 and parts[2] == "unavailable":
            if method == "DELETE":
                result = store.remove_unavailable(person_id, unquote(parts[3]))
                return _json(200, result)
            return _method_not_allowed("DELETE")

    return _json(404, {"error": "not found"})


def make_handler(store: RotaStore) -> Callable[..., BaseHTTPRequestHandler]:
    """Build a request handler bound to ``store``."""

    class RotaPlannerHandler(BaseHTTPRequestHandler):
        server_version = "RotaPlanner/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:  # quieter tests
            if os.environ.get("ROTA_PLANNER_LOG"):
                super().log_message(fmt, *args)

        # -- verbs ---------------------------------------------------------

        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            self._dispatch("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # -- plumbing ------------------------------------------------------

        def _dispatch(self, method: str) -> None:
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            if not parsed.path.startswith("/api"):
                if method in {"GET", "HEAD"}:
                    self._serve_static(parsed.path)
                else:
                    self._send_json(405, {"error": "method not allowed"}, {"Allow": "GET, HEAD"})
                return

            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            status, headers, payload = route_request(
                store, method, parsed.path, query, raw
            )
            self._send_json(status, payload, headers)

        def _send_json(self, status: int, payload: Any, headers: dict[str, str]) -> None:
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
                "Content-Type", _CONTENT_TYPES.get(extension, "application/octet-stream")
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return RotaPlannerHandler


def serve(
    host: str = "127.0.0.1",
    port: int = 8014,
    db_path: str = ":memory:",
) -> None:
    """Start the server and block until interrupted."""
    store = RotaStore(db_path)
    httpd = ThreadingHTTPServer((host, port), make_handler(store))
    print(f"Rota Planner serving on http://{host}:{port}  (Ctrl+C to stop)")
    print(f"  api:     http://{host}:{port}/api/roster?start=2026-12-07&end=2026-12-13")
    print(f"  browse:  http://{host}:{port}/")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()
        store.close()


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run the Rota Planner server.")
    parser.add_argument("--host", default=os.environ.get("ROTA_PLANNER_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("ROTA_PLANNER_PORT", "8014"))
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("ROTA_PLANNER_DB", ":memory:"),
        help="SQLite file path; defaults to an in-memory database",
    )
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, db_path=args.db)


if __name__ == "__main__":
    main()

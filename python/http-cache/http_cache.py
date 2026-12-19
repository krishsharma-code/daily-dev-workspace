"""HTTP caching decisions from response headers, per RFC 9111.

Answers the three questions a client cache, a CDN rule set or a test suite
keeps asking:

1. **May I store this response?** — ``evaluate(...).cacheable``
2. **Is the stored copy still fresh?** — ``evaluate(...).fresh``
3. **Do these two copies match?** — ``etag_matches`` / ``vary_matches``

    from http_cache import evaluate, needs_validation

    status = evaluate({"Cache-Control": "max-age=60", "Age": "30"})
    status.fresh               # True  — 30s of a 60s lifetime left
    needs_validation(status)   # False — serve from cache

Everything is explicit and injectable: pass ``now`` and ``stored_at`` to test a
timeline without sleeping, and ``shared=True`` to evaluate as a CDN would
(``s-maxage`` and ``private`` only mean something there).

Standard library only. No network access, no clock reads unless you leave
``now`` unset.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "CacheStatus",
    "evaluate",
    "needs_validation",
    "parse_cache_control",
    "parse_http_date",
    "format_http_date",
    "parse_etag",
    "etag_matches",
    "conditional_request_headers",
    "merge_not_modified",
    "parse_vary",
    "vary_matches",
    "vary_key",
]

#: Status codes a cache may store without being told to (RFC 9110 §15).
HEURISTICALLY_CACHEABLE_STATUSES = frozenset(
    {200, 203, 204, 300, 301, 308, 404, 405, 410, 414, 501}
)

#: Fields a 304 must not overwrite on the stored response (RFC 9111 §3.2).
_NOT_UPDATED_BY_304 = frozenset(
    {
        "connection",
        "content-encoding",
        "content-length",
        "content-range",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


# --------------------------------------------------------------------- time


def _to_epoch(value: Any, *, default: Optional[float] = None) -> Optional[float]:
    """Accept an epoch number or a ``datetime``; return epoch seconds.

    Naive datetimes are read as UTC, which is what every HTTP date means.
    """
    if value is None:
        return default
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()
    return float(value)


def parse_http_date(value: Optional[str]) -> Optional[datetime]:
    """Parse an HTTP date in any of the three allowed formats.

    Handles IMF-fixdate (``Sun, 06 Nov 1994 08:49:37 GMT``), the obsolete
    RFC 850 form (``Sunday, 06-Nov-94 08:49:37 GMT``) and asctime
    (``Sun Nov  6 08:49:37 1994``). Returns a timezone-aware UTC datetime, or
    ``None`` when the value is missing or unparseable — a broken ``Date`` header
    is a cache miss, not an exception.
    """
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_http_date(value: Any) -> str:
    """Format a datetime or epoch number as an IMF-fixdate in GMT."""
    epoch = _to_epoch(value)
    return format_datetime(datetime.fromtimestamp(epoch, timezone.utc), usegmt=True)


# ------------------------------------------------------------------- headers


def _normalise(headers: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """Lower-case header names so lookups never depend on casing."""
    if not headers:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def _get(headers: Mapping[str, str], name: str) -> Optional[str]:
    return headers.get(name.lower())


# ------------------------------------------------------------ cache-control


def _split_directives(value: str) -> List[str]:
    """Split on commas that are outside quoted strings."""
    parts: List[str] = []
    buf: List[str] = []
    quoted = False
    escaped = False
    for char in value:
        if escaped:
            buf.append(char)
            escaped = False
            continue
        if char == "\\" and quoted:
            buf.append(char)
            escaped = True
            continue
        if char == '"':
            quoted = not quoted
            buf.append(char)
            continue
        if char == "," and not quoted:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(char)
    parts.append("".join(buf))
    return [part.strip() for part in parts if part.strip()]


def parse_cache_control(value: Optional[str]) -> Dict[str, Optional[str]]:
    """Parse a ``Cache-Control`` value into ``{directive: value or None}``.

    Directive names are lower-cased, quoted values are unquoted, and a repeated
    directive keeps its first occurrence — the RFC 9111 rule that a duplicate
    ``max-age`` invalidates the response is stricter than most caches are in
    practice, so first-wins is the safer, predictable behaviour here.
    """
    directives: Dict[str, Optional[str]] = {}
    if not value:
        return directives
    for part in _split_directives(value):
        if "=" in part:
            name, _, raw = part.partition("=")
            name = name.strip().lower()
            raw = raw.strip()
            if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
                raw = raw[1:-1].replace('\\"', '"')
            directives.setdefault(name, raw)
        else:
            directives.setdefault(part.strip().lower(), None)
    return directives


def _delta_seconds(value: Optional[str]) -> Optional[float]:
    """Read a delta-seconds directive value; ``None`` when malformed."""
    if value is None:
        return None
    text = value.strip()
    if not text or not text.isdigit():
        return None
    return float(int(text))


# --------------------------------------------------------------------- etags


def parse_etag(value: Optional[str]) -> Optional[Tuple[bool, str]]:
    """Parse ``"abc"`` or ``W/"abc"`` into ``(weak, opaque_tag)``.

    Returns ``None`` for anything that is not a well-formed entity tag, so
    callers can treat a corrupt header as "no validator" instead of guessing.
    """
    if not value:
        return None
    text = value.strip()
    weak = False
    if text[:2].upper() == "W/":
        weak = True
        text = text[2:].strip()
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return None
    opaque = text[1:-1]
    if '"' in opaque:
        return None
    return weak, opaque


def _split_etag_list(value: str) -> List[str]:
    """Split an ``If-None-Match`` list, ignoring commas inside quotes."""
    parts: List[str] = []
    buf: List[str] = []
    quoted = False
    for char in value:
        if char == '"':
            quoted = not quoted
            buf.append(char)
            continue
        if char == "," and not quoted:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(char)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part]


def etag_matches(if_none_match: Optional[str], etag: Optional[str]) -> bool:
    """Weak comparison of a stored ``ETag`` against an ``If-None-Match`` value.

    ``W/"x"`` and ``"x"`` match: weak comparison ignores the prefix, which is
    exactly what ``If-None-Match`` asks for. ``*`` matches any existing
    representation. A list is true if any member matches.
    """
    stored = parse_etag(etag)
    if stored is None or not if_none_match:
        return False
    text = if_none_match.strip()
    if text == "*":
        return True
    for candidate in _split_etag_list(text):
        parsed = parse_etag(candidate)
        if parsed is not None and parsed[1] == stored[1]:
            return True
    return False


def conditional_request_headers(
    stored_headers: Mapping[str, Any],
) -> Dict[str, str]:
    """Build the validators to send when revalidating a stored response.

    Prefers ``If-None-Match`` over ``If-Modified-Since`` — the RFC order of
    precedence — and includes both when both validators exist.
    """
    headers = _normalise(stored_headers)
    out: Dict[str, str] = {}
    etag = _get(headers, "etag")
    if etag and parse_etag(etag) is not None:
        out["If-None-Match"] = etag.strip()
    modified = parse_http_date(_get(headers, "last-modified"))
    if modified is not None:
        out["If-Modified-Since"] = format_http_date(modified)
    return out


def merge_not_modified(
    stored_headers: Mapping[str, Any],
    not_modified_headers: Mapping[str, Any],
) -> Dict[str, str]:
    """Fold a ``304 Not Modified`` into the stored headers (RFC 9111 §4.3.4).

    Every field present on the 304 replaces the stored one, except the ones
    that describe the body (``Content-Length`` and friends) and hop-by-hop
    fields, which a 304 must never be able to corrupt. ``Age`` from the 304 is
    kept, so freshness is recomputed from the revalidation instant.
    """
    merged = _normalise(stored_headers)
    for name, value in _normalise(not_modified_headers).items():
        if name in _NOT_UPDATED_BY_304:
            continue
        merged[name] = value
    return merged


# ---------------------------------------------------------------------- vary


def parse_vary(value: Optional[str]) -> Tuple[str, ...]:
    """Split ``Vary`` into lower-cased, de-duplicated field names in order."""
    if not value:
        return ()
    seen: List[str] = []
    for part in value.split(","):
        name = part.strip().lower()
        if name and name not in seen:
            seen.append(name)
    return tuple(seen)


def vary_key(
    vary: Sequence[str], request_headers: Optional[Mapping[str, Any]]
) -> Tuple[Tuple[str, Optional[str]], ...]:
    """The part of a request that a ``Vary`` response depends on.

    Missing and empty header values both map to ``None``, so an absent
    ``Accept-Encoding`` and an empty one share a cache entry — they select the
    same representation in practice.
    """
    headers = _normalise(request_headers)
    key: List[Tuple[str, Optional[str]]] = []
    for name in vary:
        raw = headers.get(name.lower())
        value = raw.strip() if raw is not None else ""
        key.append((name.lower(), value or None))
    return tuple(key)


def _as_vary_names(vary: Any) -> Tuple[str, ...]:
    """Accept a raw ``Vary`` header value or an already-parsed sequence."""
    if vary is None:
        return ()
    if isinstance(vary, str):
        return parse_vary(vary)
    return parse_vary(", ".join(vary))


def vary_matches(
    vary: Any,
    request_headers: Optional[Mapping[str, Any]],
    stored_request_headers: Optional[Mapping[str, Any]],
) -> bool:
    """Does a stored response's ``Vary`` selection cover this request?

    ``vary`` may be the raw ``Vary`` header value or a sequence of names.
    ``Vary: *`` never matches — such a response can be stored but not reused.
    """
    names = _as_vary_names(vary)
    if not names:
        return True
    if "*" in names:
        return False
    return vary_key(names, request_headers) == vary_key(names, stored_request_headers)


# ------------------------------------------------------------------- status


@dataclass(frozen=True)
class CacheStatus:
    """The outcome of evaluating one stored response.

    ``fresh`` is the only field a caller usually needs; the rest explain *why*,
    which is what makes a caching bug debuggable from a log line.
    """

    cacheable: bool
    fresh: bool
    age: float
    freshness_lifetime: float
    lifetime_source: str
    stale_for: float
    reason: str
    must_revalidate: bool = False
    no_cache: bool = False
    immutable: bool = False
    stale_while_revalidate: Optional[float] = None
    stale_if_error: Optional[float] = None
    vary: Tuple[str, ...] = field(default_factory=tuple)
    etag: Optional[str] = None
    last_modified: Optional[datetime] = None

    @property
    def remaining(self) -> float:
        """Seconds of freshness left; negative once stale."""
        return self.freshness_lifetime - self.age

    @property
    def revalidatable(self) -> bool:
        """Whether a validator exists to revalidate with."""
        return self.etag is not None or self.last_modified is not None


def _lifetime(
    directives: Mapping[str, Optional[str]],
    headers: Mapping[str, str],
    *,
    shared: bool,
    date_value: Optional[float],
    heuristic_fraction: float,
    heuristic_cap: float,
    status: int,
) -> Tuple[float, str]:
    """Freshness lifetime and where it came from, per RFC 9111 §4.2.1."""
    if shared:
        s_maxage = _delta_seconds(directives.get("s-maxage")) if "s-maxage" in directives else None
        if "s-maxage" in directives:
            return (s_maxage if s_maxage is not None else 0.0), "s-maxage"

    if "max-age" in directives:
        max_age = _delta_seconds(directives.get("max-age"))
        return (max_age if max_age is not None else 0.0), "max-age"

    expires = parse_http_date(_get(headers, "expires"))
    if expires is not None:
        base = date_value if date_value is not None else expires.timestamp()
        return max(0.0, expires.timestamp() - base), "expires"

    last_modified = parse_http_date(_get(headers, "last-modified"))
    if last_modified is not None and heuristic_fraction > 0 and status in HEURISTICALLY_CACHEABLE_STATUSES:
        base = date_value if date_value is not None else last_modified.timestamp()
        span = max(0.0, base - last_modified.timestamp())
        return min(span * heuristic_fraction, heuristic_cap), "heuristic"

    return 0.0, "none"


def evaluate(
    response_headers: Mapping[str, Any],
    *,
    request_headers: Optional[Mapping[str, Any]] = None,
    status: int = 200,
    method: str = "GET",
    now: Any = None,
    stored_at: Any = None,
    request_time: Any = None,
    shared: bool = False,
    heuristic_fraction: float = 0.1,
    heuristic_cap: float = 86400.0,
) -> CacheStatus:
    """Evaluate a stored response's reusability.

    Args:
        response_headers: Headers of the stored response.
        request_headers: Headers of the original request, for ``Authorization``.
        status: Status code of the stored response.
        method: Method of the original request; only ``GET`` and ``HEAD`` are
            cacheable by default.
        now: Current time — epoch seconds or ``datetime``. Defaults to now.
        stored_at: When the response was received. Defaults to ``now``.
        request_time: When the request was sent, if known; sharpens ``Age``.
        shared: Evaluate as a shared cache (CDN, proxy): enables ``s-maxage``,
            ``private`` and the ``Authorization`` restriction.
        heuristic_fraction: Share of ``Date - Last-Modified`` used when nothing
            explicit is present. ``0`` disables heuristics entirely.
        heuristic_cap: Upper bound on a heuristic lifetime, in seconds.

    Returns:
        A :class:`CacheStatus`. ``cacheable`` and ``fresh`` are independent:
        a response may be stored and still need revalidating.
    """
    headers = _normalise(response_headers)
    request = _normalise(request_headers)
    directives = parse_cache_control(_get(headers, "cache-control"))

    now_epoch = _to_epoch(now, default=time.time())
    assert now_epoch is not None
    stored_epoch = _to_epoch(stored_at, default=now_epoch)
    assert stored_epoch is not None

    # ---- age (RFC 9111 §4.2.3)
    date_header = parse_http_date(_get(headers, "date"))
    date_epoch = date_header.timestamp() if date_header else stored_epoch
    apparent_age = max(0.0, stored_epoch - date_epoch)
    response_delay = max(0.0, stored_epoch - _to_epoch(request_time, default=stored_epoch))
    age_header = _delta_seconds(_get(headers, "age"))
    corrected_age = (age_header if age_header is not None else 0.0) + response_delay
    initial_age = max(apparent_age, corrected_age)
    resident = max(0.0, now_epoch - stored_epoch)
    age = initial_age + resident

    # ---- lifetime
    lifetime, source = _lifetime(
        directives,
        headers,
        shared=shared,
        date_value=date_epoch,
        heuristic_fraction=heuristic_fraction,
        heuristic_cap=heuristic_cap,
        status=status,
    )
    if "no-cache" in directives:
        lifetime = 0.0
        source = "no-cache"

    # ---- cacheability
    cacheable = True
    reason = ""
    if method.upper() not in ("GET", "HEAD"):
        cacheable, reason = False, f"method {method.upper()} is not cacheable by default"
    elif "no-store" in directives:
        cacheable, reason = False, "no-store"
    elif "private" in directives and shared:
        cacheable, reason = False, "private response in a shared cache"
    elif (
        shared
        and "authorization" in request
        and not ("public" in directives or "s-maxage" in directives or "must-revalidate" in directives)
    ):
        cacheable, reason = False, "authorized request without public, s-maxage or must-revalidate"
    elif (
        status not in HEURISTICALLY_CACHEABLE_STATUSES
        and source in ("none", "heuristic")
    ):
        cacheable, reason = False, f"status {status} is not cacheable by default"

    fresh = cacheable and lifetime > age
    if cacheable and not reason:
        if fresh:
            reason = f"fresh for {lifetime - age:.0f}s of a {lifetime:.0f}s {source} lifetime"
        elif "no-cache" in directives:
            reason = "no-cache requires validation before reuse"
        else:
            reason = f"stale by {age - lifetime:.0f}s ({source} lifetime {lifetime:.0f}s)"

    swr = _delta_seconds(directives.get("stale-while-revalidate")) if "stale-while-revalidate" in directives else None
    sie = _delta_seconds(directives.get("stale-if-error")) if "stale-if-error" in directives else None

    return CacheStatus(
        cacheable=cacheable,
        fresh=fresh,
        age=age,
        freshness_lifetime=lifetime,
        lifetime_source=source,
        stale_for=max(0.0, age - lifetime),
        reason=reason,
        must_revalidate="must-revalidate" in directives,
        no_cache="no-cache" in directives,
        immutable="immutable" in directives,
        stale_while_revalidate=swr,
        stale_if_error=sie,
        vary=parse_vary(_get(headers, "vary")),
        etag=_get(headers, "etag"),
        last_modified=parse_http_date(_get(headers, "last-modified")),
    )


def needs_validation(status: CacheStatus) -> bool:
    """True when the stored copy must be revalidated before it is served."""
    return not status.fresh

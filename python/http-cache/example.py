"""Runnable demo for http_cache: a fake-clock cache walkthrough.

    python example.py

No network, no sleeping: the clock is a number we advance by hand, so every
decision is reproducible.
"""

from datetime import datetime, timedelta, timezone

from http_cache import (
    conditional_request_headers,
    evaluate,
    etag_matches,
    merge_not_modified,
    needs_validation,
    vary_matches,
)

CLOCK = [0.0]
BASE = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


def advance(seconds):
    CLOCK[0] += seconds
    return BASE + timedelta(seconds=CLOCK[0])


def now():
    return BASE + timedelta(seconds=CLOCK[0])


def log(step, message):
    print(f"[{CLOCK[0]:>6.0f}s] {step:<12} {message}")


# A typical cacheable JSON API response.
STORED = {
    "Cache-Control": "public, max-age=300, stale-while-revalidate=60",
    "ETag": 'W/"feed-v3"',
    "Vary": "Accept-Encoding",
    "Date": "Sat, 19 Dec 2026 12:00:00 GMT",
    "Content-Length": "4821",
}

REQUEST = {"Accept-Encoding": "gzip"}

print("=== 1. Fresh window ===")
stored_at = now()
status = evaluate(STORED, request_headers=REQUEST, now=now(), stored_at=stored_at)
log("store", f"cacheable={status.cacheable} fresh={status.fresh} ({status.reason})")

advance(200)
status = evaluate(STORED, request_headers=REQUEST, now=now(), stored_at=stored_at)
log("hit", f"age={status.age:.0f}s remaining={status.remaining:.0f}s")

print("\n=== 2. Stale: revalidate with the stored ETag ===")
advance(200)
status = evaluate(STORED, request_headers=REQUEST, now=now(), stored_at=stored_at)
log("stale", f"age={status.age:.0f}s stale_for={status.stale_for:.0f}s ({status.reason})")
log("revalidate", f"needs_validation={needs_validation(status)}")

conditional = conditional_request_headers(STORED)
log("request", f"headers={conditional}")

# The origin answers 304 with a longer lifetime.
NOT_MODIFIED = {
    "Cache-Control": "public, max-age=600, stale-while-revalidate=60",
    "Date": "Sat, 19 Dec 2026 12:06:40 GMT",
    "Age": "0",
    "Content-Length": "0",
}
assert etag_matches(conditional["If-None-Match"], STORED["ETag"]), "validator should match"
updated = merge_not_modified(STORED, NOT_MODIFIED)
log("304", f"cache-control -> {updated['cache-control']}")
log("304", f"content-length kept at {updated['content-length']} (never overwritten)")

stored_at = now()
status = evaluate(updated, request_headers=REQUEST, now=now(), stored_at=stored_at)
log("refreshed", f"fresh={status.fresh} lifetime={status.freshness_lifetime:.0f}s")

print("\n=== 3. Vary: a different encoding is a different representation ===")
for encoding in ("gzip", "br"):
    matches = vary_matches(STORED["Vary"], {"Accept-Encoding": encoding}, REQUEST)
    log("vary", f"Accept-Encoding={encoding:<5} reuse_stored={matches}")

print("\n=== 4. Shared cache sees a different answer ===")
for headers in (
    {"Cache-Control": "private, max-age=60"},
    {"Cache-Control": "max-age=60, s-maxage=600"},
    {"Cache-Control": "no-store, max-age=60"},
):
    private = evaluate(headers, now=now(), stored_at=now())
    shared = evaluate(headers, now=now(), stored_at=now(), shared=True)
    log("policy", f"{headers['Cache-Control']:<32} private={private.fresh!s:<5} shared={shared.fresh}")

print("\n=== 5. Authorization blocks a shared cache ===")
auth = {"Authorization": "Bearer session-token"}
blocked = evaluate({"Cache-Control": "max-age=60"}, request_headers=auth, now=now(), stored_at=now(), shared=True)
allowed = evaluate(
    {"Cache-Control": "public, max-age=60"}, request_headers=auth, now=now(), stored_at=now(), shared=True
)
log("auth", f"max-age only -> cacheable={blocked.cacheable} ({blocked.reason})")
log("auth", f"public+max-age -> cacheable={allowed.cacheable} fresh={allowed.fresh}")

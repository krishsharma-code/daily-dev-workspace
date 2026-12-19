# http-cache

HTTP caching decisions straight from response headers, following RFC 9111:
may I store this response, is the stored copy still fresh, and do these two
copies describe the same thing? Pure standard library, no network, no clock
reads unless you leave `now` unset.

```python
from http_cache import evaluate, needs_validation

status = evaluate(
    {"Cache-Control": "max-age=60, stale-while-revalidate=30", "Age": "45"},
    shared=False,
)
status.cacheable          # True
status.fresh              # True — 15s of lifetime left
status.remaining          # 15.0
needs_validation(status)  # False — serve from cache
```

## Why not just check `max-age`?

Because `max-age` alone gets four things wrong, and each of them shows up as a
production bug:

- **`Age` and `Date`** — a response that sat in a CDN for 50 of its 60 seconds is
  not fresh for another 60 at your edge. `evaluate` computes current age the way
  the RFC specifies, including apparent age from `Date` and request/response
  delay when you supply `request_time`.
- **`s-maxage`, `private`, `Authorization`** — these only mean anything in a
  shared cache. `shared=True` switches the evaluation to CDN semantics instead of
  silently ignoring them.
- **`Expires` and heuristics** — no `max-age` does not mean "not cacheable"; it
  means the lifetime comes from `Expires`, or from `Date - Last-Modified`.
- **Validators** — a stale response with an `ETag` is a `304` away from fresh
  again. `conditional_request_headers` and `merge_not_modified` handle that
  round trip, including never letting a `304` overwrite `Content-Length`.

## API

| Name | Purpose |
| --- | --- |
| `evaluate(headers, **opts)` | Full decision as a `CacheStatus`: cacheable, fresh, age, lifetime, source, reason. |
| `needs_validation(status)` | `True` when the stored copy must be revalidated before reuse. |
| `parse_cache_control(value)` | `{directive: value or None}`, lower-cased, quote-aware, first duplicate wins. |
| `parse_http_date(value)` / `format_http_date(value)` | All three HTTP date formats, UTC in and out; unparseable values give `None`. |
| `parse_etag(value)` | `(weak, opaque_tag)`, or `None` for a malformed tag. |
| `etag_matches(if_none_match, etag)` | Weak comparison, comma-separated lists, `*`. |
| `conditional_request_headers(stored)` | `If-None-Match` / `If-Modified-Since` to send on revalidation. |
| `merge_not_modified(stored, not_modified)` | Fold a `304` into the stored headers, body and hop-by-hop fields protected. |
| `parse_vary(value)` | Lower-cased, de-duplicated `Vary` field names. |
| `vary_matches(vary, request, stored_request)` | Whether a stored response covers this request's selection. |
| `vary_key(vary, request)` | The cache-key fragment a `Vary` response depends on. |

### `evaluate` options

| Option | Default | Effect |
| --- | --- | --- |
| `request_headers` | `None` | Needed for the `Authorization` rule in shared caches. |
| `status` | `200` | Only the RFC's heuristically cacheable statuses are stored without explicit freshness. |
| `method` | `"GET"` | `GET`/`HEAD` are the only cacheable-by-default methods. |
| `now`, `stored_at` | now | Injectable timeline — pass datetimes or epoch seconds. |
| `request_time` | `None` | Sharpens age with request/response delay. |
| `shared` | `False` | CDN/proxy semantics: `s-maxage`, `private`, `Authorization`. |
| `heuristic_fraction`, `heuristic_cap` | `0.1`, `86400` | Size of the `Date - Last-Modified` heuristic; `0` disables it. |

`CacheStatus` carries `cacheable`, `fresh`, `age`, `freshness_lifetime`,
`lifetime_source` (`max-age`, `s-maxage`, `expires`, `heuristic`, `no-cache`,
`none`), `stale_for`, `reason`, `must_revalidate`, `no_cache`, `immutable`,
`stale_while_revalidate`, `stale_if_error`, `vary`, `etag`, `last_modified`,
plus the `remaining` and `revalidatable` properties.

`cacheable` and `fresh` are deliberately independent: a response can be stored
and still need revalidating on every use.

## Run it

```bash
cd python/http-cache
python example.py        # a fake-clock cache walkthrough
python -m pytest         # 37 tests
```

The example advances a hand-held clock through a fresh hit, a stale
revalidation that gets a `304`, a `Vary` mismatch and the shared-cache rules —
so the output is identical on every run.

## Scope

This module decides *whether* a copy may be reused. It does not store
responses, talk HTTP, or parse `Cache-Control` extensions it does not know
about (they are kept in the parsed dict but have no behaviour). Request
directives like `no-cache` on the *request* side are not modelled; pass the
response headers and the request's `Authorization` only.

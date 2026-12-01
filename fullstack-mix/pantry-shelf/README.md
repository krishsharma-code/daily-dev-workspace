# Pantry Shelf

A kitchen shelf that tells the truth about what is in it: which jar to open next,
what is about to go off, and how much you have thrown away.

Stock is kept in **batches** — every restock is its own row with its own expiry —
so the bag bought last month is used before the one bought yesterday, and an item
with nothing left is visibly empty rather than silently counted as stock.

The whole thing runs on the Python standard library — no framework, no build
step, no third-party packages.

```
pantry-shelf/
├── README.md
├── client/               # front end (HTML + CSS + vanilla JS)
│   ├── index.html
│   ├── app.js
│   └── styles.css
└── server/               # back end (stdlib HTTP server + SQLite)
    ├── app.py            # router + static file server
    ├── pantry.py         # the engine: expiry buckets, FEFO plans, waste
    ├── store.py          # SQLite items, batches and the ledger
    ├── example.py        # runnable tour of the engine (no sockets)
    └── tests/            # pytest suite
```

## Run it

From this folder:

```bash
python server/app.py
```

Then open <http://127.0.0.1:8013>. The server serves the API *and* the front end
from the same origin, so nothing else is needed (open the page through the
server, not as a `file://` path).

Configuration via environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `PANTRY_SHELF_HOST` | `127.0.0.1` | Bind address |
| `PANTRY_SHELF_PORT` | `8013` | Port |
| `PANTRY_SHELF_DB` | `:memory:` | SQLite path (e.g. `pantry.db` to persist) |

To keep the shelf between runs, start it with a file:

```bash
python server/app.py --db pantry.db
```

Set `PANTRY_SHELF_LOG=1` to get the stdlib request log; by default it is quiet.

## The rules that make it useful

1. **Expiry belongs to the batch, not the item.** Two cartons of milk with
   different dates are two batches, and the older one is always used first.
2. **Consumption is first-expired-first-out.** Batches are ordered by expiry,
   then by arrival, then by id — so the order is total and reproducible. Stock
   with no expiry sorts last: it is the fallback, not the preference.
3. **Expired stock is never consumed.** If the only thing left is past its date,
   the request is refused (`409`) with the numbers: what is available, how much
   is expired, and a nudge to discard it. Eating it silently would hide the
   problem this app exists to show.
4. **A withdrawal is all-or-nothing.** The plan is computed from the live
   batches first; if the good stock cannot cover the request, nothing is
   written. A half-applied consumption would leave the shelf and the ledger
   disagreeing.
5. **Discarding takes expired stock first, and is counted as waste.** Only what
   leaves the shelf is recorded, and consumption and discards are counted
   separately — that ratio is the waste figure.
6. **One item, one unit, for life.** Nothing is converted between grams and
   kilos, so every total it reports is exact rather than approximate.
7. **Dates are days.** Stock is stored as `YYYY-MM-DD`, so "expires today" and
   "expired yesterday" never depend on the hour a request arrives.

An item's `status` is one word, worst first: `expired` if anything is past its
date, else `soon` if anything is inside the warning window (7 days by default),
else `fresh`, else `no_expiry`, and `empty` when nothing is left.

## HTTP API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness check and item count |
| `GET` | `/api/items` | The whole shelf: items, stock, expiring list, waste |
| `GET` | `/api/board` | Same payload as `/api/items` |
| `GET` | `/api/overview` | Same payload as `/api/items` |
| `POST` | `/api/items` | Create an item from `{ "name", "unit" }` |
| `GET` | `/api/items/{id}` | One item with batches, stock and recent ledger |
| `DELETE` | `/api/items/{id}` | Delete an item, its batches and its ledger |
| `GET` | `/api/items/{id}/batches` | Every batch ever added, newest first |
| `POST` | `/api/items/{id}/batches` | Restock from `{ "quantity", "expires_on", "note" }` |
| `GET` | `/api/items/{id}/events` | The ledger, newest first |
| `POST` | `/api/items/{id}/consume` | Take stock out (FEFO) from `{ "quantity", "day", "note" }` |
| `POST` | `/api/items/{id}/discard` | Throw stock away (expired first) from the same body |

An item id is a slug of its name, so `"Basmati Rice"` becomes `basmati-rice`.
`unit` is one of `pcs`, `g`, `ml`, `pack` and defaults to `pcs`. `quantity` must
be a whole number above zero — `1.5` and `"200"` are refused rather than
coerced, because a silently-reinterpreted quantity is worse than an error.

Every route accepts `?today=YYYY-MM-DD` to pin the reference day and
`?warn_days=N` to widen or narrow the "soon" window; `/api/items` also takes
`?waste_days=N` (default 30). The ledger day on a withdrawal defaults to today
and may be backfilled, but never dated in the future.

Examples:

```bash
# Create an item, then restock it twice
curl -s localhost:8013/api/items \
  -H 'Content-Type: application/json' \
  -d '{"name":"Basmati Rice","unit":"g"}'

curl -s localhost:8013/api/items/basmati-rice/batches \
  -H 'Content-Type: application/json' \
  -d '{"quantity":1000,"expires_on":"2027-03-01","note":"5 kg bag"}'

# Use 400 g -- it comes off the earliest expiry first
curl -s localhost:8013/api/items/basmati-rice/consume \
  -H 'Content-Type: application/json' \
  -d '{"quantity":400}'

# Something went off: record it as waste, not as a meal
curl -s localhost:8013/api/items/basmati-rice/discard \
  -H 'Content-Type: application/json' \
  -d '{"quantity":200,"note":"weevils"}'

# The whole shelf as of a fixed day
curl -s 'localhost:8013/api/items?today=2026-11-25&warn_days=14'
```

A consumption response looks like this:

```json
{
  "item_id": "milk",
  "kind": "consume",
  "quantity": 700,
  "day": "2026-11-25",
  "allocations": [
    { "batch_id": "b1a2c3d4e5f6", "quantity": 500, "expires_on": "2026-11-27" },
    { "batch_id": "b9f8e7d6c5b4", "quantity": 200, "expires_on": "2026-12-08" }
  ],
  "batches_touched": 2,
  "stock": { "total": 800, "soon": 0, "expired": 0, "fresh": 800, "no_expiry": 0, "next_expiry": "2026-12-08", "days_left": 13, "batches": 1 },
  "item": { "id": "milk", "name": "Milk", "unit": "ml", "status": "fresh" }
}
```

Errors are JSON: `400` for a malformed body, `404` for an unknown item or path,
`405` for the wrong method, `409` when there is not enough unexpired stock (the
payload carries `wanted`, `available`, `shortfall` and `expired`), and `422` with
a human-readable `error` for anything the validator rejects — a blank name, an
unknown unit, a malformed date, a withdrawal dated tomorrow.

## Test it

```bash
pip install pytest
cd server && python -m pytest -q
```

The suite covers the engine (date parsing, bucket boundaries, FEFO ordering and
tie-breaks, expired stock being skipped, shortfalls, waste windows), the store
(validation, atomic withdrawals, cascade delete, persistence across reopen) and
every route — plus end-to-end tests that boot a real server on an ephemeral port
to check the round trip, a `409`, CORS preflight and static file serving.

## Try the engine without a socket

```bash
python server/example.py
```

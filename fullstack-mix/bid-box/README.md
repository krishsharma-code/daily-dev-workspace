# Bid Box

A silent auction that behaves like a real one. Nobody types a price — they type
the *most they are willing to pay*, and the engine keeps that number private.
The public price only moves when someone is actually beaten, a bid in the last
moments keeps the lot open instead of rewarding a snipe, and a lot whose reserve
is never reached closes unsold.

The whole thing runs on the Python standard library: no framework, no build
step, no third-party packages. One origin serves the API and the front end.

```
bid-box/
├── README.md
├── client/                 # front end (HTML + CSS + vanilla JS)
│   ├── index.html
│   ├── app.js
│   └── styles.css
└── server/                 # back end (stdlib HTTP server + SQLite)
    ├── app.py              # router + static file server
    ├── auction.py          # the engine: ceilings, prices, reserves, extensions
    ├── store.py            # SQLite-backed lots and bids
    ├── example.py          # runnable tour of the engine (no sockets)
    └── tests/              # pytest suite
```

## Run it

From this folder:

```bash
python server/app.py
```

Then open <http://127.0.0.1:8016>. Open the page *through the server*, not as a
`file://` path — the front end talks to `/api` on the same origin.

Press **Load example** to put three lots up: a camera with a reserve, a notebook
closing in four minutes, and a set of mugs. Type who you are bidding as in the
top-right box, then bid on a lot. Bid twice as two different people to watch the
price move.

Configuration via environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BID_BOX_HOST` | `127.0.0.1` | Bind address |
| `BID_BOX_PORT` | `8016` | Port |
| `BID_BOX_DB` | `:memory:` | SQLite path (e.g. `bid-box.db` to persist) |

To keep lots between runs:

```bash
BID_BOX_DB=bid-box.db python server/app.py
```

## The three rules

1. **The ceiling is the bid, not the price.** A ₹5,000 ceiling against a ₹3,000
   leader makes the price ₹3,100 — the runner-up's ceiling plus one step — and
   never more than the leader's own ceiling. A lone bidder pays the opening
   price (or the reserve, if that is higher).
2. **A bid that cannot take the lead is refused.** If the leader's ceiling is
   ₹5,000, a ₹4,000 bid changes nothing and only exposes a losing ceiling, so it
   is rejected with the minimum it would have needed. Raising your *own* ceiling
   is allowed and leaves the price where it is.
3. **A bid in the last moments extends the close.** A bid inside the extension
   window pushes the close to `now + extension_seconds`, up to `max_extensions`
   times, so a lot cannot end while somebody is still bidding.

Two consequences worth knowing:

- **A reserve behaves like a hidden competing bid.** A lone winner pays the
  reserve, not the opening price. If nobody reaches it, the lot closes `unsold`
  and there is no winner — the ceiling is never revealed.
- **Ties go to whoever got there first.** Two identical ceilings and the earlier
  bid keeps the lot, so a lot can never be won by a coin toss.

Amounts are whole rupees throughout, formatted with Indian digit grouping
(₹1,00,000) in the API's `*_label` fields and in the client.

## API

All responses are JSON. Every call accepts an optional `now` (ISO 8601, as a
query parameter or a body field) to pin the clock, which is what the tests use.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness and the number of lots |
| `GET` | `/api/board` | Every lot, settled as of now |
| `POST` | `/api/example` | Seed the three sample lots |
| `GET` | `/api/lots` | The board (same payload as `/api/board`) |
| `POST` | `/api/lots` | List a lot (`title`, `starting_price`, `closes_at`, …) |
| `GET` | `/api/lots/<id>` | One lot |
| `DELETE` | `/api/lots/<id>` | Withdraw a lot and its bids |
| `POST` | `/api/lots/<id>/bids` | Place a ceiling (`bidder`, `max_amount`) |

A bid returns the settled lot plus what the bid changed, so the client can say
what happened rather than guess:

```json
{
  "lot": { "current_price": 5100, "leader": "rahul@example.in", "status": "open" },
  "bid": { "bidder": "rahul@example.in", "max_amount": 6000, "leads": true,
           "outbid": "aisha@example.in", "extended": false,
           "closes_at": "2026-12-23T15:10:00Z" }
}
```

Errors are `400` with `{"error": "..."}` for input the rules refuse (a bid below
the minimum, a bid after the close, a reserve below the opening price) and `404`
for an unknown lot or route.

Reading a lot settles it: a `GET` after the close reports `sold` or `unsold`
without anyone having to write anything, because settlement is a function of the
clock and the bids, not a background job.

## Run the tests

```bash
cd server
python -m pytest
```

The suite covers the engine on its own (prices, ties, refusals, reserves,
extensions, formatting), the SQLite store (validation, persistence across a
restart, delete cascade) and the HTTP layer (status codes, a pinned clock, static
files and a path escape).

To see the engine without a server:

```bash
python server/example.py
```

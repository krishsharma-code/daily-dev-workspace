# RSVP & Waitlist

A guest list for an event with more people than seats. A free seat is **held**
for a few minutes rather than handed out outright, everyone past the capacity
waits in line in the order they asked, and a seat that frees up — a
cancellation or a hold that ran out — goes straight to the front of that line.

The whole thing runs on the Python standard library: no framework, no build
step, no third-party packages. One origin serves the API and the front end.

```
rsvp-waitlist/
├── README.md
├── client/                 # front end (HTML + CSS + vanilla JS)
│   ├── index.html
│   ├── app.js
│   └── styles.css
└── server/                 # back end (stdlib HTTP server + SQLite)
    ├── app.py              # router + static file server
    ├── rsvp.py             # the seat engine: holds, expiry, queue order
    ├── store.py            # SQLite-backed events and reservations
    ├── example.py          # runnable tour of the engine (no sockets)
    └── tests/              # pytest suite
```

## Run it

From this folder:

```bash
python server/app.py
```

Then open <http://127.0.0.1:8015>. Open the page *through the server*, not as a
`file://` path — the front end talks to `/api` on the same origin.

Click **Load example** to create a three-seat event with five guests: three hold
seats and two wait. Claim a seat, cancel one, or press **Settle holds now** once
a hold has run out, and watch the line move.

Configuration via environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `RSVP_HOST` | `127.0.0.1` | Bind address |
| `RSVP_PORT` | `8015` | Port |
| `RSVP_DB` | `:memory:` | SQLite path (e.g. `rsvp.db` to persist) |

To keep events between runs:

```bash
RSVP_DB=rsvp.db python server/app.py
```

## The four states

| State | Meaning | Takes a seat? |
| --- | --- | --- |
| `pending` | A seat is held for this guest until `hold_until` | Yes, until the hold runs out |
| `confirmed` | The guest claimed the seat | Yes |
| `waitlisted` | No seat yet; queued by ticket number | No |
| `cancelled` | The seat was given up (`reason` says by whom) | No |

Two rules decide everything:

1. **A seat is taken by a confirmed guest, or by a pending guest whose hold has
   not run out.** A hold is not a promise — an abandoned reservation cannot
   block the list all evening.
2. **Free seats go to the waitlist strictly in ticket order**, and whoever takes
   one gets a *fresh* hold, not the remains of someone else's.

Everything else follows from those two. Expiry is settled *before* seats are
handed out, so a hold that has just run out can never be counted as occupied,
and one pass of the engine cannot promote somebody into a seat that is about to
disappear.

A few consequences worth knowing:

- **Reserving twice is one ticket.** Identity is the e-mail address, compared
  case-insensitively, so `Priya@Example.in` and `priya@example.in` are the same
  person. The second request returns the existing ticket with `created: false`.
- **Claiming twice is not an error.** A double-tap reports `claimed: false` and
  changes nothing.
- **A cancelled guest who comes back gets a new ticket number**, so they join
  the back of the line instead of reclaiming the seat they gave up.
- **Lowering the capacity evicts nobody.** Existing holders keep their seats and
  the event reports itself as `overbooked` until it is back under the limit;
  new guests wait.
- **Reading an event settles it.** A `GET` runs the same reconciliation as a
  write, so the numbers you see are true as of now rather than as of the last
  write. `POST .../tick` does the same thing on demand and reports who moved.

## API

All responses are JSON. Every call accepts an optional `now` (ISO 8601, as a
query parameter or a body field) to pin the clock, which is what the tests use.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness and the number of events |
| `GET` | `/api/board` | Every event with its seats and reservations |
| `GET` | `/api/example` | The sample event the client loads |
| `POST` | `/api/events` | Create an event (`name`, `capacity`, `hold_minutes`, `starts_at`) |
| `GET` | `/api/events/<id>` | One event, settled as of now |
| `PATCH` | `/api/events/<id>` | Change `capacity` |
| `DELETE` | `/api/events/<id>` | Delete an event and its reservations |
| `POST` | `/api/events/<id>/reservations` | Take a ticket (`email`, `name`) |
| `POST` | `/api/events/<id>/claim` | Turn a held seat into a confirmed one |
| `POST` | `/api/events/<id>/cancel` | Give up a seat or a place in line |
| `POST` | `/api/events/<id>/tick` | Settle expired holds now |

Writes that settle the list also return `changes`, so the client can say what
happened rather than guess:

```json
{
  "created": true,
  "reservation": { "email": "aisha@example.in", "status": "pending",
                   "hold_until": "2026-12-11T12:22:00Z", "waitlist_position": null },
  "changes": { "expired": ["sam@example.in"], "promoted": ["aisha@example.in"] }
}
```

Errors are `400` with `{"error": "..."}` for input the store refuses (a blank
name, `capacity: 0`, a guest claiming while waitlisted) and `404` for an unknown
event.

## Run the tests

```bash
cd server
python -m pytest
```

The suite covers the engine on its own (order, expiry, capacity changes), the
SQLite store (idempotency, promotion, reopening a file), and the HTTP layer
(status codes, pinned clocks, static serving).

To see the engine without a server:

```bash
python server/example.py
```

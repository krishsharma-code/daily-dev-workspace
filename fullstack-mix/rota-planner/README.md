# Rota Planner

Build a fair on-call (or shift) rota for a small team: who is away, how many
shifts each person is willing to take, and a date range in — a balanced
schedule with an honest fairness report out.

Standard library only: a stdlib HTTP server, SQLite for the team, and a vanilla
HTML/CSS/JS console. No framework, no build step, no third-party packages.

```
rota-planner/
├── README.md
├── client/               # front end (HTML + CSS + vanilla JS)
│   ├── index.html
│   ├── app.js
│   └── styles.css
└── server/               # back end (stdlib HTTP server + SQLite)
    ├── app.py            # router + static file server
    ├── rota.py           # the scheduler: dates, weekdays, fairness, shortfalls
    ├── store.py          # SQLite-backed team and days away
    ├── example.py        # runnable tour of the engine (no sockets)
    └── tests/            # pytest suite
```

## Run it

From this folder:

```bash
python server/app.py
```

Then open <http://127.0.0.1:8014>. The server serves the API *and* the front end
from the same origin, so nothing else is needed (open the page through the
server, not as a `file://` path).

Configuration via environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROTA_PLANNER_HOST` | `127.0.0.1` | Bind address |
| `ROTA_PLANNER_PORT` | `8014` | Port |
| `ROTA_PLANNER_DB` | `:memory:` | SQLite path (e.g. `rota.db` to persist) |

To keep the team between runs:

```bash
ROTA_PLANNER_DB=rota.db python server/app.py
```

## How the rota is decided

The scheduler is greedy, deterministic and easy to explain to the team:

1. **Fewest shifts first.** Every slot goes to the eligible person with the
   lowest shift count so far, so the load evens out instead of drifting.
2. **Then longest-rested.** Ties go to whoever was assigned longest ago, and
   never-assigned people come first. That turns the tie-break into a clean
   round-robin rather than the same person being re-picked each time.
3. **Respect what you know.** A person is skipped on days they are marked away,
   and once they reach their shift cap (no cap means no limit).
4. **One slot per person per day.** Nobody covers two slots on the same day
   unless there is no other choice; a slot is left **unfilled** only when nobody
   is left, and the report says why ("everyone is unavailable on this day",
   "every shift limit has been reached").

Days that are not selected (for example weekends) are skipped entirely, so they
never count against anyone's cap.

The report per person carries `shifts`, `max_shifts`, `remaining` and `share`
(percentage of filled slots), plus the overall `spread` — the gap between the
busiest and the lightest person, the number to watch for fairness.

## HTTP API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness check and team size |
| `GET` | `/api/people` | The team, in the order people were added |
| `POST` | `/api/people` | Add a person from `{ "name", "max_shifts"? }` |
| `GET` | `/api/people/{id}` | One person with their days away |
| `DELETE` | `/api/people/{id}` | Remove a person and their days away |
| `POST` | `/api/people/{id}/unavailable` | Mark a day away: `{ "day": "2026-12-09" }` |
| `DELETE` | `/api/people/{id}/unavailable/{day}` | Clear a day away |
| `POST` | `/api/roster` | Plan a range: `{ "start", "end", "slots_per_day"?, "weekdays"? }` |
| `GET` | `/api/roster?start=…&end=…` | Same plan, driven from the query string |

A person id is a slug of their name, so `"Asha Rao"` becomes `asha-rao`; a name
that is already taken (ignoring case and spacing) is a `409`, not a duplicate.
`weekdays` accepts `"daily"`, `"mon,wed,fri"`, `["Mon", "Wed"]`, `[0, 2, 4]` or
is omitted for every day. `slots_per_day` defaults to `1` and is capped at `24`;
a range is capped at `366` days.

Examples:

```bash
# Add two people, one with a two-shift cap
curl -s localhost:8014/api/people \
  -H 'Content-Type: application/json' -d '{"name":"Asha","max_shifts":2}'
curl -s localhost:8014/api/people \
  -H 'Content-Type: application/json' -d '{"name":"Bharat"}'

# Asha is away on the 9th
curl -s localhost:8014/api/people/asha/unavailable \
  -H 'Content-Type: application/json' -d '{"day":"2026-12-09"}'

# Plan a working week, two slots a day
curl -s 'localhost:8014/api/roster?start=2026-12-07&end=2026-12-13&weekdays=mon,tue,wed,thu,fri'
```

A roster response looks like this (trimmed — here both people are capped at
one shift, so the third day cannot be covered):

```json
{
  "start": "2026-12-07",
  "end": "2026-12-09",
  "slots_per_day": 1,
  "weekdays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
  "days": [
    {
      "day": "2026-12-07",
      "weekday": "mon",
      "slots": [{ "slot": 1, "person_id": "asha", "person": "Asha" }]
    },
    {
      "day": "2026-12-08",
      "weekday": "tue",
      "slots": [{ "slot": 1, "person_id": "bharat", "person": "Bharat" }]
    },
    {
      "day": "2026-12-09",
      "weekday": "wed",
      "slots": [
        {
          "slot": 1,
          "person_id": null,
          "person": null,
          "reason": "every shift limit has been reached"
        }
      ]
    }
  ],
  "assignments": [
    { "day": "2026-12-07", "weekday": "mon", "slot": 1, "person_id": "asha", "person": "Asha" }
  ],
  "report": {
    "people": 2,
    "days": 3,
    "total_slots": 3,
    "filled": 2,
    "unfilled": 1,
    "spread": 0,
    "per_person": [
      { "id": "asha", "name": "Asha", "shifts": 1, "max_shifts": 1, "remaining": 0, "share": 50.0 },
      { "id": "bharat", "name": "Bharat", "shifts": 1, "max_shifts": 1, "remaining": 0, "share": 50.0 }
    ],
    "warnings": ["2026-12-09: slot(s) 1 unfilled — every shift limit has been reached"]
  }
}
```

Errors are JSON: `400` for a malformed body, `404` for an unknown person or
route, `405` for the wrong method, `409` for a duplicate name, and `422` with a
human-readable `error` for anything the validators reject (a blank name, a
non-ISO date, a backwards range, an empty weekday set).

## Test it

```bash
pip install pytest
cd server && python -m pytest -q
```

The suite covers the engine (round-robin balance, determinism, days away, caps
including zero, same-day doubles, weekday filters, shortfall reasons, every
validation path), the store (slug ids, duplicate names, idempotent days away,
cascade delete, persistence across reopen) and every route — plus end-to-end
tests that boot a real server on an ephemeral port to check the round trip and
static file serving.

## Try the engine without a socket

```bash
python server/example.py
```

It prints a one-week rota for a four-person team, then the fairness table:

```
  Asha    ██    2  (28.6%, cap 3)
  Bharat  ██    2  (28.6%, no cap)
  Chitra  ██    2  (28.6%, cap 3)
  Dev     █     1  (14.3%, no cap)
```

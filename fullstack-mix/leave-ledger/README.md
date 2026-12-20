# Leave Ledger

A leave balance is not one number that goes up and down. It is a pile of **dated
credit lots**, and this app treats it that way:

- the monthly accrual credits a lot on the 1st of the month, expiring on
  31 December of that leave year;
- a year-end carry-forward credits one more lot in January, expiring a few
  months later (31 March by default);
- a manual grant credits whatever HR hands out.

A request draws the days **that expire soonest**, so the leave someone is about
to lose is the leave they use. A cancellation puts those days back into the exact
lots they came from. At year end, only what the carry cap allows moves forward —
the rest is recorded as lapsed, never quietly added to next year.

Everything runs on the Python standard library: no framework, no build step, no
third-party packages. One origin serves the API and the front end.

```
leave-ledger/
├── README.md
├── client/                 # front end (HTML + CSS + vanilla JS)
│   ├── index.html
│   ├── app.js
│   └── styles.css
└── server/                 # back end (stdlib HTTP server + SQLite)
    ├── app.py              # router + static file server
    ├── leave.py            # the engine: lots, pro-rata accrual, draws, carry
    ├── store.py            # SQLite-backed people, lots, requests, lapses
    ├── example.py          # runnable tour of the ledger (no sockets)
    └── tests/              # pytest suite
```

## Run it

From this folder:

```bash
python server/app.py
```

Then open <http://127.0.0.1:8017>. Open the page *through the server*, not as a
`file://` path — the front end talks to `/api` on the same origin.

Press **Load example** for four people with deliberately different policies and
an Indian holiday calendar for 2026. Then approve a request, cancel one, and roll
2026 forward to watch the carry cap eat the surplus.

Configuration via environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `LEAVE_HOST` | `127.0.0.1` | Bind address |
| `LEAVE_PORT` | `8017` | Port |
| `LEAVE_DB` | `:memory:` | SQLite file, or `:memory:` to forget on exit |

Prefer the terminal? `python server/example.py` walks the same ledger with no
sockets and no browser.

## Tests

```bash
cd server && python -m pytest -q
```

112 tests, no network, no fixtures to install. `test_leave.py` covers the engine,
`test_store.py` the ledger on disk, and `test_api.py` the HTTP surface — including
one test that opens a real port.

## The rules, and why they are what they are

| Rule | Behaviour |
| --- | --- |
| **Leave year** | The calendar year. Most Indian employers run April–March; the engine only assumes that a year ends on 31 December, so switching means changing `year_end` in `leave.py` and nothing else. |
| **Accrual** | Credited on the 1st of each month, from the joining month onward. A mid-month joiner gets the share of the month measured in **working days**, so joining on a Saturday still earns the rest of the month, and joining on the 31st earns nothing. |
| **Working days** | Monday–Friday, minus the holiday calendar. Weekends and holidays never cost leave, so a Monday-to-Sunday request costs five days. |
| **Half day** | A single working date, costing 0.5. A half day across a range is refused rather than guessed at. |
| **Draw order** | Earliest expiry first, then earliest credit, then lot id — a total order, so the same ledger always produces the same answer. |
| **Approval** | Nothing is drawn while a request is `pending`; it only reserves headroom. Approval moves the days out of their lots and records which lot paid for what. |
| **Cancellation** | An approved request is put back into its own lots, not into a fresh one. |
| **Negative balance** | Off by default. A policy may allow a small overdraft (`max_negative`); anything beyond it is refused, at booking time and again at approval. |
| **Year end** | Lots expiring on 31 December are pooled: up to `carry_cap` days become one carry lot expiring after `carry_months`, and the rest lapses. Days that expired earlier in the year are recorded as already lost and are not resurrected. |
| **Idempotency** | Accrual is keyed on `(employee, credit date, source)`, so running it twice credits once. A year can be rolled over once — the second press reports what the first did. |

Every amount is rounded to two decimals at each step, and comparisons use a
small epsilon, so a balance built from 1.02s and 0.5s never fails on a float bit.

## API

All endpoints take an optional `as_of=YYYY-MM-DD` (query string or JSON body) so
a balance can be reproduced on any date.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service name, employee count, today |
| `GET` | `/api/board` | Everyone's balance, the calendar, and totals |
| `GET` | `/api/example` | The demo team, without creating it |
| `POST` | `/api/example` | Create the demo team and accrue them |
| `GET` | `/api/employees` | Same payload as `/api/board` |
| `POST` | `/api/employees` | Add a person and their policy |
| `GET` | `/api/employees/<code>` | One person's balance, lots, requests, lapses |
| `DELETE` | `/api/employees/<code>` | Remove a person and their ledger |
| `POST` | `/api/employees/<code>/accrue` | Credit every missing month up to `as_of` |
| `POST` | `/api/employees/<code>/rollover` | Carry a year forward once (`{"year": 2026}`) |
| `POST` | `/api/employees/<code>/grant` | Add days by hand (`{"days": 2, "expires_on": …}`) |
| `GET` | `/api/requests?status=pending` | Requests, optionally filtered |
| `POST` | `/api/requests` | Book leave as pending |
| `POST` | `/api/requests/<id>/approve` | Draw the days from the soonest-expiring lots |
| `POST` | `/api/requests/<id>/reject` | Turn it down; no days move |
| `POST` | `/api/requests/<id>/cancel` | Cancel, returning approved days to their lots |
| `GET` | `/api/holidays` | The holiday calendar |
| `POST` | `/api/holidays` | Add one (`{"on": …}`) or replace all (`{"holidays": […]}`) |

Errors come back as `{"error": "…"}` with a 400 for bad input and a 404 for an
unknown person, request or path. Messages are written to be read by a person:
*"Priya Nair has 6.29 day(s) free (and may go 2 into the negative), so 13 cannot
be booked."*

## Deliberate limits

- Single-tenant: no accounts, no login. Put it behind whatever auth you already
  have before exposing it.
- One leave type. Adding casual/sick/comp-off means a `leave_type` column on
  `lots` and `requests` and a policy per type — the engine already takes a
  policy per call.
- Accrual is created on demand (`accrue`), not by a scheduler, so a cron job
  calling `POST /api/employees/<code>/accrue` daily is the intended pattern.
- Balances are computed from the ledger on every read rather than cached, which
  is fine at team scale and keeps the audit trail honest.

# fullstack-mix/

Mixed projects that combine a front end and a back end. Each project is split into `client/` and `server/`.

## Projects

- [`link-vault/`](link-vault/) — a self-hosted bookmark manager: a stdlib Python
  server (SQLite + REST API) with a vanilla HTML/CSS/JS client.
- [`flashcards/`](flashcards/) — a flashcard app with a spaced-repetition
  scheduler: a stdlib Python server with a vanilla HTML/CSS/JS client.
- [`webhook-inbox/`](webhook-inbox/) — capture, inspect and replay webhook
  deliveries locally: a stdlib Python server (SQLite + REST API) with a vanilla
  HTML/CSS/JS inspector.
- [`markdown-notes/`](markdown-notes/) — a Markdown notebook with live preview:
  a stdlib Python server (SQLite + REST API, escape-first Markdown renderer)
  with a vanilla HTML/CSS/JS client.
- [`feature-flags/`](feature-flags/) — a feature-flag service with
  deterministic rollout bucketing and allowlists: a stdlib Python server
  (SQLite + REST API) with a vanilla HTML/CSS/JS console.
- [`expense-split/`](expense-split/) — split shared bills to the last paisa and
  settle up with the fewest payments: a stdlib Python server (SQLite + REST API,
  integer-paise splitting engine) with a vanilla HTML/CSS/JS client.
- [`slot-finder/`](slot-finder/) — find the first free meeting slots across
  busy calendars and time zones, with DST-correct working hours: a stdlib Python
  server (REST API, interval engine) with a vanilla HTML/CSS/JS console.
- [`ranked-choice/`](ranked-choice/) — count ranked ballots under
  instant-runoff voting, round by round, with exhausted ballots, disclosed
  tie-breaks and a head-to-head (Condorcet) cross-check: a stdlib Python server
  (REST API, tabulation engine) with a vanilla HTML/CSS/JS console.
- [`streak-board/`](streak-board/) — track habits and their streaks, with
  weekday-aware due days, idempotent check-ins and a completion rate measured
  only against scheduled days: a stdlib Python server (SQLite + REST API,
  streak engine) with a vanilla HTML/CSS/JS board.
- [`pantry-shelf/`](pantry-shelf/) — keep a kitchen shelf honest: stock kept in
  dated batches, first-expired-first-out consumption that never eats expired
  stock, and a waste rate counted from an append-only ledger: a stdlib Python
  server (SQLite + REST API, FEFO engine) with a vanilla HTML/CSS/JS client.
- [`rota-planner/`](rota-planner/) — plan a fair on-call rota from a team list,
  days away and shift caps, with least-loaded/least-recent tie-breaks and a
  fairness report that names every unfilled slot: a stdlib Python server
  (SQLite + REST API, scheduling engine) with a vanilla HTML/CSS/JS console.
- [`rsvp-waitlist/`](rsvp-waitlist/) — run a limited-seat guest list: free seats
  are held for a few minutes before they are claimed, everyone past capacity
  waits in ticket order, and a freed seat goes to the front of the line: a
  stdlib Python server (SQLite + REST API, seat/hold engine) with a vanilla
  HTML/CSS/JS console.
- [`leave-ledger/`](leave-ledger/) — keep leave balances honest: every credit is
  a dated lot, a request spends the days that expire soonest, a cancellation puts
  them back where they came from, and year end carries only what the cap allows:
  a stdlib Python server (SQLite + REST API, lot engine) with a vanilla
  HTML/CSS/JS console.

## Conventions

```
fullstack-mix/<project-name>/
├── README.md     # what the project does and how to run both halves
├── client/       # front-end code
└── server/       # back-end code
```

Each project's README explains how to start the server and the client.

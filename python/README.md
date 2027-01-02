# python/

Pure Python work: scripts, packages, tests, and middleware.

## Modules

- [`backoff-planner/`](backoff-planner/) — deadline-aware retry scheduling: capped exponential backoff, jitter, `Retry-After`
- [`bloom-filter/`](bloom-filter/) — set membership in a fixed number of bits: optimal sizing, `blake2b` double hashing, union, occupancy estimates, checksummed snapshots and a growing (scalable) filter
- [`business-hours/`](business-hours/) — business-hours aware scheduling: working windows, holidays, SLA deadlines
- [`cidr-kit/`](cidr-kit/) — IPv4 CIDR arithmetic: strict parsing, containment and overlap, splitting, collapsing allowlists, excluding holes, range-to-CIDR
- [`cron-schedule/`](cron-schedule/) — parse five-field cron expressions and compute upcoming fire times
- [`csv-schema/`](csv-schema/) — declarative column contracts for tabular data: typed coercion, per-cell errors with row numbers, uniqueness, header checks
- [`data-cleaner/`](data-cleaner/) — clean and normalise tabular records
- [`dep-graph/`](dep-graph/) — deterministic dependency graph: ordering, layers, cycles, impact
- [`env-schema/`](env-schema/) — typed, validated environment configuration: defaults, enums, ranges, lists, secrets and `.env` parsing
- [`expr-eval/`](expr-eval/) — safe arithmetic and logic expression evaluator (no `eval`)
- [`fiscal-year/`](fiscal-year/) — Indian fiscal year (April-March): FY and quarter of a date, bounds, labels and tolerant label parsing
- [`geohash-kit/`](geohash-kit/) — geohash encoding, decoding and grid navigation: neighbours, bounding-box covering, prefix helpers, haversine distance
- [`gitignore-rules/`](gitignore-rules/) — `.gitignore` pattern matching: anchoring, `**` segments, directory-only rules, last-match precedence and parent-directory exclusion
- [`hash-ring/`](hash-ring/) — consistent hashing over a ring of virtual nodes: weighted nodes, replica selection, rebalancing reports
- [`india-id-kit/`](india-id-kit/) — validate, normalise and mask Aadhaar, PAN, GSTIN, IFSC, UPI, mobile, PIN and vehicle IDs
- [`inr-money/`](inr-money/) — Indian rupee amounts: lakh/crore grouping, half-up rounding, tolerant parsing, amount in words
- [`interval-tree/`](interval-tree/) — interval index for overlap and stabbing queries: half-open ranges, free-slot gaps, unions and covered length
- [`json-diff/`](json-diff/) — RFC 6902 JSON Patch diff and apply
- [`jsonl-kit/`](jsonl-kit/) — JSON Lines streams: line-numbered parse errors, lenient skips, atomic and gzip writes, filter, de-duplicate, project, pre-flight scan
- [`log-redactor/`](log-redactor/) — redact secrets and personal data from log text: tokens, keys, URL passwords, cards, e-mail, IPs and phone numbers
- [`pagination-kit/`](pagination-kit/) — keyset (cursor) pagination with opaque, validated cursors
- [`rate-limiter/`](rate-limiter/) — token bucket and sliding window rate limiters
- [`semver-kit/`](semver-kit/) — SemVer 2.0.0 parsing, precedence, bumping and npm-style ranges
- [`sql-splitter/`](sql-splitter/) — split SQL scripts into statements: dialect-aware quoting, comments, `$tag$` bodies and `GO` batches
- [`state-machine/`](state-machine/) — deterministic finite state machine: guards, hooks, history, Mermaid export
- [`text-wrap/`](text-wrap/) — terminal-column aware text layout: display width, ANSI-safe wrapping and truncation
- [`totp-kit/`](totp-kit/) — HOTP (RFC 4226) and TOTP (RFC 6238) one-time passwords: base32 secrets, constant-time verify with drift window, `otpauth://` URI build and parse
- [`ulid-kit/`](ulid-kit/) — sortable timestamped 128-bit ids: monotonic generation, strict parsing, UUID interop

## Conventions

Each module lives in its own folder and is self-contained:

```
python/my-module/
├── README.md        # what it does and how to run it
├── my-module.py      # implementation
├── example.py       # runnable demo
└── tests/           # pytest tests
    └── test_my-module.py
```

Run a module's tests from its own folder:

```bash
cd python/my-module
python -m pytest
```

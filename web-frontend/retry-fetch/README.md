# retry-fetch

A dependency-free retry policy for `fetch`. One ES module that runs unchanged in
the browser and in Node.

Wrapping `fetch` in a `for` loop is the usual instinct, and it gets the four
things that actually bite wrong:

| Problem | What a naive loop does | What this does |
| --- | --- | --- |
| Replayed writes | Retries a `POST` that already created the order | Retries idempotent methods only, unless you opt in |
| Hopeless statuses | Retries a `404` or a `422` | Retries only `408`, `425`, `429`, `500`, `502`, `503`, `504` |
| `Retry-After` | Hammers a server that asked for 30 s | Waits what the server asked for, capped by `maxRetryAfterMs` |
| Aborts and leaks | Keeps sleeping after `abort()`, drops bodies on the floor | Stops on abort; cancels each discarded response body |

Backoff is exponential with jitter, so a hundred clients that failed together do
not come back together.

## Usage

```js
import { retryFetch } from "./retry-fetch.js";

const res = await retryFetch("/api/orders", { method: "GET" }, {
  retries: 4,          // retries after the first attempt (default 3)
  baseDelay: 300,      // first wait, in ms
  maxDelay: 8000,      // ceiling for the exponential part
  factor: 2,           // growth per retry
  jitter: 0.5,         // each wait is shortened by up to 50%
  deadlineMs: 15000,   // give up rather than start a wait that overruns this
  onRetry: ({ attempt, delay, status, error }) =>
    console.warn(`attempt ${attempt}: ${status ?? error.message}, retrying in ${delay}ms`),
});
```

### What it returns, and what it throws

- **Success** → the first `Response` with `ok === true`.
- **Non-retryable status** (`404`, `422`, …) → that `Response`, untouched. It is
  an answer, not a failure, so you inspect it yourself.
- **Retryable status with the budget used up** → the last `Response`, so you can
  still read `status`, headers and body.
- **Network failure with the budget used up** → `RetryExhaustedError`, carrying
  `.attempts` (one record per failed attempt) and `.cause` (the last error).
- **Abort** → the abort reason, immediately, at any point including mid-wait.

### Retrying a `POST`

Only when you know it is safe — a request behind an idempotency key, or a
`PUT`-style upsert:

```js
await retryFetch("/api/orders", { method: "POST", body }, {
  retryNonIdempotent: true,
});
```

### Smaller pieces

The policy maths is exported on its own, so you can test your own transport with
the same rules:

```js
import { computeDelay, parseRetryAfter, isRetryableStatus } from "./retry-fetch.js";

computeDelay(1, { baseDelay: 100, factor: 2, jitter: 0 }); // 100
computeDelay(3, { baseDelay: 100, factor: 2, jitter: 0 }); // 400

parseRetryAfter("120");                                   // 120000
parseRetryAfter("Wed, 09 Dec 2026 15:36:41 GMT", nowMs);   // ms until that date

isRetryableStatus(503);                                   // true
isRetryableStatus(404);                                   // false
```

## Policy options

| Option | Default | Meaning |
| --- | --- | --- |
| `retries` | `3` | Retries after the first attempt. `0` means one attempt. |
| `baseDelay` | `300` | First wait in ms. |
| `maxDelay` | `8000` | Ceiling for the exponential part, applied before jitter. |
| `factor` | `2` | Multiplier per retry; must be `>= 1`. |
| `jitter` | `0.5` | Fraction of the wait that may be removed, `0`–`1`. |
| `retryStatuses` | the seven above | A `Set` or array of statuses worth retrying. |
| `retryNonIdempotent` | `false` | Allow `POST`/`PATCH` to be replayed. |
| `honorRetryAfter` | `true` | Let a `Retry-After` header set the wait. |
| `maxRetryAfterMs` | `60000` | Ceiling for a server-requested wait. |
| `deadlineMs` | `null` | Total budget across all attempts, measured from the start. |
| `onRetry` | `null` | Called with `{ attempt, delay, status, error, retryAfterMs }` before each wait. |

For tests or non-browser runtimes, `fetch`, `sleep`, `random` and `now` can all
be injected through the same policy object.

## Files

```
retry-fetch/
├── README.md
├── index.html            # live demo with a deliberately flaky endpoint
├── package.json
├── retry-fetch.css
├── retry-fetch.js
└── retry-fetch.test.mjs
```

## Run it

```sh
node --test        # 37 tests, no dependencies
```

Or open `index.html` in a browser and press **Send request**: the demo swaps in a
stub `fetch` that fails on demand, so you can watch the backoff, the jitter and a
`Retry-After` wait happen in the log.

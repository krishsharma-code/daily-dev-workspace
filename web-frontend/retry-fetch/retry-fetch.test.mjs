import test from "node:test";
import assert from "node:assert/strict";

import {
  retryFetch,
  computeDelay,
  parseRetryAfter,
  isRetryableStatus,
  isIdempotentMethod,
  RetryExhaustedError,
  RETRYABLE_STATUSES,
  DEFAULT_POLICY,
} from "./retry-fetch.js";

/* ---------------------------------------------------------------- */
/* Test doubles                                                      */
/* ---------------------------------------------------------------- */

/** A fetch stand-in that plays a scripted list of results, in order. */
function scriptedFetch(steps) {
  const calls = [];
  const impl = async (input, init) => {
    calls.push({ input, init });
    const step = steps[Math.min(calls.length - 1, steps.length - 1)];
    if (typeof step === "function") return step(input, init);
    if (step instanceof Error) throw step;
    return step;
  };
  impl.calls = calls;
  return impl;
}

/** No waiting in tests; records every requested delay. */
function fakeSleep() {
  const waits = [];
  const sleep = async (ms) => {
    waits.push(ms);
  };
  sleep.waits = waits;
  return sleep;
}

const ok = (body = "ok") => new Response(body, { status: 200 });
const status = (code, headers = {}) => new Response("nope", { status: code, headers });
const networkError = () => new TypeError("fetch failed");

/* ---------------------------------------------------------------- */
/* computeDelay                                                      */
/* ---------------------------------------------------------------- */

test("computeDelay grows exponentially from baseDelay", () => {
  const policy = { baseDelay: 100, factor: 2, jitter: 0, maxDelay: 100000 };
  assert.equal(computeDelay(1, policy), 100);
  assert.equal(computeDelay(2, policy), 200);
  assert.equal(computeDelay(3, policy), 400);
  assert.equal(computeDelay(5, policy), 1600);
});

test("computeDelay caps at maxDelay before jitter", () => {
  const policy = { baseDelay: 100, factor: 10, jitter: 0, maxDelay: 500 };
  assert.equal(computeDelay(3, policy), 500);
  assert.equal(computeDelay(9, policy), 500);
});

test("jitter only ever shortens the wait, never lengthens it", () => {
  const policy = { baseDelay: 1000, factor: 1, jitter: 0.5, maxDelay: 1000 };
  assert.equal(computeDelay(1, { ...policy, random: () => 0 }), 1000);
  assert.equal(computeDelay(1, { ...policy, random: () => 1 }), 500);
  assert.equal(computeDelay(1, { ...policy, random: () => 0.5 }), 750);
});

test("jitter is clamped to the 0..1 range", () => {
  const base = { baseDelay: 100, factor: 1, maxDelay: 100 };
  assert.equal(computeDelay(1, { ...base, jitter: 5, random: () => 0 }), 100);
  assert.equal(computeDelay(1, { ...base, jitter: -5, random: () => 0.9 }), 100);
});

test("computeDelay rejects nonsense attempts and factors", () => {
  assert.throws(() => computeDelay(0), RangeError);
  assert.throws(() => computeDelay(Number.NaN), RangeError);
  assert.throws(() => computeDelay(1, { factor: 0.5 }), RangeError);
  assert.throws(() => computeDelay(1, { baseDelay: -1 }), RangeError);
});

/* ---------------------------------------------------------------- */
/* parseRetryAfter                                                   */
/* ---------------------------------------------------------------- */

test("Retry-After delta-seconds become milliseconds", () => {
  assert.equal(parseRetryAfter("120"), 120000);
  assert.equal(parseRetryAfter("0"), 0);
  assert.equal(parseRetryAfter("  1.5  "), 1500);
});

test("Retry-After accepts an HTTP-date", () => {
  const now = Date.parse("Wed, 09 Dec 2026 15:36:11 GMT");
  assert.equal(parseRetryAfter("Wed, 09 Dec 2026 15:36:41 GMT", now), 30000);
});

test("a Retry-After date in the past waits zero, not negative", () => {
  const now = Date.parse("Wed, 09 Dec 2026 15:36:11 GMT");
  assert.equal(parseRetryAfter("Wed, 09 Dec 2026 15:00:00 GMT", now), 0);
});

test("Retry-After accepts the obsolete RFC 850 and asctime forms too", () => {
  const now = Date.parse("Wed, 09 Dec 2026 15:36:11 GMT");
  assert.equal(parseRetryAfter("Wednesday, 09-Dec-26 15:36:41 GMT", now), 30000);
  assert.equal(parseRetryAfter("Wed Dec  9 15:36:41 2026", now), 30000);
});

test("absent, blank or unparseable Retry-After is null", () => {
  assert.equal(parseRetryAfter(null), null);
  assert.equal(parseRetryAfter(undefined), null);
  assert.equal(parseRetryAfter("   "), null);
  assert.equal(parseRetryAfter("soon-ish"), null);
  assert.equal(parseRetryAfter("-5"), null);
  assert.equal(parseRetryAfter("1.5.2"), null);
  assert.equal(parseRetryAfter("99999999999999999999"), 99999999999999999999000);
});

/* ---------------------------------------------------------------- */
/* Predicates                                                        */
/* ---------------------------------------------------------------- */

test("only transient statuses are retryable", () => {
  for (const code of RETRYABLE_STATUSES) assert.equal(isRetryableStatus(code), true);
  for (const code of [200, 201, 301, 400, 401, 403, 404, 409, 422, 501]) {
    assert.equal(isRetryableStatus(code), false, `status ${code} must not be retried`);
  }
});

test("a policy can narrow the retry set, as a Set or an array", () => {
  assert.equal(isRetryableStatus(503, { retryStatuses: new Set([429]) }), false);
  assert.equal(isRetryableStatus(429, { retryStatuses: new Set([429]) }), true);
  assert.equal(isRetryableStatus(503, { retryStatuses: [503] }), true);
});

test("idempotent methods are recognised case-insensitively", () => {
  for (const m of ["GET", "get", "Head", "OPTIONS", "PUT", "DELETE", "TRACE"]) {
    assert.equal(isIdempotentMethod(m), true, m);
  }
  for (const m of ["POST", "PATCH", "post"]) assert.equal(isIdempotentMethod(m), false, m);
  assert.equal(isIdempotentMethod(undefined), true); // fetch defaults to GET
});

/* ---------------------------------------------------------------- */
/* retryFetch — the happy paths                                      */
/* ---------------------------------------------------------------- */

test("a first-try success is returned without any wait", async () => {
  const fetch = scriptedFetch([ok("hello")]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, { fetch, sleep });

  assert.equal(res.status, 200);
  assert.equal(await res.text(), "hello");
  assert.equal(fetch.calls.length, 1);
  assert.deepEqual(sleep.waits, []);
});

test("a transient status is retried until it succeeds", async () => {
  const fetch = scriptedFetch([status(503), status(502), ok("recovered")]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, {
    fetch,
    sleep,
    baseDelay: 100,
    factor: 2,
    jitter: 0,
  });

  assert.equal(await res.text(), "recovered");
  assert.equal(fetch.calls.length, 3);
  assert.deepEqual(sleep.waits, [100, 200]);
});

test("a non-retryable status is handed back untouched, not thrown", async () => {
  const fetch = scriptedFetch([status(404)]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, { fetch, sleep });

  assert.equal(res.status, 404);
  assert.equal(fetch.calls.length, 1);
  assert.deepEqual(sleep.waits, []);
});

test("POST is not retried unless explicitly allowed", async () => {
  const fetch = scriptedFetch([status(503), ok()]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/orders", { method: "POST", body: "{}" }, { fetch, sleep });

  assert.equal(res.status, 503);
  assert.equal(fetch.calls.length, 1, "a POST must never be replayed by default");
});

test("retryNonIdempotent opts a POST into retries", async () => {
  const fetch = scriptedFetch([status(503), ok("created")]);
  const sleep = fakeSleep();
  const res = await retryFetch(
    "/api/orders",
    { method: "POST" },
    { fetch, sleep, retryNonIdempotent: true, jitter: 0 },
  );

  assert.equal(await res.text(), "created");
  assert.equal(fetch.calls.length, 2);
});

test("a network error is retried and can recover", async () => {
  const fetch = scriptedFetch([networkError(), networkError(), ok("fine")]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, { fetch, sleep, jitter: 0, baseDelay: 10 });

  assert.equal(await res.text(), "fine");
  assert.equal(fetch.calls.length, 3);
  assert.deepEqual(sleep.waits, [10, 20]);
});

test("retries: 0 means exactly one attempt", async () => {
  const fetch = scriptedFetch([status(500), ok()]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, { fetch, sleep, retries: 0 });

  assert.equal(res.status, 500);
  assert.equal(fetch.calls.length, 1);
});

/* ---------------------------------------------------------------- */
/* retryFetch — exhaustion and failure reporting                     */
/* ---------------------------------------------------------------- */

test("exhausted network retries throw RetryExhaustedError with the history", async () => {
  const fetch = scriptedFetch([networkError()]);
  const sleep = fakeSleep();

  await assert.rejects(
    () => retryFetch("/api/x", undefined, { fetch, sleep, retries: 2, jitter: 0, baseDelay: 5 }),
    (err) => {
      assert.ok(err instanceof RetryExhaustedError);
      assert.equal(err.attempts.length, 2, "two waits mean two retries, three attempts total");
      assert.deepEqual(
        err.attempts.map((a) => a.delay),
        [5, 10],
      );
      assert.equal(err.cause.message, "fetch failed");
      assert.match(err.message, /GET \/api\/x failed after 3 attempt\(s\)/);
      return true;
    },
  );
  assert.equal(fetch.calls.length, 3);
});

test("exhausted retryable statuses return the last response, not an error", async () => {
  const fetch = scriptedFetch([status(503)]);
  const sleep = fakeSleep();
  const res = await retryFetch("/api/x", undefined, { fetch, sleep, retries: 1, jitter: 0 });

  assert.equal(res.status, 503);
  assert.equal(fetch.calls.length, 2);
});

test("onRetry sees every scheduled wait, with status or error", async () => {
  const seen = [];
  const fetch = scriptedFetch([status(429), networkError(), ok()]);
  const sleep = fakeSleep();

  await retryFetch("/api/x", undefined, {
    fetch,
    sleep,
    jitter: 0,
    baseDelay: 100,
    onRetry: (info) => seen.push(info),
  });

  assert.equal(seen.length, 2);
  assert.deepEqual(
    seen.map((s) => [s.attempt, s.delay, s.status, s.error?.message ?? null]),
    [
      [1, 100, 429, null],
      [2, 200, null, "fetch failed"],
    ],
  );
});

/* ---------------------------------------------------------------- */
/* Retry-After and deadlines                                         */
/* ---------------------------------------------------------------- */

test("Retry-After seconds override the computed backoff", async () => {
  const fetch = scriptedFetch([status(429, { "Retry-After": "2" }), ok()]);
  const sleep = fakeSleep();

  await retryFetch("/api/x", undefined, { fetch, sleep, baseDelay: 10, jitter: 0 });

  assert.deepEqual(sleep.waits, [2000]);
});

test("Retry-After is capped by maxRetryAfterMs", async () => {
  const fetch = scriptedFetch([status(503, { "Retry-After": "3600" }), ok()]);
  const sleep = fakeSleep();

  await retryFetch("/api/x", undefined, { fetch, sleep, maxRetryAfterMs: 5000 });

  assert.deepEqual(sleep.waits, [5000]);
});

test("honorRetryAfter: false ignores the header", async () => {
  const fetch = scriptedFetch([status(429, { "Retry-After": "30" }), ok()]);
  const sleep = fakeSleep();

  await retryFetch("/api/x", undefined, {
    fetch,
    sleep,
    honorRetryAfter: false,
    baseDelay: 50,
    jitter: 0,
  });

  assert.deepEqual(sleep.waits, [50]);
});

test("an unparseable Retry-After falls back to the backoff", async () => {
  const fetch = scriptedFetch([status(429, { "Retry-After": "later" }), ok()]);
  const sleep = fakeSleep();

  await retryFetch("/api/x", undefined, { fetch, sleep, baseDelay: 77, jitter: 0 });

  assert.deepEqual(sleep.waits, [77]);
});

test("a deadline stops the loop instead of waiting past it", async () => {
  let clock = 1000;
  const fetch = scriptedFetch([status(503)]);
  const sleep = fakeSleep();

  const res = await retryFetch("/api/x", undefined, {
    fetch,
    sleep,
    retries: 5,
    baseDelay: 1000,
    factor: 10,
    jitter: 0,
    deadlineMs: 5000,
    now: () => clock,
    onRetry: () => {
      clock += 4000;
    },
  });

  assert.equal(res.status, 503, "the last response is returned, not an error");
  assert.equal(fetch.calls.length, 2, "the 10000ms wait overruns the 5000ms budget");
  assert.deepEqual(sleep.waits, [1000]);
});

test("a deadline aborts network retries with RetryExhaustedError", async () => {
  let clock = 0;
  const waits = [];
  const fetch = scriptedFetch([networkError()]);
  const sleep = async (ms) => {
    waits.push(ms);
    clock += ms;
  };

  await assert.rejects(
    () =>
      retryFetch("/api/x", undefined, {
        fetch,
        sleep,
        retries: 9,
        baseDelay: 100,
        factor: 10,
        jitter: 0,
        deadlineMs: 1000,
        now: () => clock,
      }),
    /ran out of its 1000ms deadline/,
  );
  assert.deepEqual(waits, [100], "the 1000ms wait would overrun the 1000ms budget");
  assert.equal(fetch.calls.length, 2);
});

/* ---------------------------------------------------------------- */
/* Abort, bodies and request plumbing                                */
/* ---------------------------------------------------------------- */

test("an already-aborted signal fails before the first request", async () => {
  const fetch = scriptedFetch([ok()]);
  const controller = new AbortController();
  controller.abort();

  await assert.rejects(
    () => retryFetch("/api/x", { signal: controller.signal }, { fetch, sleep: fakeSleep() }),
    (err) => err.name === "AbortError",
  );
  assert.equal(fetch.calls.length, 0);
});

test("an abort between attempts stops the loop", async () => {
  const controller = new AbortController();
  const fetch = scriptedFetch([status(503), ok()]);
  const sleep = fakeSleep();

  await assert.rejects(
    () =>
      retryFetch("/api/x", { signal: controller.signal }, {
        fetch,
        sleep,
        retries: 3,
        onRetry: () => controller.abort(),
      }),
    (err) => err.name === "AbortError",
  );
  assert.equal(fetch.calls.length, 1);
});

test("the default sleep rejects as soon as the signal aborts", async () => {
  const controller = new AbortController();
  const fetch = scriptedFetch([status(503), ok()]);

  const pending = retryFetch("/api/x", { signal: controller.signal }, {
    fetch,
    retries: 3,
    baseDelay: 5000,
  });
  setTimeout(() => controller.abort(), 10);

  await assert.rejects(pending, (err) => err.name === "AbortError");
});

test("an AbortError thrown by fetch is propagated, never retried", async () => {
  const abortErr = new Error("The operation was aborted");
  abortErr.name = "AbortError";
  const fetch = scriptedFetch([abortErr]);

  await assert.rejects(
    () => retryFetch("/api/x", undefined, { fetch, sleep: fakeSleep(), retries: 3 }),
    (err) => err.name === "AbortError",
  );
  assert.equal(fetch.calls.length, 1);
});

test("the discarded body of an intermediate response is cancelled", async () => {
  const cancelled = [];
  const makeRes = (code) => {
    const res = new Response("payload", { status: code });
    const originalCancel = res.body.cancel.bind(res.body);
    res.body.cancel = (reason) => {
      cancelled.push(code);
      return originalCancel(reason);
    };
    return res;
  };
  const fetch = scriptedFetch([makeRes(503), makeRes(502), ok()]);

  await retryFetch("/api/x", undefined, { fetch, sleep: fakeSleep(), jitter: 0 });

  assert.deepEqual(cancelled, [503, 502], "both retried responses must be released");
});

test("input and init reach fetch unchanged, on every attempt", async () => {
  const init = { method: "GET", headers: { "X-Trace": "abc" } };
  const fetch = scriptedFetch([status(500), ok()]);

  await retryFetch("https://example.test/api", init, { fetch, sleep: fakeSleep() });

  assert.equal(fetch.calls.length, 2);
  for (const call of fetch.calls) {
    assert.equal(call.input, "https://example.test/api");
    assert.equal(call.init, init);
  }
});

test("policy defaults are the documented ones and are frozen", () => {
  assert.equal(DEFAULT_POLICY.retries, 3);
  assert.equal(DEFAULT_POLICY.baseDelay, 300);
  assert.equal(DEFAULT_POLICY.factor, 2);
  assert.equal(DEFAULT_POLICY.honorRetryAfter, true);
  assert.equal(DEFAULT_POLICY.retryNonIdempotent, false);
  assert.ok(Object.isFrozen(DEFAULT_POLICY));
});

test("a negative retry count is rejected", async () => {
  await assert.rejects(
    () => retryFetch("/api/x", undefined, { fetch: scriptedFetch([ok()]), retries: -1 }),
    RangeError,
  );
});

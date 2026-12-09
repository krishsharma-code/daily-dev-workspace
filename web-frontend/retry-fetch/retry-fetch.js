/**
 * retry-fetch — a dependency-free retry policy for `fetch`.
 *
 * Runs unchanged in the browser and in Node (ES module, no globals touched).
 *
 * Why not just call `fetch` in a loop? Because a loop gets the four things that
 * matter wrong:
 *
 *  1. It retries requests that must never be retried. A POST that created an
 *     order will create a second one. Only idempotent methods are retried here
 *     unless you opt in explicitly.
 *  2. It retries statuses that will never recover. A 404 or a 422 is an answer,
 *     not a failure; only transient statuses (408, 425, 429, 5xx) are retried.
 *  3. It ignores `Retry-After`, so a rate-limited server that asked for 30
 *     seconds gets hammered in 200 ms.
 *  4. It keeps sleeping after the caller has aborted, and it leaks the bodies
 *     of the responses it throws away.
 *
 * On top of that the backoff is exponential with jitter (so a hundred clients
 * that failed together do not retry together), there is an optional total
 * deadline, and every wait can be observed through `onRetry`.
 *
 * @example
 * import { retryFetch } from "./retry-fetch.js";
 *
 * const res = await retryFetch("/api/orders", { method: "GET" }, {
 *   retries: 4,
 *   onRetry: ({ attempt, delay, status }) =>
 *     console.warn(`attempt ${attempt} got ${status}, retrying in ${delay}ms`),
 * });
 */

/** Statuses worth another attempt: the request may succeed unchanged later. */
export const RETRYABLE_STATUSES = Object.freeze([408, 425, 429, 500, 502, 503, 504]);

/** Methods that may be replayed without changing the outcome. */
export const IDEMPOTENT_METHODS = Object.freeze(["GET", "HEAD", "OPTIONS", "PUT", "DELETE", "TRACE"]);

/** Defaults for every policy field. Spread over them; never mutated. */
export const DEFAULT_POLICY = Object.freeze({
  retries: 3,
  baseDelay: 300,
  maxDelay: 8000,
  factor: 2,
  jitter: 0.5,
  retryStatuses: RETRYABLE_STATUSES,
  retryNonIdempotent: false,
  honorRetryAfter: true,
  maxRetryAfterMs: 60000,
  deadlineMs: null,
  onRetry: null,
});

/** Thrown when every attempt failed at the network level. */
export class RetryExhaustedError extends Error {
  /**
   * @param {string} message
   * @param {{ attempts: Array<object>, cause?: unknown }} details
   */
  constructor(message, { attempts, cause } = {}) {
    super(message);
    this.name = "RetryExhaustedError";
    /** One record per failed attempt, oldest first. */
    this.attempts = attempts ?? [];
    if (cause !== undefined) this.cause = cause;
  }
}

/* ---------------------------------------------------------------- */
/* Pure helpers — exported because they are the interesting parts   */
/* ---------------------------------------------------------------- */

/**
 * Exponential backoff with proportional jitter.
 *
 * `attempt` is the retry number, 1-based: the wait *after* the first failure is
 * `attempt 1`. The exponential part is `baseDelay * factor ** (attempt - 1)`,
 * capped at `maxDelay`; jitter then subtracts up to `jitter` of that value, so
 * the result is never below `(1 - jitter) * capped`.
 *
 * @param {number} attempt   1 for the first retry.
 * @param {object} [policy]  Any of baseDelay, maxDelay, factor, jitter, random.
 * @returns {number} Delay in whole milliseconds.
 */
export function computeDelay(attempt, policy = {}) {
  const {
    baseDelay = DEFAULT_POLICY.baseDelay,
    maxDelay = DEFAULT_POLICY.maxDelay,
    factor = DEFAULT_POLICY.factor,
    jitter = DEFAULT_POLICY.jitter,
    random = Math.random,
  } = policy;

  if (!Number.isFinite(attempt) || attempt < 1) {
    throw new RangeError("retry-fetch: attempt must be a number >= 1");
  }
  if (!(baseDelay >= 0) || !(maxDelay >= 0)) {
    throw new RangeError("retry-fetch: baseDelay and maxDelay must be >= 0");
  }
  if (!(factor >= 1)) {
    throw new RangeError("retry-fetch: factor must be >= 1");
  }

  const exponential = baseDelay * Math.pow(factor, attempt - 1);
  const capped = Math.min(maxDelay, exponential);
  const ratio = Math.min(1, Math.max(0, jitter));
  const jittered = capped * (1 - ratio * random());
  return Math.max(0, Math.round(jittered));
}

const MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec";
const DAYS = "Mon|Tue|Wed|Thu|Fri|Sat|Sun";
const LONG_DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday";

/* The three date forms RFC 7231 allows in an HTTP header, anchored so that a
 * stray value like "-5" cannot be read as a date by Date.parse. */
const HTTP_DATES = [
  new RegExp(`^(?:${DAYS}), \\d{2} (?:${MONTHS}) \\d{4} \\d{2}:\\d{2}:\\d{2} GMT$`, "i"), // IMF-fixdate
  new RegExp(`^(?:${LONG_DAYS}), \\d{2}-(?:${MONTHS})-\\d{2} \\d{2}:\\d{2}:\\d{2} GMT$`, "i"), // RFC 850
  new RegExp(`^(?:${DAYS}) (?:${MONTHS}) +\\d{1,2} \\d{2}:\\d{2}:\\d{2} \\d{4}$`, "i"), // asctime
];

/**
 * Parse a `Retry-After` header into milliseconds.
 *
 * Accepts both forms the spec allows: delta-seconds (`"120"`, decimals included
 * for tolerance) and an HTTP-date (`"Wed, 09 Dec 2026 15:36:11 GMT"`). A date
 * already in the past yields 0 rather than a negative wait, and anything that
 * is neither form yields null rather than a guess.
 *
 * @param {string | null | undefined} value
 * @param {number} [nowMs] Clock to measure an HTTP-date against.
 * @returns {number | null} Milliseconds, or null when absent or unparseable.
 */
export function parseRetryAfter(value, nowMs = Date.now()) {
  if (typeof value !== "string") return null;
  const raw = value.trim();
  if (raw === "") return null;

  if (/^\d+(?:\.\d+)?$/.test(raw)) return Math.round(Number(raw) * 1000);

  if (!HTTP_DATES.some((pattern) => pattern.test(raw))) return null;
  const when = Date.parse(raw);
  if (Number.isNaN(when)) return null;
  return Math.max(0, when - nowMs);
}

/** True when this status is in the policy's retry set. */
export function isRetryableStatus(status, policy = {}) {
  const statuses = policy.retryStatuses ?? RETRYABLE_STATUSES;
  return statuses instanceof Set ? statuses.has(status) : statuses.includes(status);
}

/** True when the method may be replayed. */
export function isIdempotentMethod(method) {
  return IDEMPOTENT_METHODS.includes(String(method ?? "GET").toUpperCase());
}

/* ---------------------------------------------------------------- */
/* Internals                                                        */
/* ---------------------------------------------------------------- */

function isAbortError(err) {
  return Boolean(err) && (err.name === "AbortError" || err.code === "ABORT_ERR");
}

function throwIfAborted(signal) {
  if (!signal || !signal.aborted) return;
  if (signal.reason instanceof Error) throw signal.reason;
  const err = new Error("retry-fetch: the operation was aborted");
  err.name = "AbortError";
  throw err;
}

/** Real `setTimeout` wait that rejects the moment the signal aborts. */
function defaultSleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      throwIfAborted(signal);
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener?.("abort", onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      try {
        throwIfAborted(signal);
      } catch (err) {
        reject(err);
      }
    }
    signal?.addEventListener?.("abort", onAbort, { once: true });
  });
}

/** Free a body we are deliberately discarding, without masking the retry. */
async function discardBody(response) {
  try {
    await response?.body?.cancel?.();
  } catch {
    /* a body that refuses to cancel is not our problem */
  }
}

/* ---------------------------------------------------------------- */
/* The wrapper                                                      */
/* ---------------------------------------------------------------- */

/**
 * `fetch` with bounded, jittered, abort-aware retries.
 *
 * Returns the first successful `Response`. A response with a *non-retryable*
 * status (a 404, a 422) is returned as-is — it is an answer, not a failure. A
 * retryable status that outlives the retry budget is also returned, so the
 * caller can inspect `status`; only network failures (which have no response
 * at all) throw `RetryExhaustedError`.
 *
 * @param {RequestInfo | URL} input
 * @param {RequestInit} [init]
 * @param {object} [policy] Overrides for DEFAULT_POLICY, plus:
 * @param {Function} [policy.fetch]        Fetch implementation (tests, Node).
 * @param {Function} [policy.sleep]        `(ms, signal) => Promise` wait.
 * @param {Function} [policy.random]       `() => number` in [0, 1).
 * @param {Function} [policy.now]          `() => number` clock in ms.
 * @returns {Promise<Response>}
 */
export async function retryFetch(input, init, policy = {}) {
  const p = { ...DEFAULT_POLICY, ...policy };
  const doFetch = p.fetch ?? globalThis.fetch;
  const sleep = p.sleep ?? defaultSleep;
  const now = p.now ?? Date.now;

  if (typeof doFetch !== "function") {
    throw new TypeError("retry-fetch: no fetch implementation available");
  }
  if (!Number.isFinite(p.retries) || p.retries < 0) {
    throw new RangeError("retry-fetch: retries must be a number >= 0");
  }

  const isRequest = typeof Request !== "undefined" && input instanceof Request;
  const method = String(init?.method ?? (isRequest ? input.method : "GET")).toUpperCase();
  const signal = init?.signal ?? (isRequest ? input.signal : null);

  const replayable = isIdempotentMethod(method) || p.retryNonIdempotent === true;
  const maxRetries = replayable ? Math.floor(p.retries) : 0;
  const startedAt = now();
  const attempts = [];

  for (let attempt = 1; ; attempt += 1) {
    throwIfAborted(signal);

    let response = null;
    let error = null;
    try {
      response = await doFetch(input, init);
    } catch (err) {
      if (isAbortError(err) || signal?.aborted) throw err;
      error = err;
    }

    if (response && response.ok) return response;

    const retryable = error ? true : isRetryableStatus(response.status, p);
    if (!retryable) {
      if (response) return response;
      throw error;
    }

    if (attempt > maxRetries) {
      if (response) return response;
      throw new RetryExhaustedError(
        `retry-fetch: ${method} ${describe(input)} failed after ${attempt} attempt(s): ${error?.message ?? error}`,
        { attempts, cause: error },
      );
    }

    // Pick the wait: Retry-After wins when the server sent one.
    let delay = computeDelay(attempt, p);
    let retryAfterMs = null;
    if (response && p.honorRetryAfter) {
      retryAfterMs = parseRetryAfter(response.headers?.get?.("retry-after"), now());
      if (retryAfterMs !== null) {
        delay = Math.min(retryAfterMs, p.maxRetryAfterMs);
      }
    }

    // Total budget: do not start a wait we know will overrun it.
    if (p.deadlineMs != null && now() - startedAt + delay > p.deadlineMs) {
      if (response) return response;
      throw new RetryExhaustedError(
        `retry-fetch: ${method} ${describe(input)} ran out of its ${p.deadlineMs}ms deadline after ${attempt} attempt(s)`,
        { attempts, cause: error },
      );
    }

    attempts.push({
      attempt,
      delay,
      status: response ? response.status : null,
      error: error ?? null,
      retryAfterMs,
    });

    if (response) await discardBody(response);

    if (typeof p.onRetry === "function") {
      p.onRetry(attempts[attempts.length - 1]);
    }

    await sleep(delay, signal);
  }
}

/** Best-effort short label for a request target, for error messages. */
function describe(input) {
  if (typeof input === "string") return input;
  if (input && typeof input.url === "string") return input.url;
  try {
    return String(input);
  } catch {
    return "<request>";
  }
}

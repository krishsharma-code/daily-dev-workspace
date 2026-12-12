/**
 * debounce-kit — timer-driven call scheduling with no dependencies.
 *
 * Three schedulers, one idea: decide *when* a function runs, not what it does.
 *
 *   debounce(fn, { wait, leading, trailing, maxWait })  one call per quiet period
 *   throttle(fn, { wait, leading, trailing })           at most one call per window
 *   debounceBy(fn, { wait, key })                       one quiet period per key
 *
 * Every scheduler returns a function with `cancel()`, `flush()` and `pending()`,
 * so a pending call can be inspected, forced or dropped. Timers are injectable,
 * which makes the whole thing deterministic under test and usable in workers.
 *
 * @module debounce-kit
 */

/* ------------------------------------------------------------------ */
/* Internals                                                           */
/* ------------------------------------------------------------------ */

/** Resolve the timer set, falling back to the host's globals. */
function resolveTimers(timers) {
  if (timers) {
    const { now, setTimeout: setT, clearTimeout: clearT } = timers;
    if (typeof setT !== "function" || typeof clearT !== "function") {
      throw new TypeError("timers must provide setTimeout and clearTimeout");
    }
    return {
      now: typeof now === "function" ? now : () => Date.now(),
      setTimeout: setT,
      clearTimeout: clearT,
    };
  }
  const g = globalThis;
  return {
    now: () => Date.now(),
    setTimeout: (fn, ms) => g.setTimeout(fn, ms),
    clearTimeout: (id) => g.clearTimeout(id),
  };
}

/** Validate the shared options and return them normalised. */
function readOptions(options, { leading, trailing }, name) {
  if (typeof options !== "object" || options === null) {
    throw new TypeError(`${name}(fn, options): options must be an object`);
  }
  const wait = options.wait ?? 0;
  if (typeof wait !== "number" || !Number.isFinite(wait) || wait < 0) {
    throw new RangeError(`${name}: wait must be a finite number >= 0`);
  }

  const lead = options.leading ?? leading;
  const trail = options.trailing ?? trailing;
  if (typeof lead !== "boolean" || typeof trail !== "boolean") {
    throw new TypeError(`${name}: leading and trailing must be booleans`);
  }
  if (!lead && !trail) {
    throw new TypeError(`${name}: at least one of leading or trailing must be true`);
  }

  const maxWait = options.maxWait ?? null;
  if (maxWait !== null) {
    if (typeof maxWait !== "number" || !Number.isFinite(maxWait) || maxWait < 0) {
      throw new RangeError(`${name}: maxWait must be a finite number >= 0, or null`);
    }
    if (maxWait < wait) {
      throw new RangeError(`${name}: maxWait must be >= wait`);
    }
  }

  const onError = options.onError ?? null;
  if (onError !== null && typeof onError !== "function") {
    throw new TypeError(`${name}: onError must be a function or null`);
  }

  return { wait, leading: lead, trailing: trail, maxWait, onError };
}

/**
 * A scheduler callback runs from a timer, where a thrown error would be an
 * unhandled exception in the host. Hand it to `onError`, or rethrow on a fresh
 * task so the host reports it exactly as it reports an event-listener error.
 */
function reportError(error, onError, timers) {
  if (onError) {
    onError(error);
    return;
  }
  timers.setTimeout(() => {
    throw error;
  }, 0);
}

/* ------------------------------------------------------------------ */
/* debounce                                                            */
/* ------------------------------------------------------------------ */

/**
 * Run `fn` once, `wait` ms after the last call in a burst.
 *
 * @param {Function} fn
 * @param {object} [options]
 * @param {number} [options.wait=0]          quiet period in ms
 * @param {boolean} [options.leading=false]  also run at the start of a burst
 * @param {boolean} [options.trailing=true]  run at the end of a burst
 * @param {number|null} [options.maxWait=null] longest a call may be postponed
 * @param {Function|null} [options.onError=null] receives errors thrown by timer-driven calls
 * @param {object} [options.timers]          { now, setTimeout, clearTimeout }
 * @returns {Function & { cancel: Function, flush: Function, pending: Function }}
 */
export function debounce(fn, options = {}) {
  if (typeof fn !== "function") {
    throw new TypeError("debounce(fn): fn must be a function");
  }
  const { wait, leading, trailing, maxWait, onError } = readOptions(
    options,
    { leading: false, trailing: true },
    "debounce",
  );
  const timers = resolveTimers(options.timers);

  let state = "idle"; // "idle" | "waiting"
  let burstStart = 0;
  let lastArgs = null;
  let trailingPending = false;
  let trailingTimer = null;
  let maxTimer = null;
  let lastResult;

  function clearTimers() {
    if (trailingTimer !== null) timers.clearTimeout(trailingTimer);
    if (maxTimer !== null) timers.clearTimeout(maxTimer);
    trailingTimer = null;
    maxTimer = null;
  }

  function settle() {
    state = "idle";
    trailingPending = false;
    lastArgs = null;
    clearTimers();
  }

  function run(args) {
    lastResult = fn(...args);
    return lastResult;
  }

  function runFromTimer(args) {
    try {
      return run(args);
    } catch (error) {
      reportError(error, onError, timers);
      return undefined;
    }
  }

  function armTrailing() {
    if (trailingTimer !== null) timers.clearTimeout(trailingTimer);
    trailingTimer = timers.setTimeout(onTrailing, wait);
  }

  function onTrailing() {
    trailingTimer = null;
    if (trailing && trailingPending) {
      trailingPending = false;
      runFromTimer(lastArgs);
    }
    settle();
  }

  function armMax(remaining) {
    if (maxTimer !== null) timers.clearTimeout(maxTimer);
    maxTimer = timers.setTimeout(onMax, Math.max(0, remaining));
  }

  function onMax() {
    maxTimer = null;
    if (!trailing) {
      settle();
      return;
    }
    if (trailingPending) {
      trailingPending = false;
      runFromTimer(lastArgs);
    }
    // A call may not wait longer than maxWait, so the next burst starts now and
    // a fresh trailing timer closes this window if no further call arrives.
    burstStart = timers.now();
    if (trailingTimer !== null) timers.clearTimeout(trailingTimer);
    trailingTimer = timers.setTimeout(onTrailing, wait);
  }

  function debounced(...args) {
    const now = timers.now();

    if (state === "idle") {
      state = "waiting";
      burstStart = now;
      lastArgs = args;

      if (leading) {
        trailingPending = false;
        const value = run(args);
        armTrailing();
        if (maxWait !== null) armMax(burstStart + maxWait - now);
        return value;
      }

      trailingPending = true;
      armTrailing();
      if (maxWait !== null) armMax(burstStart + maxWait - now);
      return undefined;
    }

    lastArgs = args;
    trailingPending = true;
    armTrailing();
    if (maxWait !== null && maxTimer === null) {
      armMax(burstStart + maxWait - now);
    }
    return undefined;
  }

  debounced.cancel = () => {
    settle();
  };

  debounced.flush = () => {
    if (state !== "waiting") return undefined;
    try {
      if (trailing && trailingPending) {
        trailingPending = false;
        return run(lastArgs);
      }
      return undefined;
    } finally {
      settle();
    }
  };

  debounced.pending = () => state === "waiting" && trailingPending;

  Object.defineProperty(debounced, "result", {
    get: () => lastResult,
    enumerable: false,
  });

  return debounced;
}

/* ------------------------------------------------------------------ */
/* throttle                                                            */
/* ------------------------------------------------------------------ */

/**
 * Run `fn` at most once per `wait` ms, keeping the latest arguments.
 *
 * Unlike `debounce(fn, { maxWait: wait })` this never lets a call be postponed
 * by more than one window, so calls stay on a fixed cadence.
 *
 * @param {Function} fn
 * @param {object} [options]
 * @param {number} [options.wait=0]
 * @param {boolean} [options.leading=true]
 * @param {boolean} [options.trailing=true]
 * @param {Function|null} [options.onError=null]
 * @param {object} [options.timers]
 * @returns {Function & { cancel: Function, flush: Function, pending: Function }}
 */
export function throttle(fn, options = {}) {
  if (typeof fn !== "function") {
    throw new TypeError("throttle(fn): fn must be a function");
  }
  const { wait, leading, trailing, onError } = readOptions(
    options,
    { leading: true, trailing: true },
    "throttle",
  );
  const timers = resolveTimers(options.timers);

  let nextAllowedAt = -Infinity;
  let timer = null;
  let pendingArgs = null;
  let lastResult;

  function run(args) {
    lastResult = fn(...args);
    return lastResult;
  }

  function arm(delayMs) {
    if (timer !== null) return; // the window ends at a fixed instant
    timer = timers.setTimeout(onTimer, Math.max(0, delayMs));
  }

  function onTimer() {
    timer = null;
    if (trailing && pendingArgs !== null) {
      const args = pendingArgs;
      pendingArgs = null;
      nextAllowedAt = timers.now() + wait;
      try {
        run(args);
      } catch (error) {
        reportError(error, onError, timers);
      }
      return;
    }
    pendingArgs = null;
  }

  function throttled(...args) {
    const now = timers.now();

    if (now >= nextAllowedAt) {
      nextAllowedAt = now + wait;
      pendingArgs = null;
      if (leading) return run(args);
      pendingArgs = args;
      arm(nextAllowedAt - now);
      return undefined;
    }

    pendingArgs = args;
    arm(nextAllowedAt - now);
    return undefined;
  }

  throttled.cancel = () => {
    if (timer !== null) timers.clearTimeout(timer);
    timer = null;
    pendingArgs = null;
    nextAllowedAt = -Infinity;
  };

  throttled.flush = () => {
    if (pendingArgs === null) return undefined;
    const args = pendingArgs;
    pendingArgs = null;
    if (timer !== null) {
      timers.clearTimeout(timer);
      timer = null;
    }
    nextAllowedAt = timers.now() + wait;
    return run(args);
  };

  throttled.pending = () => pendingArgs !== null;

  Object.defineProperty(throttled, "result", {
    get: () => lastResult,
    enumerable: false,
  });

  return throttled;
}

/* ------------------------------------------------------------------ */
/* debounceBy                                                          */
/* ------------------------------------------------------------------ */

/** Default key: the first call argument, stringified. */
const firstArgument = (first) => String(first);

/**
 * One independent debounce channel per key — the usual shape of a form where
 * every field saves itself.
 *
 * @param {Function} fn
 * @param {object} [options] same options as {@link debounce}
 * @param {Function} [options.key=(first) => String(first)] derives the key from the call arguments
 * @returns {Function & {
 *   cancel: Function, flush: Function, pendingKeys: Function, size: Function
 * }}
 */
export function debounceBy(fn, options = {}) {
  if (typeof fn !== "function") {
    throw new TypeError("debounceBy(fn): fn must be a function");
  }
  const { key = firstArgument, ...rest } = options;
  if (typeof key !== "function") {
    throw new TypeError("debounceBy: key must be a function");
  }
  // Validate once, up front, so a bad option fails at creation, not on first use.
  readOptions(rest, { leading: false, trailing: true }, "debounceBy");

  const channels = new Map();

  function channel(keyName) {
    let existing = channels.get(keyName);
    if (!existing) {
      existing = debounce(fn, rest);
      channels.set(keyName, existing);
    }
    return existing;
  }

  function prune() {
    for (const [keyName, debounced] of channels) {
      if (!debounced.pending()) channels.delete(keyName);
    }
  }

  function debouncedBy(...args) {
    const keyName = String(key(...args));
    const debounced = channel(keyName);
    const value = debounced(...args);
    if (!debounced.pending()) channels.delete(keyName);
    return value;
  }

  debouncedBy.cancel = (keyName) => {
    if (keyName === undefined) {
      for (const debounced of channels.values()) debounced.cancel();
      channels.clear();
      return;
    }
    const name = String(keyName);
    const debounced = channels.get(name);
    if (debounced) {
      debounced.cancel();
      channels.delete(name);
    }
  };

  debouncedBy.flush = (keyName) => {
    if (keyName === undefined) {
      const results = [];
      for (const [name, debounced] of channels) {
        if (debounced.pending()) results.push([name, debounced.flush()]);
      }
      channels.clear();
      return results;
    }
    const name = String(keyName);
    const debounced = channels.get(name);
    if (!debounced) return undefined;
    const value = debounced.flush();
    channels.delete(name);
    return value;
  };

  debouncedBy.pendingKeys = () => {
    prune();
    return [...channels.keys()];
  };

  debouncedBy.size = () => {
    prune();
    return channels.size;
  };

  return debouncedBy;
}

import test from "node:test";
import assert from "node:assert/strict";

import { debounce, throttle, debounceBy } from "./debounce-kit.js";

/* ------------------------------------------------------------------ */
/* Test doubles                                                        */
/* ------------------------------------------------------------------ */

/**
 * A deterministic clock: `advance(ms)` runs every timer due inside the window,
 * in due order, with `now()` reading the timer's own instant.
 */
function fakeClock(start = 0) {
  let time = start;
  let seq = 0;
  const queue = new Map();

  return {
    now: () => time,
    setTimeout(fn, ms) {
      const id = ++seq;
      queue.set(id, { at: time + Math.max(0, Number(ms) || 0), fn, id });
      return id;
    },
    clearTimeout(id) {
      queue.delete(id);
    },
    advance(ms) {
      const end = time + ms;
      for (;;) {
        let next = null;
        for (const entry of queue.values()) {
          if (entry.at > end) continue;
          if (!next || entry.at < next.at || (entry.at === next.at && entry.id < next.id)) {
            next = entry;
          }
        }
        if (!next) break;
        queue.delete(next.id);
        time = next.at;
        next.fn();
      }
      time = end;
    },
    pendingTimers: () => queue.size,
  };
}

/** A recorder that returns its arguments joined, so results are assertable. */
function recorder() {
  const calls = [];
  const fn = (...args) => {
    calls.push(args);
    return args.join("|");
  };
  fn.calls = calls;
  return fn;
}

const withClock = (clock) => ({ timers: clock });

/* ------------------------------------------------------------------ */
/* debounce: basics                                                    */
/* ------------------------------------------------------------------ */

test("debounce runs once after the quiet period, with the last arguments", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, ...withClock(clock) });

  debounced("a");
  debounced("b");
  debounced("c");
  assert.equal(fn.calls.length, 0, "nothing runs while the burst is open");

  clock.advance(99);
  assert.equal(fn.calls.length, 0);

  clock.advance(1);
  assert.deepEqual(fn.calls, [["c"]]);
});

test("debounce restarts the timer on every call", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, ...withClock(clock) });

  debounced(1);
  clock.advance(90);
  debounced(2);
  clock.advance(90);
  assert.equal(fn.calls.length, 0, "the second call re-armed the timer");

  clock.advance(10);
  assert.deepEqual(fn.calls, [[2]]);
});

test("debounce handles wait = 0 on the next tick", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 0, ...withClock(clock) });

  debounced("x");
  debounced("y");
  clock.advance(0);
  assert.deepEqual(fn.calls, [["y"]]);
});

test("debounce returns undefined from a postponed call and the value from flush", () => {
  const clock = fakeClock();
  const debounced = debounce((a, b) => a + b, { wait: 50, ...withClock(clock) });

  assert.equal(debounced(1, 2), undefined);
  assert.equal(debounced.flush(), 3);
});

test("debounce().pending() tracks an outstanding call", () => {
  const clock = fakeClock();
  const debounced = debounce(() => "done", { wait: 50, ...withClock(clock) });

  assert.equal(debounced.pending(), false);
  debounced();
  assert.equal(debounced.pending(), true);
  clock.advance(50);
  assert.equal(debounced.pending(), false);
});

test("debounce().cancel() drops the pending call", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, ...withClock(clock) });

  debounced("dropped");
  debounced.cancel();
  clock.advance(1000);
  assert.equal(fn.calls.length, 0);
  assert.equal(debounced.pending(), false);
  assert.equal(clock.pendingTimers(), 0, "cancel clears both timers");
});

test("debounce().flush() runs immediately, once, and clears the timers", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, maxWait: 500, ...withClock(clock) });

  debounced("a");
  debounced("b");
  assert.equal(debounced.flush(), "b");
  assert.deepEqual(fn.calls, [["b"]]);

  clock.advance(1000);
  assert.deepEqual(fn.calls, [["b"]], "no second run from the stale timers");
  assert.equal(debounced.flush(), undefined, "nothing left to flush");
});

/* ------------------------------------------------------------------ */
/* debounce: leading and trailing                                      */
/* ------------------------------------------------------------------ */

test("debounce leading runs at once and does not repeat for a single call", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, leading: true, ...withClock(clock) });

  assert.equal(debounced("first"), "first");
  clock.advance(500);
  assert.deepEqual(fn.calls, [["first"]]);
});

test("debounce leading + trailing runs at both ends of a burst", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, {
    wait: 100,
    leading: true,
    trailing: true,
    ...withClock(clock),
  });

  debounced("a");
  clock.advance(30);
  debounced("b");
  clock.advance(30);
  debounced("c");
  assert.deepEqual(fn.calls, [["a"]], "leading ran for the first call only");

  clock.advance(100);
  assert.deepEqual(fn.calls, [["a"], ["c"]], "trailing ran with the last arguments");
});

test("debounce leading-only swallows calls inside the window", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, {
    wait: 100,
    leading: true,
    trailing: false,
    ...withClock(clock),
  });

  debounced("a");
  clock.advance(20);
  debounced("b");
  clock.advance(20);
  debounced("c");
  clock.advance(1000);
  assert.deepEqual(fn.calls, [["a"]]);

  debounced("d");
  assert.deepEqual(fn.calls, [["a"], ["d"]], "a fresh burst leads again");
});

test("debounce trailing-only never runs inside the burst", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, {
    wait: 100,
    leading: false,
    trailing: true,
    ...withClock(clock),
  });

  debounced("a");
  clock.advance(10);
  debounced("b");
  assert.equal(fn.calls.length, 0);
  clock.advance(100);
  assert.deepEqual(fn.calls, [["b"]]);
});

/* ------------------------------------------------------------------ */
/* debounce: maxWait                                                   */
/* ------------------------------------------------------------------ */

test("debounce maxWait guarantees a run under a continuous burst", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, {
    wait: 100,
    maxWait: 250,
    ...withClock(clock),
  });

  for (const ms of [0, 60, 120, 180, 240]) {
    if (ms) clock.advance(ms - (clock.now() - 0));
    debounced(ms);
  }
  assert.equal(fn.calls.length, 0, "maxWait has not elapsed yet");

  clock.advance(10); // t = 250
  assert.deepEqual(fn.calls, [[240]], "ran at maxWait with the latest arguments");
});

test("debounce maxWait keeps running every maxWait while calls continue", () => {
  const clock = fakeClock();
  const fn = recorder();
  const debounced = debounce(fn, { wait: 100, maxWait: 200, ...withClock(clock) });

  // A call every 50 ms for 500 ms.
  for (let i = 0; i < 10; i += 1) {
    debounced(i);
    clock.advance(50);
  }
  // Calls land at 0,50,...,450; maxWait fires at 200 and 400.
  assert.deepEqual(fn.calls, [[3], [7]], "two maxWait runs, each with recent arguments");

  clock.advance(200);
  assert.deepEqual(fn.calls, [[3], [7], [9]], "the tail is delivered after the burst");
});

/* ------------------------------------------------------------------ */
/* throttle                                                            */
/* ------------------------------------------------------------------ */

test("throttle runs immediately, then at a fixed cadence", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, { wait: 100, ...withClock(clock) });

  for (let i = 0; i < 10; i += 1) {
    throttled(i);
    clock.advance(10);
  }
  assert.deepEqual(
    fn.calls.map((c) => c[0]),
    [0, 9],
    "leading call, then the trailing call with the newest arguments",
  );
});

test("throttle keeps the latest arguments for the trailing run", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, { wait: 100, ...withClock(clock) });

  throttled("a");
  clock.advance(50);
  throttled("b");
  clock.advance(10);
  throttled("c");
  clock.advance(50); // t = 110, window ends at 100
  assert.deepEqual(fn.calls, [["a"], ["c"]]);
});

test("throttle trailing-only defers the first call by one window", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, {
    wait: 100,
    leading: false,
    trailing: true,
    ...withClock(clock),
  });

  throttled("a");
  assert.equal(fn.calls.length, 0);
  clock.advance(100);
  assert.deepEqual(fn.calls, [["a"]]);
});

test("throttle leading-only drops calls inside the window", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, {
    wait: 100,
    leading: true,
    trailing: false,
    ...withClock(clock),
  });

  throttled("a");
  clock.advance(50);
  throttled("b");
  clock.advance(100);
  assert.deepEqual(fn.calls, [["a"]]);
  assert.equal(throttled.pending(), false);
});

test("throttle().flush() releases a waiting call at once", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, { wait: 100, ...withClock(clock) });

  throttled("a");
  clock.advance(50);
  throttled("b");
  assert.equal(throttled.flush(), "b");
  assert.deepEqual(fn.calls, [["a"], ["b"]]);

  clock.advance(1000);
  assert.deepEqual(fn.calls, [["a"], ["b"]], "the flushed timer never fires");
});

test("throttle().cancel() clears the window and reopens it", () => {
  const clock = fakeClock();
  const fn = recorder();
  const throttled = throttle(fn, { wait: 100, ...withClock(clock) });

  throttled("a");
  clock.advance(50);
  throttled("b");
  throttled.cancel();
  assert.equal(throttled.pending(), false);

  clock.advance(1000);
  assert.deepEqual(fn.calls, [["a"]]);

  throttled("c");
  assert.deepEqual(fn.calls, [["a"], ["c"]], "cancel lets the next call lead again");
});

/* ------------------------------------------------------------------ */
/* debounceBy                                                          */
/* ------------------------------------------------------------------ */

test("debounceBy keeps one quiet period per key", () => {
  const clock = fakeClock();
  const fn = recorder();
  const save = debounceBy(fn, { wait: 100, ...withClock(clock) });

  save("title", "h");
  clock.advance(20);
  save("body", "x");
  clock.advance(20);
  save("title", "hello");
  assert.deepEqual(save.pendingKeys().sort(), ["body", "title"]);

  clock.advance(80); // body settled at 120, title still open
  assert.deepEqual(fn.calls, [["body", "x"]]);

  clock.advance(20); // title settled at 140
  assert.deepEqual(fn.calls, [["body", "x"], ["title", "hello"]]);
  assert.deepEqual(save.pendingKeys(), []);
});

test("debounceBy flushes and cancels individual keys", () => {
  const clock = fakeClock();
  const fn = recorder();
  const save = debounceBy(fn, { wait: 100, ...withClock(clock) });

  save("a", 1);
  save("b", 2);
  assert.equal(save.flush("a"), "a|1");
  assert.deepEqual(save.pendingKeys(), ["b"]);

  save.cancel("b");
  clock.advance(1000);
  assert.deepEqual(fn.calls, [["a", 1]]);
  assert.equal(save.size(), 0);
});

test("debounceBy flushes every key at once and supports a custom key function", () => {
  const clock = fakeClock();
  const fn = recorder();
  const save = debounceBy(fn, {
    wait: 100,
    key: (payload) => payload.id,
    ...withClock(clock),
  });

  save({ id: "p1", text: "one" });
  save({ id: "p2", text: "two" });

  const flushed = save.flush();
  assert.deepEqual(flushed.map(([k]) => k).sort(), ["p1", "p2"]);
  assert.equal(fn.calls.length, 2);
  assert.equal(save.size(), 0);
});

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

test("debounce propagates an error thrown by a leading call", () => {
  const clock = fakeClock();
  const debounced = debounce(
    () => {
      throw new Error("boom");
    },
    { wait: 10, leading: true, ...withClock(clock) },
  );
  assert.throws(() => debounced(), /boom/);
  debounced.cancel();
});

test("debounce routes a trailing error to onError and stays usable", () => {
  const clock = fakeClock();
  const seen = [];
  const debounced = debounce(
    (value) => {
      if (value === "bad") throw new Error("boom");
      return value;
    },
    { wait: 10, onError: (error) => seen.push(error.message), ...withClock(clock) },
  );

  debounced("bad");
  clock.advance(10);
  assert.deepEqual(seen, ["boom"]);
  assert.equal(debounced.pending(), false, "the scheduler settled despite the error");

  debounced("good");
  clock.advance(10);
  assert.equal(debounced.result, "good");
});

test("throttle routes a trailing error to onError", () => {
  const clock = fakeClock();
  const seen = [];
  const throttled = throttle(
    (value) => {
      if (value === "bad") throw new Error("boom");
    },
    { wait: 100, onError: (error) => seen.push(error.message), ...withClock(clock) },
  );

  throttled("ok");
  clock.advance(50);
  throttled("bad");
  clock.advance(60);
  assert.deepEqual(seen, ["boom"]);
});

/* ------------------------------------------------------------------ */
/* Options                                                             */
/* ------------------------------------------------------------------ */

test("schedulers reject invalid options at creation time", () => {
  assert.throws(() => debounce("nope"), TypeError);
  assert.throws(() => debounce(() => {}, { wait: -1 }), RangeError);
  assert.throws(() => debounce(() => {}, { wait: Number.NaN }), RangeError);
  assert.throws(
    () => debounce(() => {}, { wait: 10, leading: false, trailing: false }),
    TypeError,
  );
  assert.throws(() => debounce(() => {}, { wait: 100, maxWait: 50 }), RangeError);
  assert.throws(() => throttle(() => {}, { wait: 10, onError: "no" }), TypeError);
  assert.throws(() => debounceBy(() => {}, { wait: 10, key: "no" }), TypeError);
  assert.throws(
    () => debounce(() => {}, { timers: { setTimeout() {} } }),
    TypeError,
  );
});

test("default timers work against the real clock", async () => {
  const seen = [];
  const debounced = debounce((value) => seen.push(value), { wait: 15 });
  debounced("real");
  assert.deepEqual(seen, []);
  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.deepEqual(seen, ["real"]);
});

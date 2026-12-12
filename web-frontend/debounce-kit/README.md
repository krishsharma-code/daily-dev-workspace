# debounce-kit

Timer-driven call scheduling in one dependency-free ES module that runs unchanged
in the browser, in a worker and in Node.

Debouncing looks like five lines until the questions start: *should the first
keystroke run immediately? what if the user never stops typing? how do I force
the pending save when the tab closes? what happens when the save throws?* This
module answers them, and lets you swap the clock so the answers are testable.

```js
import { debounce, throttle, debounceBy } from "./debounce-kit.js";

const search = debounce(runSearch, { wait: 250 });
input.addEventListener("input", (e) => search(e.target.value));
```

## The three schedulers

| Scheduler | Runs when | Typical use |
| --- | --- | --- |
| `debounce(fn, { wait })` | once, `wait` ms after the last call in a burst | search-as-you-type, resize, autosave |
| `throttle(fn, { wait })` | at most once per `wait` window, on a fixed cadence | scroll, drag, pointer move, analytics |
| `debounceBy(fn, { wait, key })` | one quiet period **per key**, independently | multi-field forms, per-chart redraws |

`throttle(fn, { wait })` is not `debounce(fn, { maxWait: wait })`. Debounce's
`maxWait` is a safety valve — it runs at `maxWait` and then waits for the next
quiet period, so the cadence drifts with the input. Throttle keeps the windows
aligned, which is what you want for a progress bar.

## Options

Shared by all three:

| Option | Default | Meaning |
| --- | --- | --- |
| `wait` | `0` | The quiet period or window, in ms. Must be finite and `>= 0`. |
| `onError` | `null` | Receives errors thrown by timer-driven calls instead of letting them surface as uncaught. |

`debounce` / `debounceBy`:

| Option | Default | Meaning |
| --- | --- | --- |
| `leading` | `false` | Also run at the **start** of a burst. |
| `trailing` | `true` | Run at the **end** of a burst. |
| `maxWait` | `null` | Longest any call may be postponed, even mid-burst. Must be `>= wait`. |

`throttle`:

| Option | Default | Meaning |
| --- | --- | --- |
| `leading` | `true` | Run the first call of a window immediately. |
| `trailing` | `true` | Run the newest call at the end of a window. |

`debounceBy`:

| Option | Default | Meaning |
| --- | --- | --- |
| `key` | `(first) => String(first)` | Derives the channel from the call's arguments. Receives the same arguments as `fn`. |
| … | | Every other `debounce` option is passed straight through. |

At least one of `leading` / `trailing` must be `true`, otherwise nothing would
ever run; the constructor throws instead of silently doing nothing.

## Returned handle

Every scheduler returns a function with the same four members:

| Member | Behaviour |
| --- | --- |
| `handle(...args)` | Schedules a call. Returns the result when it ran synchronously (a leading edge), otherwise `undefined`. |
| `handle.cancel()` | Drops the pending call and any timers. The next call starts a fresh burst or window. |
| `handle.flush()` | Runs the pending call **now** with the arguments it was holding, and returns its result. `undefined` when nothing was pending. |
| `handle.pending()` | `true` while a call is outstanding. |

`debounce` and `throttle` also expose a read-only `handle.result` — the value of
the last completed run.

`debounceBy` adds:

| Member | Behaviour |
| --- | --- |
| `handle.flush()` | No key: flushes every key, returning `[[key, result], …]`. With a key: that key's result. |
| `handle.cancel(key?)` | Cancels one channel, or all of them. |
| `handle.pendingKeys()` | The keys with a call outstanding. |
| `handle.size()` | How many channels are still alive. |

Settled channels are pruned — on the next call, or as soon as you ask for
`pendingKeys()` / `size()` — so a long-lived form does not accumulate one closure
per field ever touched.

## Semantics worth knowing

**`maxWait` is measured from the start of the burst.** Ten calls a second with
`{ wait: 500, maxWait: 2000 }` run at `t=2000`, `t=4000`, … and the trailing call
still lands when the typing stops. Add `leading: true` and the burst also runs at
`t=0`.

**Leading + trailing never double-fires for a single call.** One call in a burst
produces one run; the trailing timer only fires for arguments the leading edge
did not already consume.

**Throttle always ends with the newest arguments.** Calls made inside a window
are collapsed to the last one, which runs when the window closes.

**`flush()` is the tab-close escape hatch.** `visibilitychange` →
`save.flush()` commits the pending write instead of losing it.

```js
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") save.flush();
});
```

**Errors.** A leading edge throws to the caller, like any other function. A call
made from a timer cannot throw to anyone, so it goes to `onError`; without an
`onError` it is rethrown on a fresh task, where the host reports it exactly as it
reports an event-listener error. Either way the scheduler settles and stays
usable.

**Injecting the clock.** Pass `timers: { now, setTimeout, clearTimeout }` to run
against a fake clock — that is how the suite tests every boundary without
sleeping.

```js
const clock = fakeClock();                       // your test double
const d = debounce(fn, { wait: 100, timers: clock });
d("a"); clock.advance(100);                      // fn ran once, with "a"
```

## Files

```
debounce-kit/
├── README.md
├── index.html               # live demo: search, scroll and per-field saving
├── package.json
├── debounce-kit.css
├── debounce-kit.js          # the module
└── debounce-kit.test.mjs    # 27 tests, no dependencies
```

## Run it

```sh
node --test        # 27 tests, no dependencies
```

Or open `index.html` in a browser: type in the search box, scroll the inner panel
and edit the three fields to watch keystrokes, scroll events and edits collapse
into far fewer runs.

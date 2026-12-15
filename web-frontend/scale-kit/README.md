# scale-kit

Chart scales in one dependency-free ES module: the arithmetic between data and
pixels, without a charting library.

A scale does three jobs — `map()` a value to a coordinate, `invert()` a
coordinate back to a value, and `ticks()` the round numbers to label. Doing that
by hand is where charts quietly break: `0.1 + 0.2` ends up as an axis label, a
`range([320, 0])` flips the bars upside down, and an empty dataset paints `NaN`
through the whole SVG.

```js
import { linearScale, bandScale, logScale, timeScale } from "./scale-kit.js";

const y = linearScale().domain([0, 960]).range([320, 0]).nice();
y.map(720);        // 89.6   (domain nicened to [0, 1000] first)
y.ticks(5);        // [0, 200, 400, 600, 800, 1000]

const x = bandScale()
  .domain(["Jan", "Feb", "Mar"])
  .range([0, 300])
  .paddingInner(0.2);

x.map("Feb");      // 107.14…
x.bandwidth();     // 85.71…
x.invert(110);     // "Feb"
```

Open `index.html` in a browser for three live charts — bars, a log axis and a
time axis — each drawn entirely from these scales.

## The four scales

| Factory | Maps | Use |
| --- | --- | --- |
| `linearScale()` | number → pixel, straight-line | values, counts, percentages |
| `logScale()` | number → pixel, by ratio | latency, prices over years, anything spanning decades |
| `bandScale()` | category → slot start | bars, columns, grouped series |
| `timeScale()` | `Date` → pixel | timelines, trends over calendar time |

All four are chainable and accept a spec object:

```js
const y = linearScale({ domain: [0, 100], range: [300, 0], clamp: true });
```

## Shared API

| Method | Meaning |
| --- | --- |
| `.domain(value?)` | Get a copy of the domain, or set it. Two numbers, low-high or high-low. |
| `.range(value?)` | Get a copy of the range, or set it. Descending is how y-axes are drawn. |
| `.map(value)` | Value to pixel. |
| `.invert(pixel)` | Pixel back to value. |
| `.clamp(bool?)` | Keep output inside the range, so off-domain data stays in the plot. |
| `.ticks(count?)` | Round axis values across the domain. |
| `.nice(count?)` | Extend the domain outward to tick boundaries. *(linear only)* |

Domain and range getters return copies, so `scale.domain()[0] = 999` cannot
corrupt the scale.

## Ticks

Ticks land on 1, 2 or 5 times a power of ten — the steps a person would pick —
and are cleaned of binary floating-point dust, so an axis says `0.3` and not
`0.30000000000000004`.

```js
tickStep(0, 1, 10);    // 0.1
tickStep(0, 1200, 5);  // 200
tickValues(0, 1, 0.25); // [0, 0.25, 0.5, 0.75, 1]
```

`count` is a target, not a promise: `ticks(4)` over `[0, 100]` returns five
values at a step of 20, because 25 is not a nice step.

For a log axis, `ticks()` returns the powers of the base inside the domain and
`minorTicks()` the 2–9 multiples between them, for base 10:

```js
logScale().domain([10, 1000]).ticks();        // [10, 100, 1000]
logScale().domain([1, 100]).minorTicks().length; // 19
```

## Time ticks

`timeTicks(start, end, unit, step)` and `timeScale().ticks(unit, step)` align to
the UTC calendar: months and years follow the calendar, weeks start on Monday,
days at UTC midnight. Labels therefore do not drift across 28/30/31-day months
or a leap day.

```js
timeTicks(new Date("2024-01-01T00:00:00Z"), new Date("2024-02-01T00:00:00Z"), "week");
// 1, 8, 15, 22, 29 Jan 2024 — every one a Monday
```

Two deliberate limits:

- **Steps of fixed-length units are anchored to the epoch grid, not the window.**
  `"day", 30` gives every thirtieth day counting from 1 January 1970, so the
  first tick can fall before the window start and be skipped. Use `"week"` for
  Monday alignment or `"month"` for calendar alignment.
- **Absurd tick counts throw.** More than 2000 ticks — a second-by-second axis
  over a year — raises a `RangeError` instead of building a million-element
  array.

## Errors instead of silent `NaN`

Every scale validates its input and throws with the offending value in the
message:

| Input | Throws |
| --- | --- |
| `domain(["a", "b"])`, `map(undefined)`, `map(NaN)` | `TypeError` |
| `domain([0, 10, 20])`, `range("0,100")` | `TypeError` |
| `logScale().domain([0, 10])`, `logScale().map(0)` | `RangeError` |
| `logScale().base(1)` | `RangeError` |
| `bandScale().domain(["a", "a"])`, `.map("unknown")` | `RangeError` |
| `paddingInner(1)`, `align(1.5)`, `ticks(0)` | `RangeError` |
| `invert()` on a zero-length range | `RangeError` |

A degenerate domain — `[5, 5]`, a flat series — maps to the middle of the range
rather than dividing by zero.

`bandScale().invert(pixel)` is the one exception to throwing: it returns
`undefined` for a pixel in the padding gap or outside the bands, because a
mouse position is data, not a programming error. `map()` on an unknown category
does throw.

## Edge cases the module handles

- Descending domains and ranges, in any combination.
- A single band, an empty domain, and a zero-length range.
- `round(true)` on a band scale for crisp, whole-pixel bars.
- `align()` to pin a block of bands to the start, centre or end.
- `extent(values)` returning `[undefined, undefined]` for empty input, so an
  empty dataset is testable instead of `[Infinity, -Infinity]`.

## What this module does not do

Formatting. Label text, currency, thousands separators and locale belong to
[`number-kit`](../number-kit/); this module returns numbers and `Date` objects.
Rendering belongs to the caller — the demo writes plain SVG elements.

## Run the tests

```bash
cd web-frontend/scale-kit
npm test        # node --test, 59 tests, no dependencies
```

The suite covers tick maths and its thresholds, reversed domains and ranges,
clamping, inversion round-trips, degenerate input, calendar alignment across a
leap day, and every validation path above.

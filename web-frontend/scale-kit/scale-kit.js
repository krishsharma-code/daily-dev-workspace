/**
 * scale-kit — chart scales in one dependency-free ES module.
 *
 * A scale is the bridge between data and pixels: `map()` turns a value into a
 * coordinate, `invert()` turns a coordinate back into a value, `ticks()` picks
 * readable axis labels. This module provides the four scales that cover almost
 * every chart — linear, logarithmic, band (categorical) and time — plus the tick
 * maths they share.
 *
 *   import { linearScale, bandScale } from "./scale-kit.js";
 *
 *   const y = linearScale().domain([0, 1200]).range([320, 0]).nice();
 *   y.map(750);            // 120
 *   y.ticks(5);            // [0, 300, 600, 900, 1200]
 *
 *   const x = bandScale().domain(["a", "b", "c"]).range([0, 300]);
 *   x.map("b");            // 105
 *   x.bandwidth();         // 90
 *
 * Rules the module holds to:
 *
 * - **Ranges may be inverted.** `range([320, 0])` is the normal way to draw a
 *   y-axis, so every scale accepts descending domains and ranges.
 * - **Bad input throws.** A non-finite value, a two-element domain that is not
 *   two numbers, a log domain reaching zero: each raises a `TypeError` or
 *   `RangeError` with the offending value in the message, instead of silently
 *   painting `NaN` into an SVG path.
 * - **Ticks are clean.** Values land on 1, 2 or 5 times a power of ten, cleaned
 *   of binary-floating-point dust, so `0.1 + 0.2` never appears on an axis.
 * - **No DOM, no globals.** Everything here is arithmetic and `Date`; formatting
 *   labels belongs to `number-kit`, and rendering belongs to the caller.
 *
 * @module scale-kit
 */

/* ------------------------------------------------------------------ */
/* Validation                                                          */
/* ------------------------------------------------------------------ */

/** Render a value for an error message without exploding on cycles. */
function describe(value) {
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "number" || typeof value === "boolean" || value == null) {
    return String(value);
  }
  if (Array.isArray(value)) return `an array of ${value.length}`;
  return typeof value === "object" ? "an object" : String(value);
}

function assertFiniteNumber(value, name) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new TypeError(`${name} must be a finite number, received ${describe(value)}`);
  }
  return value;
}

function assertPositiveCount(count) {
  assertFiniteNumber(count, "count");
  if (count <= 0) {
    throw new RangeError(`count must be greater than 0, received ${count}`);
  }
  return count;
}

function assertPair(value, name) {
  if (!Array.isArray(value) || value.length !== 2) {
    throw new TypeError(`${name} must be an array of exactly two numbers, received ${describe(value)}`);
  }
  assertFiniteNumber(value[0], `${name}[0]`);
  assertFiniteNumber(value[1], `${name}[1]`);
  return [value[0], value[1]];
}

/* ------------------------------------------------------------------ */
/* Shared tick maths                                                   */
/* ------------------------------------------------------------------ */

/** Thresholds between a 1, 2, 5 and 10 step, at the geometric midpoints. */
const SQRT_2 = Math.SQRT2;
const SQRT_10 = Math.sqrt(10);
const SQRT_50 = Math.sqrt(50);

/**
 * Round a value to a precision implied by `step`, removing floating-point dust.
 *
 * `0.1 * 3` is `0.30000000000000004`; an axis should say `0.3`. The precision is
 * derived from the step's own magnitude, so a step of `0.25` keeps two decimals
 * and a step of `1000` stays an integer.
 */
function clean(value, step) {
  if (value === 0) return 0;
  const decimals = Math.max(0, -Math.floor(Math.log10(step)) + 1);
  const factor = Math.pow(10, Math.min(decimals, 320));
  const rounded = Math.round(value * factor) / factor;
  return rounded === 0 ? 0 : rounded; // normalise -0
}

/**
 * Round to 12 significant digits: enough to keep every meaningful digit of a
 * power or a 2–9 multiple, few enough to drop `1.9999999999999998` dust.
 */
function roundSignificant(value) {
  return Number(value.toPrecision(12));
}

/**
 * The nicest step — 1, 2 or 5 times a power of ten — for `count` intervals
 * across a span. This is the choice a human would make when labelling an axis.
 *
 *   tickStep(0, 1, 10)      // 0.1
 *   tickStep(0, 1, 4)       // 0.2
 *   tickStep(0, 1200, 5)    // 500
 */
export function tickStep(start, stop, count = 10) {
  assertFiniteNumber(start, "start");
  assertFiniteNumber(stop, "stop");
  assertPositiveCount(count);

  const span = Math.abs(stop - start);
  if (span === 0) return 0;

  const raw = span / count;
  const power = Math.floor(Math.log10(raw));
  const magnitude = Math.pow(10, power);
  const error = raw / magnitude;

  let factor;
  if (error >= SQRT_50) factor = 10;
  else if (error >= SQRT_10) factor = 5;
  else if (error >= SQRT_2) factor = 2;
  else factor = 1;

  return factor * magnitude;
}

/**
 * Every multiple of `step` inside `[start, stop]`, ascending, cleaned.
 * Returns an empty array for a non-positive step.
 */
export function tickValues(start, stop, step) {
  assertFiniteNumber(start, "start");
  assertFiniteNumber(stop, "stop");
  assertFiniteNumber(step, "step");
  if (!(step > 0)) return [];

  const lo = Math.min(start, stop);
  const hi = Math.max(start, stop);
  const first = Math.round(lo / step);
  const last = Math.round(hi / step);

  const values = [];
  for (let i = first; i <= last; i += 1) {
    const value = clean(i * step, step);
    if (value >= lo && value <= hi) values.push(value);
  }
  return values;
}

/**
 * The smallest and largest finite number in `values`, as `[min, max]`.
 * An accessor may pick the number out of each item. Empty input — or input with
 * no finite numbers — returns `[undefined, undefined]`, so callers can test for
 * an empty dataset instead of guarding against `Infinity` leaking into a domain.
 */
export function extent(values, accessor) {
  if (values == null || typeof values[Symbol.iterator] !== "function") {
    throw new TypeError(`values must be iterable, received ${describe(values)}`);
  }
  if (accessor !== undefined && typeof accessor !== "function") {
    throw new TypeError(`accessor must be a function, received ${describe(accessor)}`);
  }

  let min;
  let max;
  for (const item of values) {
    const value = accessor ? accessor(item) : item;
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    if (min === undefined || value < min) min = value;
    if (max === undefined || value > max) max = value;
  }
  return [min, max];
}

/* ------------------------------------------------------------------ */
/* Linear scale                                                        */
/* ------------------------------------------------------------------ */

/**
 * A linear scale: straight-line interpolation from domain to range.
 *
 * A degenerate domain (`[5, 5]`) maps every value to the middle of the range
 * rather than dividing by zero — a flat series still draws in the centre.
 */
export function linearScale(spec = {}) {
  let domain = [0, 1];
  let range = [0, 1];
  let clamped = false;

  const scale = {
    /** Domain values, low-to-high or high-to-low. */
    domain(next) {
      if (next === undefined) return domain.slice();
      domain = assertPair(next, "domain");
      return scale;
    },

    /** Pixel range, usually ascending for x and descending for y. */
    range(next) {
      if (next === undefined) return range.slice();
      range = assertPair(next, "range");
      return scale;
    },

    /** Clamp output to the range, so off-domain data stays inside the plot. */
    clamp(next) {
      if (next === undefined) return clamped;
      if (typeof next !== "boolean") {
        throw new TypeError(`clamp must be a boolean, received ${describe(next)}`);
      }
      clamped = next;
      return scale;
    },

    /** Data value to pixel. */
    map(value) {
      assertFiniteNumber(value, "value");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (d0 === d1) return (r0 + r1) / 2;

      let t = (value - d0) / (d1 - d0);
      if (clamped) t = Math.min(1, Math.max(0, t));
      return r0 + t * (r1 - r0);
    },

    /** Pixel back to data value. Throws when the range has zero length. */
    invert(pixel) {
      assertFiniteNumber(pixel, "pixel");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (d0 === d1) return d0;
      if (r0 === r1) {
        throw new RangeError("cannot invert a scale whose range has zero length");
      }

      let t = (pixel - r0) / (r1 - r0);
      if (clamped) t = Math.min(1, Math.max(0, t));
      return d0 + t * (d1 - d0);
    },

    /** Round-axis values across the domain, at most `count` intervals. */
    ticks(count = 10) {
      assertPositiveCount(count);
      const [d0, d1] = domain;
      if (d0 === d1) return [d0];
      return tickValues(d0, d1, tickStep(d0, d1, count));
    },

    /** Extend the domain outward to the nearest tick boundaries. */
    nice(count = 10) {
      assertPositiveCount(count);
      const [d0, d1] = domain;
      if (d0 === d1) return scale;

      const step = tickStep(d0, d1, count);
      if (!(step > 0)) return scale;

      const low = clean(Math.floor(Math.min(d0, d1) / step) * step, step);
      const high = clean(Math.ceil(Math.max(d0, d1) / step) * step, step);
      domain = d0 <= d1 ? [low, high] : [high, low];
      return scale;
    },
  };

  if (spec.domain !== undefined) scale.domain(spec.domain);
  if (spec.range !== undefined) scale.range(spec.range);
  if (spec.clamp !== undefined) scale.clamp(spec.clamp);
  return scale;
}

/* ------------------------------------------------------------------ */
/* Logarithmic scale                                                   */
/* ------------------------------------------------------------------ */

/**
 * A logarithmic scale: equal pixel distances for equal ratios, so `1, 10, 100`
 * sit evenly apart. The domain must be strictly positive.
 */
export function logScale(spec = {}) {
  let domain = [1, 10];
  let range = [0, 1];
  let clamped = false;
  let base = 10;

  const validateBase = (next) => {
    assertFiniteNumber(next, "base");
    if (next <= 0 || next === 1) {
      throw new RangeError(`base must be positive and not 1, received ${next}`);
    }
    return next;
  };

  const validateDomain = (next) => {
    const pair = assertPair(next, "domain");
    if (pair[0] <= 0 || pair[1] <= 0) {
      throw new RangeError(`a log domain must be strictly positive, received [${pair[0]}, ${pair[1]}]`);
    }
    return pair;
  };

  const scale = {
    domain(next) {
      if (next === undefined) return domain.slice();
      domain = validateDomain(next);
      return scale;
    },

    range(next) {
      if (next === undefined) return range.slice();
      range = assertPair(next, "range");
      return scale;
    },

    clamp(next) {
      if (next === undefined) return clamped;
      if (typeof next !== "boolean") {
        throw new TypeError(`clamp must be a boolean, received ${describe(next)}`);
      }
      clamped = next;
      return scale;
    },

    /** Logarithm base. 10 by default; 2 gives octave spacing. */
    base(next) {
      if (next === undefined) return base;
      base = validateBase(next);
      return scale;
    },

    map(value) {
      assertFiniteNumber(value, "value");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (value <= 0) {
        throw new RangeError(`cannot map ${value} on a log scale: values must be positive`);
      }

      let t = (Math.log(value) - Math.log(d0)) / (Math.log(d1) - Math.log(d0));
      if (clamped) t = Math.min(1, Math.max(0, t));
      return r0 + t * (r1 - r0);
    },

    invert(pixel) {
      assertFiniteNumber(pixel, "pixel");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (r0 === r1) {
        throw new RangeError("cannot invert a scale whose range has zero length");
      }

      let t = (pixel - r0) / (r1 - r0);
      if (clamped) t = Math.min(1, Math.max(0, t));
      return Math.exp(Math.log(d0) + t * (Math.log(d1) - Math.log(d0)));
    },

    /** Powers of the base inside the domain: 1, 10, 100 … */
    ticks() {
      const [d0, d1] = domain;
      const lo = Math.min(d0, d1);
      const hi = Math.max(d0, d1);
      const first = Math.ceil(Math.log(lo) / Math.log(base) - 1e-9);
      const last = Math.floor(Math.log(hi) / Math.log(base) + 1e-9);

      const values = [];
      for (let k = first; k <= last; k += 1) {
        values.push(roundSignificant(Math.pow(base, k)));
      }
      return values;
    },

    /**
     * The unlabelled ticks between powers, for base-10 axes: 2, 3, … 9 times
     * each power inside the domain. Other bases fall back to the powers.
     */
    minorTicks() {
      if (base !== 10) return scale.ticks();
      const [d0, d1] = domain;
      const lo = Math.min(d0, d1);
      const hi = Math.max(d0, d1);
      const first = Math.floor(Math.log(lo) / Math.log(10) - 1e-9);
      const last = Math.ceil(Math.log(hi) / Math.log(10) + 1e-9);

      const values = [];
      for (let k = first; k <= last; k += 1) {
        const magnitude = Math.pow(10, k);
        for (let m = 1; m <= 9; m += 1) {
          const value = roundSignificant(m * magnitude);
          if (value >= lo && value <= hi) values.push(value);
        }
      }
      return values;
    },
  };

  if (spec.domain !== undefined) scale.domain(spec.domain);
  if (spec.range !== undefined) scale.range(spec.range);
  if (spec.clamp !== undefined) scale.clamp(spec.clamp);
  if (spec.base !== undefined) scale.base(spec.base);
  return scale;
}

/* ------------------------------------------------------------------ */
/* Band scale                                                          */
/* ------------------------------------------------------------------ */

/**
 * A band scale: splits a range into equal slots, one per category, with padding
 * between and around them. Bars, columns and grouped series use it.
 *
 * ```js
 * const x = bandScale().domain(["a", "b", "c"]).range([0, 300]).paddingInner(0.1);
 * x.map("b")        // start of b's slot
 * x.bandwidth()     // width of one slot
 * x.invert(105)     // "b" — the category under that pixel, or undefined in a gap
 * ```
 */
export function bandScale(spec = {}) {
  let domain = [];
  let range = [0, 1];
  let paddingInner = 0;
  let paddingOuter = 0;
  let align = 0.5;
  let rounded = false;

  let step = 0;
  let bandwidth = 0;
  let start = 0;
  const positions = [];
  const index = new Map();

  const validatePadding = (value, name) => {
    assertFiniteNumber(value, name);
    if (value < 0 || value >= 1) {
      throw new RangeError(`${name} must be in [0, 1), received ${value}`);
    }
    return value;
  };

  const layout = () => {
    const [r0, r1] = range;
    const count = domain.length;

    step = count ? (r1 - r0) / Math.max(1, count - paddingInner + paddingOuter * 2) : 0;
    if (rounded) step = Math.floor(step);

    start = r0 + (r1 - r0 - step * (count - paddingInner)) * align;
    bandwidth = step * (1 - paddingInner);
    if (rounded) {
      start = Math.round(start);
      bandwidth = Math.round(bandwidth);
    }

    positions.length = 0;
    index.clear();
    for (let i = 0; i < count; i += 1) {
      positions.push(start + step * i);
      index.set(domain[i], i);
    }
  };

  const scale = {
    /** Categories, in drawing order. Duplicates are rejected. */
    domain(next) {
      if (next === undefined) return domain.slice();
      if (!Array.isArray(next)) {
        throw new TypeError(`band domain must be an array of categories, received ${describe(next)}`);
      }
      const seen = new Set();
      for (const category of next) {
        if (category === undefined || category === null) {
          throw new TypeError("band domain categories cannot be null or undefined");
        }
        if (seen.has(category)) {
          throw new RangeError(`duplicate band category ${describe(category)}`);
        }
        seen.add(category);
      }
      domain = next.slice();
      layout();
      return scale;
    },

    range(next) {
      if (next === undefined) return range.slice();
      range = assertPair(next, "range");
      layout();
      return scale;
    },

    /** Space between bands, as a fraction of the step. 0 packs them together. */
    paddingInner(next) {
      if (next === undefined) return paddingInner;
      paddingInner = validatePadding(next, "paddingInner");
      layout();
      return scale;
    },

    /** Space before the first and after the last band, as a fraction of the step. */
    paddingOuter(next) {
      if (next === undefined) return paddingOuter;
      paddingOuter = validatePadding(next, "paddingOuter");
      layout();
      return scale;
    },

    /** 0 pins bands to the start, 0.5 centres them, 1 pins to the end. */
    align(next) {
      if (next === undefined) return align;
      assertFiniteNumber(next, "align");
      if (next < 0 || next > 1) {
        throw new RangeError(`align must be in [0, 1], received ${next}`);
      }
      align = next;
      layout();
      return scale;
    },

    /** Round step and bandwidth to whole pixels for crisp bars. */
    round(next) {
      if (next === undefined) return rounded;
      if (typeof next !== "boolean") {
        throw new TypeError(`round must be a boolean, received ${describe(next)}`);
      }
      rounded = next;
      layout();
      return scale;
    },

    /** Start pixel of a category's band. Unknown categories throw. */
    map(category) {
      const position = index.get(category);
      if (position === undefined) {
        throw new RangeError(`unknown band category ${describe(category)}`);
      }
      return positions[position];
    },

    /** Width of one band. */
    bandwidth() {
      return bandwidth;
    },

    /** Distance from one band's start to the next. */
    step() {
      return step;
    },

    /** Pixel at which the first band starts. */
    start() {
      return start;
    },

    /** The category covering `pixel`, or `undefined` in a gap or outside. */
    invert(pixel) {
      assertFiniteNumber(pixel, "pixel");
      for (let i = 0; i < positions.length; i += 1) {
        if (pixel >= positions[i] && pixel < positions[i] + bandwidth) return domain[i];
      }
      return undefined;
    },
  };

  if (spec.domain !== undefined) scale.domain(spec.domain);
  if (spec.range !== undefined) scale.range(spec.range);
  if (spec.paddingInner !== undefined) scale.paddingInner(spec.paddingInner);
  if (spec.paddingOuter !== undefined) scale.paddingOuter(spec.paddingOuter);
  if (spec.align !== undefined) scale.align(spec.align);
  if (spec.round !== undefined) scale.round(spec.round);
  return scale;
}

/* ------------------------------------------------------------------ */
/* Time scale                                                          */
/* ------------------------------------------------------------------ */

const UNIT_MS = {
  second: 1000,
  minute: 60 * 1000,
  hour: 60 * 60 * 1000,
  day: 24 * 60 * 60 * 1000,
  week: 7 * 24 * 60 * 60 * 1000,
};

const UNITS = ["second", "minute", "hour", "day", "week", "month", "year"];

/** Epoch day of the first Monday after the epoch (1970-01-05). */
const EPOCH_MONDAY_DAY = 4;

const toEpoch = (value, name) => {
  if (value instanceof Date) {
    const ms = value.getTime();
    if (!Number.isFinite(ms)) throw new RangeError(`${name} is an invalid Date`);
    return ms;
  }
  return assertFiniteNumber(value, name);
};

function assertUnit(unit) {
  if (!UNITS.includes(unit)) {
    throw new RangeError(`unit must be one of ${UNITS.join(", ")}, received ${describe(unit)}`);
  }
  return unit;
}

function assertStep(step) {
  assertFiniteNumber(step, "step");
  if (!Number.isInteger(step) || step < 1) {
    throw new RangeError(`step must be a positive integer, received ${step}`);
  }
  return step;
}

/** The last aligned boundary at or before `t`, in UTC. */
function floorTime(t, unit, step) {
  if (unit === "month") {
    const date = new Date(t);
    const month = Math.floor(date.getUTCMonth() / step) * step;
    return Date.UTC(date.getUTCFullYear(), month, 1);
  }
  if (unit === "year") {
    const date = new Date(t);
    return Date.UTC(Math.floor(date.getUTCFullYear() / step) * step, 0, 1);
  }
  if (unit === "week") {
    const days = Math.floor(t / UNIT_MS.day);
    const span = 7 * step;
    return (EPOCH_MONDAY_DAY + span * Math.floor((days - EPOCH_MONDAY_DAY) / span)) * UNIT_MS.day;
  }
  const size = UNIT_MS[unit] * step;
  return Math.floor(t / size) * size;
}

/** The next aligned boundary after `t`, in UTC. */
function advanceTime(t, unit, step) {
  if (unit === "month") {
    const date = new Date(t);
    return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + step, 1);
  }
  if (unit === "year") {
    const date = new Date(t);
    return Date.UTC(date.getUTCFullYear() + step, 0, 1);
  }
  return t + UNIT_MS[unit] * step;
}

/** Safety valve: a second-by-second axis over a decade is a mistake, not a chart. */
const MAX_TICKS = 2000;

/**
 * Aligned `Date` ticks inside a window: every boundary of `unit` × `step` that
 * falls within `[start, end]`, ascending, in UTC.
 *
 * Alignment is calendar-aware — months and years follow the calendar, weeks
 * start on Monday, days at UTC midnight — so the labels do not drift with the
 * 28/30/31-day months or with DST.
 *
 *   timeTicks(new Date("2024-01-30"), new Date("2024-04-02"), "month")
 *   // 1 Feb, 1 Mar, 1 Apr 2024
 */
export function timeTicks(start, end, unit = "day", step = 1) {
  assertUnit(unit);
  assertStep(step);

  const lo = Math.min(toEpoch(start, "start"), toEpoch(end, "end"));
  const hi = Math.max(toEpoch(start, "start"), toEpoch(end, "end"));

  const ticks = [];
  let cursor = floorTime(lo, unit, step);
  while (cursor <= hi) {
    if (cursor >= lo) {
      if (ticks.length >= MAX_TICKS) {
        throw new RangeError(
          `timeTicks would produce more than ${MAX_TICKS} ticks; use a coarser unit or a larger step`,
        );
      }
      ticks.push(new Date(cursor));
    }
    cursor = advanceTime(cursor, unit, step);
  }
  return ticks;
}

/**
 * A time scale: a linear scale over epoch milliseconds whose domain and values
 * are `Date` objects.
 *
 * ```js
 * const t = timeScale()
 *   .domain([new Date("2024-01-01"), new Date("2024-12-31")])
 *   .range([0, 800]);
 * t.map(new Date("2024-07-01"));       // ~400
 * t.invert(400);                        // a Date
 * t.ticks("month", 1);                  // first of each month
 * ```
 */
export function timeScale(spec = {}) {
  let domain = [0, 1];
  let range = [0, 1];
  let clamped = false;

  const scale = {
    domain(next) {
      if (next === undefined) return domain.map((ms) => new Date(ms));
      if (!Array.isArray(next) || next.length !== 2) {
        throw new TypeError(`domain must be an array of exactly two dates, received ${describe(next)}`);
      }
      domain = [toEpoch(next[0], "domain[0]"), toEpoch(next[1], "domain[1]")];
      return scale;
    },

    range(next) {
      if (next === undefined) return range.slice();
      range = assertPair(next, "range");
      return scale;
    },

    clamp(next) {
      if (next === undefined) return clamped;
      if (typeof next !== "boolean") {
        throw new TypeError(`clamp must be a boolean, received ${describe(next)}`);
      }
      clamped = next;
      return scale;
    },

    /** A `Date` (or epoch milliseconds) to a pixel. */
    map(value) {
      const ms = toEpoch(value, "value");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (d0 === d1) return (r0 + r1) / 2;

      let t = (ms - d0) / (d1 - d0);
      if (clamped) t = Math.min(1, Math.max(0, t));
      return r0 + t * (r1 - r0);
    },

    /** A pixel back to a `Date`. */
    invert(pixel) {
      assertFiniteNumber(pixel, "pixel");
      const [d0, d1] = domain;
      const [r0, r1] = range;
      if (d0 === d1) return new Date(d0);
      if (r0 === r1) {
        throw new RangeError("cannot invert a scale whose range has zero length");
      }

      let t = (pixel - r0) / (r1 - r0);
      if (clamped) t = Math.min(1, Math.max(0, t));
      return new Date(d0 + t * (d1 - d0));
    },

    /** Aligned `Date` ticks across the domain. */
    ticks(unit = "day", step = 1) {
      return timeTicks(domain[0], domain[1], unit, step);
    },
  };

  if (spec.domain !== undefined) scale.domain(spec.domain);
  if (spec.range !== undefined) scale.range(spec.range);
  if (spec.clamp !== undefined) scale.clamp(spec.clamp);
  return scale;
}

export default {
  bandScale,
  extent,
  linearScale,
  logScale,
  tickStep,
  tickValues,
  timeScale,
  timeTicks,
};

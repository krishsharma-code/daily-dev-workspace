import test from "node:test";
import assert from "node:assert/strict";

import {
  bandScale,
  extent,
  linearScale,
  logScale,
  tickStep,
  tickValues,
  timeScale,
  timeTicks,
} from "./scale-kit.js";
import scaleKit from "./scale-kit.js";

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

const closeTo = (actual, expected, tolerance = 1e-9, message = "") => {
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `${message || "value"}: expected ${expected} ± ${tolerance}, got ${actual}`,
  );
};

/** ISO date without the time part, for readable tick assertions. */
const iso = (date) => date.toISOString().slice(0, 10);

const DAY = 24 * 60 * 60 * 1000;

/* ------------------------------------------------------------------ */
/* tickStep / tickValues / extent                                      */
/* ------------------------------------------------------------------ */

test("tickStep picks 1, 2 or 5 times a power of ten", () => {
  assert.equal(tickStep(0, 100, 10), 10);
  assert.equal(tickStep(0, 1, 10), 0.1);
  assert.equal(tickStep(0, 1, 4), 0.2);
  assert.equal(tickStep(0, 1, 3), 0.5);
  assert.equal(tickStep(0, 1200, 5), 200);
  assert.equal(tickStep(0, 1200, 3), 500);
  assert.equal(tickStep(0, 1, 100), 0.01);
  assert.equal(tickStep(-50, 50, 5), 20);
  closeTo(tickStep(0, 0.1, 3), 0.05);
});

test("tickStep is orientation-free and handles a zero span", () => {
  assert.equal(tickStep(100, 0, 10), tickStep(0, 100, 10));
  assert.equal(tickStep(7, 7, 10), 0);
});

test("tickStep rejects a bad count", () => {
  assert.throws(() => tickStep(0, 1, 0), RangeError);
  assert.throws(() => tickStep(0, 1, -2), RangeError);
  assert.throws(() => tickStep(0, 1, NaN), TypeError);
  assert.throws(() => tickStep(0, 1, "10"), TypeError);
  assert.throws(() => tickStep(NaN, 1, 10), TypeError);
});

test("tickValues walks every multiple of the step inside the span", () => {
  assert.deepEqual(tickValues(0, 1, 0.25), [0, 0.25, 0.5, 0.75, 1]);
  assert.deepEqual(tickValues(0, 10, 5), [0, 5, 10]);
  assert.deepEqual(tickValues(10, 0, 5), [0, 5, 10]);
  assert.deepEqual(tickValues(0, 1, 0), []);
});

test("tickValues leaves no binary floating-point dust", () => {
  const values = tickValues(0, 1, 0.1);
  assert.equal(values.length, 11);
  for (const value of values) {
    assert.equal(value, Math.round(value * 10) / 10, `${value} has dust`);
  }
  assert.deepEqual(tickValues(0, 0.3, 0.1), [0, 0.1, 0.2, 0.3]);
  assert.deepEqual(tickValues(0, 1, 0.2), [0, 0.2, 0.4, 0.6, 0.8, 1]);
});

test("tickValues never emits -0", () => {
  const values = tickValues(-1, 1, 0.5);
  assert.ok(values.every((value) => !Object.is(value, -0)));
});

test("extent returns the finite bounds", () => {
  assert.deepEqual(extent([3, 1, 2]), [1, 3]);
  assert.deepEqual(extent([5]), [5, 5]);
  assert.deepEqual(extent([]), [undefined, undefined]);
  assert.deepEqual(extent([NaN, Infinity, -Infinity]), [undefined, undefined]);
  assert.deepEqual(extent([1, NaN, 4, -Infinity]), [1, 4]);
});

test("extent accepts an accessor and works on iterables", () => {
  const rows = [{ n: 4 }, { n: -2 }, { n: 9 }];
  assert.deepEqual(extent(rows, (row) => row.n), [-2, 9]);
  assert.deepEqual(extent(new Set([7, 2, 5])), [2, 7]);
});

test("extent rejects non-iterable input and a non-function accessor", () => {
  assert.throws(() => extent(null), TypeError);
  assert.throws(() => extent(42), TypeError);
  assert.throws(() => extent([1], "n"), TypeError);
});

/* ------------------------------------------------------------------ */
/* Linear scale                                                        */
/* ------------------------------------------------------------------ */

test("linearScale defaults to an identity mapping", () => {
  const scale = linearScale();
  assert.deepEqual(scale.domain(), [0, 1]);
  assert.deepEqual(scale.range(), [0, 1]);
  assert.equal(scale.map(0.25), 0.25);
});

test("linearScale interpolates across domain and range", () => {
  const scale = linearScale().domain([0, 100]).range([0, 500]);
  assert.equal(scale.map(0), 0);
  assert.equal(scale.map(50), 250);
  assert.equal(scale.map(100), 500);
});

test("linearScale supports a descending range for y-axes", () => {
  const y = linearScale().domain([0, 100]).range([320, 0]);
  assert.equal(y.map(0), 320);
  assert.equal(y.map(100), 0);
  assert.equal(y.map(50), 160);
});

test("linearScale supports a descending domain", () => {
  const scale = linearScale().domain([100, 0]).range([0, 500]);
  assert.equal(scale.map(100), 0);
  assert.equal(scale.map(0), 500);
  assert.equal(scale.map(50), 250);
});

test("linearScale clamp keeps off-domain data inside the range", () => {
  const open = linearScale().domain([0, 10]).range([0, 100]);
  assert.equal(open.map(-5), -50);
  assert.equal(open.map(15), 150);
  assert.equal(open.clamp(), false);

  const closed = open.clamp(true);
  assert.equal(closed.clamp(), true);
  assert.equal(closed.map(-5), 0);
  assert.equal(closed.map(15), 100);
  assert.equal(closed.invert(-20), 0);
  assert.equal(closed.invert(400), 10);
});

test("linearScale centres a degenerate domain instead of dividing by zero", () => {
  const scale = linearScale().domain([5, 5]).range([0, 100]);
  assert.equal(scale.map(5), 50);
  assert.equal(scale.map(99), 50);
  assert.equal(scale.invert(50), 5);
});

test("linearScale invert round-trips through map", () => {
  const scale = linearScale().domain([-40, 60]).range([120, 480]);
  for (const value of [-40, -12.5, 0, 37, 60]) {
    closeTo(scale.invert(scale.map(value)), value, 1e-9, `round trip ${value}`);
  }
});

test("linearScale invert refuses a zero-length range", () => {
  const scale = linearScale().domain([0, 10]).range([42, 42]);
  assert.equal(scale.map(3), 42);
  assert.throws(() => scale.invert(42), RangeError);
});

test("linearScale validates its inputs", () => {
  const scale = linearScale();
  assert.throws(() => scale.domain([0, 1, 2]), TypeError);
  assert.throws(() => scale.domain(["a", "b"]), TypeError);
  assert.throws(() => scale.domain([0, NaN]), TypeError);
  assert.throws(() => scale.range(null), TypeError);
  assert.throws(() => scale.map(undefined), TypeError);
  assert.throws(() => scale.map("5"), TypeError);
  assert.throws(() => scale.map(Infinity), TypeError);
  assert.throws(() => scale.clamp("yes"), TypeError);
  assert.throws(() => scale.ticks(0), RangeError);
});

test("linearScale returns copies, so the caller cannot mutate state", () => {
  const scale = linearScale().domain([0, 10]).range([0, 100]);
  scale.domain()[0] = 999;
  scale.range()[1] = 999;
  assert.deepEqual(scale.domain(), [0, 10]);
  assert.deepEqual(scale.range(), [0, 100]);
  assert.equal(scale.map(5), 50);
});

test("linearScale ticks land on round values", () => {
  assert.deepEqual(
    linearScale().domain([0, 1]).range([0, 1]).ticks(10),
    [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1],
  );
  assert.deepEqual(linearScale().domain([0, 1200]).ticks(5), [0, 200, 400, 600, 800, 1000, 1200]);
  // 25 is not a 1-2-5 step, so four intervals become five at a step of 20.
  assert.deepEqual(linearScale().domain([0, 100]).ticks(4), [0, 20, 40, 60, 80, 100]);
  assert.deepEqual(linearScale().domain([-1, 1]).ticks(4), [-1, -0.5, 0, 0.5, 1]);
});

test("linearScale ticks on a degenerate domain return the single value", () => {
  assert.deepEqual(linearScale().domain([7, 7]).ticks(5), [7]);
});

test("linearScale nice extends the domain to tick boundaries", () => {
  const scale = linearScale().domain([3, 97]).nice();
  assert.deepEqual(scale.domain(), [0, 100]);

  assert.deepEqual(linearScale().domain([0.12, 0.98]).nice(5).domain(), [0, 1]);
  assert.deepEqual(linearScale().domain([-7, 3]).nice(5).domain(), [-8, 4]);
});

test("linearScale nice keeps a descending domain descending", () => {
  assert.deepEqual(linearScale().domain([97, 3]).nice().domain(), [100, 0]);
});

test("linearScale nice leaves an already-nice domain alone", () => {
  assert.deepEqual(linearScale().domain([0, 100]).nice().domain(), [0, 100]);
  assert.deepEqual(linearScale().domain([5, 5]).nice().domain(), [5, 5]);
});

test("linearScale accepts a spec object", () => {
  const scale = linearScale({ domain: [0, 10], range: [0, 100], clamp: true });
  assert.deepEqual(scale.domain(), [0, 10]);
  assert.equal(scale.map(20), 100);
});

/* ------------------------------------------------------------------ */
/* Log scale                                                           */
/* ------------------------------------------------------------------ */

test("logScale spaces equal ratios equally", () => {
  const scale = logScale().domain([1, 1000]).range([0, 300]);
  assert.equal(scale.map(1), 0);
  closeTo(scale.map(10), 100, 1e-9, "one decade");
  closeTo(scale.map(100), 200, 1e-9, "two decades");
  assert.equal(scale.map(1000), 300);
  closeTo(scale.map(Math.sqrt(10)), 50, 1e-9);
});

test("logScale honours a custom base", () => {
  const scale = logScale().domain([1, 8]).range([0, 3]).base(2);
  assert.equal(scale.base(), 2);
  assert.equal(scale.map(1), 0);
  assert.equal(scale.map(2), 1);
  assert.equal(scale.map(8), 3);
});

test("logScale supports a descending range and clamp", () => {
  const scale = logScale({ domain: [1, 100], range: [100, 0], clamp: true });
  assert.equal(scale.map(1), 100);
  assert.equal(scale.map(100), 0);
  assert.equal(scale.map(1000), 0);
});

test("logScale invert round-trips", () => {
  const scale = logScale().domain([0.1, 5000]).range([40, 900]);
  for (const value of [0.1, 1, 7.5, 250, 5000]) {
    closeTo(scale.invert(scale.map(value)), value, 1e-6, `round trip ${value}`);
  }
});

test("logScale refuses non-positive domains and values", () => {
  assert.throws(() => logScale().domain([0, 10]), RangeError);
  assert.throws(() => logScale().domain([-1, 10]), RangeError);
  assert.throws(() => logScale().map(0), RangeError);
  assert.throws(() => logScale().map(-3), RangeError);
});

test("logScale validates the base", () => {
  assert.throws(() => logScale().base(1), RangeError);
  assert.throws(() => logScale().base(0), RangeError);
  assert.throws(() => logScale().base(-2), RangeError);
  assert.throws(() => logScale().base("10"), TypeError);
});

test("logScale ticks are the powers inside the domain", () => {
  assert.deepEqual(logScale().domain([1, 1000]).ticks(), [1, 10, 100, 1000]);
  assert.deepEqual(logScale().domain([2, 500]).ticks(), [10, 100]);
  assert.deepEqual(logScale().domain([1, 0.001]).ticks(), [0.001, 0.01, 0.1, 1]);
  assert.deepEqual(logScale().domain([1, 8]).base(2).ticks(), [1, 2, 4, 8]);
});

test("logScale minorTicks fill the decades for base 10", () => {
  const ticks = logScale().domain([1, 100]).minorTicks();
  assert.equal(ticks.length, 19);
  assert.deepEqual(ticks.slice(0, 10), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  assert.deepEqual(ticks.slice(-2), [90, 100]);
});

test("logScale minorTicks fall back to powers for other bases", () => {
  assert.deepEqual(logScale().domain([1, 8]).base(2).minorTicks(), [1, 2, 4, 8]);
});

/* ------------------------------------------------------------------ */
/* Band scale                                                          */
/* ------------------------------------------------------------------ */

test("bandScale splits the range into padded slots", () => {
  const x = bandScale({
    domain: ["a", "b", "c", "d"],
    range: [0, 100],
    paddingInner: 0.1,
    paddingOuter: 0.1,
  });

  closeTo(x.step(), 100 / 4.1, 1e-9, "step");
  closeTo(x.bandwidth(), (100 / 4.1) * 0.9, 1e-9, "bandwidth");
  closeTo(x.start(), (100 - (100 / 4.1) * 3.9) / 2, 1e-9, "start");

  closeTo(x.map("a"), x.start(), 1e-9);
  closeTo(x.map("d"), x.start() + 3 * x.step(), 1e-9);

  // Outer padding plus the last band must land on the end of the range.
  closeTo(x.map("d") + x.bandwidth() + x.start(), 100, 1e-9);
});

test("bandScale with no padding packs bands edge to edge", () => {
  const x = bandScale({ domain: ["a", "b", "c", "d"], range: [0, 100] });
  assert.equal(x.step(), 25);
  assert.equal(x.bandwidth(), 25);
  assert.equal(x.start(), 0);
  assert.deepEqual(["a", "b", "c", "d"].map((c) => x.map(c)), [0, 25, 50, 75]);
});

test("bandScale handles a single category", () => {
  const x = bandScale({ domain: ["only"], range: [0, 100], paddingInner: 0.1, paddingOuter: 0.1 });
  closeTo(x.step(), 100 / 1.1, 1e-9, "step");
  closeTo(x.bandwidth(), (100 / 1.1) * 0.9, 1e-9, "bandwidth");
  closeTo(x.map("only"), (100 - (100 / 1.1) * 0.9) / 2, 1e-9, "start");
});

test("bandScale round snaps step, bandwidth and start to whole pixels", () => {
  const x = bandScale({
    domain: ["a", "b", "c", "d"],
    range: [0, 100],
    paddingInner: 0.1,
    paddingOuter: 0.1,
    round: true,
  });
  assert.equal(x.step(), 24);
  assert.equal(x.bandwidth(), 22);
  assert.equal(x.start(), 3);
  assert.deepEqual(["a", "b", "c", "d"].map((c) => x.map(c)), [3, 27, 51, 75]);
});

test("bandScale align moves the block of bands", () => {
  const domain = ["a", "b", "c", "d"];
  const atStart = bandScale({ domain, range: [0, 100], paddingOuter: 0.5, align: 0 });
  const atEnd = bandScale({ domain, range: [0, 100], paddingOuter: 0.5, align: 1 });
  assert.equal(atStart.start(), 0);
  closeTo(atEnd.map("d") + atEnd.bandwidth(), 100, 1e-9);
});

test("bandScale invert finds the category under a pixel", () => {
  const x = bandScale({ domain: ["a", "b", "c"], range: [0, 300] });
  assert.equal(x.invert(0), "a");
  assert.equal(x.invert(99), "a");
  assert.equal(x.invert(100), "b");
  assert.equal(x.invert(299), "c");
  assert.equal(x.invert(-1), undefined);
  assert.equal(x.invert(300), undefined);
});

test("bandScale invert returns undefined in the gaps between bands", () => {
  const x = bandScale({ domain: ["a", "b"], range: [0, 200], paddingInner: 0.5 });
  closeTo(x.bandwidth(), (200 / 1.5) * 0.5, 1e-9, "bandwidth");
  assert.equal(x.invert(10), "a");
  assert.equal(x.invert(100), undefined);
  assert.equal(x.invert(150), "b");
});

test("bandScale rejects unknown categories and duplicate domains", () => {
  const x = bandScale({ domain: ["a", "b"], range: [0, 100] });
  assert.throws(() => x.map("z"), RangeError);
  assert.throws(() => x.map(undefined), RangeError);
  assert.throws(() => x.domain(["a", "a"]), RangeError);
  assert.throws(() => x.domain([null]), TypeError);
  assert.throws(() => x.domain("a"), TypeError);
});

test("bandScale validates padding and align", () => {
  const x = bandScale({ domain: ["a"], range: [0, 10] });
  assert.throws(() => x.paddingInner(1), RangeError);
  assert.throws(() => x.paddingInner(-0.1), RangeError);
  assert.throws(() => x.paddingOuter(2), RangeError);
  assert.throws(() => x.align(1.5), RangeError);
  assert.throws(() => x.align(-0.5), RangeError);
  assert.throws(() => x.round("yes"), TypeError);
  assert.throws(() => x.range([0]), TypeError);
});

test("bandScale re-lays out when the range or padding changes", () => {
  const x = bandScale({ domain: ["a", "b"], range: [0, 100] });
  assert.equal(x.bandwidth(), 50);
  x.range([0, 400]).paddingInner(0.5);
  assert.equal(x.step(), 400 / 1.5);
  assert.equal(x.bandwidth(), (400 / 1.5) * 0.5);
  assert.equal(x.map("b"), x.start() + x.step());
});

test("bandScale with an empty domain has no geometry", () => {
  const x = bandScale({ domain: [], range: [0, 100] });
  assert.equal(x.step(), 0);
  assert.equal(x.bandwidth(), 0);
  assert.deepEqual(x.domain(), []);
  assert.equal(x.invert(50), undefined);
});

/* ------------------------------------------------------------------ */
/* Time scale and time ticks                                           */
/* ------------------------------------------------------------------ */

test("timeScale maps dates to pixels and back", () => {
  const t = timeScale({
    domain: [new Date("2024-01-01T00:00:00Z"), new Date("2024-01-11T00:00:00Z")],
    range: [0, 100],
  });
  assert.equal(t.map(new Date("2024-01-01T00:00:00Z")), 0);
  assert.equal(t.map(new Date("2024-01-11T00:00:00Z")), 100);
  closeTo(t.map(new Date("2024-01-06T00:00:00Z")), 50, 1e-9);
  assert.equal(iso(t.invert(50)), "2024-01-06");
});

test("timeScale accepts epoch milliseconds and clamps", () => {
  const t = timeScale({
    domain: [0, 10 * DAY],
    range: [0, 100],
    clamp: true,
  });
  assert.equal(t.map(-DAY), 0);
  assert.equal(t.map(20 * DAY), 100);
  assert.equal(t.map(5 * DAY), 50);
  assert.equal(iso(t.invert(50)), "1970-01-06");
});

test("timeScale domain returns Date copies", () => {
  const t = timeScale({ domain: [new Date("2024-03-01T00:00:00Z"), new Date("2024-03-05T00:00:00Z")] });
  const domain = t.domain();
  assert.ok(domain[0] instanceof Date);
  domain[0].setUTCFullYear(1999);
  assert.equal(iso(t.domain()[0]), "2024-03-01");
});

test("timeScale validates dates and ranges", () => {
  const t = timeScale();
  assert.throws(() => t.domain([new Date("nope"), new Date()]), RangeError);
  assert.throws(() => t.domain([1]), TypeError);
  assert.throws(() => t.map("2024-01-01"), TypeError);
  assert.throws(() => t.invert(NaN), TypeError);
  assert.throws(() => timeScale({ domain: [0, 10], range: [5, 5] }).invert(5), RangeError);
});

test("timeScale centres a degenerate domain", () => {
  const t = timeScale({ domain: [DAY, DAY], range: [0, 100] });
  assert.equal(t.map(DAY), 50);
  assert.equal(iso(t.invert(50)), "1970-01-02");
});

test("timeScale ticks align to calendar boundaries", () => {
  const t = timeScale({
    domain: [new Date("2024-01-30T00:00:00Z"), new Date("2024-04-02T00:00:00Z")],
    range: [0, 100],
  });
  assert.deepEqual(t.ticks("month").map(iso), ["2024-02-01", "2024-03-01", "2024-04-01"]);
  assert.deepEqual(t.ticks("week").map(iso), [
    "2024-02-05",
    "2024-02-12",
    "2024-02-19",
    "2024-02-26",
    "2024-03-04",
    "2024-03-11",
    "2024-03-18",
    "2024-03-25",
    "2024-04-01",
  ]);
});

test("timeTicks floors to the unit before the window starts", () => {
  assert.deepEqual(
    timeTicks(new Date("2024-01-01T05:30:00Z"), new Date("2024-01-01T09:30:00Z"), "hour", 2).map(
      (d) => d.toISOString(),
    ),
    ["2024-01-01T06:00:00.000Z", "2024-01-01T08:00:00.000Z"],
  );
  assert.deepEqual(
    timeTicks(new Date("2024-01-01T00:00:00Z"), new Date("2024-01-04T00:00:00Z"), "day").map(iso),
    ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"],
  );
});

test("timeTicks aligns weeks to Monday", () => {
  const ticks = timeTicks(new Date("2024-01-01T00:00:00Z"), new Date("2024-02-01T00:00:00Z"), "week");
  assert.deepEqual(ticks.map(iso), ["2024-01-01", "2024-01-08", "2024-01-15", "2024-01-22", "2024-01-29"]);
  for (const tick of ticks) assert.equal(tick.getUTCDay(), 1);
});

test("timeTicks handles month and year steps", () => {
  assert.deepEqual(
    timeTicks(new Date("2024-01-01T00:00:00Z"), new Date("2024-12-31T00:00:00Z"), "month", 3).map(iso),
    ["2024-01-01", "2024-04-01", "2024-07-01", "2024-10-01"],
  );
  assert.deepEqual(
    timeTicks(new Date("2020-06-15T00:00:00Z"), new Date("2024-03-01T00:00:00Z"), "year").map(iso),
    ["2021-01-01", "2022-01-01", "2023-01-01", "2024-01-01"],
  );
});

test("timeTicks crosses a leap day without drift", () => {
  const ticks = timeTicks(new Date("2024-02-27T00:00:00Z"), new Date("2024-03-02T00:00:00Z"), "day");
  assert.deepEqual(ticks.map(iso), ["2024-02-27", "2024-02-28", "2024-02-29", "2024-03-01", "2024-03-02"]);
});

test("timeTicks accepts a reversed window", () => {
  const ticks = timeTicks(new Date("2024-01-03T00:00:00Z"), new Date("2024-01-01T00:00:00Z"), "day");
  assert.deepEqual(ticks.map(iso), ["2024-01-01", "2024-01-02", "2024-01-03"]);
});

test("timeTicks validates its arguments", () => {
  assert.throws(() => timeTicks(new Date(), new Date(), "fortnight"), RangeError);
  assert.throws(() => timeTicks(new Date(), new Date(), "day", 0), RangeError);
  assert.throws(() => timeTicks(new Date(), new Date(), "day", 1.5), RangeError);
  assert.throws(() => timeTicks(new Date("nope"), new Date(), "day"), RangeError);
});

test("timeTicks refuses to generate an absurd number of ticks", () => {
  assert.throws(
    () => timeTicks(new Date("2000-01-01T00:00:00Z"), new Date("2001-01-01T00:00:00Z"), "second"),
    RangeError,
  );
});

/* ------------------------------------------------------------------ */
/* Module surface                                                      */
/* ------------------------------------------------------------------ */

test("the default export exposes every factory", () => {
  assert.equal(scaleKit.linearScale, linearScale);
  assert.equal(scaleKit.logScale, logScale);
  assert.equal(scaleKit.bandScale, bandScale);
  assert.equal(scaleKit.timeScale, timeScale);
  assert.equal(scaleKit.timeTicks, timeTicks);
  assert.equal(scaleKit.tickStep, tickStep);
  assert.equal(scaleKit.tickValues, tickValues);
  assert.equal(scaleKit.extent, extent);
});

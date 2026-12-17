import test from "node:test";
import assert from "node:assert/strict";

import {
  tokenizePath,
  parsePath,
  toPathString,
  normalizePath,
  flattenPath,
  pathLength,
  pointAtLength,
  pathBoundingBox,
  pathArea,
  transformPath,
} from "./svg-path-kit.js";

const close = (actual, expected, epsilon = 1e-6, message) => {
  assert.ok(
    Math.abs(actual - expected) <= epsilon,
    message ?? `expected ${actual} to be within ${epsilon} of ${expected}`,
  );
};

/* ---------------------------------------------------------------- */
/* tokenizer                                                         */
/* ---------------------------------------------------------------- */

test("tokenizePath splits commands and numbers, including exponents", () => {
  const tokens = tokenizePath("M1 2L3-4");
  assert.deepEqual(tokens.map((t) => t.value), ["M", 1, 2, "L", 3, -4]);

  const exp = tokenizePath("M1e2,-3.5.5");
  assert.deepEqual(exp.map((t) => t.value), ["M", 100, -3.5, 0.5]);
});

test("tokenizePath rejects a non-string", () => {
  assert.throws(() => tokenizePath(null), TypeError);
  assert.throws(() => tokenizePath(42), TypeError);
});

test("tokenizePath reports the offending character", () => {
  assert.throws(() => tokenizePath("M0 0 X1 1"), /unexpected character "X" at index 5/);
});

/* ---------------------------------------------------------------- */
/* parsing                                                           */
/* ---------------------------------------------------------------- */

test("parsePath resolves relative commands to absolute", () => {
  const segments = parsePath("M10 10 l5 0 l0 5");
  assert.deepEqual(segments, [
    { type: "M", x: 10, y: 10 },
    { type: "L", x: 15, y: 10 },
    { type: "L", x: 15, y: 15 },
  ]);
});

test("parsePath expands H and V to L", () => {
  assert.deepEqual(parsePath("M0 0 H10 V10 h-10 v-10"), [
    { type: "M", x: 0, y: 0 },
    { type: "L", x: 10, y: 0 },
    { type: "L", x: 10, y: 10 },
    { type: "L", x: 0, y: 10 },
    { type: "L", x: 0, y: 0 },
  ]);
});

test("extra coordinate pairs after M are implicit linetos", () => {
  assert.deepEqual(parsePath("M0 0 10 0 10 10"), [
    { type: "M", x: 0, y: 0 },
    { type: "L", x: 10, y: 0 },
    { type: "L", x: 10, y: 10 },
  ]);
});

test("repeated parameter sets repeat the command", () => {
  const segments = parsePath("M0 0 L1 1 2 2 3 3");
  assert.equal(segments.length, 4);
  assert.deepEqual(segments[3], { type: "L", x: 3, y: 3 });
});

test("S reflects the previous cubic control point", () => {
  const segments = parsePath("M0 0 C1 0 2 0 3 0 S5 0 6 0");
  // The reflected control is (3,0)+(3,0)-(2,0) = (4,0).
  assert.deepEqual(segments[2], { type: "C", x1: 4, y1: 0, x2: 5, y2: 0, x: 6, y: 0 });
});

test("S without a preceding cubic uses the current point as control", () => {
  const segments = parsePath("M0 0 L1 1 S3 3 4 4");
  assert.deepEqual(segments[2], { type: "C", x1: 1, y1: 1, x2: 3, y2: 3, x: 4, y: 4 });
});

test("T reflects the previous quadratic control point", () => {
  const segments = parsePath("M0 0 Q1 2 2 0 T4 0");
  // Reflected control is (2,0)+(2,0)-(1,2) = (3,-2).
  assert.deepEqual(segments[2], { type: "Q", x1: 3, y1: -2, x: 4, y: 0 });
});

test("arc flags are read as booleans", () => {
  const [move, arc] = parsePath("M0 0 A10 20 45 1 0 30 40");
  assert.deepEqual(move, { type: "M", x: 0, y: 0 });
  assert.deepEqual(arc, {
    type: "A",
    rx: 10,
    ry: 20,
    rotation: 45,
    largeArc: true,
    sweep: false,
    x: 30,
    y: 40,
  });
});

test("Z resets the current point to the subpath start", () => {
  const segments = parsePath("M5 5 L10 5 Z l1 1");
  assert.deepEqual(segments[2], { type: "Z" });
  assert.deepEqual(segments[3], { type: "L", x: 6, y: 6 });
});

test("parsePath rejects too few parameters", () => {
  assert.throws(() => parsePath("M0 0 L5"), /expects 2 number/);
});

test("parsePath rejects a path that starts with a number", () => {
  assert.throws(() => parsePath("10 10 L20 20"), /must begin with a command/);
});

/* ---------------------------------------------------------------- */
/* serialising                                                       */
/* ---------------------------------------------------------------- */

test("normalizePath absolutises and rounds", () => {
  assert.equal(normalizePath("m10.12345 10 l5 0"), "M10.123 10 L15.123 10");
});

test("toPathString drops trailing zeros and negative zero", () => {
  assert.equal(toPathString(parsePath("M0.0 0.500 L-0 -0")), "M0 0.5 L0 0");
});

test("round-trip through parse and stringify is stable", () => {
  const d = "M0 0 C1 2 3 4 5 6 Q7 8 9 10 A5 5 0 1 1 15 10 Z";
  assert.equal(normalizePath(normalizePath(d)), normalizePath(d));
});

test("toPathString rejects unknown segment types", () => {
  assert.throws(() => toPathString([{ type: "X" }]), /unknown segment type/);
});

/* ---------------------------------------------------------------- */
/* flattening                                                        */
/* ---------------------------------------------------------------- */

test("flattenPath keeps a straight line at two points", () => {
  const [sub] = flattenPath("M0 0 L100 0");
  assert.equal(sub.points.length, 2);
  assert.equal(sub.closed, false);
  assert.deepEqual(sub.points[1], { x: 100, y: 0 });
});

test("flattenPath marks closed subpaths", () => {
  const [sub] = flattenPath("M0 0 L10 0 L10 10 Z");
  assert.equal(sub.closed, true);
  assert.equal(sub.points.length, 3);
});

test("flattenPath returns one entry per subpath", () => {
  const subpaths = flattenPath("M0 0 L1 0 M5 5 L6 5");
  assert.equal(subpaths.length, 2);
  assert.deepEqual(subpaths[1].points[0], { x: 5, y: 5 });
});

test("flattenPath subdivides curves more finely as tolerance tightens", () => {
  const coarse = flattenPath("M0 0 C0 100 100 100 100 0", { tolerance: 10 })[0].points.length;
  const fine = flattenPath("M0 0 C0 100 100 100 100 0", { tolerance: 0.01 })[0].points.length;
  assert.ok(fine > coarse, `expected ${fine} > ${coarse}`);
});

test("flattenPath rejects a non-positive tolerance", () => {
  assert.throws(() => flattenPath("M0 0 L1 1", { tolerance: 0 }), RangeError);
});

test("flattened curve stays on the curve", () => {
  // A quadratic from (0,0) to (10,0) with control (5,10) peaks at y = 5.
  const [sub] = flattenPath("M0 0 Q5 10 10 0", { tolerance: 0.01 });
  const peak = Math.max(...sub.points.map((p) => p.y));
  close(peak, 5, 0.01);
});

/* ---------------------------------------------------------------- */
/* length                                                            */
/* ---------------------------------------------------------------- */

test("pathLength measures straight segments", () => {
  close(pathLength("M0 0 L3 4"), 5);
});

test("pathLength closes a Z subpath", () => {
  close(pathLength("M0 0 L10 0 L10 10 Z"), 10 + 10 + Math.hypot(10, 10));
});

test("pathLength sums multiple subpaths", () => {
  close(pathLength("M0 0 L10 0 M0 0 L0 10"), 20);
});

test("pathLength approximates a circle closely", () => {
  const r = 50;
  const length = pathLength(`M0 ${-r} A${r} ${r} 0 1 1 0 ${r} A${r} ${r} 0 1 1 0 ${-r}`, {
    tolerance: 0.01,
  });
  close(length, 2 * Math.PI * r, 0.05);
});

test("pathLength of a degenerate path is zero", () => {
  close(pathLength("M5 5"), 0);
});

/* ---------------------------------------------------------------- */
/* point at length                                                   */
/* ---------------------------------------------------------------- */

test("pointAtLength returns the midpoint of a straight line", () => {
  const p = pointAtLength("M0 0 L10 0", 5);
  close(p.x, 5);
  close(p.y, 0);
  close(p.angle, 0);
});

test("pointAtLength reports the tangent angle", () => {
  const p = pointAtLength("M0 0 L0 10", 5);
  close(p.angle, Math.PI / 2);
});

test("pointAtLength clamps past the end", () => {
  const p = pointAtLength("M0 0 L10 0", 999);
  close(p.x, 10);
  close(p.distance, 10);
});

test("pointAtLength clamps before the start", () => {
  const p = pointAtLength("M2 3 L10 3", -5);
  close(p.x, 2);
  close(p.y, 3);
  close(p.distance, 0);
});

test("pointAtLength walks across subpaths in order", () => {
  const p = pointAtLength("M0 0 L10 0 M0 10 L10 10", 15);
  close(p.x, 5);
  close(p.y, 10);
});

/* ---------------------------------------------------------------- */
/* bounds and area                                                   */
/* ---------------------------------------------------------------- */

test("pathBoundingBox wraps a square", () => {
  assert.deepEqual(pathBoundingBox("M10 20 L30 20 L30 50 L10 50 Z"), {
    x: 10,
    y: 20,
    width: 20,
    height: 30,
  });
});

test("pathBoundingBox includes curve extrema beyond the endpoints", () => {
  const box = pathBoundingBox("M0 0 Q5 10 10 0", { tolerance: 0.01 });
  close(box.y, 0);
  close(box.height, 5, 0.01);
});

test("pathBoundingBox of an empty path is a zero box", () => {
  assert.deepEqual(pathBoundingBox(""), { x: 0, y: 0, width: 0, height: 0 });
});

test("pathArea measures a square", () => {
  close(pathArea("M0 0 L10 0 L10 10 L0 10 Z"), 100, 1e-9);
});

test("pathArea is signed, so a reversed outline is negative", () => {
  close(pathArea("M0 0 L0 10 L10 10 L10 0 Z"), -100, 1e-9);
});

test("pathArea of a circle approaches pi r squared", () => {
  const r = 20;
  const area = Math.abs(
    pathArea(`M0 ${-r} A${r} ${r} 0 1 1 0 ${r} A${r} ${r} 0 1 1 0 ${-r}`, { tolerance: 0.01 }),
  );
  close(area, Math.PI * r * r, 0.5);
});

/* ---------------------------------------------------------------- */
/* transforms                                                        */
/* ---------------------------------------------------------------- */

test("transformPath translates every coordinate", () => {
  assert.equal(transformPath("M1 2 L3 4", [1, 0, 0, 1, 10, 20]), "M11 22 L13 24");
});

test("transformPath scales a cubic's control points too", () => {
  assert.equal(transformPath("M0 0 C1 1 2 2 3 3", [2, 0, 0, 2, 0, 0]), "M0 0 C2 2 4 4 6 6");
});

test("transformPath accepts an object matrix and keeps Z", () => {
  assert.equal(transformPath("M0 0 L4 0 Z", { a: 0.5, d: 0.5 }), "M0 0 L2 0 Z");
});

test("transformPath converts arcs to cubics", () => {
  const d = transformPath("M0 0 A10 10 0 0 1 20 0", [1, 0, 0, 1, 0, 0]);
  assert.match(d, /^M0 0 C/);
  assert.doesNotMatch(d, /A/);
});

test("a translated arc keeps its length", () => {
  const arc = "M0 0 A10 10 0 0 1 20 0";
  const moved = transformPath(arc, [1, 0, 0, 1, 100, -50]);
  close(pathLength(moved, { tolerance: 0.01 }), pathLength(arc, { tolerance: 0.01 }), 0.01);
});

test("a 90 degree rotation maps (1,0) to (0,1)", () => {
  const rotated = transformPath("M0 0 L10 0", [0, 1, -1, 0, 0, 0]);
  assert.equal(rotated, "M0 0 L0 10");
});

test("transformPath rejects a malformed matrix", () => {
  assert.throws(() => transformPath("M0 0", [1, 0, 0]), TypeError);
  assert.throws(() => transformPath("M0 0", null), TypeError);
});

test("transforming by identity returns the normalised path", () => {
  const d = "m1 1 l2 0 q1 1 2 0";
  assert.equal(transformPath(d, [1, 0, 0, 1, 0, 0]), normalizePath(d));
});

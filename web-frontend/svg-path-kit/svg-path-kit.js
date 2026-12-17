/**
 * svg-path-kit — SVG path geometry without a DOM, without getTotalLength(),
 * and without a rendering library.
 *
 *   parsePath(d)            -> absolute, expanded segment list
 *   toPathString(segments)  -> canonical `d` attribute
 *   flattenPath(d, opts)    -> subpaths of points, curves subdivided to a tolerance
 *   pathLength(d, opts)     -> arc length in user units
 *   pointAtLength(d, len)   -> { x, y, angle } a distance along the path
 *   pathBoundingBox(d, opts)-> { x, y, width, height }
 *   pathArea(d, opts)       -> filled area of the subpaths
 *   transformPath(d, m)     -> new `d` with a 2D affine matrix applied
 *
 * Everything is an ES module and runs unchanged in the browser and in Node.
 */

const PARAM_COUNT = { M: 2, L: 2, H: 1, V: 1, C: 6, S: 4, Q: 4, T: 2, A: 7, Z: 0 };

const NUMBER_RE = /^[+-]?(?:\d*\.\d+|\d+\.?)(?:[eE][+-]?\d+)?/;
const COMMAND_RE = /[MmZzLlHhVvCcSsQqTtAa]/;

const DEFAULT_TOLERANCE = 0.25;
const DEFAULT_PRECISION = 3;
const MAX_DEPTH = 18;

/* ------------------------------------------------------------------ */
/* Tokenising and parsing                                              */
/* ------------------------------------------------------------------ */

/**
 * Split path data into command and number tokens.
 * @param {string} d
 * @returns {Array<{type: "command"|"number", value: string|number}>}
 */
export function tokenizePath(d) {
  if (typeof d !== "string") {
    throw new TypeError(`path data must be a string, received ${typeof d}`);
  }
  const tokens = [];
  let i = 0;
  while (i < d.length) {
    const ch = d[i];
    if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r" || ch === "\f" || ch === ",") {
      i += 1;
      continue;
    }
    if (COMMAND_RE.test(ch)) {
      tokens.push({ type: "command", value: ch });
      i += 1;
      continue;
    }
    const match = NUMBER_RE.exec(d.slice(i));
    if (!match) {
      throw new SyntaxError(`unexpected character "${ch}" at index ${i} in path data`);
    }
    tokens.push({ type: "number", value: parseFloat(match[0]) });
    i += match[0].length;
  }
  return tokens;
}

/**
 * Parse path data into absolute segments. Relative commands are resolved,
 * `H`/`V` become `L`, `S`/`T` gain their reflected control point, and a
 * `Z` is kept as a marker that also resets the current point.
 *
 * Segment shapes: {type:"M",x,y} {type:"L",x,y} {type:"Q",x1,y1,x,y}
 * {type:"C",x1,y1,x2,y2,x,y} {type:"A",rx,ry,rotation,largeArc,sweep,x,y}
 * {type:"Z"}
 *
 * @param {string} d
 * @returns {Array<object>}
 */
export function parsePath(d) {
  const tokens = tokenizePath(d);
  const segments = [];

  let i = 0;
  let command = null;
  let cx = 0;
  let cy = 0;
  let startX = 0;
  let startY = 0;
  let lastCubicControl = null;
  let lastQuadControl = null;
  let previous = null;

  while (i < tokens.length) {
    if (tokens[i].type === "command") {
      command = tokens[i].value;
      i += 1;
    } else if (command === null) {
      throw new SyntaxError("path data must begin with a command");
    }

    const upper = command.toUpperCase();
    const relative = command !== upper;
    const count = PARAM_COUNT[upper];
    if (count === undefined) {
      throw new SyntaxError(`unknown command "${command}"`);
    }

    if (upper === "Z") {
      segments.push({ type: "Z" });
      cx = startX;
      cy = startY;
      previous = "Z";
      lastCubicControl = null;
      lastQuadControl = null;
      command = null; // a bare number after Z is invalid
      continue;
    }

    const p = [];
    for (let k = 0; k < count; k += 1) {
      const token = tokens[i];
      if (!token || token.type !== "number") {
        throw new SyntaxError(`command "${command}" expects ${count} number(s) but got ${k}`);
      }
      p.push(token.value);
      i += 1;
    }

    const dx = relative ? cx : 0;
    const dy = relative ? cy : 0;

    switch (upper) {
      case "M": {
        const x = p[0] + dx;
        const y = p[1] + dy;
        segments.push({ type: "M", x, y });
        cx = x;
        cy = y;
        startX = x;
        startY = y;
        lastCubicControl = null;
        lastQuadControl = null;
        // Extra coordinate pairs after a moveto are implicit linetos.
        command = relative ? "l" : "L";
        break;
      }
      case "L":
      case "H":
      case "V": {
        let x;
        let y;
        if (upper === "H") {
          x = p[0] + dx;
          y = cy;
        } else if (upper === "V") {
          x = cx;
          y = p[0] + dy;
        } else {
          x = p[0] + dx;
          y = p[1] + dy;
        }
        segments.push({ type: "L", x, y });
        cx = x;
        cy = y;
        lastCubicControl = null;
        lastQuadControl = null;
        break;
      }
      case "C": {
        const x1 = p[0] + dx;
        const y1 = p[1] + dy;
        const x2 = p[2] + dx;
        const y2 = p[3] + dy;
        const x = p[4] + dx;
        const y = p[5] + dy;
        segments.push({ type: "C", x1, y1, x2, y2, x, y });
        lastCubicControl = { x: x2, y: y2 };
        lastQuadControl = null;
        cx = x;
        cy = y;
        break;
      }
      case "S": {
        const reflect = previous === "C" || previous === "S";
        const x1 = reflect ? 2 * cx - lastCubicControl.x : cx;
        const y1 = reflect ? 2 * cy - lastCubicControl.y : cy;
        const x2 = p[0] + dx;
        const y2 = p[1] + dy;
        const x = p[2] + dx;
        const y = p[3] + dy;
        segments.push({ type: "C", x1, y1, x2, y2, x, y });
        lastCubicControl = { x: x2, y: y2 };
        lastQuadControl = null;
        cx = x;
        cy = y;
        break;
      }
      case "Q": {
        const x1 = p[0] + dx;
        const y1 = p[1] + dy;
        const x = p[2] + dx;
        const y = p[3] + dy;
        segments.push({ type: "Q", x1, y1, x, y });
        lastQuadControl = { x: x1, y: y1 };
        lastCubicControl = null;
        cx = x;
        cy = y;
        break;
      }
      case "T": {
        const reflect = previous === "Q" || previous === "T";
        const x1 = reflect ? 2 * cx - lastQuadControl.x : cx;
        const y1 = reflect ? 2 * cy - lastQuadControl.y : cy;
        const x = p[0] + dx;
        const y = p[1] + dy;
        segments.push({ type: "Q", x1, y1, x, y });
        lastQuadControl = { x: x1, y: y1 };
        lastCubicControl = null;
        cx = x;
        cy = y;
        break;
      }
      case "A": {
        const x = p[5] + dx;
        const y = p[6] + dy;
        segments.push({
          type: "A",
          rx: Math.abs(p[0]),
          ry: Math.abs(p[1]),
          rotation: p[2],
          largeArc: p[3] !== 0,
          sweep: p[4] !== 0,
          x,
          y,
        });
        lastCubicControl = null;
        lastQuadControl = null;
        cx = x;
        cy = y;
        break;
      }
      default:
        throw new SyntaxError(`unknown command "${command}"`);
    }

    previous = upper;
  }

  return segments;
}

/* ------------------------------------------------------------------ */
/* Serialising                                                         */
/* ------------------------------------------------------------------ */

function formatNumber(value, precision) {
  if (!Number.isFinite(value)) {
    throw new TypeError(`cannot serialise non-finite number ${value}`);
  }
  let text = value.toFixed(precision);
  if (text.includes(".")) {
    text = text.replace(/0+$/, "").replace(/\.$/, "");
  }
  return text === "-0" ? "0" : text;
}

/**
 * Serialise absolute segments back to a `d` string.
 * @param {Array<object>} segments output of parsePath (or hand-built)
 * @param {{precision?: number}} [options]
 * @returns {string}
 */
export function toPathString(segments, options = {}) {
  const precision = options.precision ?? DEFAULT_PRECISION;
  const f = (n) => formatNumber(n, precision);
  const parts = [];
  for (const s of segments) {
    switch (s.type) {
      case "M":
        parts.push(`M${f(s.x)} ${f(s.y)}`);
        break;
      case "L":
        parts.push(`L${f(s.x)} ${f(s.y)}`);
        break;
      case "Q":
        parts.push(`Q${f(s.x1)} ${f(s.y1)} ${f(s.x)} ${f(s.y)}`);
        break;
      case "C":
        parts.push(`C${f(s.x1)} ${f(s.y1)} ${f(s.x2)} ${f(s.y2)} ${f(s.x)} ${f(s.y)}`);
        break;
      case "A":
        parts.push(
          `A${f(s.rx)} ${f(s.ry)} ${f(s.rotation)} ${s.largeArc ? 1 : 0} ${s.sweep ? 1 : 0} ${f(s.x)} ${f(s.y)}`,
        );
        break;
      case "Z":
        parts.push("Z");
        break;
      default:
        throw new TypeError(`unknown segment type "${s.type}"`);
    }
  }
  return parts.join(" ");
}

/**
 * Parse and re-serialise: absolute coordinates, expanded shorthands, rounded
 * numbers. Useful for diffing, storage and "normalise before comparing".
 * @param {string} d
 * @param {{precision?: number}} [options]
 * @returns {string}
 */
export function normalizePath(d, options = {}) {
  return toPathString(parsePath(d), options);
}

/* ------------------------------------------------------------------ */
/* Curve subdivision                                                   */
/* ------------------------------------------------------------------ */

function midpoint(a, b) {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
}

function distanceToSegment(p, a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return Math.hypot(p.x - a.x, p.y - a.y);
  let t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2;
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

function flattenCubic(p0, p1, p2, p3, tolerance, out, depth = 0) {
  const flat =
    distanceToSegment(p1, p0, p3) <= tolerance && distanceToSegment(p2, p0, p3) <= tolerance;
  if (depth >= MAX_DEPTH || flat) {
    out.push(p3);
    return;
  }
  const p01 = midpoint(p0, p1);
  const p12 = midpoint(p1, p2);
  const p23 = midpoint(p2, p3);
  const p012 = midpoint(p01, p12);
  const p123 = midpoint(p12, p23);
  const mid = midpoint(p012, p123);
  flattenCubic(p0, p01, p012, mid, tolerance, out, depth + 1);
  flattenCubic(mid, p123, p23, p3, tolerance, out, depth + 1);
}

function quadToCubic(p0, c, p1) {
  return {
    x1: p0.x + (2 / 3) * (c.x - p0.x),
    y1: p0.y + (2 / 3) * (c.y - p0.y),
    x2: p1.x + (2 / 3) * (c.x - p1.x),
    y2: p1.y + (2 / 3) * (c.y - p1.y),
  };
}

/* ------------------------------------------------------------------ */
/* Arcs                                                                */
/* ------------------------------------------------------------------ */

function vectorAngle(ux, uy, vx, vy) {
  const sign = ux * vy - uy * vx < 0 ? -1 : 1;
  const dot = ux * vx + uy * vy;
  const len = Math.hypot(ux, uy) * Math.hypot(vx, vy);
  if (len === 0) return 0;
  let ratio = dot / len;
  ratio = ratio < -1 ? -1 : ratio > 1 ? 1 : ratio;
  return sign * Math.acos(ratio);
}

/**
 * Convert an endpoint-parameterised elliptical arc into cubic Bézier
 * segments (SVG 1.1 implementation notes, F.6). Never more than 90° per
 * segment, so the cubic approximation stays well under 0.03% error.
 *
 * @returns {Array<{x1:number,y1:number,x2:number,y2:number,x:number,y:number}>}
 */
function arcToCubics(x0, y0, rx, ry, rotationDeg, largeArc, sweep, x1, y1) {
  if (rx === 0 || ry === 0) return [];
  const phi = (rotationDeg * Math.PI) / 180;
  const cosPhi = Math.cos(phi);
  const sinPhi = Math.sin(phi);

  const dx2 = (x0 - x1) / 2;
  const dy2 = (y0 - y1) / 2;
  const x1p = cosPhi * dx2 + sinPhi * dy2;
  const y1p = -sinPhi * dx2 + cosPhi * dy2;

  let radiusX = Math.abs(rx);
  let radiusY = Math.abs(ry);
  const lambda = (x1p * x1p) / (radiusX * radiusX) + (y1p * y1p) / (radiusY * radiusY);
  if (lambda > 1) {
    const scale = Math.sqrt(lambda);
    radiusX *= scale;
    radiusY *= scale;
  }

  const sign = largeArc === sweep ? -1 : 1;
  const numerator =
    radiusX * radiusX * radiusY * radiusY -
    radiusX * radiusX * y1p * y1p -
    radiusY * radiusY * x1p * x1p;
  const denominator = radiusX * radiusX * y1p * y1p + radiusY * radiusY * x1p * x1p;
  const coefficient = sign * Math.sqrt(Math.max(0, numerator / denominator));

  const cxp = (coefficient * radiusX * y1p) / radiusY;
  const cyp = (-coefficient * radiusY * x1p) / radiusX;
  const cx = cosPhi * cxp - sinPhi * cyp + (x0 + x1) / 2;
  const cy = sinPhi * cxp + cosPhi * cyp + (y0 + y1) / 2;

  const ux = (x1p - cxp) / radiusX;
  const uy = (y1p - cyp) / radiusY;
  const vx = (-x1p - cxp) / radiusX;
  const vy = (-y1p - cyp) / radiusY;

  const theta1 = vectorAngle(1, 0, ux, uy);
  let deltaTheta = vectorAngle(ux, uy, vx, vy);
  if (!sweep && deltaTheta > 0) deltaTheta -= 2 * Math.PI;
  if (sweep && deltaTheta < 0) deltaTheta += 2 * Math.PI;

  const count = Math.max(1, Math.ceil(Math.abs(deltaTheta) / (Math.PI / 2)));
  const step = deltaTheta / count;
  const k = (4 / 3) * Math.tan(step / 4);

  const pointAt = (theta) => ({
    x: cx + radiusX * Math.cos(theta) * cosPhi - radiusY * Math.sin(theta) * sinPhi,
    y: cy + radiusX * Math.cos(theta) * sinPhi + radiusY * Math.sin(theta) * cosPhi,
  });
  const derivativeAt = (theta) => ({
    x: -radiusX * Math.sin(theta) * cosPhi - radiusY * Math.cos(theta) * sinPhi,
    y: -radiusX * Math.sin(theta) * sinPhi + radiusY * Math.cos(theta) * cosPhi,
  });

  const cubics = [];
  for (let i = 0; i < count; i += 1) {
    const a0 = theta1 + i * step;
    const a1 = a0 + step;
    const p0 = pointAt(a0);
    const p1 = pointAt(a1);
    const d0 = derivativeAt(a0);
    const d1 = derivativeAt(a1);
    cubics.push({
      x1: p0.x + k * d0.x,
      y1: p0.y + k * d0.y,
      x2: p1.x - k * d1.x,
      y2: p1.y - k * d1.y,
      x: p1.x,
      y: p1.y,
    });
  }
  return cubics;
}

/* ------------------------------------------------------------------ */
/* Flattening                                                          */
/* ------------------------------------------------------------------ */

/**
 * Flatten path data into subpaths of points. Curves are subdivided until they
 * are within `tolerance` user units of a straight line.
 *
 * @param {string} d
 * @param {{tolerance?: number}} [options]
 * @returns {Array<{points: Array<{x:number,y:number}>, closed: boolean}>}
 */
export function flattenPath(d, options = {}) {
  const tolerance = options.tolerance ?? DEFAULT_TOLERANCE;
  if (!(tolerance > 0)) {
    throw new RangeError("tolerance must be a positive number");
  }
  const segments = parsePath(d);
  const subpaths = [];
  let current = null;
  let cursor = { x: 0, y: 0 };

  const ensure = () => {
    if (!current) {
      current = { points: [{ x: cursor.x, y: cursor.y }], closed: false };
      subpaths.push(current);
    }
    return current;
  };

  for (const s of segments) {
    switch (s.type) {
      case "M":
        current = { points: [{ x: s.x, y: s.y }], closed: false };
        subpaths.push(current);
        cursor = { x: s.x, y: s.y };
        break;
      case "L":
        ensure().points.push({ x: s.x, y: s.y });
        cursor = { x: s.x, y: s.y };
        break;
      case "Q": {
        const c = quadToCubic(cursor, { x: s.x1, y: s.y1 }, { x: s.x, y: s.y });
        const out = [];
        flattenCubic(cursor, { x: c.x1, y: c.y1 }, { x: c.x2, y: c.y2 }, { x: s.x, y: s.y }, tolerance, out);
        ensure().points.push(...out);
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "C": {
        const out = [];
        flattenCubic(
          cursor,
          { x: s.x1, y: s.y1 },
          { x: s.x2, y: s.y2 },
          { x: s.x, y: s.y },
          tolerance,
          out,
        );
        ensure().points.push(...out);
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "A": {
        const cubics = arcToCubics(
          cursor.x,
          cursor.y,
          s.rx,
          s.ry,
          s.rotation,
          s.largeArc,
          s.sweep,
          s.x,
          s.y,
        );
        const sub = ensure();
        let from = cursor;
        if (cubics.length === 0) {
          sub.points.push({ x: s.x, y: s.y });
        }
        for (const c of cubics) {
          const out = [];
          flattenCubic(from, { x: c.x1, y: c.y1 }, { x: c.x2, y: c.y2 }, { x: c.x, y: c.y }, tolerance, out);
          sub.points.push(...out);
          from = { x: c.x, y: c.y };
        }
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "Z":
        if (current) {
          current.closed = true;
          cursor = { ...current.points[0] };
        }
        break;
      default:
        break;
    }
  }

  return subpaths;
}

function subpathSegments(subpath) {
  const points = subpath.points;
  const pairs = [];
  for (let i = 1; i < points.length; i += 1) {
    pairs.push([points[i - 1], points[i]]);
  }
  if (subpath.closed && points.length > 1) {
    const first = points[0];
    const last = points[points.length - 1];
    if (first.x !== last.x || first.y !== last.y) pairs.push([last, first]);
  }
  return pairs;
}

/* ------------------------------------------------------------------ */
/* Measurements                                                        */
/* ------------------------------------------------------------------ */

/**
 * Total arc length of the path in user units.
 * @param {string} d
 * @param {{tolerance?: number}} [options]
 * @returns {number}
 */
export function pathLength(d, options = {}) {
  let total = 0;
  for (const subpath of flattenPath(d, options)) {
    for (const [a, b] of subpathSegments(subpath)) {
      total += Math.hypot(b.x - a.x, b.y - a.y);
    }
  }
  return total;
}

/**
 * The point a given distance along the path, with the tangent angle in radians.
 * Distances outside the path clamp to its ends.
 *
 * @param {string} d
 * @param {number} distance
 * @param {{tolerance?: number}} [options]
 * @returns {{x:number, y:number, angle:number, distance:number}}
 */
export function pointAtLength(d, distance, options = {}) {
  const subpaths = flattenPath(d, options);
  const total = subpaths.reduce(
    (sum, sp) => sum + subpathSegments(sp).reduce((s, [a, b]) => s + Math.hypot(b.x - a.x, b.y - a.y), 0),
    0,
  );
  const target = Math.min(Math.max(distance, 0), total);

  let walked = 0;
  let last = { x: 0, y: 0, angle: 0 };
  for (const subpath of subpaths) {
    for (const [a, b] of subpathSegments(subpath)) {
      const len = Math.hypot(b.x - a.x, b.y - a.y);
      if (len === 0) {
        last = { x: a.x, y: a.y, angle: last.angle };
        continue;
      }
      if (walked + len >= target) {
        const t = (target - walked) / len;
        return {
          x: a.x + (b.x - a.x) * t,
          y: a.y + (b.y - a.y) * t,
          angle: Math.atan2(b.y - a.y, b.x - a.x),
          distance: target,
        };
      }
      walked += len;
      last = { x: b.x, y: b.y, angle: Math.atan2(b.y - a.y, b.x - a.x) };
    }
  }
  return { x: last.x, y: last.y, angle: last.angle, distance: target };
}

/**
 * Axis-aligned bounds of the flattened path. Accurate to within `tolerance`.
 * @param {string} d
 * @param {{tolerance?: number}} [options]
 * @returns {{x:number, y:number, width:number, height:number}}
 */
export function pathBoundingBox(d, options = {}) {
  const subpaths = flattenPath(d, options);
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const subpath of subpaths) {
    for (const p of subpath.points) {
      if (p.x < minX) minX = p.x;
      if (p.y < minY) minY = p.y;
      if (p.x > maxX) maxX = p.x;
      if (p.y > maxY) maxY = p.y;
    }
  }
  if (minX === Infinity) return { x: 0, y: 0, width: 0, height: 0 };
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY };
}

/**
 * Area enclosed by the subpaths, using the shoelace formula over the
 * flattened outline. Even-odd and nonzero fills agree for simple shapes;
 * overlapping subpaths add their signed areas.
 * @param {string} d
 * @param {{tolerance?: number}} [options]
 * @returns {number}
 */
export function pathArea(d, options = {}) {
  let total = 0;
  for (const subpath of flattenPath(d, options)) {
    const points = subpath.points;
    if (points.length < 3) continue;
    let sum = 0;
    for (let i = 0; i < points.length; i += 1) {
      const a = points[i];
      const b = points[(i + 1) % points.length];
      sum += a.x * b.y - b.x * a.y;
    }
    total += sum / 2;
  }
  return total;
}

/* ------------------------------------------------------------------ */
/* Transforms                                                          */
/* ------------------------------------------------------------------ */

function readMatrix(matrix) {
  if (Array.isArray(matrix)) {
    if (matrix.length !== 6) {
      throw new TypeError("matrix array must have 6 numbers [a, b, c, d, e, f]");
    }
    const [a, b, c, d, e, f] = matrix;
    return { a, b, c, d, e, f };
  }
  if (matrix && typeof matrix === "object") {
    const { a = 1, b = 0, c = 0, d = 1, e = 0, f = 0 } = matrix;
    return { a, b, c, d, e, f };
  }
  throw new TypeError("matrix must be [a, b, c, d, e, f] or { a, b, c, d, e, f }");
}

/**
 * Apply a 2D affine matrix to path data and return a new `d` string.
 * Arcs are converted to cubic Béziers first, because an arc's radii cannot
 * describe a non-uniform scale and keeping the original flags would be wrong.
 *
 * @param {string} d
 * @param {number[]|{a:number,b:number,c:number,d:number,e:number,f:number}} matrix
 * @param {{precision?: number}} [options]
 * @returns {string}
 */
export function transformPath(d, matrix, options = {}) {
  const m = readMatrix(matrix);
  const apply = (x, y) => ({ x: m.a * x + m.c * y + m.e, y: m.b * x + m.d * y + m.f });

  const source = parsePath(d);
  const out = [];
  let cursor = { x: 0, y: 0 };

  for (const s of source) {
    switch (s.type) {
      case "M": {
        const p = apply(s.x, s.y);
        out.push({ type: "M", x: p.x, y: p.y });
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "L": {
        const p = apply(s.x, s.y);
        out.push({ type: "L", x: p.x, y: p.y });
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "Q": {
        const c = apply(s.x1, s.y1);
        const p = apply(s.x, s.y);
        out.push({ type: "Q", x1: c.x, y1: c.y, x: p.x, y: p.y });
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "C": {
        const c1 = apply(s.x1, s.y1);
        const c2 = apply(s.x2, s.y2);
        const p = apply(s.x, s.y);
        out.push({ type: "C", x1: c1.x, y1: c1.y, x2: c2.x, y2: c2.y, x: p.x, y: p.y });
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "A": {
        const cubics = arcToCubics(
          cursor.x,
          cursor.y,
          s.rx,
          s.ry,
          s.rotation,
          s.largeArc,
          s.sweep,
          s.x,
          s.y,
        );
        if (cubics.length === 0) {
          const p = apply(s.x, s.y);
          out.push({ type: "L", x: p.x, y: p.y });
        }
        for (const c of cubics) {
          const c1 = apply(c.x1, c.y1);
          const c2 = apply(c.x2, c.y2);
          const p = apply(c.x, c.y);
          out.push({ type: "C", x1: c1.x, y1: c1.y, x2: c2.x, y2: c2.y, x: p.x, y: p.y });
        }
        cursor = { x: s.x, y: s.y };
        break;
      }
      case "Z":
        out.push({ type: "Z" });
        break;
      default:
        break;
    }
  }

  return toPathString(out, options);
}

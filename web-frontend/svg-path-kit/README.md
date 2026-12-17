# svg-path-kit

SVG path geometry without a DOM: parse path data, flatten curves to a
tolerance, measure length, sample a point along it, compute bounds and area, and
apply an affine transform — all in one dependency-free ES module that runs
unchanged in the browser and in Node.

`getTotalLength()` and `getPointAtLength()` only exist on an `<svg>` element in a
live document, so they are unavailable on the server, in a canvas renderer, in a
test, or before the element is laid out. They also give you no say in precision.
This module is the arithmetic underneath them, so it works anywhere.

```js
import {
  parsePath,
  flattenPath,
  pathLength,
  pointAtLength,
  pathBoundingBox,
  transformPath,
} from "./svg-path-kit.js";

const d = "M0 0 C0 100 100 100 100 0";

pathLength(d);                       // 199.923… (199.9997 at tolerance 0.001)
pointAtLength(d, 100);               // { x: 50.038…, y: 74.998…, angle: -0.0625, distance: 100 }
pathBoundingBox(d);                  // { x: 0, y: 0, width: 100, height: 75 }

transformPath(d, [2, 0, 0, 2, 10, 10]);  // "M10 10 C10 210 210 210 210 10"
```

## API

| Function | Purpose |
| --- | --- |
| `parsePath(d)` | Absolute, expanded segments: relative commands resolved, `H`/`V` → `L`, `S`/`T` given their reflected control point, `A` kept as an arc. |
| `toPathString(segments, options)` | Segments back to a `d` string, rounded to `options.precision` (default 3) with trailing zeros dropped. |
| `normalizePath(d, options)` | Parse and re-serialise. The canonical form to diff, hash or store. |
| `flattenPath(d, options)` | Subpaths of `{ x, y }` points, curves subdivided until within `options.tolerance` user units (default `0.25`). |
| `pathLength(d, options)` | Arc length in user units, summed over subpaths and across `Z`. |
| `pointAtLength(d, distance, options)` | `{ x, y, angle, distance }` — the tangent angle is in radians. Out-of-range distances clamp to the ends. |
| `pathBoundingBox(d, options)` | `{ x, y, width, height }` over the flattened path, accurate to the tolerance. |
| `pathArea(d, options)` | Shoelace area of the flattened outline; signed, so a reversed outline is negative. |
| `transformPath(d, matrix, options)` | New `d` with an affine matrix applied. `matrix` is `[a, b, c, d, e, f]` or `{ a, b, c, d, e, f }`. |
| `tokenizePath(d)` | The raw command/number tokens, if you want to build your own pass. |

### Segment shapes

`parsePath` always returns absolute segments:

```
{ type: "M", x, y }
{ type: "L", x, y }
{ type: "Q", x1, y1, x, y }
{ type: "C", x1, y1, x2, y2, x, y }
{ type: "A", rx, ry, rotation, largeArc, sweep, x, y }
{ type: "Z" }
```

## Notes worth knowing

- **Arcs are exact to parse, cubic when transformed.** `A` commands are
  converted through the SVG spec's endpoint → centre parameterisation and split
  into ≤90° cubic segments, which is accurate to well under 0.03% of the radius.
  `transformPath` therefore always emits cubics for arcs: an arc's radii cannot
  describe a non-uniform scale, and copying the flags through would silently
  move the curve.
- **Arc flags must be separated.** `A25 25 0 1 0 50 0` parses; the packed
  shorthand `A25,25 0 1050,0` does not, because `1050` is a number.
- **Length and bounds are approximate by design.** Both are computed from the
  flattened path, so they are within `tolerance` of the true value; tighten the
  tolerance for exactness. Straight-line paths are exact at any tolerance.
- **A path that is only a moveto is a point**, with zero length and a zero-size
  box at its start, not an error.
- Malformed input throws `SyntaxError` naming the offending character and index,
  and a non-string throws `TypeError` — nothing fails silently.

## Files

| File | What it is |
| --- | --- |
| `svg-path-kit.js` | The module. No dependencies, no DOM. |
| `svg-path-kit.test.mjs` | 48 tests on `node:test`. |
| `index.html` | Playground: edit path data, see the flattened outline, points, bounds and the point at a chosen distance. |
| `svg-path-kit.css` | Styles for the playground only. |

## Running it

```sh
cd web-frontend/svg-path-kit
npm test          # or: node --test
```

The demo is an ES module, so serve the folder over HTTP rather than opening the
file directly (browsers block module imports from `file://`):

```sh
python3 -m http.server 8000
# then open http://localhost:8000/
```

There is no build step and no dependency.

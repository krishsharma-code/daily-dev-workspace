# anchored-position-kit

Floating-element positioning maths, done properly and without the DOM: given an
anchor rectangle, the floating box's size and the viewport, it returns the
top-left coordinate for a popover, tooltip, dropdown or context menu — flipped
and shifted so the box stays on screen.

Dependency-free ES module that runs unchanged in the browser and in Node. It
measures nothing and touches no DOM, so it is easy to test and to drive from
your own positioning loop (a scroll listener, `ResizeObserver`, `requestAnimationFrame`).

```js
import { computePosition } from "./anchored-position-kit.js";

computePosition({
  anchor: { left: 400, top: 740, width: 100, height: 40 }, // viewport coords
  floating: { width: 200, height: 100 },                   // measured box
  viewport: { width: 1000, height: 800 },
  placement: "bottom-start",                               // the default
  arrow: { width: 12, height: 12 },
});
// {
//   x: 400, y: 632,
//   placement: "top-start",   // flipped: bottom would overflow the viewport
//   side: "top", align: "start",
//   flipped: true, shifted: false,
//   arrow: { x: 44, y: 94 },
//   overflow: { top: 0, right: 0, bottom: 0, left: 0 },
// }
```

```js
floating.style.transform = `translate(${result.x}px, ${result.y}px)`;
if (result.arrow) arrow.style.transform = `translate(${result.arrow.x}px, ${result.arrow.y}px)`;
```

## API

| Function | Purpose |
| --- | --- |
| `computePosition(options)` | Top-left `{x, y}`, final `placement`, `flipped`/`shifted` flags, `arrow` coordinates and remaining `overflow`. |
| `availableSpace(options)` | Free room on each side of the anchor inside the padded viewport. |
| `bestPlacement(options)` | Pick a placement from the room around the anchor (optionally requiring it to fit `floating`). |
| `parsePlacement(text)` | `{ side, align, placement }` from a placement string. |
| `sideOf(text)` / `alignOf(text)` | Just the side or the alignment. |
| `oppositePlacement(text)` | Mirror to the opposite side, keeping the alignment. |

### `computePosition` options

| Option | Default | Meaning |
| --- | --- | --- |
| `anchor` | — | `{left, top, width, height}` or `{x, y, width, height}` (a `DOMRect` works). |
| `floating` | — | `{width, height}` of the floating box. |
| `viewport` | — | `{width, height}` of the visible area (the window, or a clipping container). |
| `placement` | `"bottom-start"` | One of the 12 placements: a side (`top`/`right`/`bottom`/`left`) plus an optional `-start` or `-end`. A bare side centres the box. |
| `gap` | `8` | Space between the anchor edge and the floating edge. |
| `padding` | `8` | Minimum distance kept from the viewport edges. |
| `flip` | `true` | Try other placements when the preferred one overflows. |
| `fallbackPlacements` | `[opposite]` | Ordered alternatives to try after the preferred placement. Replaces the default opposite-side fallback. |
| `shift` | `true` | Slide along the cross axis to stay inside the viewport. |
| `arrow` | `null` | `{width, height}` or a single number for a square. Enables arrow output. |
| `arrowPadding` | `4` | Minimum inset of the arrow from the floating box's edge. |

## Semantics worth knowing

- **Placements.** `bottom-start` puts the box below the anchor, left edges
  aligned; `bottom` centres it on the anchor; `bottom-end` aligns right edges.
  `left`/`right` behave the same way with vertical alignment.
- **Flip picks the best candidate, not just the opposite side.** Candidates are
  the preferred placement followed by `fallbackPlacements` (default: the
  opposite side). The first candidate that fits inside the padded viewport
  wins. If none fits, the candidate with the least total overflow is used, so
  the box still lands on the roomier side. `flipped` is true whenever the final
  placement differs from the requested one.
- **Shift only moves along the cross axis.** A box placed above or below the
  anchor is clamped horizontally, one placed left or right is clamped
  vertically. `shifted` is true when the clamp moved it. The main axis is the
  flip's job; a floating box larger than the viewport is pinned to the start
  padding rather than pushed off the far edge.
- **The arrow sits on the floating edge that faces the anchor.** Its centre is
  on that edge (so a 12px arrow gets `y: -6` for a box below the anchor) and it
  tracks the anchor's centre along the cross axis, clamped by `arrowPadding` so
  it never detaches from the box after a shift.
- **Everything is in viewport coordinates.** Subtract the viewport's own origin
  first if you are positioning inside a container: anchor and result share the
  same coordinate space, so `left = anchorRect.left - viewportRect.left`.
- **Overflow is reported after shift.** `overflow` tells you how much of the box
  still pokes past the padded viewport on each edge; zero on every edge means it
  fits. It is non-zero only when the box is too big for the space available.
- **Bad input fails loudly.** A missing or malformed rect raises `TypeError`; a
  negative `gap`/`padding`, an unknown placement or alignment raises
  `RangeError`. Inputs are never mutated.

## Run it

Open `index.html` in a browser — it is a live stage with a draggable anchor and
controls for placement, gap, padding, flip, shift and arrow. Serving the folder
(`python3 -m http.server`) is only needed if your browser blocks module imports
over `file://`.

```sh
npm test        # node --test, 36 tests, no dependencies
```

## Files

```
anchored-position-kit/
├── README.md
├── anchored-position-kit.js       # the module
├── anchored-position-kit.css      # styles for the demo only
├── anchored-position-kit.test.mjs # node:test suite
├── index.html                     # live playground
└── package.json
```

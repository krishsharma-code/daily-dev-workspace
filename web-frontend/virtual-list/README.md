# virtual-list

A virtual list answers one question, over and over: *for this scroll offset and
this viewport, which rows exist?* That is arithmetic — offsets, prefix sums,
binary search — yet it usually ends up tangled into a component that also owns
DOM nodes, event listeners and framework state, which makes the interesting
part untestable.

`virtual-list` keeps the arithmetic on its own. It is a dependency-free ES
module that never touches `document`, never reads `getBoundingClientRect`, and
runs unchanged in Node, so the window logic has a real test suite while your
renderer stays a thin loop.

Item sizes live in a Fenwick (binary indexed) tree. Prefix sums, offset
lookups and re-measures are all **O(log n)** — the difference between a smooth
100,000-row list and one that stutters, because a naive prefix-sum array makes
every measurement O(n).

```js
import { SizeIndex, VirtualList, computeWindow } from "./virtual-list.js";

const index = new SizeIndex(100000, 44);      // 100k rows, 44px each
const win = computeWindow(index, {
  scrollOffset: 4400,
  viewportSize: 600,
  overscan: 4,
});

win.start;    // 96   — first row to render
win.end;      // 118  — exclusive
win.offset;   // 4224 — pixel offset of row 96 (= win.padTop)
win.padBottom;// 4,394,808 — the rest of the 4,400,000px list
```

Render `win.start … win.end` into an element that sits `win.padTop` pixels
down, with `win.padBottom` of padding below it. The two paddings plus the
rendered rows always add up to the full list height, so the scrollbar and
keyboard paging behave as they would for a real list.

## API

| Export | Purpose |
| --- | --- |
| `new SizeIndex(count, defaultSize)` | Item sizes with O(log n) prefix sums. |
| `index.offsetOf(i)` | Pixel offset where item `i` starts. Accepts `i === count` (returns the total). |
| `index.sizeOf(i)` | Size of one item. |
| `index.set(i, size)` | Record a measured size; returns the change in total size. |
| `index.indexAt(offset)` | Which item covers a pixel offset. |
| `index.totalSize` / `index.count` | Total height and item count. |
| `computeWindow(index, options)` | `{ start, end, offset, padTop, padBottom, totalSize, count, size }`. |
| `offsetForIndex(index, target, options)` | Scroll offset that aligns an item (`start`, `end`, `center`, `nearest`). |
| `new VirtualList(options)` | Stateful wrapper: remembers the viewport, measures rows, holds the scroll position still. |
| `list.window()` | The window for the remembered viewport. |
| `list.measure(i, size)` | Record a height; returns `{ delta, scrollOffset }`. |
| `list.scrollToIndex(i, { align })` | Move the remembered offset so item `i` is aligned. |
| `clamp(value, min, max)` | Inclusive clamp with validation. |

Options for `computeWindow`: `scrollOffset` (default `0`), `viewportSize`
(default `0`), `overscan` (default `3`, extra items on each side).

## Semantics worth knowing

- **`end` is exclusive.** `win.size === win.end - win.start` is the number of
  rows to render, and `for (let i = win.start; i < win.end; i++)` is the loop.
- **A boundary belongs to the item that starts there.** With 40px rows,
  `indexAt(80)` is `2`, not `1`, so a window that begins exactly on an item
  edge starts at that item rather than ending one row early.
- **A partially visible item is rendered.** A viewport of 201px over 40px rows
  renders six rows, not five: the row cut by the fold is the one the user is
  looking at.
- **Overscan is clamped.** Near the top and bottom the window shrinks instead
  of running past the ends, so `start` is never negative and `end` never
  exceeds `count`.
- **Zero viewports still render one row.** Before the container is measured
  (`viewportSize: 0`, common on first paint) you get the row under the scroll
  offset rather than an empty list.
- **`offsetOf` accepts `count`.** `offsetOf(i + 1)` is always valid, which is
  how `padBottom` and `offsetForIndex` avoid off-by-one guards.
- **Measurement returns the scroll delta.** When a row *entirely above* the
  viewport changes height, `VirtualList.measure` moves the remembered offset by
  the same amount, so content under the cursor stays put. A row inside or below
  the viewport never moves the scroll position.
- **Offsets are clamped to the scrollable range.** `offsetForIndex` never
  returns a negative offset or one past `totalSize - viewportSize`, so
  `el.scrollTop = offset` is always safe.
- **`align: "nearest"` is a no-op when the item is visible**, using
  `currentOffset`; it only scrolls when the item is above or below the
  viewport. That is the alignment a keyboard "focus this row" flow wants.

## Errors

Bad arguments throw rather than returning something plausible:

- `SizeIndex` — `TypeError` for a non-integer count, `RangeError` for a
  negative count or a default size of zero or less.
- `SizeIndex` methods — `RangeError` for an index outside the list, `TypeError`
  for a non-finite offset.
- `computeWindow` — `TypeError` for a missing/incorrect index, `RangeError` for
  negative offsets or overscan.
- `offsetForIndex` — `RangeError` for a target outside the list or an empty
  list, `TypeError` for an unknown `align`.

## Run it

Open `index.html` in a browser: 100,000 rows, a live row count, a jump-to-row
box and a fixed/variable height switch. In variable mode the demo lays rows out
at their real height and feeds the measurements back, which is where the
anchoring matters. No build step, no dependencies; serve the folder with
`python3 -m http.server` if your browser blocks module imports over `file://`.

```sh
npm test        # node --test, 25 tests, no dependencies
```

## Files

```
virtual-list/
├── README.md
├── index.html            # live demo: 100k rows
├── package.json
├── virtual-list.css      # styles for the demo only
├── virtual-list.js       # the module
└── virtual-list.test.mjs # node:test suite
```

# roving-focus

The keyboard navigation core behind composite widgets — listboxes, menus,
toolbars, tab strips and grids. Pure functions over a plain array of items: no
DOM, no build step, so it runs unchanged in the browser and in Node.

Roving tabindex is easy to describe and fiddly to get right. The awkward parts
are handled here, once:

- **Disabled items are skipped, never landed on.** Moving down from the item
  above an unavailable row lands on the next usable one, not on the dead cell.
- **Wrapping is a policy, not a constant.** Arrow keys wrap only when you ask
  them to, so a toolbar can stop at its edges while a menu cycles.
  `Home`/`End` and paging never wrap.
- **Page moves clamp.** `PageUp`/`PageDown` travel a page and stop at the ends;
  cycling a page of a long list is never what a user wants.
- **Two-dimensional grids.** With `cols > 1` the arrows move in both axes:
  left/right stay inside the row, up/down move by a row and wrap around the
  column. Short last rows and dead cells are accounted for.
- **Right-to-left layouts.** `rtl: true` swaps the horizontal arrows, so the key
  that moves toward the start of the reading order is always the expected one.
- **Typeahead.** Typing `ch` jumps to the first item starting with `ch`,
  cycling on repeat (`"a"`, `"aa"`, `"aaa"`), driven by a buffer that expires
  on its own after a pause.

Every call reports whether it handled the key, so the caller knows when to
`preventDefault()`.

## What it does

| Member | Purpose |
| --- | --- |
| `navigate(state)` | Resolve one `keydown` into `{ index, handled }`. |
| `resolveTypeahead(state)` | Resolve a typed query into `{ index, matched }`. |
| `createTypeaheadBuffer(config?)` | Keystroke buffer that forgets itself after a pause. |
| `enabledIndexes(items, options?)` | Indexes of the usable items, in order. |
| `firstEnabled` / `lastEnabled` | The usable ends, or `-1`. |
| `nearestEnabled(items, index, options?)` | Closest usable index — for when the focused item is removed. |

### `navigate(state)`

| Field | Meaning |
| --- | --- |
| `items` | The widget's items, in DOM order. Any values; objects may carry `disabled: true`. |
| `index` | Currently focused index, or `-1` for none. |
| `key` | `event.key`: `ArrowUp`, `ArrowDown`, `ArrowLeft`, `ArrowRight`, `Home`, `End`, `PageUp`, `PageDown`. |
| `wrap` | `true` (default) wraps the arrow keys; `false` stops at the ends. |
| `orientation` | `"vertical"` (default) or `"horizontal"`. The off-axis arrows are reported unhandled. |
| `cols` | Columns; `> 1` switches to grid mode. |
| `rtl` | Swap the horizontal arrows. |
| `page` | Page size for `PageUp`/`PageDown` (default `10`). |
| `isDisabled` | `(item, index) => boolean`, replacing the default `disabled` test. |

Returns `{ index, handled }`. `handled: false` means the key is not this
widget's business — let it through.

In grid mode, left/right stay inside the row (wrapping within the row when
`wrap` is on, never jumping to the neighbouring row) and up/down move a whole
row, wrapping around the column. `Home`, `End` and paging still walk the whole
set.

### `resolveTypeahead(state)`

Takes the same `items` / `index` / `isDisabled`, plus `query` and an optional
`labelOf(item, index)` (default: `item.label`, then `item.text`, then
`String(item)`). Matching is a case-insensitive prefix test; a query made of one
repeated character cycles through that character's matches instead of looking
for the literal string. Returns `{ index, matched }`.

```js
import { createTypeaheadBuffer, navigate, resolveTypeahead } from "./roving-focus.js";

const buffer = createTypeaheadBuffer();
let index = 0;

list.addEventListener("keydown", (event) => {
  if (event.key.length === 1 && event.key !== " ") {
    const result = resolveTypeahead({ items, index, query: buffer.push(event.key), labelOf });
    if (result.matched) moveFocus(result.index);
    return;
  }

  const result = navigate({ items, index, key: event.key, cols: 1 });
  if (!result.handled) return;
  event.preventDefault();
  if (result.index !== index) moveFocus(result.index);
});

// moveFocus: set tabIndex = -1 on the old item, 0 on the new one, then focus it.
```

## Run it

Open `index.html` in a browser for a working listbox, a 3-column grid with dead
cells, and a tab strip with an RTL toggle — each wired to the same core.

Tests (Node 20+, no dependencies):

```bash
cd web-frontend/roving-focus
npm test        # or: node --test
```

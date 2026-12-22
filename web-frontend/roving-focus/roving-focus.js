/**
 * roving-focus — the keyboard navigation core behind composite widgets:
 * listboxes, menus, toolbars, tab strips and grids.
 *
 * Roving tabindex (one focusable item at a time, moved by the arrow keys) is
 * easy to describe and fiddly to get right. The awkward parts live here, once,
 * as pure functions over a plain array of items — no DOM, no build step, so it
 * runs unchanged in the browser and in Node:
 *
 * - **Disabled items are skipped, never landed on.** Moving down from the item
 *   above a disabled row lands on the next usable one.
 * - **Wrapping is a policy, not a constant.** `Home`/`End` jump to the first
 *   and last usable item; arrow keys wrap only when you ask them to, so a
 *   toolbar can stop at its edges while a menu cycles.
 * - **Page moves clamp.** `PageUp`/`PageDown` move by a page and stop at the
 *   ends — cycling through a page of a long list is never what a user wants.
 * - **Two-dimensional grids.** With `cols > 1` the arrow keys move in both
 *   axes: left/right stay inside the row, up/down move by a row and wrap
 *   around the column.
 * - **Right-to-left layouts.** `rtl: true` swaps the horizontal arrows, so the
 *   key that moves toward the start of the reading order is always the same
 *   one the user expects.
 * - **Typeahead.** Typing `ch` jumps to the first item starting with `ch`,
 *   cycling on repeat, with an injectable buffer that expires on its own.
 *
 * Every function returns `{ index, handled }` (or `{ index, matched }` for
 * typeahead) so the caller knows whether to call `preventDefault()`.
 */

/** How far PageUp/PageDown travel by default. */
export const DEFAULT_PAGE = 10;

/** How long a typeahead query stays alive between keystrokes, in ms. */
export const DEFAULT_TYPEAHEAD_TIMEOUT = 500;

/** Default "is this item unusable?" test: objects may carry `disabled: true`. */
function defaultIsDisabled(item) {
  return Boolean(item && typeof item === "object" && item.disabled === true);
}

function disabledTest(options) {
  const fn = options && options.isDisabled;
  if (typeof fn === "function") return (item, i) => Boolean(fn(item, i));
  return (item) => defaultIsDisabled(item);
}

function mod(value, size) {
  return ((value % size) + size) % size;
}

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

/**
 * Indexes of every usable item, in order.
 *
 * @param {Array} items
 * @param {{ isDisabled?: (item: any, index: number) => boolean }} [options]
 * @returns {number[]}
 */
export function enabledIndexes(items, options = {}) {
  const isDisabled = disabledTest(options);
  const out = [];
  const list = items || [];
  for (let i = 0; i < list.length; i += 1) {
    if (!isDisabled(list[i], i)) out.push(i);
  }
  return out;
}

/**
 * First usable index, or `-1` when nothing is usable.
 */
export function firstEnabled(items, options = {}) {
  const enabled = enabledIndexes(items, options);
  return enabled.length ? enabled[0] : -1;
}

/**
 * Last usable index, or `-1` when nothing is usable.
 */
export function lastEnabled(items, options = {}) {
  const enabled = enabledIndexes(items, options);
  return enabled.length ? enabled[enabled.length - 1] : -1;
}

/**
 * The usable index closest to `index` — `index` itself when it is usable.
 * Useful when the focused item gets removed or disabled underneath you.
 */
export function nearestEnabled(items, index, options = {}) {
  const enabled = enabledIndexes(items, options);
  if (!enabled.length) return -1;
  if (enabled.includes(index)) return index;
  let best = enabled[0];
  let bestDistance = Infinity;
  for (const candidate of enabled) {
    const distance = Math.abs(candidate - index);
    if (distance < bestDistance) {
      best = candidate;
      bestDistance = distance;
    }
  }
  return best;
}

/**
 * Step `delta` places through an ordered list of indexes.
 *
 * When `current` is not in the list (nothing focused yet, or the item was
 * removed) the step starts from the position `current` would occupy, so a
 * downward move still lands on the next item rather than jumping to the top.
 */
function step(list, current, delta, wrap) {
  const size = list.length;
  if (size === 0) return -1;

  let pos = list.indexOf(current);
  if (pos === -1) {
    pos = 0;
    while (pos < size && list[pos] < current) pos += 1;
    // From an insertion point, a forward step starts just before it and a
    // backward step starts just after it.
    if (delta > 0) pos -= 1;
  }

  const target = wrap ? mod(pos + delta, size) : clamp(pos + delta, 0, size - 1);
  return list[target];
}

function directionOf(key, rtl) {
  switch (key) {
    case "ArrowUp":
      return "up";
    case "ArrowDown":
      return "down";
    case "ArrowLeft":
      return rtl ? "right" : "left";
    case "ArrowRight":
      return rtl ? "left" : "right";
    case "Home":
      return "home";
    case "End":
      return "end";
    case "PageUp":
      return "pagePrev";
    case "PageDown":
      return "pageNext";
    default:
      return null;
  }
}

function navigateFlat({ items, index, dir, wrap, page, options }) {
  const enabled = enabledIndexes(items, options);
  if (enabled.length === 0) return { index: -1, handled: true };

  switch (dir) {
    case "home":
      return { index: enabled[0], handled: true };
    case "end":
      return { index: enabled[enabled.length - 1], handled: true };
    case "pageNext":
      return { index: step(enabled, index, page, false), handled: true };
    case "pagePrev":
      return { index: step(enabled, index, -page, false), handled: true };
    case "next":
    case "down":
    case "right":
      return { index: step(enabled, index, 1, wrap), handled: true };
    case "prev":
    case "up":
    case "left":
      return { index: step(enabled, index, -1, wrap), handled: true };
    default:
      return { index, handled: false };
  }
}

function columnOf(index, cols, len) {
  const col = index % cols;
  const out = [];
  for (let i = col; i < len; i += cols) out.push(i);
  return out;
}

function rowOf(index, cols, len) {
  const row = Math.floor(index / cols);
  const out = [];
  const end = Math.min(len, (row + 1) * cols);
  for (let i = row * cols; i < end; i += 1) out.push(i);
  return out;
}

function navigateGrid({ items, index, dir, wrap, page, cols, options }) {
  const len = items.length;
  if (len === 0) return { index: -1, handled: true };

  const start = index >= 0 && index < len ? index : 0;
  const isDisabled = disabledTest(options);

  // Home/End and paging stay meaningful in a grid: they walk the whole set.
  if (dir === "home" || dir === "end" || dir === "pageNext" || dir === "pagePrev") {
    return navigateFlat({ items, index: start, dir, wrap, page, options });
  }

  if (dir === "left" || dir === "right") {
    const row = rowOf(start, cols, len).filter((i) => !isDisabled(items[i], i));
    if (row.length === 0) return { index: start, handled: true };
    const next = step(row, start, dir === "right" ? 1 : -1, wrap);
    return { index: next, handled: true };
  }

  const column = columnOf(start, cols, len).filter((i) => !isDisabled(items[i], i));
  if (column.length === 0) return { index: start, handled: true };
  const next = step(column, start, dir === "down" ? 1 : -1, wrap);
  return { index: next, handled: true };
}

/**
 * Resolve one keyboard event into the index that should hold focus.
 *
 * @param {object} state
 * @param {Array} state.items            the widget's items
 * @param {number} [state.index]         currently focused index (-1 for none)
 * @param {string} state.key             `event.key`
 * @param {boolean} [state.wrap]         arrow keys wrap around (default true)
 * @param {"vertical"|"horizontal"} [state.orientation]  default "vertical"
 * @param {number} [state.cols]          columns; `> 1` switches to grid mode
 * @param {boolean} [state.rtl]          swap the horizontal arrows
 * @param {number} [state.page]          PageUp/PageDown distance
 * @param {(item: any, index: number) => boolean} [state.isDisabled]
 * @returns {{ index: number, handled: boolean }}
 */
export function navigate(state = {}) {
  const {
    items = [],
    index = -1,
    key,
    wrap = true,
    orientation = "vertical",
    cols = 1,
    rtl = false,
    page = DEFAULT_PAGE,
    isDisabled,
  } = state;

  const dir = directionOf(key, rtl);
  if (!dir) return { index, handled: false };

  const options = isDisabled ? { isDisabled } : {};

  if (cols > 1) {
    return navigateGrid({ items, index, dir, wrap, page, cols, options });
  }

  // In a one-dimensional widget only the axis it runs along is meaningful.
  const isPageOrEdge = dir === "home" || dir === "end" || dir === "pageNext" || dir === "pagePrev";
  if (!isPageOrEdge) {
    const vertical = dir === "up" || dir === "down";
    if (orientation === "vertical" && !vertical) return { index, handled: false };
    if (orientation === "horizontal" && vertical) return { index, handled: false };
  }

  return navigateFlat({ items, index, dir, wrap, page, options });
}

function defaultLabel(item) {
  if (item && typeof item === "object") {
    if (typeof item.label === "string") return item.label;
    if (typeof item.text === "string") return item.text;
  }
  return item == null ? "" : String(item);
}

/**
 * Resolve a typeahead query into the index it should move focus to.
 *
 * Typing a single repeated character (`"a"`, `"aa"`, `"aaa"`) cycles through
 * the items starting with that character, which is the behaviour users get in
 * native select elements. A multi-character query that matches nothing leaves
 * focus where it is.
 *
 * @param {object} state
 * @param {Array} state.items
 * @param {number} [state.index]
 * @param {string} state.query
 * @param {(item: any, index: number) => string} [state.labelOf]
 * @param {boolean} [state.wrap]     cycle past the end back to the top (default true)
 * @param {(item: any, index: number) => boolean} [state.isDisabled]
 * @returns {{ index: number, matched: boolean }}
 */
export function resolveTypeahead(state = {}) {
  const {
    items = [],
    index = -1,
    query = "",
    labelOf,
    wrap = true,
    isDisabled,
  } = state;

  const needle = String(query || "").toLowerCase();
  if (!needle) return { index, matched: false };

  const options = isDisabled ? { isDisabled } : {};
  const enabled = enabledIndexes(items, options);
  if (enabled.length === 0) return { index: -1, matched: false };

  const label = typeof labelOf === "function" ? labelOf : defaultLabel;
  const repeat = needle.split("").every((ch) => ch === needle[0]);
  const probe = repeat ? needle[0] : needle;

  const hits = enabled.filter((i) => String(label(items[i], i) ?? "").toLowerCase().startsWith(probe));
  if (hits.length === 0) return { index, matched: false };

  const pos = enabled.indexOf(index);
  const after = hits.find((i) => enabled.indexOf(i) > pos);
  if (after !== undefined) return { index: after, matched: true };
  return wrap ? { index: hits[0], matched: true } : { index, matched: false };
}

/**
 * A typeahead query buffer that forgets itself after a pause.
 *
 * Pass `now` to drive it from a fake clock in tests.
 *
 * @param {{ timeout?: number, now?: () => number }} [config]
 */
export function createTypeaheadBuffer(config = {}) {
  const { timeout = DEFAULT_TYPEAHEAD_TIMEOUT, now = () => Date.now() } = config;
  let value = "";
  let lastAt = -Infinity;

  return {
    /** Add one typed character and return the query so far. */
    push(char) {
      const at = now();
      if (at - lastAt > timeout) value = "";
      value += char;
      lastAt = at;
      return value;
    },
    get value() {
      return value;
    },
    get lastAt() {
      return lastAt;
    },
    clear() {
      value = "";
      lastAt = -Infinity;
    },
  };
}

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_TYPEAHEAD_TIMEOUT,
  createTypeaheadBuffer,
  enabledIndexes,
  firstEnabled,
  lastEnabled,
  navigate,
  nearestEnabled,
  resolveTypeahead,
} from "./roving-focus.js";

// Three usable items with a disabled one wedged in the middle.
const fruits = [
  { label: "Apple" },
  { label: "Apricot" },
  { label: "Banana" },
  { label: "Blueberry", disabled: true },
  { label: "Cherry" },
  { label: "Custard apple" },
];

// ---------------------------------------------------------------------------
// enabledIndexes / firstEnabled / lastEnabled / nearestEnabled
// ---------------------------------------------------------------------------

test("enabledIndexes drops disabled items and keeps order", () => {
  assert.deepEqual(enabledIndexes(fruits), [0, 1, 2, 4, 5]);
  assert.deepEqual(enabledIndexes([]), []);
});

test("enabledIndexes accepts a custom isDisabled predicate", () => {
  const numbers = [1, 2, 3, 4, 5, 6];
  const options = { isDisabled: (n) => n % 2 === 0 };
  assert.deepEqual(enabledIndexes(numbers, options), [0, 2, 4]);
  // The default test does not touch primitives.
  assert.deepEqual(enabledIndexes(numbers), [0, 1, 2, 3, 4, 5]);
});

test("firstEnabled and lastEnabled report -1 when nothing is usable", () => {
  assert.equal(firstEnabled(fruits), 0);
  assert.equal(lastEnabled(fruits), 5);
  assert.equal(firstEnabled([]), -1);
  assert.equal(lastEnabled([{ disabled: true }, { disabled: true }]), -1);
});

test("nearestEnabled moves a dead index to the closest usable one", () => {
  assert.equal(nearestEnabled(fruits, 3), 2, "tie goes to the earlier item");
  assert.equal(nearestEnabled(fruits, 2), 2);
  assert.equal(nearestEnabled(fruits, 99), 5);
  assert.equal(nearestEnabled(fruits, -4), 0);
  assert.equal(nearestEnabled([], 0), -1);
});

// ---------------------------------------------------------------------------
// Flat navigation
// ---------------------------------------------------------------------------

test("arrow keys step one usable item at a time", () => {
  assert.deepEqual(navigate({ items: fruits, index: 1, key: "ArrowDown" }), { index: 2, handled: true });
  assert.deepEqual(navigate({ items: fruits, index: 2, key: "ArrowDown" }), { index: 4, handled: true });
  assert.deepEqual(navigate({ items: fruits, index: 4, key: "ArrowUp" }), { index: 2, handled: true });
});

test("arrow keys wrap by default and stop at the ends when asked", () => {
  assert.equal(navigate({ items: fruits, index: 0, key: "ArrowUp" }).index, 5);
  assert.equal(navigate({ items: fruits, index: 5, key: "ArrowDown" }).index, 0);
  assert.equal(navigate({ items: fruits, index: 0, key: "ArrowUp", wrap: false }).index, 0);
  assert.equal(navigate({ items: fruits, index: 5, key: "ArrowDown", wrap: false }).index, 5);
});

test("a move with nothing focused lands on the first or last usable item", () => {
  assert.equal(navigate({ items: fruits, index: -1, key: "ArrowDown" }).index, 0);
  assert.equal(navigate({ items: fruits, index: -1, key: "ArrowUp" }).index, 5);
});

test("Home and End ignore wrap and land on the usable ends", () => {
  assert.equal(navigate({ items: fruits, index: 4, key: "Home" }).index, 0);
  assert.equal(navigate({ items: fruits, index: 1, key: "End" }).index, 5);
  assert.equal(navigate({ items: fruits, index: 1, key: "Home", wrap: false }).index, 0);
});

test("PageUp and PageDown clamp instead of cycling", () => {
  const many = Array.from({ length: 25 }, (_, i) => `item ${i}`);
  assert.equal(navigate({ items: many, index: 0, key: "PageDown" }).index, 10);
  assert.equal(navigate({ items: many, index: 10, key: "PageDown" }).index, 20);
  assert.equal(navigate({ items: many, index: 20, key: "PageDown" }).index, 24, "clamps at the end");
  assert.equal(navigate({ items: many, index: 3, key: "PageUp" }).index, 0, "clamps at the start");
  assert.equal(navigate({ items: many, index: 20, key: "PageUp", page: 5 }).index, 15);
});

test("the off-axis arrows are ignored for a one-dimensional widget", () => {
  const down = navigate({ items: fruits, index: 1, key: "ArrowLeft" });
  assert.deepEqual(down, { index: 1, handled: false });

  const across = navigate({ items: fruits, index: 1, key: "ArrowDown", orientation: "horizontal" });
  assert.deepEqual(across, { index: 1, handled: false });

  const along = navigate({ items: fruits, index: 1, key: "ArrowRight", orientation: "horizontal" });
  assert.deepEqual(along, { index: 2, handled: true });
});

test("rtl swaps the horizontal arrows", () => {
  const state = { items: fruits, index: 2, orientation: "horizontal" };
  assert.equal(navigate({ ...state, key: "ArrowRight" }).index, 4);
  assert.equal(navigate({ ...state, key: "ArrowLeft", rtl: true }).index, 4);
  assert.equal(navigate({ ...state, key: "ArrowRight", rtl: true }).index, 1);
});

test("unknown keys are left alone", () => {
  assert.deepEqual(navigate({ items: fruits, index: 2, key: "Enter" }), { index: 2, handled: false });
  assert.deepEqual(navigate({ items: fruits, index: 2, key: "a" }), { index: 2, handled: false });
});

test("an empty or fully disabled widget reports -1", () => {
  assert.deepEqual(navigate({ items: [], key: "ArrowDown" }), { index: -1, handled: true });
  const off = [{ disabled: true }, { disabled: true }];
  assert.deepEqual(navigate({ items: off, key: "ArrowDown" }), { index: -1, handled: true });
});

test("a custom isDisabled predicate drives flat navigation", () => {
  const numbers = [1, 2, 3, 4, 5];
  const options = { isDisabled: (n) => n % 2 === 0 };
  assert.equal(navigate({ items: numbers, index: 0, key: "ArrowDown", ...options }).index, 2);
  assert.equal(navigate({ items: numbers, index: 2, key: "ArrowDown", ...options }).index, 4);
});

// ---------------------------------------------------------------------------
// Grid navigation
// ---------------------------------------------------------------------------

const cells = Array.from({ length: 9 }, (_, i) => `cell ${i}`);

test("a grid moves sideways inside the row only", () => {
  const grid = { items: cells, cols: 3, index: 1 };
  assert.equal(navigate({ ...grid, key: "ArrowRight" }).index, 2);
  assert.equal(navigate({ ...grid, key: "ArrowRight", wrap: false }).index, 2);
  assert.equal(navigate({ ...grid, index: 3, key: "ArrowLeft", wrap: false }).index, 3, "no jump to the previous row");
  assert.equal(navigate({ ...grid, index: 3, key: "ArrowLeft", wrap: true }).index, 5, "wraps within the row");
});

test("a grid moves a whole row vertically and wraps around the column", () => {
  const grid = { items: cells, cols: 3, index: 1 };
  assert.equal(navigate({ ...grid, key: "ArrowDown" }).index, 4);
  assert.equal(navigate({ ...grid, index: 7, key: "ArrowDown" }).index, 1);
  assert.equal(navigate({ ...grid, index: 1, key: "ArrowUp" }).index, 7);
  assert.equal(navigate({ ...grid, index: 1, key: "ArrowUp", wrap: false }).index, 1);
});

test("a grid skips disabled cells in both axes", () => {
  const items = cells.map((c, i) => (i === 4 || i === 7 ? { label: c, disabled: true } : c));
  const grid = { items, cols: 3, index: 1 };
  assert.equal(navigate({ ...grid, key: "ArrowDown" }).index, 1 + 0, "column 1 has no usable cell below, so it stays");
  assert.equal(navigate({ ...grid, index: 3, key: "ArrowDown" }).index, 6);
  assert.equal(navigate({ ...grid, index: 3, key: "ArrowRight" }).index, 5);
});

test("a grid's last row may be short", () => {
  const items = cells.slice(0, 7);
  assert.equal(navigate({ items, cols: 3, index: 3, key: "ArrowDown" }).index, 6);
  assert.equal(navigate({ items, cols: 3, index: 6, key: "ArrowDown" }).index, 0, "wraps to the top of the column");
  assert.equal(navigate({ items, cols: 3, index: 6, key: "ArrowRight", wrap: false }).index, 6);
});

test("a grid still honours Home, End and paging across the whole set", () => {
  const grid = { items: cells, cols: 3, index: 4 };
  assert.equal(navigate({ ...grid, key: "Home" }).index, 0);
  assert.equal(navigate({ ...grid, key: "End" }).index, 8);
  assert.equal(navigate({ ...grid, key: "PageDown" }).index, 8, "a page is longer than the grid");
});

// ---------------------------------------------------------------------------
// Typeahead
// ---------------------------------------------------------------------------

const words = ["Apple", "Apricot", "Banana", "Blueberry", "Avocado", "Cherry"];

test("typeahead jumps to the first match and cycles on repeat", () => {
  assert.deepEqual(resolveTypeahead({ items: words, index: -1, query: "a" }), { index: 0, matched: true });
  assert.equal(resolveTypeahead({ items: words, index: 0, query: "a" }).index, 1);
  assert.equal(resolveTypeahead({ items: words, index: 1, query: "a" }).index, 4);
  assert.equal(resolveTypeahead({ items: words, index: 4, query: "a" }).index, 0, "cycles past the end");
});

test("a repeated character cycles rather than searching for the literal", () => {
  assert.equal(resolveTypeahead({ items: words, index: 0, query: "aa" }).index, 1);
  assert.equal(resolveTypeahead({ items: words, index: 1, query: "aaa" }).index, 4);
});

test("a multi-character query narrows to its prefix", () => {
  assert.equal(resolveTypeahead({ items: words, index: -1, query: "ap" }).index, 0);
  assert.equal(resolveTypeahead({ items: words, index: 0, query: "ap" }).index, 1);
  assert.equal(resolveTypeahead({ items: words, index: -1, query: "bl" }).index, 3);
});

test("typeahead is case-insensitive and tolerates missing labels", () => {
  assert.equal(resolveTypeahead({ items: words, index: -1, query: "BAN" }).index, 2);
  const loose = [{ text: "Korma" }, { label: "Kofta" }, { id: 3 }];
  assert.equal(resolveTypeahead({ items: loose, index: -1, query: "ko" }).index, 0);
  assert.equal(resolveTypeahead({ items: loose, index: 0, query: "kof" }).index, 1);
  assert.deepEqual(resolveTypeahead({ items: loose, index: 1, query: "zz" }), { index: 1, matched: false });
});

test("typeahead skips disabled items and supports a custom label", () => {
  const items = [
    { label: "Apple" },
    { label: "Apricot", disabled: true },
    { label: "Avocado" },
  ];
  assert.equal(resolveTypeahead({ items, index: -1, query: "ap" }).index, 0);
  assert.equal(resolveTypeahead({ items, index: 0, query: "a" }).index, 2);

  const records = [{ name: "Gita" }, { name: "Gopal" }];
  const labelOf = (r) => r.name;
  assert.equal(resolveTypeahead({ items: records, index: -1, query: "go", labelOf }).index, 1);
});

test("typeahead does not cycle when wrap is off", () => {
  assert.deepEqual(resolveTypeahead({ items: words, index: 4, query: "a", wrap: false }), {
    index: 4,
    matched: false,
  });
});

test("an empty query leaves focus alone", () => {
  assert.deepEqual(resolveTypeahead({ items: words, index: 2, query: "" }), { index: 2, matched: false });
  assert.deepEqual(resolveTypeahead({ items: [], index: -1, query: "a" }), { index: -1, matched: false });
});

// ---------------------------------------------------------------------------
// Typeahead buffer
// ---------------------------------------------------------------------------

test("the buffer accumulates keystrokes until the pause expires", () => {
  let clock = 0;
  const buffer = createTypeaheadBuffer({ timeout: 500, now: () => clock });

  clock = 1000;
  assert.equal(buffer.push("b"), "b");
  clock = 1300;
  assert.equal(buffer.push("a"), "ba");
  clock = 1600;
  assert.equal(buffer.push("n"), "ban");
  clock = 2200;
  assert.equal(buffer.push("c"), "c", "the pause cleared the query");
  assert.equal(buffer.value, "c");
  assert.equal(buffer.lastAt, 2200);
});

test("the buffer can be cleared and defaults its timeout", () => {
  let clock = 0;
  const buffer = createTypeaheadBuffer({ now: () => clock });
  clock = 10;
  buffer.push("x");
  clock = 10 + DEFAULT_TYPEAHEAD_TIMEOUT + 1;
  assert.equal(buffer.push("y"), "y", "expires at the default timeout");

  buffer.clear();
  assert.equal(buffer.value, "");
  assert.equal(buffer.lastAt, -Infinity);
});

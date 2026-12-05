import test from "node:test";
import assert from "node:assert/strict";

import {
  SizeIndex,
  VirtualList,
  clamp,
  computeWindow,
  offsetForIndex,
} from "./virtual-list.js";

const sizes = (list) => new SizeIndex(list.length, 0 + list[0]);
const build = (list) => {
  const index = new SizeIndex(list.length, 1);
  list.forEach((size, i) => index.set(i, size));
  return index;
};

test("SizeIndex starts every item at the default size", () => {
  const index = new SizeIndex(5, 40);
  assert.equal(index.count, 5);
  assert.equal(index.totalSize, 200);
  for (let i = 0; i <= 5; i += 1) assert.equal(index.offsetOf(i), i * 40);
});

test("SizeIndex handles an empty list", () => {
  const index = new SizeIndex(0, 30);
  assert.equal(index.count, 0);
  assert.equal(index.totalSize, 0);
  assert.equal(index.offsetOf(0), 0);
  assert.equal(index.indexAt(0), 0);
  assert.equal(index.indexAt(500), 0);
});

test("SizeIndex.set reports the delta and updates totals", () => {
  const index = new SizeIndex(3, 10);
  assert.equal(index.set(1, 25), 15);
  assert.equal(index.totalSize, 45);
  assert.equal(index.offsetOf(2), 35);
  assert.equal(index.sizeOf(1), 25);
  assert.equal(index.set(1, 25), 0, "re-setting the same size is a no-op");
  assert.equal(index.set(1, 5), -20);
  assert.equal(index.totalSize, 25);
});

test("SizeIndex offsets match a naive prefix sum", () => {
  const list = [12, 48, 7, 33, 90, 1, 64, 18, 27, 55];
  const index = build(list);
  let running = 0;
  for (let i = 0; i < list.length; i += 1) {
    assert.equal(index.offsetOf(i), running, `offset of ${i}`);
    assert.equal(index.sizeOf(i), list[i], `size of ${i}`);
    running += list[i];
  }
  assert.equal(index.offsetOf(list.length), running);
  assert.equal(index.totalSize, running);
});

test("SizeIndex.indexAt finds the item containing an offset", () => {
  const index = build([100, 50, 50, 200]);
  assert.equal(index.indexAt(0), 0);
  assert.equal(index.indexAt(99.9), 0);
  assert.equal(index.indexAt(100), 1, "a boundary belongs to the item starting there");
  assert.equal(index.indexAt(149), 1);
  assert.equal(index.indexAt(150), 2);
  assert.equal(index.indexAt(199), 2);
  assert.equal(index.indexAt(200), 3);
  assert.equal(index.indexAt(399), 3);
  assert.equal(index.indexAt(400), 3, "past the end clamps to the last item");
  assert.equal(index.indexAt(-20), 0);
});

test("SizeIndex.indexAt agrees with a linear scan over many items", () => {
  const list = Array.from({ length: 200 }, (_, i) => 10 + ((i * 37) % 61));
  const index = build(list);
  const offsets = [];
  let running = 0;
  for (const size of list) {
    offsets.push(running);
    running += size;
  }
  for (let probe = 0; probe < running; probe += 17) {
    let expected = 0;
    while (expected < list.length - 1 && offsets[expected + 1] <= probe) expected += 1;
    assert.equal(index.indexAt(probe), expected, `offset ${probe}`);
  }
});

test("SizeIndex rejects nonsense", () => {
  assert.throws(() => new SizeIndex(-1, 10), RangeError);
  assert.throws(() => new SizeIndex(1.5, 10), TypeError);
  assert.throws(() => new SizeIndex(3, 0), RangeError);
  assert.throws(() => new SizeIndex(3, -4), RangeError);
  const index = new SizeIndex(2, 10);
  assert.throws(() => index.offsetOf(3), RangeError);
  assert.throws(() => index.sizeOf(2), RangeError);
  assert.throws(() => index.set(2, 5), RangeError);
  assert.throws(() => index.set(0, -1), RangeError);
  assert.throws(() => index.indexAt(Number.NaN), TypeError);
});

test("computeWindow renders exactly the visible fixed-height items", () => {
  const index = new SizeIndex(1000, 40);
  const win = computeWindow(index, { scrollOffset: 0, viewportSize: 200, overscan: 0 });
  assert.equal(win.start, 0);
  assert.equal(win.end, 5);
  assert.equal(win.offset, 0);
  assert.equal(win.padTop, 0);
  assert.equal(win.padBottom, 40000 - 200);
  assert.equal(win.totalSize, 40000);
});

test("computeWindow includes a partially visible item at the bottom", () => {
  const index = new SizeIndex(100, 40);
  const win = computeWindow(index, { scrollOffset: 0, viewportSize: 201, overscan: 0 });
  assert.equal(win.end, 6, "the item cut by the viewport edge is rendered");
});

test("computeWindow starts at the item covering the scroll offset", () => {
  const index = new SizeIndex(100, 40);
  const win = computeWindow(index, { scrollOffset: 100, viewportSize: 80, overscan: 0 });
  assert.equal(win.start, 2);
  assert.equal(win.end, 5);
  assert.equal(win.offset, 80);
  assert.equal(win.padTop, 80);
});

test("computeWindow adds overscan on both sides and clamps at the edges", () => {
  const index = new SizeIndex(100, 40);
  const top = computeWindow(index, { scrollOffset: 0, viewportSize: 80, overscan: 3 });
  assert.equal(top.start, 0);
  assert.equal(top.end, 5);

  const middle = computeWindow(index, { scrollOffset: 400, viewportSize: 80, overscan: 2 });
  assert.equal(middle.start, 8);
  assert.equal(middle.end, 14);

  const bottom = computeWindow(index, { scrollOffset: 3920, viewportSize: 80, overscan: 3 });
  assert.equal(bottom.start, 95);
  assert.equal(bottom.end, 100);
  assert.equal(bottom.padBottom, 0);
});

test("computeWindow copes with variable heights", () => {
  const index = build([100, 20, 20, 20, 100, 20]);
  const win = computeWindow(index, { scrollOffset: 0, viewportSize: 150, overscan: 0 });
  assert.equal(win.start, 0);
  assert.equal(win.end, 4, "the 100px item that crosses the fold is not needed");
  assert.equal(win.offset, 0);
  assert.equal(win.padBottom, 280 - 160);
});

test("computeWindow keeps the window non-empty for a zero-height viewport", () => {
  const index = new SizeIndex(10, 30);
  const win = computeWindow(index, { scrollOffset: 60, viewportSize: 0, overscan: 0 });
  assert.equal(win.start, 2);
  assert.equal(win.end, 3);
  assert.equal(win.size, 1);
});

test("computeWindow pads the whole list when nothing fits", () => {
  const index = new SizeIndex(0, 30);
  const win = computeWindow(index, { scrollOffset: 0, viewportSize: 500 });
  assert.deepEqual(
    { start: win.start, end: win.end, padTop: win.padTop, padBottom: win.padBottom },
    { start: 0, end: 0, padTop: 0, padBottom: 0 },
  );
});

test("computeWindow padding always reconstructs the total size", () => {
  const index = build(Array.from({ length: 60 }, (_, i) => 20 + (i % 7) * 11));
  for (let offset = 0; offset < index.totalSize; offset += 97) {
    const win = computeWindow(index, { scrollOffset: offset, viewportSize: 300, overscan: 2 });
    assert.equal(win.padTop, win.offset);
    assert.equal(win.padTop + win.padBottom <= index.totalSize, true);
    assert.equal(win.end - win.start, win.size);
  }
});

test("computeWindow validates its input", () => {
  const index = new SizeIndex(10, 10);
  assert.throws(() => computeWindow({ count: 3 }), TypeError);
  assert.throws(() => computeWindow(index, { scrollOffset: -1 }), RangeError);
  assert.throws(() => computeWindow(index, { viewportSize: Number.NaN }), TypeError);
  assert.throws(() => computeWindow(index, { overscan: -1 }), RangeError);
});

test("offsetForIndex aligns to start, end, centre and nearest", () => {
  const index = new SizeIndex(100, 50);
  assert.equal(offsetForIndex(index, 4, { align: "start" }), 200);
  assert.equal(offsetForIndex(index, 4, { align: "end", viewportSize: 100 }), 150);
  assert.equal(offsetForIndex(index, 4, { align: "center", viewportSize: 100 }), 175);

  // nearest: already visible, so nothing moves
  assert.equal(offsetForIndex(index, 4, { align: "nearest", viewportSize: 100, currentOffset: 190 }), 190);
  // nearest: above the viewport
  assert.equal(offsetForIndex(index, 2, { align: "nearest", viewportSize: 100, currentOffset: 400 }), 100);
  // nearest: below the viewport
  assert.equal(offsetForIndex(index, 20, { align: "nearest", viewportSize: 100, currentOffset: 0 }), 950);
});

test("offsetForIndex clamps to the scrollable range", () => {
  const index = new SizeIndex(10, 50);
  assert.equal(offsetForIndex(index, 0, { align: "center", viewportSize: 100 }), 0);
  assert.equal(offsetForIndex(index, 9, { align: "start", viewportSize: 100 }), 400);
  assert.equal(offsetForIndex(index, 0, { align: "end", viewportSize: 500 }), 0);
});

test("offsetForIndex rejects bad targets and alignments", () => {
  const index = new SizeIndex(5, 20);
  assert.throws(() => offsetForIndex(index, 5), RangeError);
  assert.throws(() => offsetForIndex(index, -1), RangeError);
  assert.throws(() => offsetForIndex(index, 1, { align: "middle" }), TypeError);
  assert.throws(() => offsetForIndex(new SizeIndex(0, 20), 0), RangeError);
});

test("clamp constrains and validates", () => {
  assert.equal(clamp(5, 0, 10), 5);
  assert.equal(clamp(-5, 0, 10), 0);
  assert.equal(clamp(50, 0, 10), 10);
  assert.throws(() => clamp(1, 10, 0), RangeError);
  assert.throws(() => clamp(Number.NaN, 0, 1), TypeError);
});

test("VirtualList remembers the viewport between calls", () => {
  const list = new VirtualList({ count: 200, size: 30, overscan: 1 });
  assert.equal(list.totalSize, 6000);
  list.setViewport({ scrollOffset: 300, viewportSize: 120 });
  const win = list.window();
  assert.equal(win.start, 9);
  assert.equal(win.end, 15);
  assert.equal(list.scrollOffset, 300);
});

test("VirtualList.measure keeps content stable when an item above the viewport grows", () => {
  const list = new VirtualList({ count: 50, size: 20, viewportSize: 100, overscan: 0 });
  list.setViewport({ scrollOffset: 400, viewportSize: 100 });

  const { delta, scrollOffset } = list.measure(2, 60);
  assert.equal(delta, 40);
  assert.equal(scrollOffset, 440, "the scroll offset follows the height change");
  assert.equal(list.window().start, 20, "the same item stays at the top");

  // A measurement inside the viewport must not move the scroll position.
  list.measure(25, 30);
  assert.equal(list.scrollOffset, 440);
});

test("VirtualList.measure ignores no-op measurements", () => {
  const list = new VirtualList({ count: 10, size: 20, viewportSize: 40 });
  list.setViewport({ scrollOffset: 100, viewportSize: 40 });
  assert.deepEqual(list.measure(1, 20), { delta: 0, scrollOffset: 100 });
  assert.throws(() => list.measure(10, 20), RangeError);
});

test("VirtualList.scrollToIndex moves the remembered offset", () => {
  const list = new VirtualList({ count: 100, size: 25, viewportSize: 200, overscan: 0 });
  assert.equal(list.scrollToIndex(40), 1000);
  assert.equal(list.scrollOffset, 1000);
  assert.equal(list.window().start, 40);
  assert.equal(list.scrollToIndex(99, { align: "end" }), 2300);
});

test("VirtualList follows a shrinking list without leaving a stale offset", () => {
  const list = new VirtualList({ count: 3, size: 100, viewportSize: 250 });
  list.setViewport({ scrollOffset: 100, viewportSize: 250 });
  list.measure(0, 10);
  const win = list.window();
  assert.equal(win.totalSize, 210);
  assert.equal(win.start, 0);
  assert.equal(win.end, 3);
});

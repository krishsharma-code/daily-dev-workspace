/**
 * virtual-list — windowing maths for long lists, kept out of the DOM.
 *
 * A virtual list has one job: given a scroll offset, a viewport height and a
 * pile of item sizes, say which items to render and where the rendered block
 * starts. That is arithmetic, not layout, so this module does no DOM work at
 * all: it never touches `document`, never reads `getBoundingClientRect` and
 * runs unchanged in Node. You render the window; the module decides it.
 *
 * Sizes live in a Fenwick (binary indexed) tree, so a prefix sum, a lookup by
 * offset and a re-measure are all O(log n) even with 100,000 variable-height
 * rows. Naive prefix-sum arrays make measurement O(n) per row, which is the
 * classic reason a variable-height list stutters while scrolling.
 *
 * Dependency-free ES module.
 */

const EPSILON = 1e-9;

function assertFinite(value, name) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new TypeError(`${name} must be a finite number, got ${String(value)}`);
  }
}

function assertSize(value, name) {
  assertFinite(value, name);
  if (value < 0) throw new RangeError(`${name} must be zero or greater, got ${value}`);
}

function assertInteger(value, name, min = 0) {
  if (!Number.isInteger(value)) throw new TypeError(`${name} must be an integer, got ${String(value)}`);
  if (value < min) throw new RangeError(`${name} must be at least ${min}, got ${value}`);
}

function assertCount(index) {
  if (!(index instanceof SizeIndex)) {
    throw new TypeError("expected a SizeIndex as the first argument");
  }
}

/** Clamp `value` into the inclusive range [min, max]. */
export function clamp(value, min, max) {
  assertFinite(value, "value");
  assertFinite(min, "min");
  assertFinite(max, "max");
  if (min > max) throw new RangeError(`min (${min}) must not exceed max (${max})`);
  return Math.min(Math.max(value, min), max);
}

/**
 * Item sizes with O(log n) prefix sums, offset lookups and updates.
 *
 * `offsetOf(i)` is the pixel offset at which item `i` starts, which is also
 * the total height of every item before it — the single number a virtual
 * list needs for `translateY` and for spacer heights.
 */
export class SizeIndex {
  #tree;
  #count;
  #total;

  /**
   * @param {number} count Number of items (integer, zero or more).
   * @param {number} defaultSize Size of every item until it is measured.
   */
  constructor(count = 0, defaultSize = 1) {
    assertInteger(count, "count");
    assertSize(defaultSize, "defaultSize");
    if (defaultSize === 0) throw new RangeError("defaultSize must be greater than zero");

    this.#count = count;
    this.#tree = new Float64Array(count + 1);
    this.#total = count * defaultSize;

    for (let i = 1; i <= count; i += 1) this.#tree[i] = defaultSize;
    for (let i = 1; i <= count; i += 1) {
      const parent = i + (i & -i);
      if (parent <= count) this.#tree[parent] += this.#tree[i];
    }
  }

  /** Number of items. */
  get count() {
    return this.#count;
  }

  /** Height of the whole list in pixels. */
  get totalSize() {
    return this.#total;
  }

  #prefix(n) {
    let sum = 0;
    for (let i = n; i > 0; i -= i & -i) sum += this.#tree[i];
    return sum;
  }

  /**
   * Pixel offset at which item `index` starts. Accepts `index === count`,
   * which returns the total size, so `offsetOf(i + 1)` is always valid.
   */
  offsetOf(index) {
    assertInteger(index, "index");
    if (index > this.#count) {
      throw new RangeError(`index ${index} is beyond the list (count ${this.#count})`);
    }
    return this.#prefix(index);
  }

  /** Size of a single item. */
  sizeOf(index) {
    assertInteger(index, "index");
    if (index >= this.#count) {
      throw new RangeError(`index ${index} is outside the list (count ${this.#count})`);
    }
    return this.#prefix(index + 1) - this.#prefix(index);
  }

  /**
   * Record a measured size. Returns the change in total size, which the
   * caller adds to the scroll offset to keep content from jumping.
   */
  set(index, size) {
    assertInteger(index, "index");
    if (index >= this.#count) {
      throw new RangeError(`index ${index} is outside the list (count ${this.#count})`);
    }
    assertSize(size, "size");

    const delta = size - this.sizeOf(index);
    if (delta === 0) return 0;
    for (let i = index + 1; i <= this.#count; i += i & -i) this.#tree[i] += delta;
    this.#total += delta;
    return delta;
  }

  /**
   * Index of the item covering pixel `offset`. Offsets before the first item
   * give `0`, offsets past the end give `count - 1`, and an empty list gives
   * `0`. An offset sitting exactly on a boundary belongs to the item that
   * starts there.
   */
  indexAt(offset) {
    assertFinite(offset, "offset");
    if (this.#count === 0) return 0;
    if (offset <= 0) return 0;
    if (offset >= this.#total) return this.#count - 1;

    // Binary lifting over the Fenwick tree: the largest k with prefix(k) <= offset.
    let pos = 0;
    let remaining = offset;
    let step = 1;
    while (step * 2 <= this.#count) step *= 2;
    for (; step > 0; step >>= 1) {
      const next = pos + step;
      if (next <= this.#count && this.#tree[next] <= remaining + EPSILON) {
        pos = next;
        remaining -= this.#tree[next];
      }
    }
    return Math.min(pos, this.#count - 1);
  }
}

/**
 * Which items to render for a given scroll position.
 *
 * @param {SizeIndex} index Sizes for the list.
 * @param {object} [options]
 * @param {number} [options.scrollOffset=0] Pixels scrolled past the top.
 * @param {number} [options.viewportSize=0] Visible height in pixels.
 * @param {number} [options.overscan=3] Extra items rendered on each side.
 * @returns {{start:number, end:number, offset:number, totalSize:number,
 *            padTop:number, padBottom:number, count:number, size:number}}
 *   `start` is inclusive and `end` is exclusive; `offset` is the pixel offset
 *   of `start`, so `padTop === offset` and `padBottom` fills the rest.
 */
export function computeWindow(index, { scrollOffset = 0, viewportSize = 0, overscan = 3 } = {}) {
  assertCount(index);
  assertSize(scrollOffset, "scrollOffset");
  assertSize(viewportSize, "viewportSize");
  assertInteger(overscan, "overscan");

  const { count, totalSize } = index;
  if (count === 0) {
    return { start: 0, end: 0, offset: 0, totalSize: 0, padTop: 0, padBottom: 0, count: 0, size: 0 };
  }

  const top = Math.min(scrollOffset, Math.max(0, totalSize - 1));
  const bottom = top + viewportSize;

  const startIndex = index.indexAt(top);
  // The window ends at the first item that starts at or after `bottom`,
  // unless `bottom` falls inside an item, in which case that item is included.
  let endIndex = index.indexAt(bottom);
  if (index.offsetOf(endIndex) + EPSILON < bottom) endIndex += 1;
  if (viewportSize <= 0) endIndex = startIndex + 1;

  const start = Math.max(0, startIndex - overscan);
  const end = Math.min(count, Math.max(endIndex, startIndex + 1) + overscan);
  const offset = index.offsetOf(start);

  return {
    start,
    end,
    offset,
    totalSize,
    padTop: offset,
    padBottom: totalSize - index.offsetOf(end),
    count,
    size: end - start,
  };
}

/**
 * Scroll offset that brings item `target` into view.
 *
 * Alignments: `start` (top edge), `end` (bottom edge), `center`, and
 * `nearest` (move only if the item is currently out of view, using
 * `currentOffset`). The result is clamped to the scrollable range.
 */
export function offsetForIndex(index, target, { align = "start", viewportSize = 0, currentOffset = 0 } = {}) {
  assertCount(index);
  assertInteger(target, "target");
  if (index.count === 0) throw new RangeError("cannot align an item in an empty list");
  if (target >= index.count) {
    throw new RangeError(`target ${target} is outside the list (count ${index.count})`);
  }
  assertSize(viewportSize, "viewportSize");
  assertSize(currentOffset, "currentOffset");

  const start = index.offsetOf(target);
  const size = index.sizeOf(target);
  let offset;

  switch (align) {
    case "start":
      offset = start;
      break;
    case "end":
      offset = start + size - viewportSize;
      break;
    case "center":
      offset = start - (viewportSize - size) / 2;
      break;
    case "nearest":
      offset = currentOffset;
      if (start < currentOffset) offset = start;
      else if (start + size > currentOffset + viewportSize) offset = start + size - viewportSize;
      break;
    default:
      throw new TypeError(`unknown align "${align}"; use start, end, center or nearest`);
  }

  return clamp(offset, 0, Math.max(0, index.totalSize - viewportSize));
}

/**
 * Stateful wrapper: keeps the last viewport, measures items and holds the
 * scroll offset steady when something above the viewport changes height.
 *
 * ```js
 * const list = new VirtualList({ count: rows.length, size: 44 });
 * const win = list.window({ scrollOffset: el.scrollTop, viewportSize: el.clientHeight });
 * ```
 */
export class VirtualList {
  #index;
  #overscan;
  #scrollOffset;
  #viewportSize;

  constructor({ count = 0, size = 1, overscan = 3, scrollOffset = 0, viewportSize = 0 } = {}) {
    this.#index = new SizeIndex(count, size);
    assertInteger(overscan, "overscan");
    assertSize(scrollOffset, "scrollOffset");
    assertSize(viewportSize, "viewportSize");
    this.#overscan = overscan;
    this.#scrollOffset = scrollOffset;
    this.#viewportSize = viewportSize;
  }

  get index() {
    return this.#index;
  }

  get count() {
    return this.#index.count;
  }

  get totalSize() {
    return this.#index.totalSize;
  }

  get scrollOffset() {
    return this.#scrollOffset;
  }

  get viewportSize() {
    return this.#viewportSize;
  }

  /** Update the remembered scroll position and viewport height. */
  setViewport({ scrollOffset = this.#scrollOffset, viewportSize = this.#viewportSize } = {}) {
    assertSize(scrollOffset, "scrollOffset");
    assertSize(viewportSize, "viewportSize");
    this.#scrollOffset = scrollOffset;
    this.#viewportSize = viewportSize;
    return this;
  }

  /** The window for the remembered viewport. */
  window() {
    return computeWindow(this.#index, {
      scrollOffset: this.#scrollOffset,
      viewportSize: this.#viewportSize,
      overscan: this.#overscan,
    });
  }

  /**
   * Record a measured height. When the item sits entirely above the viewport,
   * the scroll offset moves by the same delta, so the content under the
   * cursor stays put. Returns `{ delta, scrollOffset }` for the caller to
   * apply to the scroll container.
   */
  measure(target, size) {
    assertInteger(target, "target");
    if (target >= this.#index.count) {
      throw new RangeError(`target ${target} is outside the list (count ${this.#index.count})`);
    }
    assertSize(size, "size");

    const start = this.#index.offsetOf(target);
    const oldSize = this.#index.sizeOf(target);
    const delta = this.#index.set(target, size);

    if (delta !== 0 && start + oldSize <= this.#scrollOffset) {
      this.#scrollOffset = Math.max(0, this.#scrollOffset + delta);
    }
    return { delta, scrollOffset: this.#scrollOffset };
  }

  /** Move the remembered scroll offset so item `target` is aligned. */
  scrollToIndex(target, { align = "start" } = {}) {
    this.#scrollOffset = offsetForIndex(this.#index, target, {
      align,
      viewportSize: this.#viewportSize,
      currentOffset: this.#scrollOffset,
    });
    return this.#scrollOffset;
  }
}

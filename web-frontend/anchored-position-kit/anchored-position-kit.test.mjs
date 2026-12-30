import test from "node:test";
import assert from "node:assert/strict";

import {
  alignOf,
  availableSpace,
  bestPlacement,
  computePosition,
  oppositePlacement,
  parsePlacement,
  sideOf,
} from "./anchored-position-kit.js";

const VIEWPORT = { width: 1000, height: 800 };
const ANCHOR = { left: 400, top: 300, width: 100, height: 40 };
const FLOATING = { width: 200, height: 100 };

function place(overrides = {}) {
  return computePosition({
    anchor: ANCHOR,
    floating: FLOATING,
    viewport: VIEWPORT,
    gap: 8,
    padding: 8,
    ...overrides,
  });
}

/* ------------------------------------------------------------------ */
/* Placement strings                                                   */
/* ------------------------------------------------------------------ */

test("parsePlacement reads a bare side as centred", () => {
  assert.deepEqual(parsePlacement("bottom"), {
    side: "bottom",
    align: "center",
    placement: "bottom",
  });
});

test("parsePlacement reads side and alignment", () => {
  assert.deepEqual(parsePlacement("top-start"), {
    side: "top",
    align: "start",
    placement: "top-start",
  });
  assert.deepEqual(parsePlacement("LEFT-END"), {
    side: "left",
    align: "end",
    placement: "left-end",
  });
});

test("parsePlacement rejects unknown sides, alignments and shapes", () => {
  assert.throws(() => parsePlacement("middle"), RangeError);
  assert.throws(() => parsePlacement("bottom-middle"), RangeError);
  assert.throws(() => parsePlacement("bottom-start-end"), RangeError);
  assert.throws(() => parsePlacement(""), RangeError);
  assert.throws(() => parsePlacement(42), TypeError);
});

test("sideOf and alignOf pull the parts out", () => {
  assert.equal(sideOf("right-end"), "right");
  assert.equal(alignOf("right-end"), "end");
  assert.equal(sideOf("top"), "top");
  assert.equal(alignOf("top"), "center");
});

test("oppositePlacement mirrors the side and keeps the alignment", () => {
  assert.equal(oppositePlacement("bottom-start"), "top-start");
  assert.equal(oppositePlacement("top-end"), "bottom-end");
  assert.equal(oppositePlacement("left"), "right");
  assert.equal(oppositePlacement("right-center"), "left");
});

/* ------------------------------------------------------------------ */
/* Raw placement maths                                                 */
/* ------------------------------------------------------------------ */

test("bottom placements sit below the anchor with the right alignment", () => {
  const start = place({ placement: "bottom-start" });
  assert.deepEqual([start.x, start.y], [400, 348]);
  const centred = place({ placement: "bottom" });
  assert.deepEqual([centred.x, centred.y], [350, 348]);
  const end = place({ placement: "bottom-end" });
  assert.deepEqual([end.x, end.y], [300, 348]);
});

test("top placements sit above the anchor", () => {
  const start = place({ placement: "top-start" });
  assert.deepEqual([start.x, start.y], [400, 192]);
  const centred = place({ placement: "top" });
  assert.deepEqual([centred.x, centred.y], [350, 192]);
  const end = place({ placement: "top-end" });
  assert.deepEqual([end.x, end.y], [300, 192]);
});

test("right placements sit beside the anchor", () => {
  const start = place({ placement: "right-start" });
  assert.deepEqual([start.x, start.y], [508, 300]);
  const centred = place({ placement: "right" });
  assert.deepEqual([centred.x, centred.y], [508, 270]);
  const end = place({ placement: "right-end" });
  assert.deepEqual([end.x, end.y], [508, 240]);
});

test("left placements sit beside the anchor on the left", () => {
  const start = place({ placement: "left-start" });
  assert.deepEqual([start.x, start.y], [192, 300]);
  const centred = place({ placement: "left" });
  assert.deepEqual([centred.x, centred.y], [192, 270]);
  const end = place({ placement: "left-end" });
  assert.deepEqual([end.x, end.y], [192, 240]);
});

test("gap is the distance between anchor edge and floating edge", () => {
  const flush = place({ placement: "bottom-start", gap: 0 });
  assert.equal(flush.y, 340);
  const wide = place({ placement: "right-start", gap: 24 });
  assert.equal(wide.x, 524);
});

test("a floating box that fits is not flipped or shifted", () => {
  const result = place({ placement: "bottom-start" });
  assert.equal(result.placement, "bottom-start");
  assert.equal(result.side, "bottom");
  assert.equal(result.align, "start");
  assert.equal(result.flipped, false);
  assert.equal(result.shifted, false);
  assert.deepEqual(result.overflow, { top: 0, right: 0, bottom: 0, left: 0 });
  assert.equal(result.arrow, null);
});

test("default placement is bottom-start with gap 8 and padding 8", () => {
  const result = computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: VIEWPORT });
  assert.equal(result.placement, "bottom-start");
  assert.deepEqual([result.x, result.y], [400, 348]);
});

test("anchor given as x/y instead of left/top behaves the same", () => {
  const xy = place({ anchor: { x: 400, y: 300, width: 100, height: 40 } });
  const ltrb = place({
    anchor: { left: 400, top: 300, right: 500, bottom: 340 },
  });
  assert.deepEqual([xy.x, xy.y], [400, 348]);
  assert.deepEqual([ltrb.x, ltrb.y], [400, 348]);
});

/* ------------------------------------------------------------------ */
/* Flip                                                                */
/* ------------------------------------------------------------------ */

test("flip moves to the opposite side when the preferred side overflows", () => {
  const result = place({
    anchor: { left: 400, top: 740, width: 100, height: 40 },
    placement: "bottom-start",
  });
  assert.equal(result.placement, "top-start");
  assert.equal(result.flipped, true);
  assert.equal(result.side, "top");
  assert.deepEqual([result.x, result.y], [400, 632]);
  assert.deepEqual(result.overflow, { top: 0, right: 0, bottom: 0, left: 0 });
});

test("flip:false keeps the requested side and reports the overflow", () => {
  const result = place({
    anchor: { left: 400, top: 740, width: 100, height: 40 },
    placement: "bottom-start",
    flip: false,
  });
  assert.equal(result.placement, "bottom-start");
  assert.equal(result.flipped, false);
  assert.equal(result.y, 788);
  assert.equal(result.overflow.bottom, 96);
});

test("flip picks the opposite side on a left-edge overflow", () => {
  const result = place({
    anchor: { left: 20, top: 300, width: 40, height: 40 },
    placement: "left-start",
  });
  assert.equal(result.placement, "right-start");
  assert.equal(result.flipped, true);
  assert.deepEqual([result.x, result.y], [68, 300]);
});

test("fallbackPlacements are tried in order after the preferred side", () => {
  const result = place({
    anchor: { left: 100, top: 350, width: 100, height: 100 },
    floating: { width: 200, height: 400 },
    placement: "bottom-start",
    fallbackPlacements: ["left-start", "right-start", "top-start"],
  });
  // bottom and top both overflow; left overflows the left edge; right fits.
  assert.equal(result.placement, "right-start");
  assert.equal(result.flipped, true);
  assert.deepEqual([result.x, result.y], [208, 350]);
});

test("when nothing fits, the candidate with the least overflow wins", () => {
  const result = place({
    anchor: { left: 100, top: 80, width: 100, height: 40 },
    floating: { width: 250, height: 150 },
    viewport: { width: 300, height: 200 },
    placement: "bottom-start",
  });
  // bottom and top tie at 86px of overflow, so the preferred one stays.
  assert.equal(result.placement, "bottom-start");
  assert.equal(result.flipped, false);
  assert.equal(result.overflow.bottom, 86);
  assert.equal(result.overflow.top, 0);
});

/* ------------------------------------------------------------------ */
/* Shift                                                               */
/* ------------------------------------------------------------------ */

test("shift slides the box back inside the right edge", () => {
  const result = place({
    anchor: { left: 920, top: 300, width: 60, height: 40 },
    placement: "bottom-start",
  });
  assert.equal(result.placement, "bottom-start");
  assert.equal(result.flipped, false);
  assert.equal(result.shifted, true);
  assert.equal(result.x, 792);
  assert.equal(result.overflow.right, 0);
});

test("shift:false leaves the cross-axis position alone", () => {
  const result = place({
    anchor: { left: 920, top: 300, width: 60, height: 40 },
    placement: "bottom-start",
    shift: false,
  });
  assert.equal(result.shifted, false);
  assert.equal(result.x, 920);
  assert.equal(result.overflow.right, 128);
});

test("shift keeps the left padding gutter", () => {
  const result = place({
    anchor: { left: 0, top: 300, width: 10, height: 40 },
    placement: "bottom-start",
  });
  assert.equal(result.x, 8);
  assert.equal(result.shifted, true);
  assert.equal(result.overflow.left, 0);
});

test("shift clamps the cross axis for left/right placements too", () => {
  const result = place({
    anchor: { left: 400, top: 780, width: 100, height: 10 },
    placement: "right-start",
    padding: 8,
  });
  // right-start fits horizontally (x=508) but its y=780 pushes the box past
  // the bottom edge, so it is clamped to 800 - 8 - 100 = 692.
  assert.equal(result.placement, "right-start");
  assert.equal(result.y, 692);
  assert.equal(result.shifted, true);
  assert.equal(result.overflow.bottom, 0);
});

test("a floating box wider than the viewport stays at the left padding", () => {
  const result = place({
    anchor: { left: 400, top: 300, width: 100, height: 40 },
    floating: { width: 1200, height: 100 },
    placement: "bottom-start",
  });
  assert.equal(result.x, 8);
  assert.equal(result.shifted, true);
  assert.equal(result.overflow.left, 0);
});

/* ------------------------------------------------------------------ */
/* Arrow                                                               */
/* ------------------------------------------------------------------ */

test("arrow is centred on the anchor along the cross axis", () => {
  const result = place({ placement: "bottom-start", arrow: { width: 12, height: 12 } });
  assert.deepEqual(result.arrow, { x: 44, y: -6 });
});

test("arrow sits on the floating edge facing the anchor for every side", () => {
  const arrow = { width: 12, height: 12 };
  const bottom = place({ placement: "bottom-start", arrow });
  assert.equal(bottom.arrow.y, -6);
  const top = place({ placement: "top-start", arrow });
  assert.equal(top.arrow.y, 100 - 6);
  const right = place({ placement: "right-start", arrow });
  assert.equal(right.arrow.x, -6);
  const left = place({ placement: "left-start", arrow });
  assert.equal(left.arrow.x, 200 - 6);
});

test("arrow accepts a plain number as a square size", () => {
  const result = place({ placement: "bottom-start", arrow: 12 });
  assert.deepEqual(result.arrow, { x: 44, y: -6 });
});

test("arrow is clamped to the floating box after a shift", () => {
  const result = place({
    anchor: { left: 0, top: 300, width: 10, height: 40 },
    placement: "bottom-start",
    arrow: { width: 12, height: 12 },
    arrowPadding: 4,
  });
  assert.equal(result.x, 8);
  assert.equal(result.arrow.x, 4);
});

test("arrow follows the anchor centre when the box is centred on it", () => {
  const result = place({ placement: "bottom", arrow: { width: 12, height: 12 } });
  assert.equal(result.x, 350);
  assert.equal(result.arrow.x, 94); // (450 - 350) - 6
});

/* ------------------------------------------------------------------ */
/* availableSpace and bestPlacement                                    */
/* ------------------------------------------------------------------ */

test("availableSpace measures free room on each side", () => {
  assert.deepEqual(
    availableSpace({
      anchor: { left: 100, top: 100, width: 200, height: 50 },
      viewport: VIEWPORT,
      gap: 8,
      padding: 8,
    }),
    { top: 84, right: 684, bottom: 634, left: 84 },
  );
});

test("availableSpace never returns negative room", () => {
  const space = availableSpace({
    anchor: { left: -50, top: 10, width: 200, height: 50 },
    viewport: { width: 100, height: 60 },
    gap: 8,
    padding: 8,
  });
  assert.equal(space.left, 0);
  assert.equal(space.right, 0);
  assert.equal(space.bottom, 0);
});

test("bestPlacement picks the roomiest side when no size is given", () => {
  const placement = bestPlacement({
    anchor: { left: 400, top: 700, width: 100, height: 40 },
    viewport: VIEWPORT,
    gap: 8,
    padding: 8,
  });
  assert.equal(placement, "top-start");
});

test("bestPlacement honours the requested alignment", () => {
  const placement = bestPlacement({
    anchor: { left: 400, top: 700, width: 100, height: 40 },
    viewport: VIEWPORT,
    align: "end",
  });
  assert.equal(placement, "top-end");
  const centred = bestPlacement({
    anchor: { left: 400, top: 700, width: 100, height: 40 },
    viewport: VIEWPORT,
    align: "center",
  });
  assert.equal(centred, "top");
});

test("bestPlacement prefers the first side that fits the floating box", () => {
  const anchor = { left: 400, top: 700, width: 100, height: 40 };
  // bottom has only 44px of room: too small for a 100px-tall box.
  assert.equal(
    bestPlacement({ anchor, viewport: VIEWPORT, floating: { width: 200, height: 100 }, gap: 8, padding: 8 }),
    "top-start",
  );
  // 700px tall fits neither top nor bottom, but right (484px) fits.
  assert.equal(
    bestPlacement({ anchor, viewport: VIEWPORT, floating: { width: 200, height: 700 }, gap: 8, padding: 8 }),
    "right-start",
  );
});

test("bestPlacement rejects an unknown alignment", () => {
  assert.throws(
    () => bestPlacement({ anchor: ANCHOR, viewport: VIEWPORT, align: "middle" }),
    RangeError,
  );
});

/* ------------------------------------------------------------------ */
/* Validation and purity                                               */
/* ------------------------------------------------------------------ */

test("missing or malformed inputs raise clear errors", () => {
  assert.throws(() => computePosition({ floating: FLOATING, viewport: VIEWPORT }), TypeError);
  assert.throws(() => computePosition({ anchor: ANCHOR, viewport: VIEWPORT }), TypeError);
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: { width: -1, height: 10 }, viewport: VIEWPORT }),
    TypeError,
  );
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: { width: 1000 } }),
    TypeError,
  );
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: VIEWPORT, gap: -2 }),
    RangeError,
  );
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: VIEWPORT, padding: Infinity }),
    RangeError,
  );
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: VIEWPORT, placement: "middle" }),
    RangeError,
  );
  assert.throws(
    () => computePosition({ anchor: ANCHOR, floating: FLOATING, viewport: VIEWPORT, arrow: "big" }),
    TypeError,
  );
});

test("inputs are never mutated", () => {
  const anchor = { left: 400, top: 300, width: 100, height: 40 };
  const floating = { width: 200, height: 100 };
  const viewport = { width: 1000, height: 800 };
  const snapshot = JSON.stringify([anchor, floating, viewport]);
  computePosition({ anchor, floating, viewport, arrow: 12 });
  assert.equal(JSON.stringify([anchor, floating, viewport]), snapshot);
});

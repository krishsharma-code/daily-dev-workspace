/**
 * anchored-position-kit — floating-element positioning maths, DOM-free.
 *
 * Dependency-free ES module that runs unchanged in the browser and in Node.
 * It answers the question a popover, tooltip, dropdown or context menu has to
 * answer every time it opens: where does the floating box go, relative to its
 * anchor, without falling off the screen?
 *
 * It does no measuring and touches no DOM: you pass plain rectangles in and get
 * plain coordinates out, so it is trivial to test and to drive from a custom
 * positioning loop (ResizeObserver, scroll listener, …).
 *
 *  - 12 placements: `bottom-start`, `top`, `right-end`, … (a bare side centres
 *    the floating box on the anchor);
 *  - `flip` moves to the opposite side when the preferred side would overflow
 *    the viewport, or tries a caller-supplied `fallbackPlacements` list;
 *  - `shift` slides the floating box along the cross axis to keep it inside the
 *    viewport, with a `padding` gutter;
 *  - optional arrow coordinates, clamped so the arrow never leaves the floating
 *    box even when the box was shifted;
 *  - `availableSpace` / `bestPlacement` for picking a side from free room.
 */

const SIDES = ["top", "right", "bottom", "left"];
const ALIGNS = ["start", "center", "end"];
const OPPOSITE = { top: "bottom", bottom: "top", left: "right", right: "left" };
const SIDE_PREFERENCE = ["bottom", "top", "right", "left"];

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

function isFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function nonNegative(value, fallback, name) {
  if (value == null) return fallback;
  if (!isFiniteNumber(value) || value < 0) {
    throw new RangeError(`${name} must be a non-negative finite number`);
  }
  return value;
}

/** Accept `{left, top, width, height}` or `{x, y, width, height}` (DOMRect works). */
function toRect(rect, name) {
  if (rect == null || typeof rect !== "object") {
    throw new TypeError(`${name} must be an object with left/top/width/height`);
  }
  const left = rect.left ?? rect.x;
  const top = rect.top ?? rect.y;
  let width = rect.width;
  if (width == null && isFiniteNumber(rect.right) && isFiniteNumber(left)) {
    width = rect.right - left;
  }
  let height = rect.height;
  if (height == null && isFiniteNumber(rect.bottom) && isFiniteNumber(top)) {
    height = rect.bottom - top;
  }
  if (!isFiniteNumber(left) || !isFiniteNumber(top)) {
    throw new TypeError(`${name} needs a finite left/x and top/y`);
  }
  if (!isFiniteNumber(width) || !isFiniteNumber(height) || width < 0 || height < 0) {
    throw new TypeError(`${name} needs a non-negative width and height`);
  }
  return { left, top, width, height, right: left + width, bottom: top + height };
}

function toSize(size, name) {
  if (size == null || typeof size !== "object") {
    throw new TypeError(`${name} must be an object with width and height`);
  }
  const { width, height } = size;
  if (!isFiniteNumber(width) || !isFiniteNumber(height) || width < 0 || height < 0) {
    throw new TypeError(`${name} needs a non-negative width and height`);
  }
  return { width, height };
}

function toArrowSize(arrow) {
  if (isFiniteNumber(arrow)) {
    if (arrow < 0) throw new RangeError("arrow must be a non-negative number");
    return { width: arrow, height: arrow };
  }
  if (arrow == null || typeof arrow !== "object") {
    throw new TypeError("arrow must be a number or an object with width and height");
  }
  return toSize(arrow, "arrow");
}

/* ------------------------------------------------------------------ */
/* Placement strings                                                   */
/* ------------------------------------------------------------------ */

/**
 * Parse a placement string into `{ side, align, placement }`.
 *
 * A bare side (`"bottom"`) means centred alignment; `"bottom-start"` and
 * `"bottom-end"` align the near / far edges. `placement` is the canonical
 * string with the alignment written out only when it is not `center`.
 *
 * @param {string} placement
 * @returns {{ side: string, align: string, placement: string }}
 */
export function parsePlacement(placement) {
  if (typeof placement !== "string") {
    throw new TypeError("placement must be a string such as 'bottom-start'");
  }
  const parts = placement.trim().toLowerCase().split("-");
  if (parts.length > 2) throw new RangeError(`unknown placement: ${placement}`);
  const [side, align = "center"] = parts;
  if (!SIDES.includes(side)) throw new RangeError(`unknown placement side: ${placement}`);
  if (!ALIGNS.includes(align)) throw new RangeError(`unknown placement alignment: ${placement}`);
  return { side, align, placement: align === "center" ? side : `${side}-${align}` };
}

/** The side of a placement: `'top' | 'right' | 'bottom' | 'left'`. */
export function sideOf(placement) {
  return parsePlacement(placement).side;
}

/** The alignment of a placement: `'start' | 'center' | 'end'`. */
export function alignOf(placement) {
  return parsePlacement(placement).align;
}

/** Mirror a placement to the opposite side, keeping its alignment. */
export function oppositePlacement(placement) {
  const { side, align } = parsePlacement(placement);
  return align === "center" ? OPPOSITE[side] : `${OPPOSITE[side]}-${align}`;
}

/* ------------------------------------------------------------------ */
/* Geometry                                                            */
/* ------------------------------------------------------------------ */

/** Top-left of the floating box for one placement, before flip / shift. */
function rawPosition(anchor, floating, { side, align }, gap) {
  let x;
  let y;
  if (side === "top" || side === "bottom") {
    y = side === "bottom" ? anchor.bottom + gap : anchor.top - gap - floating.height;
    if (align === "start") x = anchor.left;
    else if (align === "end") x = anchor.right - floating.width;
    else x = anchor.left + (anchor.width - floating.width) / 2;
  } else {
    x = side === "right" ? anchor.right + gap : anchor.left - gap - floating.width;
    if (align === "start") y = anchor.top;
    else if (align === "end") y = anchor.bottom - floating.height;
    else y = anchor.top + (anchor.height - floating.height) / 2;
  }
  return { x, y };
}

/** How far the box pokes past the padded viewport on each edge (0 = inside). */
function overflowOf(x, y, width, height, viewport, padding) {
  return {
    top: Math.max(0, padding - y),
    left: Math.max(0, padding - x),
    bottom: Math.max(0, y + height - (viewport.height - padding)),
    right: Math.max(0, x + width - (viewport.width - padding)),
  };
}

function totalOverflow(o) {
  return o.top + o.right + o.bottom + o.left;
}

/**
 * Compute where a floating box should sit relative to its anchor.
 *
 * @param {object} options
 * @param {{left?: number, top?: number, x?: number, y?: number, width: number, height: number}} options.anchor
 *   The anchor rectangle in viewport coordinates.
 * @param {{width: number, height: number}} options.floating The floating box's size.
 * @param {{width: number, height: number}} options.viewport The visible area (viewport, or a clipping container).
 * @param {string} [options.placement="bottom-start"] Preferred placement.
 * @param {number} [options.gap=8] Space between anchor and floating box.
 * @param {number} [options.padding=8] Minimum distance from the viewport edges.
 * @param {boolean} [options.flip=true] Try other placements when the preferred one overflows.
 * @param {string[]} [options.fallbackPlacements] Placements tried in order after the preferred one (replaces the default opposite-side fallback).
 * @param {boolean} [options.shift=true] Slide along the cross axis to stay inside the viewport.
 * @param {number | {width: number, height: number} | null} [options.arrow=null] Arrow size; when given, arrow coordinates are returned.
 * @param {number} [options.arrowPadding=4] Minimum inset of the arrow from the floating box's edge.
 * @returns {{x: number, y: number, placement: string, side: string, align: string,
 *   flipped: boolean, shifted: boolean,
 *   arrow: {x: number, y: number} | null,
 *   overflow: {top: number, right: number, bottom: number, left: number}}}
 */
export function computePosition(options = {}) {
  const anchor = toRect(options.anchor, "anchor");
  const floating = toSize(options.floating, "floating");
  const viewport = toSize(options.viewport, "viewport");
  const requested = parsePlacement(options.placement ?? "bottom-start");
  const gap = nonNegative(options.gap, 8, "gap");
  const padding = nonNegative(options.padding, 8, "padding");
  const flip = options.flip ?? true;
  const shift = options.shift ?? true;
  const arrow = options.arrow == null ? null : toArrowSize(options.arrow);
  const arrowPadding = nonNegative(options.arrowPadding, 4, "arrowPadding");

  // Candidate placements, preferred one first.
  const candidates = [requested.placement];
  if (flip) {
    const fallbacks =
      Array.isArray(options.fallbackPlacements) && options.fallbackPlacements.length > 0
        ? options.fallbackPlacements
        : [oppositePlacement(requested.placement)];
    for (const fallback of fallbacks) {
      const canonical = parsePlacement(fallback).placement;
      if (!candidates.includes(canonical)) candidates.push(canonical);
    }
  }

  // Pick the first candidate that fits, else the one with the least overflow.
  let chosen = null;
  let bestTotal = Infinity;
  for (const placement of candidates) {
    const parsed = parsePlacement(placement);
    const { x, y } = rawPosition(anchor, floating, parsed, gap);
    const total = totalOverflow(
      overflowOf(x, y, floating.width, floating.height, viewport, padding),
    );
    if (total === 0) {
      chosen = { parsed, x, y };
      break;
    }
    if (total < bestTotal) {
      bestTotal = total;
      chosen = { parsed, x, y };
    }
  }

  const { parsed } = chosen;
  const { side, align } = parsed;
  let { x, y } = chosen;
  let shifted = false;

  if (shift) {
    if (side === "top" || side === "bottom") {
      const maxX = Math.max(padding, viewport.width - padding - floating.width);
      const nextX = clamp(x, padding, maxX);
      shifted = nextX !== x;
      x = nextX;
    } else {
      const maxY = Math.max(padding, viewport.height - padding - floating.height);
      const nextY = clamp(y, padding, maxY);
      shifted = nextY !== y;
      y = nextY;
    }
  }

  let arrowPos = null;
  if (arrow) {
    if (side === "top" || side === "bottom") {
      const centred = anchor.left + anchor.width / 2 - x - arrow.width / 2;
      const maxArrowX = Math.max(arrowPadding, floating.width - arrow.width - arrowPadding);
      arrowPos = {
        x: clamp(centred, arrowPadding, maxArrowX),
        y: side === "bottom" ? -arrow.height / 2 : floating.height - arrow.height / 2,
      };
    } else {
      const centred = anchor.top + anchor.height / 2 - y - arrow.height / 2;
      const maxArrowY = Math.max(arrowPadding, floating.height - arrow.height - arrowPadding);
      arrowPos = {
        x: side === "right" ? -arrow.width / 2 : floating.width - arrow.width / 2,
        y: clamp(centred, arrowPadding, maxArrowY),
      };
    }
  }

  return {
    x,
    y,
    placement: parsed.placement,
    side,
    align,
    flipped: parsed.placement !== requested.placement,
    shifted,
    arrow: arrowPos,
    overflow: overflowOf(x, y, floating.width, floating.height, viewport, padding),
  };
}

/**
 * Free room on each side of the anchor, inside the padded viewport.
 *
 * @param {object} options
 * @param {object} options.anchor
 * @param {{width: number, height: number}} options.viewport
 * @param {number} [options.gap=0]
 * @param {number} [options.padding=0]
 * @returns {{top: number, right: number, bottom: number, left: number}}
 */
export function availableSpace(options = {}) {
  const anchor = toRect(options.anchor, "anchor");
  const viewport = toSize(options.viewport, "viewport");
  const gap = nonNegative(options.gap, 0, "gap");
  const padding = nonNegative(options.padding, 0, "padding");
  return {
    top: Math.max(0, anchor.top - gap - padding),
    right: Math.max(0, viewport.width - anchor.right - gap - padding),
    bottom: Math.max(0, viewport.height - anchor.bottom - gap - padding),
    left: Math.max(0, anchor.left - gap - padding),
  };
}

/**
 * Pick a placement from the room around the anchor.
 *
 * With `floating` given, the first side (in `bottom, top, right, left` order)
 * whose free room is at least the floating box's extent on that axis wins.
 * Without it — or when no side is big enough — the side with the most room is
 * used instead.
 *
 * @param {object} options
 * @param {object} options.anchor
 * @param {{width: number, height: number}} options.viewport
 * @param {{width: number, height: number}} [options.floating]
 * @param {number} [options.gap=0]
 * @param {number} [options.padding=0]
 * @param {"start"|"center"|"end"} [options.align="start"]
 * @returns {string} a canonical placement string
 */
export function bestPlacement(options = {}) {
  const space = availableSpace(options);
  const align = options.align ?? "start";
  if (!ALIGNS.includes(align)) throw new RangeError(`unknown alignment: ${align}`);
  const floating = options.floating == null ? null : toSize(options.floating, "floating");

  const fits = (side) => {
    if (!floating) return false;
    return side === "top" || side === "bottom"
      ? space[side] >= floating.height
      : space[side] >= floating.width;
  };

  let side = null;
  if (floating) {
    for (const candidate of SIDE_PREFERENCE) {
      if (fits(candidate)) {
        side = candidate;
        break;
      }
    }
  }
  if (!side) {
    side = SIDE_PREFERENCE[0];
    for (const candidate of SIDE_PREFERENCE) {
      if (space[candidate] > space[side]) side = candidate;
    }
  }
  return align === "center" ? side : `${side}-${align}`;
}

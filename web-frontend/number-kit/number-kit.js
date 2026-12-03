/**
 * number-kit — number formatting and parsing for the UI, done carefully.
 *
 * Formatting goes through `Intl.NumberFormat`, so locales, currencies and
 * compact notations come from the platform's CLDR data rather than from a
 * hard-coded table. Parsing is deliberately tolerant: grouped digits, Indian
 * lakh/crore grouping, currency symbols, parenthesised negatives, Unicode
 * minus signs and mixed decimal separators all come back as numbers, and
 * anything ambiguous or malformed comes back as `null` instead of `NaN`.
 *
 * Dependency-free ES module; runs unchanged in the browser and in Node.
 */

export const DEFAULT_LOCALE = "en-IN";
export const FALLBACK = "\u2014"; // em dash
const MAX_CACHE = 100;

const cache = new Map();

/** Drop every cached `Intl.NumberFormat`. Only useful in tests. */
export function clearFormatterCache() {
  cache.clear();
}

function getFormatter(locale, options) {
  const key = `${locale}|${JSON.stringify(options)}`;
  let formatter = cache.get(key);
  if (!formatter) {
    formatter = new Intl.NumberFormat(locale, options);
    if (cache.size >= MAX_CACHE) cache.clear();
    cache.set(key, formatter);
  }
  return formatter;
}

/**
 * Turn any supported input into a finite number, or `null`.
 * Numbers and bigints pass through; strings go through `parseNumber`.
 */
function coerce(value, options) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "bigint") {
    const asNumber = Number(value);
    return Number.isFinite(asNumber) ? asNumber : null;
  }
  if (typeof value === "string") return parseNumber(value, options);
  return null;
}

/* ------------------------------------------------------------------ *
 * Formatting
 * ------------------------------------------------------------------ */

/**
 * Format a number for display.
 *
 * @param {number|string|bigint} value
 * @param {object} [options] Any `Intl.NumberFormat` option, plus:
 *   `locale` (default `"en-IN"`) and `fallback` (default an em dash).
 * @returns {string}
 */
export function formatNumber(value, options = {}) {
  const { locale = DEFAULT_LOCALE, fallback = FALLBACK, ...intl } = options;
  const number = coerce(value);
  if (number === null) return fallback;
  return getFormatter(locale, intl).format(number);
}

/**
 * Format an amount of money.
 *
 * @param {number|string} amount
 * @param {string} currency ISO 4217 code, e.g. `"INR"`.
 * @param {object} [options] Any `Intl.NumberFormat` option, plus:
 *   `locale`, `fallback`, and `fromMinorUnits` — pass paise/cents and let the
 *   currency's own minor-unit digits do the division (`1234` INR → `₹12.34`).
 */
export function formatCurrency(amount, currency, options = {}) {
  if (typeof currency !== "string" || !/^[A-Za-z]{3}$/.test(currency)) {
    throw new TypeError(`formatCurrency needs a three-letter ISO 4217 code, got ${JSON.stringify(currency)}`);
  }
  const code = currency.toUpperCase();
  const { locale = DEFAULT_LOCALE, fallback = FALLBACK, fromMinorUnits = false, ...intl } = options;
  const formatter = getFormatter(locale, { style: "currency", currency: code, ...intl });
  let value = coerce(amount);
  if (value === null) return fallback;
  if (fromMinorUnits) {
    // Ask the currency itself how many minor-unit digits it has, so display
    // options such as `maximumFractionDigits: 0` cannot skew the division.
    const digits = getFormatter(locale, { style: "currency", currency: code })
      .resolvedOptions().maximumFractionDigits ?? 2;
    value = despeckle(value / 10 ** digits);
  }
  return formatter.format(value);
}

/**
 * Format a ratio as a percentage: `0.125` → `12.5%`.
 * Pass `fromPercent: true` to feed in `12.5` instead.
 */
export function formatPercent(ratio, options = {}) {
  const { locale = DEFAULT_LOCALE, fallback = FALLBACK, fromPercent = false, ...intl } = options;
  const value = coerce(ratio);
  if (value === null) return fallback;
  const formatter = getFormatter(locale, { style: "percent", ...intl });
  return formatter.format(fromPercent ? value / 100 : value);
}

/**
 * Short notation: `1200` → `1.2K` (en-US) or `12L` (en-IN).
 * Pass `compactDisplay: "long"` for `1.2 thousand`.
 */
export function formatCompact(value, options = {}) {
  return formatNumber(value, { ...options, notation: "compact" });
}

/**
 * Format a range the way the locale writes it: `3–7` (en), `3 bis 7` (de).
 * Falls back to joining two formatted numbers when the platform has no
 * `formatRange`, or when the range is reversed.
 */
export function formatRange(start, end, options = {}) {
  const { locale = DEFAULT_LOCALE, fallback = FALLBACK, ...intl } = options;
  const from = coerce(start);
  const to = coerce(end);
  if (from === null || to === null) return fallback;
  const formatter = getFormatter(locale, intl);
  if (typeof formatter.formatRange === "function") {
    try {
      return formatter.formatRange(from, to);
    } catch {
      // `formatRange` throws when start > end; join manually below.
    }
  }
  return `${formatter.format(from)}\u2013${formatter.format(to)}`;
}

/* ------------------------------------------------------------------ *
 * Parsing
 * ------------------------------------------------------------------ */

const MULTIPLIERS = {
  k: 1e3,
  m: 1e6,
  b: 1e9,
  l: 1e5,
  lac: 1e5,
  lakh: 1e5,
  cr: 1e7,
  crore: 1e7,
};

// 1,234,567 (western) or 12,34,567 (Indian) — commas as grouping only.
const GROUPED_WESTERN = /^\d{1,3}(?:,\d{3})+$/;
const GROUPED_INDIAN = /^\d{1,2}(?:,\d{2})+,\d{3}$/;

/**
 * Read a human-typed number.
 *
 * @param {string|number|bigint} input
 * @param {object} [options]
 *   `locale` — default `"en-IN"`.
 *   `decimalSeparator` / `groupSeparator` — override the auto-detection.
 *   `percent` — when true a trailing `%` divides by 100 (`"12%"` → `0.12`).
 *   `multipliers` — when true accept `k`, `m`, `b`, `l`/`lakh`, `cr`/`crore`
 *     suffixes (`"1.2cr"` → `12000000`).
 * @returns {number|null} `null` when the text is not a number.
 */
export function parseNumber(input, options = {}) {
  const { percent = false, multipliers = false } = options;

  if (typeof input === "number") return Number.isFinite(input) ? input : null;
  if (typeof input === "bigint") {
    const asNumber = Number(input);
    return Number.isFinite(asNumber) ? asNumber : null;
  }
  if (typeof input !== "string") return null;

  let text = input.replace(/\s+/g, "");
  if (!text) return null;

  // Accounting negatives: (1,234) is -1234.
  let negative = false;
  const parenthesised = /^\((.*)\)$/.exec(text);
  if (parenthesised) {
    negative = true;
    text = parenthesised[1];
  }

  text = text.replace(/\u2212/g, "-"); // Unicode minus sign
  text = text.replace(/\p{Sc}/gu, ""); // currency symbols: ₹ $ € £ ¥ …

  let isPercent = false;
  if (text.endsWith("%")) {
    isPercent = true;
    text = text.slice(0, -1);
  }

  let multiplier = 1;
  if (multipliers) {
    const suffix = /(crore|cr|lakh|lac|k|m|b|l)$/i.exec(text);
    if (suffix) {
      const key = suffix[1].toLowerCase();
      multiplier = MULTIPLIERS[key];
      text = text.slice(0, suffix.index);
    }
  }

  if (!text) return null;

  // Underscore digit separators: 1_000_000.
  if (/^[+-]?[\d_]+$/.test(text)) text = text.replace(/_/g, "");

  let { decimalSeparator, groupSeparator } = options;
  if (decimalSeparator === "" || groupSeparator === "") {
    throw new TypeError("parseNumber needs non-empty separator strings");
  }
  if (decimalSeparator === undefined || groupSeparator === undefined) {
    const dots = text.includes(".");
    const commas = text.includes(",");
    let decimal;
    if (dots && commas) {
      // The right-most separator wins: 1.234,56 → comma, 1,234.56 → dot.
      decimal = text.lastIndexOf(".") > text.lastIndexOf(",") ? "." : ",";
    } else if (commas) {
      decimal = GROUPED_WESTERN.test(text) || GROUPED_INDIAN.test(text) ? "." : ",";
    } else {
      decimal = ".";
    }
    decimalSeparator ??= decimal;
    groupSeparator ??= decimal === "." ? "," : ".";
  }

  // A group separator must sit between digits, and never next to the decimal.
  if (groupSeparator && text.includes(groupSeparator)) {
    const escaped = groupSeparator.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const decimalEscaped = decimalSeparator.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const stray = new RegExp(`^${escaped}|${escaped}$|${escaped}{2}|${escaped}${decimalEscaped}|${decimalEscaped}${escaped}`);
    if (stray.test(text)) return null;
    text = text.split(groupSeparator).join("");
  }

  let sign = 1;
  if (text.startsWith("+")) text = text.slice(1);
  else if (text.startsWith("-")) {
    sign = -1;
    text = text.slice(1);
  }
  if (negative) sign = -1;

  // A leading decimal mark is only a decimal mark when it is a dot: ",5" is
  // never 0.5, it is a stray separator.
  if (decimalSeparator !== "." && text.startsWith(decimalSeparator)) return null;
  if (decimalSeparator !== "." && text.endsWith(decimalSeparator)) return null;

  const parts = text.split(decimalSeparator);
  if (parts.length > 2) return null;
  const [integerPart = "", fractionPart = ""] = parts;
  if (!/^\d*$/.test(integerPart) || !/^\d*$/.test(fractionPart)) return null;
  if (!integerPart && !fractionPart) return null;

  const magnitude = Number(`${integerPart || "0"}.${fractionPart || "0"}`);
  if (!Number.isFinite(magnitude)) return null;

  const result = sign * magnitude * multiplier * (isPercent && percent ? 0.01 : 1);
  return Number.isFinite(result) ? result : null;
}

/* ------------------------------------------------------------------ *
 * Rounding and clamping
 * ------------------------------------------------------------------ */

/**
 * Remove the binary-floating-point speckle from a value: `1.005` is stored as
 * `1.00499999999999989…`, which breaks half-up rounding. Fifteen significant
 * digits is all a double actually guarantees, so this is a lossless clean-up
 * at that precision.
 */
function despeckle(value) {
  if (!Number.isFinite(value) || value === 0) return value;
  const rounded = Number(value.toPrecision(15));
  return Number.isFinite(rounded) ? rounded : value;
}

const ROUNDING_MODES = new Set(["half-up", "half-even", "floor", "ceil", "trunc"]);

function roundInteger(value, mode) {
  const sign = value < 0 ? -1 : 1;
  const magnitude = Math.abs(value);
  switch (mode) {
    case "half-up": // halves go away from zero, the usual financial rule
      return sign * Math.floor(magnitude + 0.5);
    case "half-even": {
      const floor = Math.floor(magnitude);
      const fraction = magnitude - floor;
      if (fraction > 0.5) return sign * (floor + 1);
      if (fraction < 0.5) return sign * floor;
      return sign * (floor % 2 === 0 ? floor : floor + 1);
    }
    case "floor":
      return Math.floor(value);
    case "ceil":
      return Math.ceil(value);
    case "trunc":
      return Math.trunc(value);
    default:
      throw new TypeError(`unknown rounding mode: ${JSON.stringify(mode)}`);
  }
}

/**
 * Round to a multiple of `step`, without floating-point drift.
 *
 * `roundTo(1.005, 0.01)` is `1.01`, and `roundTo(0.1 + 0.2, 0.01)` is `0.3`.
 *
 * @param {number|string} value
 * @param {number} [step=1] Must be greater than zero.
 * @param {object} [options] `mode`: `"half-up"` (default), `"half-even"`,
 *   `"floor"`, `"ceil"` or `"trunc"`.
 * @returns {number}
 */
export function roundTo(value, step = 1, options = {}) {
  const mode = options.mode ?? "half-up";
  if (!ROUNDING_MODES.has(mode)) throw new TypeError(`unknown rounding mode: ${JSON.stringify(mode)}`);
  const amount = typeof value === "string" ? parseNumber(value) : Number(value);
  const size = Number(step);
  if (amount === null || !Number.isFinite(amount)) throw new TypeError(`roundTo needs a finite value, got ${JSON.stringify(value)}`);
  if (!Number.isFinite(size)) throw new TypeError(`roundTo needs a finite step, got ${JSON.stringify(step)}`);
  if (size <= 0) throw new RangeError("roundTo needs a step greater than zero");
  const steps = despeckle(amount / size);
  return despeckle(roundInteger(steps, mode) * size);
}

/** Constrain `value` to the inclusive range `[min, max]`. */
export function clamp(value, min, max) {
  const amount = Number(value);
  const lower = Number(min);
  const upper = Number(max);
  for (const [name, candidate] of [["value", amount], ["min", lower], ["max", upper]]) {
    if (!Number.isFinite(candidate)) throw new TypeError(`clamp needs a finite ${name}`);
  }
  if (lower > upper) throw new RangeError("clamp needs min <= max");
  return Math.min(Math.max(amount, lower), upper);
}

/* ------------------------------------------------------------------ *
 * Pluralisation
 * ------------------------------------------------------------------ */

/** The CLDR plural category for a count: `"one"`, `"few"`, `"other"`, … */
export function pluralCategory(count, locale = DEFAULT_LOCALE) {
  const number = Number(count);
  if (!Number.isFinite(number)) throw new TypeError(`pluralCategory needs a finite count, got ${JSON.stringify(count)}`);
  return new Intl.PluralRules(locale).select(number);
}

/**
 * Attach the right word form to a count: `pluralize(2, ["item", "items"])`.
 *
 * @param {number} count
 * @param {Record<string,string>|string[]} forms CLDR categories keyed by name,
 *   or `[singular, plural]`. A category with no entry falls back to `other`.
 * @param {string} [locale]
 * @returns {string} The formatted count and the chosen word.
 */
export function pluralize(count, forms, locale = DEFAULT_LOCALE) {
  const number = Number(count);
  if (!Number.isFinite(number)) throw new TypeError(`pluralize needs a finite count, got ${JSON.stringify(count)}`);
  const category = pluralCategory(number, locale);
  const table = Array.isArray(forms) ? { one: forms[0], other: forms[1] ?? forms[0] } : forms;
  const word = table?.[category] ?? table?.other;
  if (typeof word !== "string") {
    throw new TypeError("pluralize needs a word for every plural category, or an `other` fallback");
  }
  return `${formatNumber(number, { locale })} ${word}`;
}

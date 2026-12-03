import test from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_LOCALE,
  FALLBACK,
  clearFormatterCache,
  formatNumber,
  formatCurrency,
  formatPercent,
  formatCompact,
  formatRange,
  parseNumber,
  roundTo,
  clamp,
  pluralCategory,
  pluralize,
} from "./number-kit.js";

test("formatNumber groups digits per locale", () => {
  assert.equal(formatNumber(1234567.891, { locale: "en-US" }), "1,234,567.891");
  assert.match(formatNumber(1234567.891, { locale: "en-IN" }), /^12,34,567\.891$/);
});

test("formatNumber defaults to the Indian locale", () => {
  assert.equal(DEFAULT_LOCALE, "en-IN");
  assert.equal(formatNumber(1234567), formatNumber(1234567, { locale: "en-IN" }));
});

test("formatNumber honours Intl options", () => {
  assert.equal(
    formatNumber(3.14159, { locale: "en-US", minimumFractionDigits: 2, maximumFractionDigits: 2 }),
    "3.14",
  );
  assert.equal(formatNumber(-1234.5, { locale: "en-US" }), "-1,234.5");
  assert.equal(formatNumber(0, { locale: "en-US", signDisplay: "always" }), "+0");
});

test("formatNumber reads numeric strings and falls back on junk", () => {
  assert.equal(formatNumber("1234.5", { locale: "en-US" }), "1,234.5");
  assert.equal(formatNumber("1,23,456", { locale: "en-US" }), "123,456");
  assert.equal(formatNumber("not a number", { locale: "en-US" }), FALLBACK);
  assert.equal(formatNumber("not a number", { fallback: "n/a" }), "n/a");
});

test("formatNumber refuses non-finite values", () => {
  assert.equal(formatNumber(Number.NaN), FALLBACK);
  assert.equal(formatNumber(Number.POSITIVE_INFINITY), FALLBACK);
  assert.equal(formatNumber(null), FALLBACK);
  assert.equal(formatNumber(undefined), FALLBACK);
});

test("formatNumber caches formatters without changing the output", () => {
  clearFormatterCache();
  const first = formatNumber(1200, { locale: "en-US" });
  const second = formatNumber(1200, { locale: "en-US" });
  assert.equal(first, second);
  assert.equal(first, "1,200");
});

test("formatCurrency renders Indian rupees", () => {
  const text = formatCurrency(1234.5, "INR", { locale: "en-IN" });
  assert.match(text, /^₹1,234\.50$/);
});

test("formatCurrency is negative-aware and accepts lowercase codes", () => {
  assert.equal(formatCurrency(-1234.5, "usd", { locale: "en-US" }), "-$1,234.50");
});

test("formatCurrency can take minor units", () => {
  assert.match(formatCurrency(1234, "INR", { locale: "en-IN", fromMinorUnits: true }), /^₹12\.34$/);
  assert.equal(formatCurrency(1999, "USD", { locale: "en-US", fromMinorUnits: true }), "$19.99");
});

test("formatCurrency divides minor units by the currency's own digits", () => {
  // Japanese yen has no minor unit, so no division happens.
  assert.equal(formatCurrency(1200, "JPY", { locale: "en-US", fromMinorUnits: true }), "¥1,200");
  // Display options must not skew the minor-unit division.
  assert.match(
    formatCurrency(1234, "INR", { locale: "en-IN", fromMinorUnits: true, maximumFractionDigits: 0 }),
    /^₹12$/,
  );
});

test("formatCurrency rejects malformed currency codes", () => {
  assert.throws(() => formatCurrency(1, "rupees"), TypeError);
  assert.throws(() => formatCurrency(1, "I"), TypeError);
  assert.throws(() => formatCurrency(1, undefined), TypeError);
});

test("formatCurrency falls back for junk amounts", () => {
  assert.equal(formatCurrency("abc", "INR"), FALLBACK);
});

test("formatPercent treats input as a ratio by default", () => {
  assert.equal(formatPercent(0.125, { locale: "en-US", maximumFractionDigits: 1 }), "12.5%");
  assert.equal(formatPercent(1, { locale: "en-US" }), "100%");
  assert.equal(formatPercent(0.5, { locale: "en-US", fromPercent: true }), "1%");
  assert.equal(formatPercent("0.25", { locale: "en-US" }), "25%");
});

test("formatCompact shortens large numbers per locale", () => {
  assert.equal(formatCompact(1200, { locale: "en-US" }), "1.2K");
  assert.equal(formatCompact(1e9, { locale: "en-US" }), "1B");
  assert.equal(formatCompact(1200000, { locale: "en-IN" }), "12L");
  assert.equal(formatCompact(150000, { locale: "en-IN" }), "1.5L");
});

test("formatCompact can spell the units out", () => {
  assert.equal(formatCompact(1200, { locale: "en-US", compactDisplay: "long" }), "1.2 thousand");
  // ICU may use a non-breaking space before the long unit name.
  assert.match(formatCompact(1200000, { locale: "en-IN", compactDisplay: "long" }), /^12\slakh$/);
});

test("formatRange uses the locale's range form", () => {
  assert.equal(formatRange(3, 7, { locale: "en-US" }), "3–7");
  assert.equal(formatRange(1000, 2000, { locale: "en-US" }), "1,000–2,000");
  assert.equal(formatRange(3, 7, { locale: "de-DE" }), "3–7");
});

test("formatRange joins manually when the range is reversed", () => {
  assert.equal(formatRange(7, 3, { locale: "en-US" }), "7–3");
});

test("formatRange falls back when an end is missing", () => {
  assert.equal(formatRange(3, "x"), FALLBACK);
});

test("parseNumber reads plain and grouped western numbers", () => {
  assert.equal(parseNumber("1234"), 1234);
  assert.equal(parseNumber("1,234.56"), 1234.56);
  assert.equal(parseNumber("12,345,678"), 12345678);
  assert.equal(parseNumber("-1,234.5"), -1234.5);
  assert.equal(parseNumber("+5"), 5);
});

test("parseNumber reads Indian lakh/crore grouping", () => {
  assert.equal(parseNumber("12,34,567"), 1234567);
  assert.equal(parseNumber("1,23,456.78"), 123456.78);
  assert.equal(parseNumber("₹1,23,456.78"), 123456.78);
});

test("parseNumber handles currency symbols, spaces and Unicode minus", () => {
  assert.equal(parseNumber("₹ 1,234.50"), 1234.5);
  assert.equal(parseNumber("$1 234.50"), 1234.5);
  assert.equal(parseNumber("\u221242"), -42);
  assert.equal(parseNumber("\u00a01,234\u00a0"), 1234);
});

test("parseNumber handles accounting negatives", () => {
  assert.equal(parseNumber("(1,234)"), -1234);
  assert.equal(parseNumber("(0.5)"), -0.5);
});

test("parseNumber resolves ambiguous separators", () => {
  // Both present: the right-most one is the decimal separator.
  assert.equal(parseNumber("1.234,56"), 1234.56);
  assert.equal(parseNumber("1,234.56"), 1234.56);
  // Only commas, and not a grouping pattern: a decimal comma.
  assert.equal(parseNumber("1,5"), 1.5);
  assert.equal(parseNumber("1,234"), 1234);
});

test("parseNumber accepts explicit separators", () => {
  assert.equal(parseNumber("1.234,56", { decimalSeparator: ",", groupSeparator: "." }), 1234.56);
  assert.equal(parseNumber("1,234.56", { decimalSeparator: ".", groupSeparator: "," }), 1234.56);
});

test("parseNumber handles partial decimals and digit separators", () => {
  assert.equal(parseNumber(".5"), 0.5);
  assert.equal(parseNumber("5."), 5);
  assert.equal(parseNumber("1_000_000"), 1000000);
});

test("parseNumber only divides by 100 for percent when asked", () => {
  assert.equal(parseNumber("12%"), 12);
  assert.equal(parseNumber("12%", { percent: true }), 0.12);
});

test("parseNumber understands multiplier suffixes only when asked", () => {
  assert.equal(parseNumber("1.2k"), null);
  assert.equal(parseNumber("1.2k", { multipliers: true }), 1200);
  assert.equal(parseNumber("1.2cr", { multipliers: true }), 12000000);
  assert.equal(parseNumber("2 lakh", { multipliers: true }), 200000);
  assert.equal(parseNumber("3 crore", { multipliers: true }), 30000000);
});

test("parseNumber rejects anything it cannot read as a number", () => {
  for (const junk of ["", "   ", "abc", "1.2.3", "1,,2", ",123", "123,", "1-2", "--3", "1e", null, undefined, {}, []]) {
    assert.equal(parseNumber(junk), null, `expected null for ${JSON.stringify(junk)}`);
  }
  assert.equal(parseNumber("1,2,3"), null);
});

test("parseNumber rejects a group separator next to the decimal", () => {
  assert.equal(parseNumber("1,.5", { groupSeparator: "," }), null);
  assert.equal(parseNumber("1.,5", { groupSeparator: "." }), null);
});

test("parseNumber passes finite numbers through and drops the rest", () => {
  assert.equal(parseNumber(42), 42);
  assert.equal(parseNumber(Number.NaN), null);
  assert.equal(parseNumber(Number.POSITIVE_INFINITY), null);
  assert.equal(parseNumber(10n), 10);
});

test("roundTo rounds to the nearest step without float drift", () => {
  assert.equal(roundTo(1.005, 0.01), 1.01);
  assert.equal(roundTo(0.1 + 0.2, 0.01), 0.3);
  assert.equal(roundTo(1234, 5), 1235);
  assert.equal(roundTo(1231, 5), 1230);
  assert.equal(roundTo(2.345, 0.001), 2.345);
});

test("roundTo sends halves away from zero by default", () => {
  assert.equal(roundTo(2.5, 1), 3);
  assert.equal(roundTo(-2.5, 1), -3);
  assert.equal(roundTo(0.25, 0.5), 0.5);
});

test("roundTo supports banker's rounding", () => {
  assert.equal(roundTo(2.5, 1, { mode: "half-even" }), 2);
  assert.equal(roundTo(3.5, 1, { mode: "half-even" }), 4);
  assert.equal(roundTo(-2.5, 1, { mode: "half-even" }), -2);
  assert.equal(roundTo(2.51, 1, { mode: "half-even" }), 3);
});

test("roundTo supports directional modes", () => {
  assert.equal(roundTo(2.1, 1, { mode: "floor" }), 2);
  assert.equal(roundTo(-2.1, 1, { mode: "floor" }), -3);
  assert.equal(roundTo(2.1, 1, { mode: "ceil" }), 3);
  assert.equal(roundTo(-2.9, 1, { mode: "trunc" }), -2);
  assert.equal(roundTo(1.37, 0.25, { mode: "floor" }), 1.25);
  assert.equal(roundTo(1.37, 0.25, { mode: "ceil" }), 1.5);
});

test("roundTo reads numeric strings", () => {
  assert.equal(roundTo("1,234.5", 1), 1235);
});

test("roundTo rejects impossible arguments", () => {
  assert.throws(() => roundTo(1, 0), RangeError);
  assert.throws(() => roundTo(1, -2), RangeError);
  assert.throws(() => roundTo(Number.NaN, 1), TypeError);
  assert.throws(() => roundTo("abc", 1), TypeError);
  assert.throws(() => roundTo(1, 1, { mode: "nearest" }), TypeError);
});

test("clamp keeps values inside the range", () => {
  assert.equal(clamp(5, 0, 10), 5);
  assert.equal(clamp(-1, 0, 10), 0);
  assert.equal(clamp(11, 0, 10), 10);
  assert.equal(clamp(-0.4, -0.5, 0.5), -0.4);
});

test("clamp rejects bad bounds", () => {
  assert.throws(() => clamp(1, 10, 0), RangeError);
  assert.throws(() => clamp(Number.NaN, 0, 1), TypeError);
});

test("pluralCategory reports CLDR categories", () => {
  assert.equal(pluralCategory(1, "en-IN"), "one");
  assert.equal(pluralCategory(2, "en-IN"), "other");
  assert.equal(pluralCategory(0, "en-IN"), "other");
  assert.equal(pluralCategory(1.5, "en-IN"), "other");
});

test("pluralize picks the matching word", () => {
  assert.equal(pluralize(1, ["item", "items"], "en-US"), "1 item");
  assert.equal(pluralize(2, ["item", "items"], "en-US"), "2 items");
  assert.equal(pluralize(0, ["item", "items"], "en-US"), "0 items");
  assert.equal(pluralize(1234, { one: "file", other: "files" }, "en-US"), "1,234 files");
});

test("pluralize falls back to other, then one", () => {
  assert.equal(pluralize(2, { other: "things" }, "en-US"), "2 things");
  assert.equal(pluralize(1, { one: "thing" }, "en-US"), "1 thing");
});

test("pluralize rejects forms it cannot resolve", () => {
  assert.throws(() => pluralize(2, { one: "thing" }, "en-US"), TypeError);
  assert.throws(() => pluralize(Number.NaN, ["a", "b"]), TypeError);
});

# number-kit

Numbers in a user interface are three problems wearing one coat: showing them,
reading them back, and rounding them without drift. `number-kit` handles all
three in a single dependency-free ES module that runs unchanged in the browser
and in Node.

Formatting goes through `Intl.NumberFormat`, so grouping, currency symbols and
compact units come from the platform's CLDR data — including Indian lakh/crore
grouping, which no hand-written formatter gets right by accident. Parsing is
tolerant on purpose: grouped digits, currency symbols, accounting parentheses,
Unicode minus signs and mixed decimal separators all come back as numbers, and
anything ambiguous comes back as `null` rather than `NaN`.

```js
import {
  formatNumber, formatCurrency, formatCompact, parseNumber, roundTo, pluralize,
} from "./number-kit.js";

formatNumber(1234567.891);                                  // "12,34,567.891"
formatNumber(1234567.891, { locale: "en-US" });             // "1,234,567.891"
formatCurrency(1234.5, "INR");                              // "₹1,234.50"
formatCurrency(1234, "INR", { fromMinorUnits: true });      // "₹12.34"
formatCompact(1200000, { locale: "en-IN" });                // "12L"

parseNumber("₹ 12,34,567.89");                              // 1234567.89
parseNumber("(1,234)");                                     // -1234
parseNumber("1.234,56");                                    // 1234.56
parseNumber("1,5");                                         // 1.5
parseNumber("abc");                                         // null

roundTo(1.005, 0.01);                                       // 1.01
roundTo(0.1 + 0.2, 0.01);                                   // 0.3
roundTo(2.5, 1, { mode: "half-even" });                     // 2

pluralize(2, ["item", "items"], "en-US");                   // "2 items"
```

## API

| Function | Purpose |
| --- | --- |
| `formatNumber(value, options)` | Format a number. Any `Intl.NumberFormat` option, plus `locale` (default `"en-IN"`) and `fallback`. |
| `formatCurrency(amount, currency, options)` | Format money. `fromMinorUnits: true` reads paise/cents and divides by the currency's own minor-unit digits. |
| `formatPercent(ratio, options)` | `0.125` → `12.5%`. `fromPercent: true` feeds in `12.5` instead. |
| `formatCompact(value, options)` | Short notation: `1.2K`, `12L`. `compactDisplay: "long"` spells the unit out. |
| `formatRange(start, end, options)` | Locale-correct ranges: `3–7`, `3 bis 7`. |
| `parseNumber(input, options)` | Text to a number, or `null`. Options: `decimalSeparator`, `groupSeparator`, `percent`, `multipliers`. |
| `roundTo(value, step, options)` | Round to a multiple of `step` with no float drift. Modes: `half-up`, `half-even`, `floor`, `ceil`, `trunc`. |
| `clamp(value, min, max)` | Constrain to an inclusive range. |
| `pluralCategory(count, locale)` | The CLDR category: `"one"`, `"few"`, `"other"`, … |
| `pluralize(count, forms, locale)` | Count plus the matching word form. |
| `clearFormatterCache()` | Drop the `Intl.NumberFormat` cache (tests only). |

## Semantics worth knowing

- **`null`, not `NaN`.** A failed parse is `null`; a failed format is the
  `fallback` string (an em dash by default). Neither function ever returns
  `NaN`, so `Number.isFinite` checks stay meaningful at the call site.
- **Strings are parsed, not coerced.** `formatNumber("1,23,456")` gives
  `1,23,456`, not `NaN` — the same tolerant parser is used everywhere, so a
  value that came out of an `<input>` formats without a separate step.
- **Indian grouping is first-class.** `12,34,567` parses to `1234567`, and
  `formatNumber` under `en-IN` writes it back the same way.
- **Separator detection.** With both `.` and `,` present, the right-most one is
  the decimal mark (`1.234,56` → `1234.56`). With only commas, the text is
  grouping if it matches western (`1,234,567`) or Indian (`12,34,567`) shape,
  and a decimal comma otherwise (`1,5` → `1.5`). A separator may not lead,
  trail, or double up. Override with `decimalSeparator` / `groupSeparator`.
- **Negatives.** `(1,234)` is `-1234`, `\u221242` is `-42`, `-1,234.5` is
  `-1234.5`. Parentheses win over a leading sign.
- **Percent and multipliers are opt-in.** `"12%"` is `12` unless you pass
  `percent: true` (then `0.12`); `"1.2cr"` is rejected unless you pass
  `multipliers: true` (then `12000000`). Silent scaling is how money bugs
  happen, so nothing is scaled unless asked.
- **Minor units are currency-aware.** `formatCurrency(1200, "JPY",
  { fromMinorUnits: true })` is `¥1,200` — yen has no minor unit, so nothing is
  divided. Display options such as `maximumFractionDigits: 0` do not change the
  division.
- **Rounding is drift-free.** `roundTo` cleans the binary speckle off the
  quotient before rounding, so `roundTo(1.005, 0.01)` is `1.01` and
  `roundTo(0.1 + 0.2, 0.01)` is `0.3`. `half-up` sends halves away from zero
  (the financial convention); `half-even` is banker's rounding.
- **Formatting is cached.** `Intl.NumberFormat` construction is the expensive
  part of formatting, so formatters are memoised by locale and options, up to
  100 entries.

## Errors

Bad arguments throw instead of returning something plausible:

- `formatCurrency` — `TypeError` for a currency that is not a three-letter code.
- `roundTo` — `RangeError` for a step of zero or less, `TypeError` for a
  non-finite value or an unknown mode.
- `clamp` — `RangeError` when `min > max`, `TypeError` for non-finite bounds.
- `pluralize` — `TypeError` when no form matches and there is no `other`.

## Run it

Open `index.html` in a browser — a live playground over the module with no build
step and no dependencies. Serving the folder (`python3 -m http.server`) is only
needed if your browser blocks module imports over `file://`.

```sh
npm test        # node --test, 42 tests, no dependencies
```

## Files

```
number-kit/
├── README.md
├── index.html           # live playground
├── package.json
├── number-kit.css       # styles for the demo only
├── number-kit.js        # the module
└── number-kit.test.mjs  # node:test suite
```

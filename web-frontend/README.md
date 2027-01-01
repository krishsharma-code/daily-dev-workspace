# web-frontend/

Standalone front-end work: HTML, CSS, and modern JavaScript components and utilities that run in the browser without a build step.

## Modules

- [`anchored-position-kit/`](anchored-position-kit/) — floating-element positioning maths: 12 placements, flip on overflow, cross-axis shift, arrow coordinates and available-space helpers, DOM-free.
- [`color-kit/`](color-kit/) — dependency-free colour parsing, conversion, blending and WCAG contrast utilities.
- [`cookie-kit/`](cookie-kit/) — RFC 6265 cookie parsing, `Set-Cookie` serialization, expiry, and domain/path request matching.
- [`csv-table/`](csv-table/) — RFC 4180 CSV parser and writer with delimiter detection and object mapping.
- [`debounce-kit/`](debounce-kit/) — debounce, throttle and per-key debounce with leading/trailing edges, `maxWait`, `flush`/`cancel` and injectable timers.
- [`duration-kit/`](duration-kit/) — ISO 8601 duration parser, formatter, humanised labels and calendar-aware date arithmetic.
- [`fuzzy-matcher/`](fuzzy-matcher/) — fuzzy subsequence matching and ranking for typeahead search.
- [`input-mask/`](input-mask/) — format-as-you-type input masking: digit/letter tokens, lazy literals, caret preservation, pasted separators and multi-pattern fields.
- [`form-validate/`](form-validate/) — declarative form validation: one schema, structured errors, sync and async rules.
- [`json-patch-kit/`](json-patch-kit/) — JSON Pointer (RFC 6901), JSON Patch (RFC 6902) and Merge Patch (RFC 7396): read, apply, validate and diff JSON documents without mutating the input.
- [`keyboard-shortcuts/`](keyboard-shortcuts/) — shortcut registry with chord/sequence matching, scopes and platform-aware labels.
- [`number-kit/`](number-kit/) — `Intl`-backed number, currency, percentage and compact formatting with a tolerant parser, drift-free step rounding and plural selection.
- [`retry-fetch/`](retry-fetch/) — retry policy for `fetch`: idempotent-only replay, jittered exponential backoff, `Retry-After`, deadlines and abort awareness.
- [`roving-focus/`](roving-focus/) — keyboard navigation core for composite widgets: roving tabindex over usable items only, wrap/clamp policies, 2-D grids, RTL and typeahead.
- [`scale-kit/`](scale-kit/) — chart scales without a charting library: linear, log, band and time, with 1-2-5 ticks, inversion, clamping and calendar-aligned time ticks.
- [`snippet-kit/`](snippet-kit/) — match-centred search snippets with merged, Unicode-safe highlight ranges, HTML escaping and word-boundary ellipsis trimming.
- [`sort-kit/`](sort-kit/) — locale-aware comparators and a stable multi-key sorter with natural ordering and direction-independent blank placement.
- [`sse-parser/`](sse-parser/) — spec-correct Server-Sent Events parser: chunk-safe line handling, multi-line data, ids, retry and comments.
- [`storage-kit/`](storage-kit/) — namespaced, TTL-aware store over Web Storage with lazy expiry, quota recovery and safe reads.
- [`svg-path-kit/`](svg-path-kit/) — DOM-free SVG path geometry: parse, flatten to a tolerance, measure length, sample points, compute bounds and area, and apply affine transforms.
- [`text-diff/`](text-diff/) — word, character and line diffs from a linear-space Myers algorithm, with reconstruction, similarity scoring and unified-patch output.
- [`toc-spy/`](toc-spy/) — table of contents generated from headings, with scroll-spy highlighting and accessible anchors.
- [`undo-stack/`](undo-stack/) — undo/redo history manager with keystroke coalescing and transactions.
- [`url-kit/`](url-kit/) — query string and URL utilities: nested and repeated params, strict RFC 3986 encoding, tolerant decoding and surgical edits.
- [`virtual-list/`](virtual-list/) — DOM-free windowing maths for long lists: Fenwick-tree item sizes, visible-range computation, scroll alignment and anchoring.

## Conventions

```
web-frontend/<module-name>/
├── README.md      # what it does and how to use it
├── index.html     # runnable demo / usage example
├── <module>.js    # the component or utility
└── <module>.css   # styles, if needed
```

Open `index.html` in a browser to try a module, or import the JavaScript module directly.

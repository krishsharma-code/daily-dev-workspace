# text-diff

A small, dependency-free text comparison engine for the browser and Node. It
produces word-, character- or line-level diffs, rebuilds either side from a
diff, scores how alike two strings are, and renders a unified patch.

It exists because "show me what changed" is rarely `a === b`. The awkward parts
are handled here, once:

- **Minimal edit scripts.** The engine is Myers' O(ND) algorithm in its
  linear-space (bisecting) form, so the diff is the shortest edit script — not
  "everything after the first difference was replaced".
- **Memory that does not explode.** A classic LCS table needs `n × m` cells; a
  3,000-line file would allocate nine million of them. Bisecting keeps memory at
  `O(n + m)` and stays fast when the two sides are broadly alike, which is the
  normal case for revisions and edits.
- **Granularity that fits the text.** Words for prose, characters for typos and
  code, lines for patches. Indic scripts tokenise as words, not per-character
  mush.
- **Output you can act on.** `applyChanges` rebuilds the new text, and
  `unifiedDiff` renders a patch you could hand to `git apply`.

Everything is pure: no DOM, no build step, no dependencies.

## What it does

| Member | Purpose |
| --- | --- |
| `diffWords(before, after, options?)` | Word-level diff: whitespace, word runs and punctuation runs. |
| `diffChars(before, after, options?)` | Character (code point) diff — the finest view. |
| `diffLines(before, after, options?)` | Line-level diff, keeping each line's own terminator. |
| `applyChanges(changes)` | Rebuild the **after** text (everything not deleted). |
| `revertChanges(changes)` | Rebuild the **before** text (everything not inserted). |
| `similarity(before, after, options?)` | Character-level Dice score, `0` to `1`. |
| `unifiedDiff(before, after, options?)` | Unified patch with configurable context. |
| `tokenizeChars` / `tokenizeWords` / `tokenizeLines` | The tokenizers, exported for reuse. |

### Changes

Every diff returns an array of changes, in order, where each change is:

```js
{ type: "equal" | "delete" | "insert", value: "the text of that run" }
```

Adjacent runs of the same type are always merged, and empty runs never appear.
`delete` runs hold text from `before`, `insert` runs hold text from `after`, and
`equal` runs hold text present in both.

### Options

| Option | Applies to | Default | Notes |
| --- | --- | --- | --- |
| `ignoreCase` | all diffs, `similarity`, `unifiedDiff` | `false` | Comparison only: equal runs quote the text from `before`, so reconstruction is exact only for case-sensitive diffs. |
| `maxTokens` | all diffs | `40000` | Token budget for one comparison. Exceeding it throws a `RangeError` suggesting a coarser granularity. |
| `context` | `unifiedDiff` | `3` | Lines of context around each hunk. `0` gives bare change lines. |
| `fromLabel` / `toLabel` | `unifiedDiff` | `"before"` / `"after"` | The names on the `---` and `+++` lines. |

### Tokenizers

| Tokenizer | Split on | Round-trip |
| --- | --- | --- |
| `tokenizeChars` | Code points (`Array.from`), so emoji stay whole | exact |
| `tokenizeWords` | Runs of whitespace, of `\p{L}\p{M}\p{N}_`, and of anything else | exact |
| `tokenizeLines` | Line breaks, keeping `\n`, `\r\n` or a missing terminator | exact |

`join(tokenize(text)) === text` holds for all three, which is what makes
`applyChanges` and `revertChanges` byte-exact.

`\p{M}` (combining marks) is part of a word, so `नमस्ते` is one token rather
than `नमस` + `्` + `ते`, and `வணக்கம்` likewise. Punctuation and currency
symbols such as `₹` are separate tokens, so a price edit reads as `₹` / digits.

## Layout

```
web-frontend/text-diff/
├── README.md
├── text-diff.js           # implementation (ES module)
├── text-diff.css          # styles for the demo
├── index.html             # runnable side-by-side demo
├── package.json           # `npm test` runs the suite
└── text-diff.test.mjs     # node:test suite
```

## Try the demo

The demo is an ES module, so serve the folder over HTTP rather than opening the
file directly (module scripts are blocked on `file://`):

```bash
cd web-frontend/text-diff
python3 -m http.server 8000
# then open http://localhost:8000/
```

Edit either pane. The inline diff, the similarity score and the unified patch
update as you type. Switch **Granularity** between words, characters and lines,
change the patch **context**, or tick **ignore case** to see a case-only edit
collapse to a single equal run.

## Run the tests

```bash
cd web-frontend/text-diff
node --test
```

34 tests, no third-party dependencies; Node 18+ is enough. They include two
property tests that matter for correctness:

- **Optimality** — 400 random character pairs and 120 random line sets, each
  checked against a textbook LCS table: the number of inserted plus deleted
  tokens must equal `n + m − 2 × LCS`.
- **Reconstruction** — 300 random strings (including emoji and newlines) must
  round-trip through `applyChanges` and `revertChanges` exactly.

## Example

```js
import { diffWords, applyChanges, similarity, unifiedDiff } from "./text-diff.js";

const before = "Retry budget is configurable per endpoint.";
const after = "Retry budget is now configurable per endpoint and per route.";

const changes = diffWords(before, after);
// [
//   { type: "equal",  value: "Retry budget is " },
//   { type: "insert", value: "now " },
//   { type: "equal",  value: "configurable per endpoint" },
//   { type: "insert", value: " and per route" },
//   { type: "equal",  value: "." }
// ]

applyChanges(changes) === after;   // true
similarity(before, after);          // ≈ 0.82

// A patch, ready for `git apply` or a code review comment.
unifiedDiff(before + "\n", after + "\n", { fromLabel: "a/notes.md", toLabel: "b/notes.md" });
```

## Behaviour notes

- **The diff is minimal, not "prettiest".** Myers gives the shortest edit
  script, so a moved clause may be reported as a deletion here and an insertion
  there rather than as one neat move. Semantic clean-up is a deliberate
  non-goal; a minimal script is what you want for reconstruction and for
  computing similarity.
- **`delete` runs come before `insert` runs** at a replacement point, which
  matches the order a unified patch expects.
- **Line diffs preserve terminators**, so `applyChanges(diffLines(a, b))` is
  `b` byte for byte, including a missing final newline. `unifiedDiff` normalises
  line endings to `\n` inside the patch body and adds the standard
  `\ No newline at end of file` marker where a file does not end with one.
- **`ignoreCase` compares case-insensitively but quotes the original text**, so
  a case-only edit becomes one `equal` run whose `value` comes from `before`.
  Reconstruction is therefore exact only when `ignoreCase` is off; the demo
  labels that case as `case-insensitive view`.
- **`similarity` is a Dice coefficient over characters**, computed from a real
  character diff rather than from length or n-grams, so it agrees with the diff
  you are looking at. Identical strings short-circuit to `1`, and two empty
  strings are `1` as well.
- **Hunk headers follow the usual convention.** A hunk that only inserts has
  `-N,0` for the old side (anchored after line `N`), and a hunk at the top of
  the file reads `-0,0`. Changes closer together than `2 × context + 1` lines
  share a hunk.
- **Bad input fails loudly.** Non-string text, an unknown change type, a
  non-integer `context` or `maxTokens`, or a token budget overrun all throw a
  `TypeError`/`RangeError` naming the offending value, rather than returning a
  diff that quietly does not reconstruct.

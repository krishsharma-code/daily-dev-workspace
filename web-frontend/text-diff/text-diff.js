/**
 * text-diff — dependency-free text comparison: word, character and line diffs,
 * reconstruction, similarity scoring and unified-diff output.
 *
 * The engine is Myers' O(ND) difference algorithm in its linear-space form
 * (the "middle snake" divide-and-conquer variant), not a quadratic LCS table.
 * That matters for real documents: a table needs O(n*m) cells, so a 2,000-line
 * file would allocate millions of entries, while the bisecting version keeps
 * memory at O(n + m) and stays fast whenever the two sides are broadly alike —
 * which is exactly the case for edits, revisions and re-rendered content.
 *
 * Everything here is pure: no DOM, no build step, no dependencies. It runs
 * unchanged in the browser and in Node.
 */

const OP_EQUAL = "equal";
const OP_DELETE = "delete";
const OP_INSERT = "insert";

const OP_TYPES = new Set([OP_EQUAL, OP_DELETE, OP_INSERT]);

/**
 * Upper bound on the number of tokens a single diff may see. Past this, a
 * character-level diff of a huge document is a bug in the caller, not a job
 * for the engine, so we fail loudly with advice instead of stalling a tab.
 */
const DEFAULT_MAX_TOKENS = 40_000;

// ---------------------------------------------------------------------------
// Validation helpers
// ---------------------------------------------------------------------------

function describeValue(value) {
  if (value === null) return "null";
  if (value === undefined) return "undefined";
  if (typeof value === "string") {
    return value.length > 20 ? `"${value.slice(0, 20)}…"` : `"${value}"`;
  }
  if (typeof value === "function") return "a function";
  if (Array.isArray(value)) return "an array";
  if (typeof value === "object") return "an object";
  return String(value);
}

function assertString(value, name) {
  if (typeof value !== "string") {
    throw new TypeError(`${name} must be a string, received ${describeValue(value)}`);
  }
}

function readOptions(options) {
  if (options === undefined || options === null) return {};
  if (typeof options !== "object" || Array.isArray(options)) {
    throw new TypeError(`options must be an object, received ${describeValue(options)}`);
  }
  return options;
}

function readMaxTokens(options) {
  const raw = options.maxTokens === undefined ? DEFAULT_MAX_TOKENS : options.maxTokens;
  if (!Number.isInteger(raw) || raw < 1) {
    throw new RangeError(`maxTokens must be a positive integer, received ${describeValue(raw)}`);
  }
  return raw;
}

// ---------------------------------------------------------------------------
// Tokenizers
//
// Every tokenizer satisfies join(tokenize(text)) === text, so a diff can be
// expressed as tokens and still reconstruct either side byte for byte.
// ---------------------------------------------------------------------------

/** Split into code points, so surrogate pairs (emoji) never break in half. */
export function tokenizeChars(text) {
  assertString(text, "text");
  return Array.from(text);
}

/**
 * Split into runs of whitespace, runs of letters/digits (any script, via
 * Unicode property escapes) and runs of everything else. Devanagari, Tamil and
 * other Indic scripts tokenise as words rather than per-character mush, and
 * punctuation moves as its own token.
 *
 * Combining marks (`\p{M}`) belong to the word they sit on, which is what
 * keeps "नमस्ते" one token instead of "नमस" + "्" + "ते": vowel signs and
 * viramas are marks, not letters.
 */
export function tokenizeWords(text) {
  assertString(text, "text");
  return text.match(/\s+|[\p{L}\p{M}\p{N}_]+|[^\s\p{L}\p{M}\p{N}_]+/gu) ?? [];
}

/** Split into lines, keeping each line's own terminator (`\n`, `\r\n` or none). */
export function tokenizeLines(text) {
  assertString(text, "text");
  return text.match(/[^\n]*\n|[^\n]+/g) ?? [];
}

// ---------------------------------------------------------------------------
// Myers' linear-space diff
// ---------------------------------------------------------------------------

/**
 * Locate the middle snake of the edit graph for a[aLo, aHi) vs b[bLo, bHi).
 *
 * Runs the forward and reverse greedy searches a half-step at a time and
 * returns the first point where they overlap, expressed as offsets from the
 * range start. Returns null when the two ranges share no token at all.
 */
function bisect(a, aLo, aHi, b, bLo, bHi, eq) {
  const n = aHi - aLo;
  const m = bHi - bLo;
  const maxD = Math.ceil((n + m) / 2);
  const offset = maxD + 1;
  const size = 2 * maxD + 3;

  const forward = new Int32Array(size).fill(-1);
  const reverse = new Int32Array(size).fill(-1);
  forward[offset + 1] = 0;
  reverse[offset + 1] = 0;

  const delta = n - m;
  const oddDelta = delta % 2 !== 0;

  let k1start = 0;
  let k1end = 0;
  let k2start = 0;
  let k2end = 0;

  for (let d = 0; d < maxD; d += 1) {
    // Forward pass: extend every diagonal reachable in d edits.
    for (let k1 = -d + k1start; k1 <= d - k1end; k1 += 2) {
      const k1Offset = offset + k1;
      let x1;
      if (k1 === -d || (k1 !== d && forward[k1Offset - 1] < forward[k1Offset + 1])) {
        x1 = forward[k1Offset + 1];
      } else {
        x1 = forward[k1Offset - 1] + 1;
      }
      let y1 = x1 - k1;
      while (x1 < n && y1 < m && eq(a[aLo + x1], b[bLo + y1])) {
        x1 += 1;
        y1 += 1;
      }
      forward[k1Offset] = x1;

      if (x1 > n) {
        k1end += 2;
      } else if (y1 > m) {
        k1start += 2;
      } else if (oddDelta) {
        const k2Offset = offset + delta - k1;
        if (k2Offset >= 0 && k2Offset < size && reverse[k2Offset] !== -1) {
          const x2 = n - reverse[k2Offset];
          if (x1 >= x2) return { x: x1, y: y1 };
        }
      }
    }

    // Reverse pass: same walk from the far corner of the graph.
    for (let k2 = -d + k2start; k2 <= d - k2end; k2 += 2) {
      const k2Offset = offset + k2;
      let x2;
      if (k2 === -d || (k2 !== d && reverse[k2Offset - 1] < reverse[k2Offset + 1])) {
        x2 = reverse[k2Offset + 1];
      } else {
        x2 = reverse[k2Offset - 1] + 1;
      }
      let y2 = x2 - k2;
      while (x2 < n && y2 < m && eq(a[aHi - x2 - 1], b[bHi - y2 - 1])) {
        x2 += 1;
        y2 += 1;
      }
      reverse[k2Offset] = x2;

      if (x2 > n) {
        k2end += 2;
      } else if (y2 > m) {
        k2start += 2;
      } else if (!oddDelta) {
        const k1Offset = offset + delta - k2;
        if (k1Offset >= 0 && k1Offset < size && forward[k1Offset] !== -1) {
          const x1 = forward[k1Offset];
          const y1 = offset + x1 - k1Offset;
          if (x1 >= n - x2) return { x: x1, y: y1 };
        }
      }
    }
  }

  return null;
}

/**
 * Walk a token range, emitting ops in order: equal runs are peeled off both
 * ends, and whatever is left is split at the middle snake and recursed into.
 * Each recursion strictly shrinks the token count, so the walk always ends.
 */
function walk(a, aLo, aHi, b, bLo, bHi, eq, out) {
  let prefix = "";
  while (aLo < aHi && bLo < bHi && eq(a[aLo], b[bLo])) {
    prefix += a[aLo];
    aLo += 1;
    bLo += 1;
  }
  if (prefix !== "") out.push({ type: OP_EQUAL, value: prefix });

  const tail = [];
  while (aLo < aHi && bLo < bHi && eq(a[aHi - 1], b[bHi - 1])) {
    tail.push(a[aHi - 1]);
    aHi -= 1;
    bHi -= 1;
  }
  const suffix = tail.reverse().join("");

  if (aLo === aHi) {
    if (bLo < bHi) out.push({ type: OP_INSERT, value: b.slice(bLo, bHi).join("") });
  } else if (bLo === bHi) {
    out.push({ type: OP_DELETE, value: a.slice(aLo, aHi).join("") });
  } else {
    const n = aHi - aLo;
    const m = bHi - bLo;
    const split = bisect(a, aLo, aHi, b, bLo, bHi, eq);
    const degenerate =
      split === null ||
      (split.x === 0 && split.y === 0) ||
      (split.x === n && split.y === m);

    if (degenerate) {
      // No shared token, or a split that would make no progress: replace.
      out.push({ type: OP_DELETE, value: a.slice(aLo, aHi).join("") });
      out.push({ type: OP_INSERT, value: b.slice(bLo, bHi).join("") });
    } else {
      walk(a, aLo, aLo + split.x, b, bLo, bLo + split.y, eq, out);
      walk(a, aLo + split.x, aHi, b, bLo + split.y, bHi, eq, out);
    }
  }

  if (suffix !== "") out.push({ type: OP_EQUAL, value: suffix });
}

/** Fold consecutive ops of the same type and drop empty ones. */
function mergeOps(ops) {
  const merged = [];
  for (const op of ops) {
    if (op.value === "") continue;
    const last = merged[merged.length - 1];
    if (last && last.type === op.type) last.value += op.value;
    else merged.push({ type: op.type, value: op.value });
  }
  return merged;
}

function diffTokenArrays(aTokens, bTokens, eq, maxTokens) {
  const total = aTokens.length + bTokens.length;
  if (total > maxTokens) {
    throw new RangeError(
      `diff would compare ${total} tokens, above the ${maxTokens} token limit; ` +
        "use a coarser granularity (diffLines) or raise maxTokens",
    );
  }
  if (total === 0) return [];

  const out = [];
  walk(aTokens, 0, aTokens.length, bTokens, 0, bTokens.length, eq, out);
  return mergeOps(out);
}

function buildEquality(ignoreCase) {
  return ignoreCase
    ? (x, y) => x.toLowerCase() === y.toLowerCase()
    : (x, y) => x === y;
}

function runDiff(tokenizer, a, b, options) {
  assertString(a, "before");
  assertString(b, "after");
  const opts = readOptions(options);
  const maxTokens = readMaxTokens(opts);
  const eq = buildEquality(opts.ignoreCase === true);
  return diffTokenArrays(tokenizer(a), tokenizer(b), eq, maxTokens);
}

// ---------------------------------------------------------------------------
// Public diff functions
// ---------------------------------------------------------------------------

/**
 * Diff at word granularity: whitespace, word runs and punctuation runs each
 * move as a unit, so "₹1,200" edits read as words rather than characters.
 */
export function diffWords(before, after, options) {
  return runDiff(tokenizeWords, before, after, options);
}

/** Diff at character (code point) granularity — the finest, most precise view. */
export function diffChars(before, after, options) {
  return runDiff(tokenizeChars, before, after, options);
}

/** Diff at line granularity, preserving each line's own terminator. */
export function diffLines(before, after, options) {
  return runDiff(tokenizeLines, before, after, options);
}

// ---------------------------------------------------------------------------
// Reconstruction
// ---------------------------------------------------------------------------

function normaliseChanges(changes) {
  if (!Array.isArray(changes)) {
    throw new TypeError(`changes must be an array, received ${describeValue(changes)}`);
  }
  return changes.map((change, index) => {
    if (change === null || typeof change !== "object") {
      throw new TypeError(`changes[${index}] must be an object, received ${describeValue(change)}`);
    }
    if (!OP_TYPES.has(change.type)) {
      throw new TypeError(`changes[${index}].type must be "equal", "delete" or "insert", received ${describeValue(change.type)}`);
    }
    assertString(change.value, `changes[${index}].value`);
    return change;
  });
}

/** Rebuild the "after" text from a diff: every part that was not deleted. */
export function applyChanges(changes) {
  return normaliseChanges(changes)
    .filter((change) => change.type !== OP_DELETE)
    .map((change) => change.value)
    .join("");
}

/** Rebuild the "before" text from a diff: every part that was not inserted. */
export function revertChanges(changes) {
  return normaliseChanges(changes)
    .filter((change) => change.type !== OP_INSERT)
    .map((change) => change.value)
    .join("");
}

// ---------------------------------------------------------------------------
// Similarity
// ---------------------------------------------------------------------------

/**
 * Character-level Dice coefficient: 2 × shared characters ÷ total characters,
 * from 0 (nothing in common) to 1 (identical). Computed from a real diff, so
 * it reflects the same alignment the rest of the module reports.
 */
export function similarity(before, after, options) {
  assertString(before, "before");
  assertString(after, "after");
  if (before === after) return 1;

  const ops = runDiff(tokenizeChars, before, after, options);
  let shared = 0;
  for (const op of ops) {
    if (op.type === OP_EQUAL) shared += op.value.length;
  }
  const total = before.length + after.length;
  if (total === 0) return 1;
  return (2 * shared) / total;
}

// ---------------------------------------------------------------------------
// Unified diff
// ---------------------------------------------------------------------------

function lastLineNumberBefore(entries, index, field) {
  for (let i = index - 1; i >= 0; i -= 1) {
    if (entries[i][field] !== null) return entries[i][field];
  }
  return 0;
}

function readContext(options) {
  const raw = options.context === undefined ? 3 : options.context;
  if (!Number.isInteger(raw) || raw < 0) {
    throw new RangeError(`context must be a non-negative integer, received ${describeValue(raw)}`);
  }
  return raw;
}

function readLabel(options, key, fallback) {
  const raw = options[key];
  if (raw === undefined) return fallback;
  assertString(raw, key);
  return raw;
}

/**
 * Render a patch in the familiar unified format:
 *
 *   --- before
 *   +++ after
 *   @@ -1,3 +1,3 @@
 *    unchanged
 *   -old line
 *   +new line
 *
 * Line endings are normalised to "\n" inside the body, and a file whose last
 * line has no terminator gets the standard `\ No newline at end of file` note.
 */
export function unifiedDiff(before, after, options) {
  assertString(before, "before");
  assertString(after, "after");
  const opts = readOptions(options);
  const context = readContext(opts);
  const fromLabel = readLabel(opts, "fromLabel", "before");
  const toLabel = readLabel(opts, "toLabel", "after");

  const changes = diffLines(before, after, opts);
  if (changes.every((change) => change.type === OP_EQUAL)) return "";

  const entries = [];
  for (const change of changes) {
    for (const line of tokenizeLines(change.value)) {
      entries.push({ type: change.type, text: line });
    }
  }

  // Number every entry in its own file, so hunk headers need no second pass.
  let oldNo = 1;
  let newNo = 1;
  for (const entry of entries) {
    if (entry.type === OP_EQUAL) {
      entry.oldNo = oldNo;
      oldNo += 1;
      entry.newNo = newNo;
      newNo += 1;
    } else if (entry.type === OP_DELETE) {
      entry.oldNo = oldNo;
      oldNo += 1;
      entry.newNo = null;
    } else {
      entry.oldNo = null;
      entry.newNo = newNo;
      newNo += 1;
    }
  }

  // Group changes whose context windows touch into a single hunk.
  const hunks = [];
  for (let i = 0; i < entries.length; i += 1) {
    if (entries[i].type === OP_EQUAL) continue;
    const last = hunks[hunks.length - 1];
    if (last && i - last.last <= 2 * context + 1) last.last = i;
    else hunks.push({ first: i, last: i });
  }

  const lines = [`--- ${fromLabel}`, `+++ ${toLabel}`];

  for (const hunk of hunks) {
    const start = Math.max(0, hunk.first - context);
    const end = Math.min(entries.length - 1, hunk.last + context);

    let oldStart = 0;
    let oldCount = 0;
    let newStart = 0;
    let newCount = 0;

    for (let i = start; i <= end; i += 1) {
      const entry = entries[i];
      if (entry.oldNo !== null) {
        if (oldCount === 0) oldStart = entry.oldNo;
        oldCount += 1;
      }
      if (entry.newNo !== null) {
        if (newCount === 0) newStart = entry.newNo;
        newCount += 1;
      }
    }

    // A hunk that only inserts (or only deletes) has no lines on one side; the
    // convention is to anchor it just after the preceding line of that file.
    if (oldCount === 0) oldStart = lastLineNumberBefore(entries, start, "oldNo");
    if (newCount === 0) newStart = lastLineNumberBefore(entries, start, "newNo");

    lines.push(`@@ -${oldStart},${oldCount} +${newStart},${newCount} @@`);

    for (let i = start; i <= end; i += 1) {
      const entry = entries[i];
      const prefix = entry.type === OP_EQUAL ? " " : entry.type === OP_DELETE ? "-" : "+";
      const terminated = entry.text.endsWith("\n");
      const body = entry.text.replace(/\r?\n$/, "");
      lines.push(prefix + body);
      if (!terminated) lines.push("\\ No newline at end of file");
    }
  }

  return `${lines.join("\n")}\n`;
}

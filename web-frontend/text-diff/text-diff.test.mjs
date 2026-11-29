import { test } from "node:test";
import assert from "node:assert/strict";

import {
  applyChanges,
  diffChars,
  diffLines,
  diffWords,
  revertChanges,
  similarity,
  tokenizeChars,
  tokenizeLines,
  tokenizeWords,
  unifiedDiff,
} from "./text-diff.js";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** Deterministic PRNG so the property tests fail the same way every run. */
function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomString(random, alphabet, maxLength) {
  const length = Math.floor(random() * (maxLength + 1));
  let out = "";
  for (let i = 0; i < length; i += 1) {
    out += alphabet[Math.floor(random() * alphabet.length)];
  }
  return out;
}

/** Textbook LCS length, used only as the oracle for the diff's optimality. */
function lcsLength(a, b) {
  const previous = new Array(b.length + 1).fill(0);
  const current = new Array(b.length + 1).fill(0);
  for (let i = 1; i <= a.length; i += 1) {
    for (let j = 1; j <= b.length; j += 1) {
      current[j] = a[i - 1] === b[j - 1] ? previous[j - 1] + 1 : Math.max(previous[j], current[j - 1]);
    }
    previous.splice(0, previous.length, ...current);
  }
  return previous[b.length];
}

function countByType(ops) {
  const counts = { equal: 0, delete: 0, insert: 0 };
  for (const op of ops) counts[op.type] += op.value.length;
  return counts;
}

/** Token counts (not characters), for diffs whose tokens are whole lines. */
function countLines(ops) {
  const counts = { equal: 0, delete: 0, insert: 0 };
  for (const op of ops) counts[op.type] += tokenizeLines(op.value).length;
  return counts;
}

function isSubsequence(needle, haystack) {
  let index = 0;
  for (const char of haystack) {
    if (index < needle.length && needle[index] === char) index += 1;
  }
  return index === needle.length;
}

// ---------------------------------------------------------------------------
// Tokenizers
// ---------------------------------------------------------------------------

test("every tokenizer round-trips its input exactly", () => {
  const samples = [
    "",
    "a",
    "hello world",
    "  leading and trailing  ",
    "line one\nline two\n",
    "crlf\r\nlines\r\n",
    "no trailing newline",
    "Devanagari: नमस्ते दुनिया",
    "Tamil: வணக்கம்",
    "emoji 😀 and 👩‍👩‍👧 family",
    "mixed\t tabs\n\n and blanks",
    "punctuation!!! ??? ,,, ;;;",
  ];
  for (const sample of samples) {
    assert.equal(tokenizeChars(sample).join(""), sample, `chars: ${JSON.stringify(sample)}`);
    assert.equal(tokenizeWords(sample).join(""), sample, `words: ${JSON.stringify(sample)}`);
    assert.equal(tokenizeLines(sample).join(""), sample, `lines: ${JSON.stringify(sample)}`);
  }
});

test("tokenizeChars keeps surrogate pairs whole", () => {
  assert.deepEqual(tokenizeChars("a😀b"), ["a", "😀", "b"]);
});

test("tokenizeWords treats Indic scripts as words, not single characters", () => {
  const tokens = tokenizeWords("नमस्ते दुनिया!");
  assert.deepEqual(tokens, ["नमस्ते", " ", "दुनिया", "!"]);
});

test("tokenizeWords separates words, whitespace and punctuation", () => {
  assert.deepEqual(tokenizeWords("cost: ₹1,200 (approx)"), [
    "cost",
    ":",
    " ",
    "₹",
    "1",
    ",",
    "200",
    " ",
    "(",
    "approx",
    ")",
  ]);
});

test("tokenizeLines keeps each line's own terminator", () => {
  assert.deepEqual(tokenizeLines("a\r\nb\nc"), ["a\r\n", "b\n", "c"]);
  assert.deepEqual(tokenizeLines(""), []);
  assert.deepEqual(tokenizeLines("\n\n"), ["\n", "\n"]);
});

test("tokenizers reject non-strings", () => {
  for (const tokenizer of [tokenizeChars, tokenizeWords, tokenizeLines]) {
    assert.throws(() => tokenizer(null), TypeError);
    assert.throws(() => tokenizer(42), TypeError);
  }
});

// ---------------------------------------------------------------------------
// diffWords
// ---------------------------------------------------------------------------

test("diffWords reports a single equal run for identical text", () => {
  assert.deepEqual(diffWords("same text", "same text"), [
    { type: "equal", value: "same text" },
  ]);
});

test("diffWords reports a pure insertion and a pure deletion", () => {
  assert.deepEqual(diffWords("the cat", "the black cat"), [
    { type: "equal", value: "the " },
    { type: "insert", value: "black " },
    { type: "equal", value: "cat" },
  ]);

  assert.deepEqual(diffWords("the black cat", "the cat"), [
    { type: "equal", value: "the " },
    { type: "delete", value: "black " },
    { type: "equal", value: "cat" },
  ]);
});

test("diffWords replaces a changed word without touching its neighbours", () => {
  assert.deepEqual(diffWords("ship it today", "ship it tomorrow"), [
    { type: "equal", value: "ship it " },
    { type: "delete", value: "today" },
    { type: "insert", value: "tomorrow" },
  ]);
});

test("diffWords handles empty sides", () => {
  assert.deepEqual(diffWords("", "hello"), [{ type: "insert", value: "hello" }]);
  assert.deepEqual(diffWords("hello", ""), [{ type: "delete", value: "hello" }]);
  assert.deepEqual(diffWords("", ""), []);
});

test("diffWords can ignore case, still quoting the original text", () => {
  assert.deepEqual(diffWords("Hello World", "hello world", { ignoreCase: true }), [
    { type: "equal", value: "Hello World" },
  ]);
  const sensitive = diffWords("Hello World", "hello world");
  assert.ok(sensitive.some((op) => op.type !== "equal"), "case differences are reported by default");
  assert.equal(applyChanges(sensitive), "hello world");
  assert.equal(revertChanges(sensitive), "Hello World");
});

test("diffWords never emits two adjacent ops of the same type", () => {
  const ops = diffWords("alpha beta gamma delta", "alpha zeta gamma epsilon");
  for (let i = 1; i < ops.length; i += 1) {
    assert.notEqual(ops[i].type, ops[i - 1].type);
  }
});

// ---------------------------------------------------------------------------
// Reconstruction
// ---------------------------------------------------------------------------

test("applyChanges rebuilds the after text and revertChanges the before text", () => {
  const cases = [
    ["", ""],
    ["", "added"],
    ["removed", ""],
    ["the quick brown fox", "the quick red fox"],
    ["one\ntwo\nthree\n", "one\nthree\nfour\n"],
    ["नमस्ते दुनिया", "नमस्ते भारत"],
  ];
  for (const [before, after] of cases) {
    for (const diff of [diffWords, diffChars, diffLines]) {
      const ops = diff(before, after);
      assert.equal(applyChanges(ops), after);
      assert.equal(revertChanges(ops), before);
    }
  }
});

test("reconstruction holds for randomly generated text", () => {
  const random = mulberry32(20261129);
  const alphabet = ["a", "b", "c", " ", "\n", "1", "😀"];
  for (let run = 0; run < 300; run += 1) {
    const before = randomString(random, alphabet, 24);
    const after = randomString(random, alphabet, 24);
    const ops = diffChars(before, after);
    assert.equal(applyChanges(ops), after);
    assert.equal(revertChanges(ops), before);
  }
});

test("applyChanges and revertChanges validate their input", () => {
  assert.throws(() => applyChanges(null), TypeError);
  assert.throws(() => applyChanges([null]), TypeError);
  assert.throws(() => applyChanges([{ type: "replace", value: "x" }]), TypeError);
  assert.throws(() => applyChanges([{ type: "equal", value: 7 }]), TypeError);
});

// ---------------------------------------------------------------------------
// Optimality — the real test of the Myers implementation
// ---------------------------------------------------------------------------

test("diffChars produces a minimal edit script (matches LCS optimality)", () => {
  const random = mulberry32(42);
  for (let run = 0; run < 400; run += 1) {
    const before = randomString(random, ["a", "b", "c"], 8);
    const after = randomString(random, ["a", "b", "c"], 8);
    const counts = countByType(diffChars(before, after));
    const optimal = before.length + after.length - 2 * lcsLength(before, after);
    assert.equal(
      counts.delete + counts.insert,
      optimal,
      `edit cost for ${JSON.stringify(before)} -> ${JSON.stringify(after)}`,
    );
  }
});

test("diffChars keeps every equal run in both sides in order", () => {
  const random = mulberry32(7);
  for (let run = 0; run < 200; run += 1) {
    const before = randomString(random, ["a", "b", "c", "d"], 12);
    const after = randomString(random, ["a", "b", "c", "d"], 12);
    const ops = diffChars(before, after);
    const shared = ops.filter((op) => op.type === "equal").map((op) => op.value).join("");
    assert.ok(isSubsequence(shared, before), "equal text is a subsequence of before");
    assert.ok(isSubsequence(shared, after), "equal text is a subsequence of after");
  }
});

test("diffLines finds a minimal line edit script on shuffled files", () => {
  const random = mulberry32(99);
  const pool = ["alpha\n", "beta\n", "gamma\n", "delta\n", "epsilon\n"];
  for (let run = 0; run < 120; run += 1) {
    const before = Array.from({ length: 5 }, () => pool[Math.floor(random() * pool.length)]).join("");
    const after = Array.from({ length: 5 }, () => pool[Math.floor(random() * pool.length)]).join("");
    const counts = countLines(diffLines(before, after));
    const beforeLines = tokenizeLines(before);
    const afterLines = tokenizeLines(after);
    const optimal = beforeLines.length + afterLines.length - 2 * lcsLength(beforeLines, afterLines);
    assert.equal(counts.delete + counts.insert, optimal);
  }
});

test("a large, mostly similar document diffs quickly and correctly", () => {
  const lines = [];
  for (let i = 0; i < 3000; i += 1) lines.push(`line ${i}\n`);
  const before = lines.join("");
  const edited = lines.slice();
  edited[10] = "line 10 changed\n";
  edited.splice(1500, 0, "inserted line\n");
  const after = edited.join("");

  const ops = diffLines(before, after);
  assert.equal(applyChanges(ops), after);
  assert.equal(revertChanges(ops), before);
  const counts = countByType(ops);
  assert.equal(counts.insert, "inserted line\n".length + "line 10 changed\n".length);
  assert.equal(counts.delete, "line 10\n".length);
});

// ---------------------------------------------------------------------------
// Guards
// ---------------------------------------------------------------------------

test("oversized inputs raise a RangeError with guidance", () => {
  const long = "a".repeat(500);
  assert.throws(
    () => diffChars(long, "b".repeat(500), { maxTokens: 100 }),
    (error) => error instanceof RangeError && /coarser granularity/.test(error.message),
  );
  // The same input is fine at line granularity.
  assert.doesNotThrow(() => diffLines(long, "b".repeat(500), { maxTokens: 100 }));
});

test("invalid options fail loudly", () => {
  assert.throws(() => diffWords("a", "b", { maxTokens: 0 }), RangeError);
  assert.throws(() => diffWords("a", "b", { maxTokens: 1.5 }), RangeError);
  assert.throws(() => diffWords("a", "b", "words"), TypeError);
  assert.throws(() => diffWords(null, "b"), TypeError);
  assert.throws(() => unifiedDiff("a\n", "b\n", { context: -1 }), RangeError);
});

// ---------------------------------------------------------------------------
// similarity
// ---------------------------------------------------------------------------

test("similarity is 1 for identical text and 0 for disjoint text", () => {
  assert.equal(similarity("anything at all", "anything at all"), 1);
  assert.equal(similarity("", ""), 1);
  assert.equal(similarity("aaaa", "bbbb"), 0);
});

test("similarity sits between 0 and 1 and rises with the shared share", () => {
  const near = similarity("the quick brown fox", "the quick brown cat");
  const far = similarity("the quick brown fox", "completely different words");
  assert.ok(near > far);
  assert.ok(near < 1);
  assert.ok(far >= 0);
  for (const [a, b] of [["ab", "ba"], ["abc", "abd"], ["", "xyz"]]) {
    const value = similarity(a, b);
    assert.ok(value >= 0 && value <= 1, `${a}/${b} gave ${value}`);
  }
});

test("similarity counts a single inserted character as a small change", () => {
  const value = similarity("abcdefghij", "abcdefghijk");
  assert.ok(value > 0.9 && value < 1);
});

// ---------------------------------------------------------------------------
// unifiedDiff
// ---------------------------------------------------------------------------

test("unifiedDiff returns an empty string when nothing changed", () => {
  assert.equal(unifiedDiff("same\nlines\n", "same\nlines\n"), "");
});

test("unifiedDiff renders a single hunk with context", () => {
  const before = "one\ntwo\nthree\nfour\nfive\nsix\nseven\n";
  const after = "one\ntwo\nthree\nFOUR\nfive\nsix\nseven\n";
  assert.equal(
    unifiedDiff(before, after),
    ["--- before", "+++ after", "@@ -1,7 +1,7 @@", " one", " two", " three", "-four", "+FOUR", " five", " six", " seven", ""].join("\n"),
  );
});

test("unifiedDiff splits distant changes into separate hunks", () => {
  const before = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k"].join("\n") + "\n";
  const after = ["a", "B", "c", "d", "e", "f", "g", "h", "i", "J", "k"].join("\n") + "\n";
  const patch = unifiedDiff(before, after);
  const headers = patch.split("\n").filter((line) => line.startsWith("@@"));
  assert.equal(headers.length, 2);
  assert.equal(headers[0], "@@ -1,5 +1,5 @@");
  assert.equal(headers[1], "@@ -7,5 +7,5 @@");
});

test("unifiedDiff merges nearby changes into one hunk", () => {
  const before = ["a", "b", "c", "d", "e", "f", "g"].join("\n") + "\n";
  const after = ["a", "B", "c", "D", "e", "f", "g"].join("\n") + "\n";
  const headers = unifiedDiff(before, after)
    .split("\n")
    .filter((line) => line.startsWith("@@"));
  assert.deepEqual(headers, ["@@ -1,7 +1,7 @@"]);
});

test("unifiedDiff honours a zero context", () => {
  const before = "a\nb\nc\n";
  const after = "a\nB\nc\n";
  assert.equal(
    unifiedDiff(before, after, { context: 0 }),
    ["--- before", "+++ after", "@@ -2,1 +2,1 @@", "-b", "+B", ""].join("\n"),
  );
});

test("unifiedDiff marks a missing trailing newline", () => {
  const patch = unifiedDiff("a\nb", "a\nc");
  assert.match(patch, /^-b\n\\ No newline at end of file\n\+c\n\\ No newline at end of file\n$/m);
});

test("unifiedDiff handles pure insertions and deletions", () => {
  const inserted = unifiedDiff("a\nb\n", "a\nnew\nb\n");
  assert.equal(
    inserted,
    ["--- before", "+++ after", "@@ -1,2 +1,3 @@", " a", "+new", " b", ""].join("\n"),
  );

  const deleted = unifiedDiff("a\nb\nc\n", "a\nc\n");
  assert.equal(
    deleted,
    ["--- before", "+++ after", "@@ -1,3 +1,2 @@", " a", "-b", " c", ""].join("\n"),
  );
});

test("unifiedDiff handles an empty file on either side", () => {
  assert.equal(
    unifiedDiff("", "hello\n"),
    ["--- before", "+++ after", "@@ -0,0 +1,1 @@", "+hello", ""].join("\n"),
  );
  assert.equal(
    unifiedDiff("hello\n", ""),
    ["--- before", "+++ after", "@@ -1,1 +0,0 @@", "-hello", ""].join("\n"),
  );
});

test("unifiedDiff accepts custom labels", () => {
  const patch = unifiedDiff("a\n", "b\n", { fromLabel: "a/notes.md", toLabel: "b/notes.md" });
  assert.ok(patch.startsWith("--- a/notes.md\n+++ b/notes.md\n"));
});

test("unifiedDiff normalises CRLF line endings in the body", () => {
  const patch = unifiedDiff("a\r\nb\r\n", "a\r\nc\r\n");
  assert.equal(patch, ["--- before", "+++ after", "@@ -1,2 +1,2 @@", " a", "-b", "+c", ""].join("\n"));
});

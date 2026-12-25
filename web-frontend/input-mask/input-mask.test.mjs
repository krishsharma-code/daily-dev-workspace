import test from "node:test";
import assert from "node:assert/strict";

import {
  applyMask,
  attachMask,
  compileMask,
  isComplete,
  maskValue,
  unmask,
} from "./input-mask.js";
import inputMask from "./input-mask.js";

const PHONE = "(000) 000-0000";
const DATE = "00/00/0000";
const CARD = ["0000 0000 0000 000", "0000 0000 0000 0000"];
const IFSC = "AAAA0******";
const PAN = "AAAAA0000A";
const INTL_PHONE = "+\\9\\1 00000 00000";
const GSTIN = "00AAAAA0000A0Z*";

/* ------------------------------------------------------------------ */
/* maskValue — filling slots                                           */
/* ------------------------------------------------------------------ */

test("fills digit slots and inserts the literals", () => {
  assert.equal(maskValue("9876543210", PHONE), "(987) 654-3210");
  assert.equal(maskValue("25122026", DATE), "25/12/2026");
  assert.equal(maskValue("4111111111111111", CARD), "4111 1111 1111 1111");
});

test("literals are lazy: no separator until something follows it", () => {
  assert.equal(maskValue("", DATE), "");
  assert.equal(maskValue("2", DATE), "2");
  assert.equal(maskValue("25", DATE), "25");
  assert.equal(maskValue("251", DATE), "25/1");
  assert.equal(maskValue("2512", DATE), "25/12");
  assert.equal(maskValue("25122", DATE), "25/12/2");
  assert.equal(maskValue("987", PHONE), "(987");
  assert.equal(maskValue("9876", PHONE), "(987) 6");
});

test("a mask with a leading literal does not emit it for empty input", () => {
  assert.equal(maskValue("", "+00 0000 0000"), "");
  assert.equal(maskValue("9", "+00 0000 0000"), "+9");
  assert.equal(maskValue("9123456789", "+00 0000 0000"), "+91 2345 6789");
});

test("characters that cannot fill the next slot are dropped", () => {
  assert.equal(maskValue("abc", "000"), "");
  assert.equal(maskValue("a1b2c3", "000"), "123");
  assert.equal(maskValue("98765abc43210", PHONE), "(987) 654-3210");
  assert.equal(maskValue("12-34", "0000"), "1234");
  assert.equal(maskValue("   ", PHONE), "");
});

test("input past the last slot is cut off", () => {
  assert.equal(maskValue("123456789", DATE), "12/34/5678");
  assert.equal(maskValue("98765432109876", PHONE), "(987) 654-3210");
});

test("A upper-cases, a lower-cases, * keeps the case as typed", () => {
  assert.equal(maskValue("abcde1234f", PAN), "ABCDE1234F");
  assert.equal(maskValue("ABCDE1234F", PAN), "ABCDE1234F");
  assert.equal(maskValue("ABCDE1234F", "aaaaa0000a"), "abcde1234f");
  assert.equal(maskValue("a1B2c3", "******"), "a1B2c3");
  assert.equal(maskValue("a1B2c3", "****"), "a1B2");
});

test("tokens accept Unicode letters but only ASCII digits", () => {
  assert.equal(maskValue("josé", "AAAA"), "JOSÉ");
  assert.equal(maskValue("münchen", "aaaaaaa"), "münchen");
  assert.equal(maskValue("१२३", "000"), "");
  assert.equal(maskValue("५a1", "*"), "a");
});

test("a backslash escapes a token character into a literal", () => {
  // "+91" is a fixed prefix: 10 digit slots, not 12.
  assert.equal(compileMask(INTL_PHONE)[0].slots, 10);
  assert.equal(maskValue("9876543210", INTL_PHONE), "+91 98765 43210");
  assert.equal(maskValue("98765", INTL_PHONE), "+91 98765");
  // The fixed 9 and 1 never eat the first digits typed.
  assert.equal(maskValue("9123456789", INTL_PHONE), "+91 91234 56789");
  // An unescaped "0" would be a slot instead of a literal.
  assert.equal(maskValue("1234", String.raw`00\000`), "12034");
  assert.equal(maskValue("12", String.raw`0\00`), "102");
  assert.equal(maskValue("1\\2", String.raw`0\\0`), "1\\2");
});

test("a pasted prefix is consumed whole, a typed one is not", () => {
  assert.equal(maskValue("+91 98765 43210", INTL_PHONE), "+91 98765 43210");
  assert.equal(maskValue("+91 9876543210", INTL_PHONE), "+91 98765 43210");
  // Without the separator the prefix does not match, so nothing is taken from it.
  assert.equal(maskValue("+919876543210", INTL_PHONE), "+91 91987 65432");
  // Typing the digits one at a time never loses the first one to the prefix.
  assert.equal(maskValue("9", INTL_PHONE), "+91 9");
  assert.equal(maskValue("91", INTL_PHONE), "+91 91");
  assert.equal(maskValue("9876543210", INTL_PHONE), "+91 98765 43210");
});

test("a literal that is part of the data is consumed from pasted text", () => {
  // The fixed Z in a GSTIN: a pasted code carries it, so it is not duplicated.
  assert.equal(maskValue("27AAPFU0939F1ZV", GSTIN), "27AAPFU0939F1ZV");
  assert.equal(maskValue("27aapfu0939f1zv", GSTIN), "27AAPFU0939F1Zv");
  // The trailing Z is a lazy literal: with nothing after it there is nothing to separate.
  assert.equal(maskValue("27AAPFU0939F1Z", GSTIN), "27AAPFU0939F1");
  // An unescaped Z would be a slot and the code would be cut short.
  assert.equal(maskValue("27AAPFU0939F1ZV", "00AAAAA0000A0**"), "27AAPFU0939F1ZV");
});

test("text that already carries the separators is consumed, not doubled", () => {
  assert.equal(maskValue("(987) 654-3210", PHONE), "(987) 654-3210");
  assert.equal(maskValue("25/12/2026", DATE), "25/12/2026");
  assert.equal(maskValue("4111 1111 1111 1111", CARD), "4111 1111 1111 1111");
  assert.equal(maskValue("25-12-2026", DATE), "25/12/2026");
  assert.equal(maskValue("  987.654.3210  ", PHONE), "(987) 654-3210");
});

test("a literal that does not match the input is still inserted", () => {
  assert.equal(maskValue("25x12x2026", DATE), "25/12/2026");
});

test("null and undefined read as empty input", () => {
  assert.equal(maskValue(null, DATE), "");
  assert.equal(maskValue(undefined, PHONE), "");
  assert.equal(maskValue(25122026, DATE), "25/12/2026");
});

/* ------------------------------------------------------------------ */
/* several patterns in one field                                       */
/* ------------------------------------------------------------------ */

test("the first pattern with room for the input wins", () => {
  assert.equal(maskValue("411111111111111", CARD), "4111 1111 1111 111");
  assert.equal(maskValue("4111111111111111", CARD), "4111 1111 1111 1111");
  assert.equal(maskValue("41111111111111", CARD), "4111 1111 1111 11");
  assert.equal(maskValue("411111111111", CARD), "4111 1111 1111");
});

test("the longest pattern takes the input when none has room", () => {
  assert.equal(maskValue("41111111111111119999", CARD), "4111 1111 1111 1111");
});

test("pasted separators do not change which pattern is chosen", () => {
  assert.equal(maskValue("4111 1111 1111 111", CARD), "4111 1111 1111 111");
  assert.equal(maskValue("4111 1111 1111 1111", CARD), "4111 1111 1111 1111");
});

/* ------------------------------------------------------------------ */
/* applyMask — the caret                                               */
/* ------------------------------------------------------------------ */

test("typing at the end leaves the caret at the end", () => {
  assert.deepEqual(applyMask("98765", PHONE, 5), { value: "(987) 65", caret: 8 });
  assert.deepEqual(applyMask("251", DATE, 3), { value: "25/1", caret: 4 });
  assert.deepEqual(applyMask("2512", DATE, 4), { value: "25/12", caret: 5 });
});

test("the caret stays after the character just typed, past the literals", () => {
  // "25" then "1" typed at the end: the "/" is inserted and the caret goes after it.
  assert.deepEqual(applyMask("251", DATE, 3), { value: "25/1", caret: 4 });
  // Editing in the middle: insert "1" after the "9" of a full number.
  const inserted = applyMask("(9187) 654-3210", PHONE, 3);
  assert.equal(inserted.value, "(918) 765-4321");
  assert.equal(inserted.caret, 3);
});

test("the caret is counted in entered characters, not in raw offsets", () => {
  // Deleting the "5" from "(987) 654-3210" leaves the caret before the "4".
  const deleted = applyMask("(987) 64-3210", PHONE, 7);
  assert.equal(deleted.value, "(987) 643-210");
  assert.equal(deleted.caret, 7);
});

test("the caret skips the separators that follow the edit", () => {
  // A separator was deleted: it comes back and the caret lands after it.
  const result = applyMask("(987 654-3210", PHONE, 4);
  assert.equal(result.value, "(987) 654-3210");
  assert.equal(result.caret, 6);
});

test("the caret never sits inside a separator run", () => {
  const separators = new Set(["(", ")", " ", "-"]);
  for (const caret of [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]) {
    const { value, caret: next } = applyMask("(987) 654-3210", PHONE, caret);
    assert.equal(value, "(987) 654-3210");
    assert.ok(
      next === value.length || !separators.has(value[next]),
      `caret ${caret} landed before a separator: ${next} in "${value}"`,
    );
  }
});

test("caret 0 and out-of-range carets are clamped", () => {
  assert.deepEqual(applyMask("987", PHONE, 0), { value: "(987", caret: 1 });
  assert.deepEqual(applyMask("987", PHONE, 99), { value: "(987", caret: 4 });
  assert.deepEqual(applyMask("987", PHONE, -5), { value: "(987", caret: 1 });
  assert.deepEqual(applyMask("987", PHONE, NaN), { value: "(987", caret: 4 });
});

test("a missing caret means the end of the value", () => {
  assert.deepEqual(applyMask("9876543210", PHONE), { value: "(987) 654-3210", caret: 14 });
  assert.deepEqual(applyMask("9876543210", PHONE, null), { value: "(987) 654-3210", caret: 14 });
});

test("a fractional caret is truncated, not rounded", () => {
  assert.equal(applyMask("251", DATE, 2.9).caret, 3);
});

test("deleting every character empties the field", () => {
  for (const remaining of ["(987) 654-321", "(987) 654-32", "9", ""]) {
    const { value } = applyMask(remaining, PHONE, remaining.length);
    assert.equal(value, maskValue(remaining, PHONE));
  }
  assert.deepEqual(applyMask("", PHONE, 0), { value: "", caret: 0 });
});

test("applyMask and maskValue agree on the value for the same input", () => {
  const samples = ["", "2", "25", "2512", "25/12/2026", "25-12-2026", "2512202612", "abc", "2x5x1x2x"];
  for (const sample of samples) {
    assert.equal(applyMask(sample, DATE, sample.length).value, maskValue(sample, DATE));
  }
});

/* ------------------------------------------------------------------ */
/* unmask and isComplete                                               */
/* ------------------------------------------------------------------ */

test("unmask returns the value with the separators removed", () => {
  assert.equal(unmask("(987) 654-3210", PHONE), "9876543210");
  assert.equal(unmask("25/12/2026", DATE), "25122026");
  assert.equal(unmask("(987) 654-3210", "0000 0000 0000 0000"), "9876543210");
  assert.equal(unmask("sbin0001234", IFSC), "SBIN0001234");
  assert.equal(unmask("27AAPFU0939F1ZV", GSTIN), "27AAPFU0939F1ZV");
  // Alphanumeric literals are data: the 91 stays, the "+" and spaces go.
  assert.equal(unmask("+91 98765 43210", INTL_PHONE), "919876543210");
  assert.equal(unmask("", PHONE), "");
  assert.equal(unmask(null, PHONE), "");
});

test("unmask normalises the case the mask stores", () => {
  assert.equal(unmask("abcde1234f", PAN), "ABCDE1234F");
  assert.equal(unmask("ABCDE1234F", "aaaaa0000a"), "abcde1234f");
});

test("isComplete is true only when every slot is filled", () => {
  assert.equal(isComplete("(987) 654-3210", PHONE), true);
  assert.equal(isComplete("9876543210", PHONE), true);
  assert.equal(isComplete("(987) 654-321", PHONE), false);
  assert.equal(isComplete("", PHONE), false);
  assert.equal(isComplete("25/12/2026", DATE), true);
  assert.equal(isComplete("25/12/202", DATE), false);
  assert.equal(isComplete("ABCDE1234F", PAN), true);
  assert.equal(isComplete("ABCDE1234", PAN), false);
});

test("isComplete follows the pattern the input would be masked into", () => {
  assert.equal(isComplete("4111 1111 1111 111", CARD), true);
  assert.equal(isComplete("4111 1111 1111 11", CARD), false);
  assert.equal(isComplete("4111 1111 1111 1111", CARD), true);
});

test("isComplete ignores characters the mask would drop", () => {
  assert.equal(isComplete("98765abc43210", PHONE), true);
});

/* ------------------------------------------------------------------ */
/* compileMask — the contract                                          */
/* ------------------------------------------------------------------ */

test("compileMask reports the pattern, its parts and its slot count", () => {
  const [compiled] = compileMask(PHONE);
  assert.equal(compiled.pattern, PHONE);
  assert.equal(compiled.slots, 10);
  assert.equal(compiled.parts.length, 14);
  assert.deepEqual(compiled.parts[0], { literal: "(" });
  assert.deepEqual(compiled.parts[1], { token: "0" });

  const all = compileMask(CARD);
  assert.equal(all.length, 2);
  assert.deepEqual(all.map((entry) => entry.slots), [15, 16]);
});

test("compileMask reads an escaped character as a literal", () => {
  const [compiled] = compileMask(INTL_PHONE);
  assert.equal(compiled.slots, 10);
  assert.deepEqual(compiled.parts[0], { literal: "+" });
  assert.deepEqual(compiled.parts[1], { literal: "9" });
  assert.deepEqual(compiled.parts[2], { literal: "1" });
  assert.deepEqual(compiled.parts[3], { literal: " " });
  assert.deepEqual(compiled.parts[4], { token: "0" });
});

test("a digit that is not escaped stays a slot", () => {
  const [compiled] = compileMask(IFSC);
  assert.equal(compiled.slots, 11);
  assert.deepEqual(compiled.parts[4], { token: "0" });
  assert.deepEqual(compiled.parts[5], { token: "*" });
  assert.equal(maskValue("SBIN0001234", IFSC), "SBIN0001234");
  assert.equal(maskValue("SBIN9001234", IFSC), "SBIN9001234");
});

test("a bad mask is rejected with a TypeError", () => {
  assert.throws(() => compileMask(""), TypeError);
  assert.throws(() => compileMask([]), TypeError);
  assert.throws(() => compileMask("no tokens here"), TypeError);
  assert.throws(() => compileMask(["000", "xyz"]), TypeError);
  assert.throws(() => compileMask(42), TypeError);
  assert.throws(() => compileMask(["000", 7]), TypeError);
  assert.throws(() => compileMask("00\\"), TypeError);
  assert.throws(() => compileMask(null), TypeError);
  assert.throws(() => maskValue("1", "xyz"), TypeError);
  assert.throws(() => applyMask("1", "xyz"), TypeError);
  assert.throws(() => isComplete("1", "xyz"), TypeError);
  assert.throws(() => unmask("1", "xyz"), TypeError);
});

test("a mask that is a single pattern works everywhere an array does", () => {
  assert.equal(maskValue("25122026", [DATE]), maskValue("25122026", DATE));
  assert.equal(isComplete("25/12/2026", [DATE]), true);
  assert.equal(unmask("25/12/2026", [DATE]), "25122026");
});

/* ------------------------------------------------------------------ */
/* attachMask — the DOM binding                                        */
/* ------------------------------------------------------------------ */

function fakeInput(value = "", caret = value.length) {
  const listeners = new Map();
  return {
    value,
    selectionStart: caret,
    selection: [caret, caret],
    setSelectionRange(start, end) {
      this.selectionStart = start;
      this.selection = [start, end];
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    listenerCount(type) {
      return listeners.get(type)?.size ?? 0;
    },
    // Simulate the browser: text arrives, caret ends up after the edit.
    type(text) {
      const start = this.selectionStart;
      this.value = this.value.slice(0, start) + text + this.value.slice(start);
      this.selectionStart = start + text.length;
      for (const fn of [...(listeners.get("input") ?? [])]) fn({ target: this });
    },
  };
}

test("attachMask masks on input and restores the caret", () => {
  const input = fakeInput();
  const seen = [];
  const detach = attachMask(input, PHONE, { onValue: (value) => seen.push(value) });

  for (const ch of "9876543210") input.type(ch);
  assert.equal(input.value, "(987) 654-3210");
  assert.equal(input.selectionStart, 14);
  assert.deepEqual(seen.slice(-2), ["(987) 654-321", "(987) 654-3210"]);

  detach();
  assert.equal(input.listenerCount("input"), 0);
});

test("attachMask keeps the caret in place when editing mid-value", () => {
  const input = fakeInput("(987) 654-3210", 2);
  attachMask(input, PHONE);
  input.type("1");
  assert.equal(input.value, "(918) 765-4321");
  assert.equal(input.selectionStart, 3);
});

test("attachMask drops rejected characters and leaves the caret before them", () => {
  const input = fakeInput("25/12/", 6);
  attachMask(input, DATE);
  input.type("x");
  assert.equal(input.value, "25/12");
  assert.equal(input.selectionStart, 5);
});

test("attachMask reads the field on every input event, not the typed text", () => {
  const input = fakeInput();
  attachMask(input, DATE);
  input.value = "25122026"; // a paste that arrived without a selection
  input.selectionStart = 8;
  for (const fn of [() => input.type("")]) fn();
  assert.equal(input.value, "25/12/2026");
});

test("attachMask survives an input that has no selection", () => {
  const input = fakeInput();
  input.selectionStart = undefined;
  input.setSelectionRange = undefined;
  attachMask(input, "000");
  input.value = "12";
  for (const fn of [() => input.type("3")]) fn();
  assert.equal(input.value, "123");
});

test("attachMask rejects a non-element and a bad mask up front", () => {
  assert.throws(() => attachMask(null, "000"), TypeError);
  assert.throws(() => attachMask({}, "000"), TypeError);
  assert.throws(() => attachMask(fakeInput(), "letters only"), TypeError);
});

/* ------------------------------------------------------------------ */
/* the default export                                                  */
/* ------------------------------------------------------------------ */

test("the default export carries the whole API", () => {
  assert.deepEqual(Object.keys(inputMask).sort(), [
    "applyMask",
    "attachMask",
    "compileMask",
    "isComplete",
    "maskValue",
    "unmask",
  ]);
  assert.equal(inputMask.maskValue("25122026", DATE), "25/12/2026");
});

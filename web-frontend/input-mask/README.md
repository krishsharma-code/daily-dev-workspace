# input-mask

Format-as-you-type masking for text inputs. The formatting rules are pure
string functions — no DOM, no build step — so they run unchanged in the browser
and in Node; a thin `attachMask` binding wires them to an `<input>`.

A mask is a template string. Token characters are filled from what the user
enters; every other character is a literal the mask inserts for you:

| Token | Accepts | Stored as |
| --- | --- | --- |
| `0` | ASCII digit `0`–`9` | as typed |
| `A` | any Unicode letter | upper-case |
| `a` | any Unicode letter | lower-case |
| `*` | letter or digit | as typed |
| `\` | escapes the next character: `\0` is a literal "0" | — |

```js
import { maskValue, applyMask, unmask, isComplete } from "./input-mask.js";

maskValue("9876543210", "(000) 000-0000")   // '(987) 654-3210'
maskValue("25122026", "00/00/0000")         // '25/12/2026'
maskValue("abcde1234f", "AAAAA0000A")       // 'ABCDE1234F'   — PAN
maskValue("SBIN0001234", "AAAA0******")     // 'SBIN0001234'  — IFSC
maskValue("9876543210", "+\\9\\1 00000 00000") // '+91 98765 43210'

applyMask("(987 654-3210", "(000) 000-0000", 4)
// { value: '(987) 654-3210', caret: 6 }

unmask("(987) 654-3210", "(000) 000-0000")  // '9876543210'
isComplete("(987) 654-321", "(000) 000-0000") // false
```

## What it does

| Member | Purpose |
| --- | --- |
| `maskValue(raw, mask)` | The masked string for any input text. |
| `applyMask(nextValue, mask, caret?)` | Mask a field after an edit: `{ value, caret }`. |
| `unmask(text, mask)` | The value with the mask's separators removed. |
| `isComplete(text, mask)` | True when every slot of the chosen pattern is filled. |
| `compileMask(mask)` | The parsed form: `[{ pattern, parts, slots }]`. |
| `attachMask(input, mask, options?)` | Bind a mask to an `<input>`; returns a detach function. |

### `maskValue(raw, mask)`

Formats anything — typed text, a paste, a stored value — and returns the masked
string. Characters that cannot fill the next slot are dropped, so
`maskValue("98765abc43210", "(000) 000-0000")` is still `(987) 654-3210`, and
input past the last slot is cut off.

### `applyMask(nextValue, mask, caret?)`

Use this in an `input` handler. Give it the field's text *after* the edit and
the caret offset in that text; it returns the masked value and where the caret
should go. The caret is counted in entered characters, not copied as an offset:
it ends up after the same number of value characters it had before the edit,
then moves past the separators that follow. So editing in the middle of a
filled value keeps the caret next to the character you just typed.

```js
applyMask("25", "00/00/0000", 2)          // { value: '25',      caret: 2 }
applyMask("251", "00/00/0000", 3)         // { value: '25/1',    caret: 4 }
applyMask("(9187) 654-3210", "(000) 000-0000", 3)
// { value: '(918) 765-4321', caret: 3 }
```

### `unmask(text, mask)`

Returns the value: the characters that filled slots, with the case the mask
normalised them to, plus any letter or digit the mask fixed in place — the `Z`
of a GSTIN and the `91` of a `+91` prefix are data, so they stay. Punctuation
and spaces are separators, so they go.

```js
unmask("(987) 654-3210", "(000) 000-0000")        // '9876543210'
unmask("+91 98765 43210", "+\\9\\1 00000 00000")   // '919876543210'
unmask("27AAPFU0939F1ZV", "00AAAAA0000A0Z*")      // '27AAPFU0939F1ZV'
```

### `isComplete(text, mask)`

True when the chosen pattern has no empty slot. It accepts a masked or an
unformatted value, and ignores characters the mask would drop.

### `attachMask(input, mask, options?)`

Adds an `input` listener that re-masks the field and restores the caret after
every edit, and returns a function that removes it. `options.onValue(value)` is
called with the masked value on each input event. A bad mask throws straight
away rather than on the first keystroke.

```js
const detach = attachMask(document.querySelector("#phone"), "(000) 000-0000", {
  onValue: (value) => { saveButton.disabled = !isComplete(value, "(000) 000-0000"); },
});
```

## Behaviour worth knowing

- **Literals are lazy.** A separator appears only once something follows it:
  `"25"` under `00/00/0000` is `25`, not `25/`. Backspace can therefore empty a
  field instead of fighting a separator that keeps coming back, and the last
  character of `"25/12/2026"` never leaves a dangling `/`.
- **A caret never sits inside a separator run.** Offsets 0 and past-the-end are
  clamped, and a caret that would land on a separator steps past it.
- **Pasted text is accepted whole.** Separators already in the text are
  consumed rather than doubled: `"(987) 654-3210"` and `"987.654.3210"` both
  land on `(987) 654-3210`, and `"25-12-2026"` on `25/12/2026`. A literal that
  is a letter or digit (the fixed `Z` in a GSTIN) is consumed too, once the
  value has started, and matched in any case.
- **A leading prefix is consumed only as a whole block.** `+91 98765 43210`
  pasted into `+\9\1 00000 00000` keeps its prefix, while the digits someone
  types one at a time are never eaten by it: typing `9` first gives `+91 9`.
  A paste without the separator (`+919876543210`) does not match the prefix.
- **Escape a literal that looks like a token.** In `+\9\1 00000 00000` the `9`
  and `1` are literals; unescaped they would be digit slots. In `AAAA0******`
  the `0` of an IFSC code *is* a slot, because it is part of the value.
- **Only ASCII digits count as digits.** `0` accepts `0`–`9`; Devanagari or
  Arabic-Indic digits are not accepted, and `*` does not take them either.
  Letters are Unicode-aware: `josé` under `AAAA` is `JOSÉ`.
- **`mask` may be an array of patterns.** The first pattern with room for the
  entered characters wins, and the last pattern takes the input when none has
  room — so one field can accept a 15- or 16-digit card:

  ```js
  const CARD = ["0000 0000 0000 000", "0000 0000 0000 0000"];
  maskValue("411111111111111", CARD)  // '4111 1111 1111 111'
  maskValue("4111111111111111", CARD) // '4111 1111 1111 1111'
  ```

- **A bad mask throws a `TypeError`**: not a string or array of strings, an
  empty list, a pattern with no token slot, or a dangling `\`.
- **Null and undefined read as empty input**; numbers are formatted as text.

## Formats worth copying

```js
const PHONE   = "(000) 000-0000";
const INTL    = "+\\9\\1 00000 00000";      // +91 98765 43210
const DATE    = "00/00/0000";
const AADHAAR = "0000 0000 0000";
const PAN     = "AAAAA0000A";               // ABCDE1234F
const GSTIN   = "00AAAAA0000A0Z*";          // 27AAPFU0939F1ZV
const IFSC    = "AAAA0******";              // SBIN0001234
const CARD    = ["0000 0000 0000 000", "0000 0000 0000 0000"];
```

## Run the demo

Open `index.html` in a browser and type into the fields — the phone, date and
card fields show the caret staying put while editing in the middle, and the
`+91` field shows the prefix surviving a paste.

## Run the tests

```bash
cd web-frontend/input-mask
node --test
```

43 tests, no dependencies: every token class and its case handling, escaping and
literal-vs-slot digits, lazy literals at every prefix length, dropped and
overflowing characters, pasted separators and pasted prefixes, multi-pattern
selection, caret placement at every offset of a full value, mid-value edits and
deleted separators, clamping, `unmask`, `isComplete`, `compileMask` errors, and
the `attachMask` binding against a stand-in input element.

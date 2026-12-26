/**
 * input-mask — format-as-you-type masking for text inputs.
 *
 * The formatting rules live here as pure string functions, so they run
 * unchanged in the browser and in Node; a thin `attachMask` binding wires them
 * to an <input> element.
 *
 * A mask is a template string. Token characters are filled from the input,
 * every other character is a literal that the mask inserts for you:
 *
 *   0  ASCII digit (0-9)
 *   A  letter, stored upper-case
 *   a  letter, stored lower-case
 *   *  letter or digit, stored as typed
 *   \  escapes the next character, so \0 is a literal "0"
 *
 * The behaviour that makes masking awkward, and that this module pins down:
 *
 * - **Literals are lazy.** A separator appears only once something follows it,
 *   so "12" under `00/00/0000` is "12", not "12/" — and backspace can empty the
 *   field instead of fighting a separator that keeps coming back.
 * - **The caret is counted, not copied.** The caret is placed after the same
 *   number of entered characters it had before the edit, then moved past any
 *   literals that follow. Editing in the middle of a filled value works.
 * - **Pasted text is accepted whole.** Separators already in the text are
 *   consumed rather than doubled, so "(987) 654-3210" pastes into
 *   `(000) 000-0000` and "25-12-2026" into `00/00/0000`. A letter or digit the
 *   mask fixes in place (the Z of a GSTIN) is consumed too, once the value has
 *   started — and a leading prefix ("+91 ") is consumed only as a whole block,
 *   so it can never eat the first digit someone types.
 * - **Characters that cannot fill the next slot are dropped.** Letters typed
 *   into a digit slot disappear instead of shifting the value.
 * - **Several patterns per field.** `mask` may be an array: the first pattern
 *   with room for the entered characters wins, so a card field can be 15 or 16
 *   digits long.
 */

const DIGIT = /[0-9]/;
const LETTER = /\p{L}/u;
const ALNUM = /[0-9\p{L}]/u;

/** Token → character class and the canonical form it is stored in. */
const TOKENS = new Map([
  ["0", { accept: (ch) => DIGIT.test(ch), transform: (ch) => ch }],
  [
    "A",
    {
      accept: (ch) => LETTER.test(ch),
      transform: (ch) => {
        const upper = ch.toUpperCase();
        return upper.length === 1 ? upper : ch;
      },
    },
  ],
  [
    "a",
    {
      accept: (ch) => LETTER.test(ch),
      transform: (ch) => {
        const lower = ch.toLowerCase();
        return lower.length === 1 ? lower : ch;
      },
    },
  ],
  ["*", { accept: (ch) => ALNUM.test(ch), transform: (ch) => ch }],
]);

const isObject = (value) => value !== null && typeof value === "object";
const asText = (value) => (value == null ? "" : String(value));

/** A literal is taken from the input when it reads the same, letters in any case. */
function matchesLiteral(ch, literal) {
  if (ch === literal) return true;
  return LETTER.test(ch) && LETTER.test(literal) && ch.toLowerCase() === literal.toLowerCase();
}

function parsePattern(pattern) {
  const parts = [];
  for (let i = 0; i < pattern.length; i += 1) {
    const ch = pattern[i];
    if (ch === "\\") {
      if (i + 1 >= pattern.length) {
        throw new TypeError(`input-mask: dangling escape in mask "${pattern}"`);
      }
      parts.push({ literal: pattern[i + 1] });
      i += 1;
      continue;
    }
    parts.push(TOKENS.has(ch) ? { token: ch } : { literal: ch });
  }
  return parts;
}

/**
 * Turn a mask (one pattern, or an ordered list of patterns) into the internal
 * form. Each entry is `{ pattern, parts, slots }`.
 *
 * @param {string|string[]} mask
 * @returns {{ pattern: string, parts: object[], slots: number }[]}
 */
export function compileMask(mask) {
  const patterns = Array.isArray(mask) ? mask : [mask];
  if (patterns.length === 0) {
    throw new TypeError("input-mask: mask must contain at least one pattern");
  }
  return patterns.map((pattern) => {
    if (typeof pattern !== "string") {
      throw new TypeError("input-mask: a mask pattern must be a string");
    }
    const parts = parsePattern(pattern);
    const slots = parts.reduce((n, part) => n + (part.token ? 1 : 0), 0);
    if (slots === 0) {
      throw new TypeError(`input-mask: mask "${pattern}" has no token positions`);
    }
    return { pattern, parts, slots };
  });
}

/**
 * Fill one compiled pattern from raw input.
 * Returns the masked value plus the bookkeeping the caret needs: which raw
 * index landed on which output index, and whether each output character is a
 * token or a literal.
 */
function fill(raw, compiled) {
  let out = "";
  const kinds = [];
  const consumed = [];
  let lastFilledEnd = 0;
  let ri = 0;

  // A leading run of literals is taken from the input only as a whole block:
  // a pasted "+91 98765 43210" keeps its prefix, while the digits someone types
  // one at a time never get eaten by it.
  let prefix = "";
  let p = 0;
  while (p < compiled.parts.length && compiled.parts[p].literal !== undefined) {
    prefix += compiled.parts[p].literal;
    p += 1;
  }
  if (prefix !== "" && raw.startsWith(prefix)) ri = prefix.length;

  for (const part of compiled.parts) {
    if (part.literal !== undefined) {
      out += part.literal;
      kinds.push("literal");
      // Text that already carries the separator is consumed, not duplicated —
      // but never before the first slot is filled, so a fixed prefix such as
      // "+91" cannot eat the first digit someone types. A letter literal is
      // matched in any case, so a pasted "…f1zv" still lands on the fixed Z.
      if (consumed.length > 0 && ri < raw.length && matchesLiteral(raw[ri], part.literal)) ri += 1;
      continue;
    }

    const token = TOKENS.get(part.token);
    let placed = false;
    while (ri < raw.length) {
      const ch = raw[ri];
      ri += 1;
      if (!token.accept(ch)) continue;
      out += token.transform(ch);
      kinds.push("token");
      consumed.push({ rawIndex: ri - 1, outIndex: out.length - 1 });
      lastFilledEnd = out.length;
      placed = true;
      break;
    }
    if (!placed) break;
  }

  return { value: out.slice(0, lastFilledEnd), kinds, consumed };
}

/** How many characters of `raw` any token in the mask set would accept. */
function countSignificant(raw, compiledList) {
  const accepts = [];
  for (const compiled of compiledList) {
    for (const part of compiled.parts) {
      if (part.token && !accepts.includes(part.token)) accepts.push(part.token);
    }
  }
  let n = 0;
  for (const ch of raw) {
    if (accepts.some((name) => TOKENS.get(name).accept(ch))) n += 1;
  }
  return n;
}

/** First pattern with room for the input; the last pattern if none has. */
function selectPattern(raw, compiledList) {
  if (compiledList.length === 1) return compiledList[0];
  const n = countSignificant(raw, compiledList);
  return compiledList.find((compiled) => compiled.slots >= n) ?? compiledList[compiledList.length - 1];
}

/**
 * Format `raw` and return just the masked string.
 *
 * @param {string} raw
 * @param {string|string[]} mask
 * @returns {string}
 */
export function maskValue(raw, mask) {
  const compiledList = compileMask(mask);
  const text = asText(raw);
  return fill(text, selectPattern(text, compiledList)).value;
}

/**
 * Mask the value of a field after an edit and work out where the caret goes.
 *
 * @param {string} nextValue  the field's text after the edit (before masking)
 * @param {string|string[]} mask
 * @param {number} [caret]    caret offset in `nextValue`; defaults to its end
 * @returns {{ value: string, caret: number }}
 */
export function applyMask(nextValue, mask, caret) {
  const compiledList = compileMask(mask);
  const text = asText(nextValue);
  const rawCaret = caret == null ? text.length : Number(caret);
  const position = Number.isFinite(rawCaret)
    ? Math.max(0, Math.min(Math.trunc(rawCaret), text.length))
    : text.length;

  const { value, kinds, consumed } = fill(text, selectPattern(text, compiledList));

  let index = 0;
  for (const entry of consumed) {
    if (entry.rawIndex < position) index = entry.outIndex + 1;
  }
  // Step over the separators that follow the character just typed.
  while (index < value.length && kinds[index] === "literal") index += 1;

  return { value, caret: index };
}

/**
 * The value of a masked (or unformatted) string: separators removed, the
 * characters that filled slots kept with the case the mask normalised them to,
 * and any letter or digit the mask fixed in place (the Z of a GSTIN, the 91 of
 * a "+91" prefix) kept because it is part of the value.
 *
 * @param {string} text
 * @param {string|string[]} mask
 * @returns {string}
 */
export function unmask(text, mask) {
  const compiledList = compileMask(mask);
  const source = asText(text);
  const { value, kinds } = fill(source, selectPattern(source, compiledList));
  let out = "";
  for (let i = 0; i < value.length; i += 1) {
    // Separators go; a letter or digit the mask fixed in place is data.
    if (kinds[i] === "token" || ALNUM.test(value[i])) out += value[i];
  }
  return out;
}

/**
 * True when every slot of the chosen pattern is filled.
 *
 * @param {string} text
 * @param {string|string[]} mask
 * @returns {boolean}
 */
export function isComplete(text, mask) {
  const compiledList = compileMask(mask);
  const source = asText(text);
  const chosen = selectPattern(source, compiledList);
  return fill(source, chosen).consumed.length === chosen.slots;
}

/**
 * Bind a mask to an <input>. Every `input` event re-masks the field and
 * restores the caret. Returns a function that removes the listener.
 *
 * @param {HTMLInputElement} input
 * @param {string|string[]} mask
 * @param {{ onValue?: (value: string) => void }} [options]
 * @returns {() => void}
 */
export function attachMask(input, mask, options = {}) {
  if (!isObject(input) || typeof input.addEventListener !== "function") {
    throw new TypeError("input-mask: attachMask needs an input element");
  }
  compileMask(mask); // reject a bad mask now, not on the first keystroke

  const { onValue } = options;
  const handle = () => {
    const before = input.value;
    const caret = typeof input.selectionStart === "number" ? input.selectionStart : before.length;
    const { value, caret: nextCaret } = applyMask(before, mask, caret);
    if (value !== before) input.value = value;
    if (typeof input.setSelectionRange === "function") {
      try {
        input.setSelectionRange(nextCaret, nextCaret);
      } catch {
        // input types such as email or number do not expose a selection
      }
    }
    if (typeof onValue === "function") onValue(value);
  };

  input.addEventListener("input", handle);
  return () => input.removeEventListener("input", handle);
}

export default {
  applyMask,
  attachMask,
  compileMask,
  isComplete,
  maskValue,
  unmask,
};

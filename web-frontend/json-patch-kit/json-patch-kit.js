/**
 * json-patch-kit — JSON Pointer, JSON Patch and JSON Merge Patch, DOM-free.
 *
 * Dependency-free ES module that runs unchanged in the browser and in Node.
 * It covers the three RFCs that describe how to address, diff and update a
 * JSON document without sending the whole thing again:
 *
 *  - RFC 6901 JSON Pointer: `parsePointer` / `formatPointer` / `getPointer` /
 *    `hasPointer`;
 *  - RFC 6902 JSON Patch: `applyPatch` (add, remove, replace, move, copy,
 *    test), `generatePatch` (diff two documents into operations) and
 *    `validatePatch`;
 *  - RFC 7396 JSON Merge Patch: `applyMergePatch` / `generateMergePatch`.
 *
 * Everything works on plain JSON values (objects, arrays, strings, numbers,
 * booleans, null). `applyPatch` never mutates the document it was given: it
 * clones first and returns the patched copy, so a failed operation leaves the
 * original exactly as it was.
 */

const OPERATIONS = new Set(["add", "remove", "replace", "move", "copy", "test"]);

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

/** Error thrown for anything wrong with a pointer, an operation or a patch. */
export class PatchError extends Error {
  /**
   * @param {string} message
   * @param {{operation?: number, pointer?: string|null, code?: string}} [details]
   */
  constructor(message, details = {}) {
    super(message);
    this.name = "PatchError";
    /** Index of the failing operation inside the patch, or -1 if not op-specific. */
    this.operation = details.operation ?? -1;
    /** The pointer the failure is about, when there is one. */
    this.pointer = details.pointer ?? null;
    /** Machine-readable reason: missing_target, invalid_index, type_mismatch, invalid_operation, test_failed. */
    this.code = details.code ?? "patch_error";
  }
}

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Deep copy of a JSON value. Objects and arrays are copied; primitives pass through. */
function cloneJson(value) {
  if (Array.isArray(value)) return value.map(cloneJson);
  if (isObject(value)) {
    const copy = {};
    for (const key of Object.keys(value)) copy[key] = cloneJson(value[key]);
    return copy;
  }
  return value;
}

/** JSON equality: same shape, same values; object key order is irrelevant. */
export function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a === "number" && typeof b === "number") {
    return Number.isNaN(a) && Number.isNaN(b);
  }
  if (a === null || b === null || typeof a !== "object" || typeof b !== "object") return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (!deepEqual(a[i], b[i])) return false;
    return true;
  }
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  if (keysA.length !== keysB.length) return false;
  for (const key of keysA) {
    if (!Object.prototype.hasOwnProperty.call(b, key)) return false;
    if (!deepEqual(a[key], b[key])) return false;
  }
  return true;
}

/* ------------------------------------------------------------------ */
/* RFC 6901 — JSON Pointer                                             */
/* ------------------------------------------------------------------ */

/**
 * Split a pointer string into its reference tokens.
 *
 * `""` addresses the whole document and yields `[]`; `"/a/b"` yields
 * `["a", "b"]`. The escapes `~1` (a `/`) and `~0` (a `~`) are decoded.
 *
 * @param {string} pointer
 * @returns {string[]}
 */
export function parsePointer(pointer) {
  if (typeof pointer !== "string") {
    throw new TypeError("pointer must be a string");
  }
  if (pointer === "") return [];
  if (!pointer.startsWith("/")) {
    throw new SyntaxError(`pointer must be empty or start with "/": ${JSON.stringify(pointer)}`);
  }
  const tokens = pointer.slice(1).split("/");
  return tokens.map((token) => {
    if (/~(?![01])/.test(token)) {
      throw new SyntaxError(`invalid escape in pointer token ${JSON.stringify(token)}`);
    }
    return token.replace(/~1/g, "/").replace(/~0/g, "~");
  });
}

/**
 * Build a pointer string from reference tokens, escaping `/` and `~`.
 *
 * @param {Array<string|number>} tokens
 * @returns {string}
 */
export function formatPointer(tokens) {
  if (!Array.isArray(tokens)) {
    throw new TypeError("tokens must be an array of strings or numbers");
  }
  if (tokens.length === 0) return "";
  return tokens
    .map((token) => {
      if (typeof token === "number") {
        if (!Number.isInteger(token) || token < 0) {
          throw new RangeError(`array index token must be a non-negative integer: ${token}`);
        }
        return `/${token}`;
      }
      if (typeof token !== "string") {
        throw new TypeError("pointer tokens must be strings or numbers");
      }
      return `/${token.replace(/~/g, "~0").replace(/\//g, "~1")}`;
    })
    .join("");
}

/** Turn a token into an array index. `forAdd` allows the `-` append token and `index === length`. */
function toIndex(token, length, forAdd, pointer) {
  if (token === "-") {
    if (forAdd) return length;
    throw new PatchError(`"-" is only valid when adding to an array: ${pointer}`, {
      pointer,
      code: "invalid_index",
    });
  }
  if (!/^(?:0|[1-9][0-9]*)$/.test(token)) {
    throw new PatchError(`invalid array index ${JSON.stringify(token)}: ${pointer}`, {
      pointer,
      code: "invalid_index",
    });
  }
  const index = Number(token);
  if (forAdd) {
    if (index > length) {
      throw new PatchError(`array index ${index} is past the end of the array: ${pointer}`, {
        pointer,
        code: "invalid_index",
      });
    }
  } else if (index >= length) {
    throw new PatchError(`array index ${index} is out of range: ${pointer}`, {
      pointer,
      code: "missing_target",
    });
  }
  return index;
}

/** Walk `tokens` from `document`, returning the value found there. */
function resolve(document, tokens, pointer) {
  let node = document;
  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i];
    const here = formatPointer(tokens.slice(0, i + 1));
    if (Array.isArray(node)) {
      node = node[toIndex(token, node.length, false, here)];
    } else if (isObject(node)) {
      if (!Object.prototype.hasOwnProperty.call(node, token)) {
        throw new PatchError(`no such key ${JSON.stringify(token)} at ${here}`, {
          pointer,
          code: "missing_target",
        });
      }
      node = node[token];
    } else {
      throw new PatchError(`cannot look up ${JSON.stringify(token)} inside a ${node === null ? "null" : typeof node}: ${here}`, {
        pointer,
        code: "type_mismatch",
      });
    }
  }
  return node;
}

/**
 * Read the value a pointer addresses. Throws `PatchError` if it does not exist.
 *
 * @param {unknown} document
 * @param {string} pointer
 */
export function getPointer(document, pointer) {
  const tokens = parsePointer(pointer);
  return resolve(document, tokens, pointer);
}

/**
 * Does the pointer address something that exists?
 *
 * @param {unknown} document
 * @param {string} pointer
 * @returns {boolean}
 */
export function hasPointer(document, pointer) {
  try {
    getPointer(document, pointer);
    return true;
  } catch (error) {
    if (error instanceof PatchError) return false;
    throw error;
  }
}

/* ------------------------------------------------------------------ */
/* RFC 6902 — JSON Patch                                               */
/* ------------------------------------------------------------------ */

function childPointer(pointer, token) {
  return `${pointer}/${String(token).replace(/~/g, "~0").replace(/\//g, "~1")}`;
}

/** Add `value` at the location `tokens` addresses (creates the last key if needed). */
function addAt(document, tokens, pointer, value) {
  if (tokens.length === 0) return value;
  const parent = resolve(document, tokens.slice(0, -1), pointer);
  const key = tokens[tokens.length - 1];
  if (Array.isArray(parent)) {
    parent.splice(toIndex(key, parent.length, true, pointer), 0, value);
  } else if (isObject(parent)) {
    parent[key] = value;
  } else {
    throw new PatchError(`cannot add ${JSON.stringify(key)} to a ${parent === null ? "null" : typeof parent}: ${pointer}`, {
      pointer,
      code: "type_mismatch",
    });
  }
  return document;
}

/** Remove the location `tokens` addresses; returns the removed value. */
function removeAt(document, tokens, pointer) {
  if (tokens.length === 0) {
    throw new PatchError("the document root cannot be removed", {
      pointer,
      code: "invalid_operation",
    });
  }
  const parent = resolve(document, tokens.slice(0, -1), pointer);
  const key = tokens[tokens.length - 1];
  if (Array.isArray(parent)) {
    const index = toIndex(key, parent.length, false, pointer);
    return parent.splice(index, 1)[0];
  }
  if (isObject(parent)) {
    if (!Object.prototype.hasOwnProperty.call(parent, key)) {
      throw new PatchError(`no such key ${JSON.stringify(key)} at ${pointer}`, {
        pointer,
        code: "missing_target",
      });
    }
    const removed = parent[key];
    delete parent[key];
    return removed;
  }
  throw new PatchError(`cannot remove ${JSON.stringify(key)} from a ${parent === null ? "null" : typeof parent}: ${pointer}`, {
    pointer,
    code: "type_mismatch",
  });
}

/** Replace the value at `tokens`; the target must already exist. */
function replaceAt(document, tokens, pointer, value) {
  if (tokens.length === 0) return value;
  const parent = resolve(document, tokens.slice(0, -1), pointer);
  const key = tokens[tokens.length - 1];
  if (Array.isArray(parent)) {
    parent[toIndex(key, parent.length, false, pointer)] = value;
  } else if (isObject(parent)) {
    if (!Object.prototype.hasOwnProperty.call(parent, key)) {
      throw new PatchError(`cannot replace a missing key ${JSON.stringify(key)} at ${pointer}`, {
        pointer,
        code: "missing_target",
      });
    }
    parent[key] = value;
  } else {
    throw new PatchError(`cannot replace ${JSON.stringify(key)} inside a ${parent === null ? "null" : typeof parent}: ${pointer}`, {
      pointer,
      code: "type_mismatch",
    });
  }
  return document;
}

/** True when `prefix` is a proper prefix of `tokens`. */
function isProperPrefix(prefix, tokens) {
  if (prefix.length >= tokens.length) return false;
  for (let i = 0; i < prefix.length; i++) if (prefix[i] !== tokens[i]) return false;
  return true;
}

function applyOperation(document, operation, index) {
  if (!isObject(operation)) {
    throw new PatchError(`operation ${index} must be an object`, { operation: index, code: "invalid_operation" });
  }
  const { op, path } = operation;
  if (typeof op !== "string" || !OPERATIONS.has(op)) {
    throw new PatchError(`operation ${index} has an unknown op ${JSON.stringify(op)}`, {
      operation: index,
      code: "invalid_operation",
    });
  }
  if (typeof path !== "string") {
    throw new PatchError(`operation ${index} (${op}) needs a string path`, {
      operation: index,
      code: "invalid_operation",
    });
  }
  const needsValue = op === "add" || op === "replace" || op === "test";
  if (needsValue && !Object.prototype.hasOwnProperty.call(operation, "value")) {
    throw new PatchError(`operation ${index} (${op}) needs a value member`, {
      operation: index,
      pointer: path,
      code: "invalid_operation",
    });
  }

  const tokens = parsePointer(path);

  try {
    switch (op) {
      case "add":
        return addAt(document, tokens, path, cloneJson(operation.value));

      case "remove":
        removeAt(document, tokens, path);
        return document;

      case "replace":
        return replaceAt(document, tokens, path, cloneJson(operation.value));

      case "move":
      case "copy": {
        if (typeof operation.from !== "string") {
          throw new PatchError(`operation ${index} (${op}) needs a string from member`, {
            operation: index,
            pointer: path,
            code: "invalid_operation",
          });
        }
        const fromTokens = parsePointer(operation.from);
        if (op === "move" && isProperPrefix(fromTokens, tokens)) {
          throw new PatchError(`cannot move ${operation.from} into its own child ${path}`, {
            operation: index,
            pointer: path,
            code: "invalid_operation",
          });
        }
        const value = resolve(document, fromTokens, operation.from);
        if (op === "copy") {
          return addAt(document, tokens, path, cloneJson(value));
        }
        const moved = removeAt(document, fromTokens, operation.from);
        return addAt(document, tokens, path, moved);
      }

      case "test": {
        const actual = resolve(document, tokens, path);
        if (!deepEqual(actual, operation.value)) {
          throw new PatchError(`test failed at ${path}`, {
            operation: index,
            pointer: path,
            code: "test_failed",
          });
        }
        return document;
      }

      default:
        throw new PatchError(`operation ${index} has an unknown op ${JSON.stringify(op)}`, {
          operation: index,
          code: "invalid_operation",
        });
    }
  } catch (error) {
    if (error instanceof PatchError) {
      error.operation = index;
      if (error.pointer === null) error.pointer = path;
      throw error;
    }
    throw error;
  }
}

/**
 * Apply an RFC 6902 patch and return the patched document.
 *
 * The input document is never modified: it is cloned first, operations run in
 * order on the copy, and the copy is returned. If any operation fails a
 * `PatchError` is thrown and the caller's document is untouched.
 *
 * @param {unknown} document
 * @param {Array<object>} patch
 * @param {{mutate?: boolean}} [options] `mutate: true` applies the patch to
 *   `document` in place instead of cloning (faster, but a later failing
 *   operation can leave the document half-patched).
 * @returns {unknown}
 */
export function applyPatch(document, patch, options = {}) {
  if (!Array.isArray(patch)) {
    throw new TypeError("patch must be an array of operations");
  }
  let result = options.mutate === true ? document : cloneJson(document);
  for (let i = 0; i < patch.length; i++) {
    result = applyOperation(result, patch[i], i);
  }
  return result;
}

/**
 * Check that a patch is structurally valid without applying it.
 * Throws `PatchError` describing the first problem; returns `true` otherwise.
 *
 * @param {unknown} patch
 * @returns {true}
 */
export function validatePatch(patch) {
  if (!Array.isArray(patch)) {
    throw new TypeError("patch must be an array of operations");
  }
  patch.forEach((operation, index) => {
    if (!isObject(operation)) {
      throw new PatchError(`operation ${index} must be an object`, { operation: index, code: "invalid_operation" });
    }
    if (typeof operation.op !== "string" || !OPERATIONS.has(operation.op)) {
      throw new PatchError(`operation ${index} has an unknown op ${JSON.stringify(operation.op)}`, {
        operation: index,
        code: "invalid_operation",
      });
    }
    if (typeof operation.path !== "string") {
      throw new PatchError(`operation ${index} (${operation.op}) needs a string path`, {
        operation: index,
        code: "invalid_operation",
      });
    }
    parsePointer(operation.path);
    if ((operation.op === "add" || operation.op === "replace" || operation.op === "test") &&
        !Object.prototype.hasOwnProperty.call(operation, "value")) {
      throw new PatchError(`operation ${index} (${operation.op}) needs a value member`, {
        operation: index,
        pointer: operation.path,
        code: "invalid_operation",
      });
    }
    if (operation.op === "move" || operation.op === "copy") {
      if (typeof operation.from !== "string") {
        throw new PatchError(`operation ${index} (${operation.op}) needs a string from member`, {
          operation: index,
          pointer: operation.path,
          code: "invalid_operation",
        });
      }
      parsePointer(operation.from);
    }
  });
  return true;
}

/* ------------------------------------------------------------------ */
/* Diffing: two documents -> a JSON Patch                              */
/* ------------------------------------------------------------------ */

/** Longest common subsequence of two arrays of JSON values, as [indexInA, indexInB] pairs. */
function lcsPairs(a, b) {
  const n = a.length;
  const m = b.length;
  const table = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i][j] = deepEqual(a[i], b[j])
        ? table[i + 1][j + 1] + 1
        : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  const pairs = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (deepEqual(a[i], b[j])) {
      pairs.push([i, j]);
      i++;
      j++;
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      i++;
    } else {
      j++;
    }
  }
  return pairs;
}

/**
 * Align two arrays into pairs of indices that line up.
 *
 * Elements that are deep-equal are anchored by a longest-common-subsequence
 * match. Between two anchors, whatever is left over is paired positionally, so
 * an edited object in a list is diffed field by field instead of being removed
 * and re-added. Only genuinely extra elements become removals or additions.
 *
 * @returns {{aligned: Array<[number, number]>, removed: number[]}}
 */
function alignArrays(before, after) {
  const pairs = lcsPairs(before, after);
  const aligned = [];
  const removed = [];

  function pairGap(startBefore, endBefore, startAfter, endAfter) {
    const lengthBefore = endBefore - startBefore;
    const lengthAfter = endAfter - startAfter;
    const paired = Math.min(lengthBefore, lengthAfter);
    for (let k = 0; k < paired; k++) aligned.push([startBefore + k, startAfter + k]);
    for (let k = paired; k < lengthBefore; k++) removed.push(startBefore + k);
  }

  let previousBefore = 0;
  let previousAfter = 0;
  for (const [i, j] of pairs) {
    pairGap(previousBefore, i, previousAfter, j);
    aligned.push([i, j]);
    previousBefore = i + 1;
    previousAfter = j + 1;
  }
  pairGap(previousBefore, before.length, previousAfter, after.length);

  return { aligned, removed };
}

function diffArrays(before, after, pointer, operations) {
  const { aligned, removed } = alignArrays(before, after);
  const matchOfAfter = new Map(aligned.map(([i, j]) => [j, i]));

  // Removals run from the highest index down so earlier indices stay valid.
  for (let k = removed.length - 1; k >= 0; k--) {
    operations.push({ op: "remove", path: childPointer(pointer, removed[k]) });
  }

  // Walk the target array, keeping `position` in step with the array as patched so far.
  let position = 0;
  for (let j = 0; j < after.length; j++) {
    if (matchOfAfter.has(j)) {
      diffValue(before[matchOfAfter.get(j)], after[j], childPointer(pointer, position), operations);
    } else {
      operations.push({ op: "add", path: childPointer(pointer, position), value: cloneJson(after[j]) });
    }
    position++;
  }
}

function diffValue(before, after, pointer, operations) {
  if (deepEqual(before, after)) return;

  if (Array.isArray(before) && Array.isArray(after)) {
    diffArrays(before, after, pointer, operations);
    return;
  }

  if (isObject(before) && isObject(after)) {
    for (const key of Object.keys(before)) {
      if (!Object.prototype.hasOwnProperty.call(after, key)) {
        operations.push({ op: "remove", path: childPointer(pointer, key) });
      }
    }
    for (const key of Object.keys(after)) {
      if (Object.prototype.hasOwnProperty.call(before, key)) {
        diffValue(before[key], after[key], childPointer(pointer, key), operations);
      } else {
        operations.push({ op: "add", path: childPointer(pointer, key), value: cloneJson(after[key]) });
      }
    }
    return;
  }

  operations.push({ op: "replace", path: pointer, value: cloneJson(after) });
}

/**
 * Diff two JSON documents into the RFC 6902 patch that turns `before` into
 * `after`. Arrays are diffed with a longest-common-subsequence alignment, so
 * inserting one item in a long list produces one `add` rather than a rewrite.
 *
 * @param {unknown} before
 * @param {unknown} after
 * @returns {Array<object>} the patch (`[]` when the documents are equal)
 */
export function generatePatch(before, after) {
  const operations = [];
  diffValue(before, after, "", operations);
  return operations;
}

/* ------------------------------------------------------------------ */
/* RFC 7396 — JSON Merge Patch                                         */
/* ------------------------------------------------------------------ */

const NO_CHANGE = Symbol("no change");

/**
 * Apply an RFC 7396 merge patch and return the result. Objects are merged key
 * by key, `null` deletes a key, and any non-object patch replaces the target
 * outright. Neither argument is modified.
 *
 * @param {unknown} target
 * @param {unknown} patch
 * @returns {unknown}
 */
export function applyMergePatch(target, patch) {
  if (!isObject(patch)) return cloneJson(patch);
  const result = isObject(target) ? cloneJson(target) : {};
  for (const key of Object.keys(patch)) {
    if (patch[key] === null) {
      delete result[key];
    } else {
      result[key] = applyMergePatch(result[key], patch[key]);
    }
  }
  return result;
}

function mergeDiff(before, after) {
  if (deepEqual(before, after)) return NO_CHANGE;

  if (isObject(before) && isObject(after)) {
    const patch = {};
    for (const key of Object.keys(before)) {
      if (!Object.prototype.hasOwnProperty.call(after, key)) patch[key] = null;
    }
    for (const key of Object.keys(after)) {
      if (Object.prototype.hasOwnProperty.call(before, key)) {
        const sub = mergeDiff(before[key], after[key]);
        if (sub !== NO_CHANGE) patch[key] = sub;
      } else {
        patch[key] = cloneJson(after[key]);
      }
    }
    return Object.keys(patch).length === 0 ? NO_CHANGE : patch;
  }

  return cloneJson(after);
}

/**
 * Build the RFC 7396 merge patch that turns `before` into `after`.
 *
 * One limitation comes from the format itself, not this implementation: a
 * merge patch writes `null` to mean "delete this member", so it cannot create
 * a member whose value is `null`. When `after` contains such a member (and
 * `before` does not already have it), applying the returned patch gives a
 * document without that member.
 *
 * @param {unknown} before
 * @param {unknown} after
 * @returns {unknown} the merge patch (`{}` when equal objects need no change)
 */
export function generateMergePatch(before, after) {
  const patch = mergeDiff(before, after);
  if (patch !== NO_CHANGE) return patch;
  // Equal objects need no operations; equal non-objects still need the value
  // itself, because `{}` would turn a non-object target into an empty object.
  return isObject(after) ? {} : cloneJson(after);
}

export default {
  PatchError,
  applyMergePatch,
  applyPatch,
  deepEqual,
  formatPointer,
  generateMergePatch,
  generatePatch,
  getPointer,
  hasPointer,
  parsePointer,
  validatePatch,
};

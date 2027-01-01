# json-patch-kit

Read, diff and update JSON documents with the three RFCs that were written for
the job, in a dependency-free ES module that runs unchanged in the browser and
in Node:

- **RFC 6901 — JSON Pointer:** `"/items/1/name"` addresses a value inside a
  document; `~1` escapes `/` and `~0` escapes `~`.
- **RFC 6902 — JSON Patch:** a list of `add` / `remove` / `replace` / `move` /
  `copy` / `test` operations applied in order.
- **RFC 7396 — JSON Merge Patch:** a document-shaped patch where `null` deletes
  a member and objects merge key by key.

`applyPatch` clones before it edits, so the document you pass in is never
changed — a patch that fails halfway leaves your original untouched.

```js
import { applyPatch, generatePatch } from "./json-patch-kit.js";

const before = { name: "notes", tags: ["python", "web"], stars: 12 };
const after = { name: "notes", tags: ["web", "python", "fullstack"], stars: 13 };

const patch = generatePatch(before, after);
// [
//   { op: "remove", path: "/tags/0" },
//   { op: "add", path: "/tags/1", value: "python" },
//   { op: "add", path: "/tags/2", value: "fullstack" },
//   { op: "replace", path: "/stars", value: 13 },
// ]

applyPatch(before, patch); // deep-equals `after`; `before` is unchanged
```

```js
import { applyMergePatch, generateMergePatch } from "./json-patch-kit.js";

applyMergePatch({ a: "b", c: "d" }, { a: null, e: "f" }); // { c: "d", e: "f" }
generateMergePatch({ a: 1, b: 2 }, { b: 2, c: 3 });        // { a: null, c: 3 }
```

## API

| Function | Purpose |
| --- | --- |
| `parsePointer(pointer)` | `["items", "1", "name"]` from a pointer string (`""` → `[]`). |
| `formatPointer(tokens)` | Pointer string from reference tokens, escaping `/` and `~`. |
| `getPointer(document, pointer)` | The value at a pointer; throws `PatchError` if it is missing. |
| `hasPointer(document, pointer)` | `true`/`false` — does the pointer address something? |
| `applyPatch(document, patch, options?)` | Apply an RFC 6902 patch and return the new document. |
| `generatePatch(before, after)` | The RFC 6902 patch that turns `before` into `after`. |
| `validatePatch(patch)` | Structural check without applying; throws `PatchError` or returns `true`. |
| `applyMergePatch(target, patch)` | Apply an RFC 7396 merge patch. |
| `generateMergePatch(before, after)` | The RFC 7396 merge patch that turns `before` into `after`. |
| `deepEqual(a, b)` | JSON equality: same shape and values, object key order ignored. |
| `PatchError` | Error with `code`, `operation` (index in the patch) and `pointer`. |

### `applyPatch` options

| Option | Default | Meaning |
| --- | --- | --- |
| `mutate` | `false` | `true` applies the patch to `document` in place instead of cloning it. Faster, but a later failing operation can leave the document half-patched. |

### `PatchError` codes

| `code` | Meaning |
| --- | --- |
| `invalid_operation` | Unknown `op`, missing `path`/`value`/`from`, moving a value into its own child, or removing the document root. |
| `missing_target` | The pointer addresses nothing — a missing key, an array index past the end, or a `replace`/`remove` of something that is not there. |
| `invalid_index` | An array token that is not a canonical index: `01`, `-1`, or `-` where only an existing element will do. |
| `type_mismatch` | A pointer tries to descend into a string, number, boolean or `null`. |
| `test_failed` | A `test` operation did not match. |

A malformed pointer string throws `SyntaxError` and a non-string pointer throws
`TypeError`; everything else about a patch raises `PatchError`.

`error.operation` is the index of the failing operation in the patch, so a UI
can point at the offending line; `error.pointer` is the pointer it was about.

## Semantics worth knowing

- **Operations are sequential and atomic.** Each operation sees the result of
  the one before it. `applyPatch` works on a clone, so if operation 5 of 7
  fails, your document is exactly as it was — the caller only has to catch the
  error. `mutate: true` trades that guarantee for speed.
- **`add` on an object creates or replaces**, `replace` on an object requires
  the key to exist, and `remove` requires it too. `add` at `/list/-` appends to
  an array; `add` at `/list/1` inserts before the current element 1.
- **`move` is a remove followed by an add**, so indices behave the way the RFC
  says: moving `/list/1` to `/list/3` in a four-item list gives the order
  `0, 2, 3, 1`. Moving a value into its own descendant is refused.
- **`copy` and `add` deep-copy the value** out of the patch, so the result
  never shares structure with the patch object you passed in.
- **The document root is addressable.** `path: ""` with `add` or `replace`
  swaps the whole document; `remove` on the root is refused rather than
  silently producing `undefined`.
- **`generatePatch` keeps arrays readable.** Elements are anchored with a
  longest-common-subsequence match on deep equality, and whatever is left
  between anchors is paired positionally — so editing one field of one object
  in a list of 200 produces one `add` at `/137/touched`, not 200 rewrites.
- **Diffing only ever emits `add`, `remove` and `replace`.** `move`, `copy` and
  `test` are for patches you write by hand; a generated patch is always valid
  input for `validatePatch` and `applyPatch`.
- **JSON data only.** Documents are plain JSON values (objects, arrays,
  strings, numbers, booleans, `null`). Objects are compared by own enumerable
  keys; key order is not significant, array order is.
- **`generateMergePatch` cannot create a `null` member.** That is the format,
  not the implementation: a `null` in a merge patch means "delete this member".
  Use JSON Patch when a `null` value has to be set.
- **Bad input fails loudly.** A non-string pointer throws `TypeError`, a
  malformed pointer throws `SyntaxError`, and anything wrong with a patch
  throws `PatchError` (a non-array patch throws `TypeError`). No input object is
  ever mutated.

## Run it

Open `index.html` in a browser — edit the before/after documents, generate a
patch, edit the patch and apply it, then look up values with a JSON Pointer.
Serving the folder (`python3 -m http.server`) is only needed if your browser
blocks module imports over `file://`.

```sh
npm test        # node --test, 50 tests, no dependencies
```

The suite walks the examples from the RFC 6902 and RFC 7396 appendices, plus a
seeded property test that diffs and re-applies 2000 random document pairs.

## Files

```
json-patch-kit/
├── README.md
├── json-patch-kit.js       # the module
├── json-patch-kit.css      # styles for the demo only
├── json-patch-kit.test.mjs # node:test suite
├── index.html              # live playground
└── package.json
```

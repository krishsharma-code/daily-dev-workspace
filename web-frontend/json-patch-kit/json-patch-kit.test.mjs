import test from "node:test";
import assert from "node:assert/strict";

import {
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
} from "./json-patch-kit.js";

/* ------------------------------------------------------------------ */
/* RFC 6901 — JSON Pointer                                             */
/* ------------------------------------------------------------------ */

test("parsePointer: empty pointer is the whole document", () => {
  assert.deepEqual(parsePointer(""), []);
});

test("parsePointer: splits on / and decodes ~1 then ~0", () => {
  assert.deepEqual(parsePointer("/a/b"), ["a", "b"]);
  assert.deepEqual(parsePointer("/a~1b"), ["a/b"]);
  assert.deepEqual(parsePointer("/m~0n"), ["m~n"]);
  assert.deepEqual(parsePointer("/~01"), ["~1"]);
  assert.deepEqual(parsePointer("/"), [""]);
});

test("parsePointer: rejects malformed input", () => {
  assert.throws(() => parsePointer("a/b"), SyntaxError);
  assert.throws(() => parsePointer(7), TypeError);
  assert.throws(() => parsePointer("/a~2b"), SyntaxError);
  assert.throws(() => parsePointer("/trailing~"), SyntaxError);
});

test("formatPointer: escapes / and ~, and round-trips through parsePointer", () => {
  assert.equal(formatPointer([]), "");
  assert.equal(formatPointer(["a", "b"]), "/a/b");
  assert.equal(formatPointer(["a/b"]), "/a~1b");
  assert.equal(formatPointer(["m~n"]), "/m~0n");
  assert.equal(formatPointer(["a~1b"]), "/a~01b");
  assert.equal(formatPointer([0, "x"]), "/0/x");

  for (const pointer of ["", "/a/b", "/a~1b", "/m~0n", "/~01", "/"]) {
    assert.equal(formatPointer(parsePointer(pointer)), pointer);
  }
});

test("formatPointer: rejects bad tokens", () => {
  assert.throws(() => formatPointer("a"), TypeError);
  assert.throws(() => formatPointer([-1]), RangeError);
  assert.throws(() => formatPointer([1.5]), RangeError);
  assert.throws(() => formatPointer([null]), TypeError);
});

const RFC_POINTER_DOC = {
  foo: ["bar", "baz"],
  "": 0,
  "a/b": 1,
  "c%d": 2,
  "e^f": 3,
  "g|h": 4,
  "i\\j": 5,
  'k"l': 6,
  " ": 7,
  "m~n": 8,
};

test("getPointer: the RFC 6901 example document", () => {
  assert.deepEqual(getPointer(RFC_POINTER_DOC, ""), RFC_POINTER_DOC);
  assert.deepEqual(getPointer(RFC_POINTER_DOC, "/foo"), ["bar", "baz"]);
  assert.equal(getPointer(RFC_POINTER_DOC, "/foo/0"), "bar");
  assert.equal(getPointer(RFC_POINTER_DOC, "/"), 0);
  assert.equal(getPointer(RFC_POINTER_DOC, "/a~1b"), 1);
  assert.equal(getPointer(RFC_POINTER_DOC, "/c%d"), 2);
  assert.equal(getPointer(RFC_POINTER_DOC, "/e^f"), 3);
  assert.equal(getPointer(RFC_POINTER_DOC, "/g|h"), 4);
  assert.equal(getPointer(RFC_POINTER_DOC, "/i\\j"), 5);
  assert.equal(getPointer(RFC_POINTER_DOC, '/k"l'), 6);
  assert.equal(getPointer(RFC_POINTER_DOC, "/ "), 7);
  assert.equal(getPointer(RFC_POINTER_DOC, "/m~0n"), 8);
});

test("getPointer: missing key, out-of-range index and non-container fail with a code", () => {
  assert.throws(() => getPointer({ a: 1 }, "/b"), (error) => {
    assert.ok(error instanceof PatchError);
    assert.equal(error.code, "missing_target");
    return true;
  });
  assert.throws(() => getPointer([1, 2], "/2"), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
  assert.throws(() => getPointer([1, 2], "/-"), (error) => {
    assert.equal(error.code, "invalid_index");
    return true;
  });
  assert.throws(() => getPointer([1, 2], "/01"), (error) => {
    assert.equal(error.code, "invalid_index");
    return true;
  });
  assert.throws(() => getPointer({ a: 1 }, "/a/b"), (error) => {
    assert.equal(error.code, "type_mismatch");
    return true;
  });
});

test("hasPointer: reports existence without throwing", () => {
  assert.equal(hasPointer({ a: { b: [1, 2] } }, "/a/b/1"), true);
  assert.equal(hasPointer({ a: { b: [1, 2] } }, "/a/b/9"), false);
  assert.equal(hasPointer({ a: 1 }, "/b"), false);
  assert.equal(hasPointer([1, 2], "/-"), false);
  assert.throws(() => hasPointer({ a: 1 }, "a"), SyntaxError);
});

/* ------------------------------------------------------------------ */
/* RFC 6902 — applying patches                                         */
/* ------------------------------------------------------------------ */

test("applyPatch: RFC 6902 Appendix A.1 — add an object member", () => {
  assert.deepEqual(applyPatch({ foo: "bar" }, [{ op: "add", path: "/baz", value: "qux" }]), {
    baz: "qux",
    foo: "bar",
  });
});

test("applyPatch: RFC 6902 Appendix A.2 — add an array element", () => {
  assert.deepEqual(applyPatch({ foo: ["bar", "baz"] }, [{ op: "add", path: "/foo/1", value: "qux" }]), {
    foo: ["bar", "qux", "baz"],
  });
});

test("applyPatch: RFC 6902 Appendix A.3/A.4 — remove a member and an element", () => {
  assert.deepEqual(applyPatch({ baz: "qux", foo: "bar" }, [{ op: "remove", path: "/baz" }]), { foo: "bar" });
  assert.deepEqual(applyPatch({ foo: ["bar", "qux", "baz"] }, [{ op: "remove", path: "/foo/1" }]), {
    foo: ["bar", "baz"],
  });
});

test("applyPatch: RFC 6902 Appendix A.5 — replace a value", () => {
  assert.deepEqual(applyPatch({ baz: "qux", foo: "bar" }, [{ op: "replace", path: "/baz", value: "boo" }]), {
    baz: "boo",
    foo: "bar",
  });
});

test("applyPatch: RFC 6902 Appendix A.6/A.7 — move a member and an array element", () => {
  assert.deepEqual(
    applyPatch(
      { foo: { bar: "baz", waldo: "fred" }, qux: { corge: "grault" } },
      [{ op: "move", from: "/foo/waldo", path: "/qux/thud" }],
    ),
    { foo: { bar: "baz" }, qux: { corge: "grault", thud: "fred" } },
  );
  assert.deepEqual(
    applyPatch({ foo: ["all", "grass", "cows", "eat"] }, [{ op: "move", from: "/foo/1", path: "/foo/3" }]),
    { foo: ["all", "cows", "eat", "grass"] },
  );
});

test("applyPatch: RFC 6902 Appendix A.8/A.9 — test passes and fails", () => {
  assert.deepEqual(
    applyPatch({ baz: "qux", foo: ["a", 2, "c"] }, [
      { op: "test", path: "/baz", value: "qux" },
      { op: "test", path: "/foo/1", value: 2 },
    ]),
    { baz: "qux", foo: ["a", 2, "c"] },
  );

  assert.throws(
    () => applyPatch({ baz: "qux" }, [{ op: "test", path: "/baz", value: "bar" }]),
    (error) => {
      assert.ok(error instanceof PatchError);
      assert.equal(error.code, "test_failed");
      assert.equal(error.operation, 0);
      assert.equal(error.pointer, "/baz");
      return true;
    },
  );
});

test("applyPatch: RFC 6902 Appendix A.10 — add a nested member object", () => {
  assert.deepEqual(applyPatch({ foo: "bar" }, [{ op: "add", path: "/child", value: { grandchild: {} } }]), {
    foo: "bar",
    child: { grandchild: {} },
  });
});

test("applyPatch: RFC 6902 Appendix A.11 — unknown members on an operation are ignored", () => {
  assert.deepEqual(
    applyPatch({ foo: "bar" }, [{ op: "add", path: "/baz", value: "qux", xyz: 123 }]),
    { foo: "bar", baz: "qux" },
  );
});

test("applyPatch: RFC 6902 Appendix A.12 — adding under a missing parent fails", () => {
  assert.throws(() => applyPatch({ foo: "bar" }, [{ op: "add", path: "/baz/bat", value: "qux" }]), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
});

test("applyPatch: RFC 6902 Appendix A.14 — ~1 unescapes before ~0", () => {
  assert.deepEqual(applyPatch({ "/": 9, "~1": 10 }, [{ op: "test", path: "/~01", value: 10 }]), {
    "/": 9,
    "~1": 10,
  });
});

test("applyPatch: RFC 6902 Appendix A.16 — the - token appends to an array", () => {
  assert.deepEqual(applyPatch({ foo: ["bar"] }, [{ op: "add", path: "/foo/-", value: ["abc", "def"] }]), {
    foo: ["bar", ["abc", "def"]],
  });
});

test("applyPatch: copy duplicates a value deeply", () => {
  const result = applyPatch({ a: { deep: [1, 2] } }, [{ op: "copy", from: "/a", path: "/b" }]);
  assert.deepEqual(result, { a: { deep: [1, 2] }, b: { deep: [1, 2] } });
  result.b.deep.push(3);
  assert.deepEqual(result.a.deep, [1, 2]);
});

test("applyPatch: operations run in order, each seeing the previous result", () => {
  const result = applyPatch({ list: [] }, [
    { op: "add", path: "/list/-", value: 1 },
    { op: "add", path: "/list/-", value: 2 },
    { op: "replace", path: "/list/0", value: 10 },
    { op: "remove", path: "/list/1" },
  ]);
  assert.deepEqual(result, { list: [10] });
});

test("applyPatch: root add/replace swap the whole document", () => {
  assert.deepEqual(applyPatch({ a: 1 }, [{ op: "replace", path: "", value: [1, 2] }]), [1, 2]);
  assert.deepEqual(applyPatch({ a: 1 }, [{ op: "add", path: "", value: "text" }]), "text");
  assert.equal(applyPatch({ a: 1 }, [{ op: "test", path: "", value: { a: 1 } }]).a, 1);
});

test("applyPatch: removing the document root is refused", () => {
  assert.throws(() => applyPatch({ a: 1 }, [{ op: "remove", path: "" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
});

test("applyPatch: the input document and the patch are never mutated", () => {
  const document = { a: 1, list: [1, 2] };
  const snapshot = structuredClone(document);
  const patch = [{ op: "add", path: "/list/-", value: { nested: true } }];
  const result = applyPatch(document, patch);

  assert.deepEqual(document, snapshot);
  result.list[2].nested = false;
  assert.equal(patch[0].value.nested, true, "patch value must not be aliased into the result");
});

test("applyPatch: mutate option patches in place", () => {
  const document = { a: 1 };
  const result = applyPatch(document, [{ op: "add", path: "/b", value: 2 }], { mutate: true });
  assert.equal(result, document);
  assert.deepEqual(document, { a: 1, b: 2 });
});

test("applyPatch: a failure midway leaves the caller's document untouched", () => {
  const document = { a: 1 };
  assert.throws(
    () =>
      applyPatch(document, [
        { op: "replace", path: "/a", value: 99 },
        { op: "test", path: "/a", value: 1 },
      ]),
    (error) => {
      assert.equal(error.code, "test_failed");
      assert.equal(error.operation, 1);
      return true;
    },
  );
  assert.deepEqual(document, { a: 1 });
});

test("applyPatch: malformed operations are rejected with the operation index", () => {
  assert.throws(() => applyPatch({}, "not an array"), TypeError);
  assert.throws(() => applyPatch({}, ["nope"]), (error) => {
    assert.equal(error.code, "invalid_operation");
    assert.equal(error.operation, 0);
    return true;
  });
  assert.throws(() => applyPatch({}, [{ op: "frobnicate", path: "/a" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
  assert.throws(() => applyPatch({}, [{ op: "add", path: "/a" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
  assert.throws(() => applyPatch({}, [{ op: "add" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
  assert.throws(() => applyPatch({}, [{ op: "move", path: "/a" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
});

test("applyPatch: bad array indices are rejected", () => {
  assert.throws(() => applyPatch([1, 2], [{ op: "add", path: "/3", value: 9 }]), (error) => {
    assert.equal(error.code, "invalid_index");
    return true;
  });
  assert.throws(() => applyPatch([1, 2], [{ op: "add", path: "/01", value: 9 }]), (error) => {
    assert.equal(error.code, "invalid_index");
    return true;
  });
  assert.throws(() => applyPatch([1, 2], [{ op: "replace", path: "/2", value: 9 }]), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
  assert.throws(() => applyPatch([1, 2], [{ op: "remove", path: "/-" }]), (error) => {
    assert.equal(error.code, "invalid_index");
    return true;
  });
});

test("applyPatch: replace refuses a missing key, add creates it", () => {
  assert.throws(() => applyPatch({}, [{ op: "replace", path: "/a", value: 1 }]), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
  assert.deepEqual(applyPatch({}, [{ op: "add", path: "/a", value: 1 }]), { a: 1 });
});

test("applyPatch: a move into the moved value's own child is refused", () => {
  assert.throws(
    () => applyPatch({ a: { b: 1 } }, [{ op: "move", from: "/a", path: "/a/b/c" }]),
    (error) => {
      assert.equal(error.code, "invalid_operation");
      return true;
    },
  );
});

test("applyPatch: move and copy read a missing source as missing_target", () => {
  assert.throws(() => applyPatch({}, [{ op: "move", from: "/a", path: "/b" }]), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
  assert.throws(() => applyPatch({}, [{ op: "copy", from: "/a", path: "/b" }]), (error) => {
    assert.equal(error.code, "missing_target");
    return true;
  });
});

test("applyPatch: keys containing / and ~ survive a round trip", () => {
  const document = { "a/b": { "c~d": 1 } };
  const result = applyPatch(document, [
    { op: "replace", path: "/a~1b/c~0d", value: 2 },
    { op: "add", path: "/a~1b/e~1f", value: true },
  ]);
  assert.deepEqual(result, { "a/b": { "c~d": 2, "e/f": true } });
});

test("validatePatch: accepts a valid patch and names the first bad operation", () => {
  assert.equal(validatePatch([{ op: "add", path: "/a", value: 1 }]), true);
  assert.equal(validatePatch([]), true);

  assert.throws(() => validatePatch("nope"), TypeError);
  assert.throws(() => validatePatch([{ op: "add", path: "/a", value: 1 }, { op: "add", path: "/b" }]), (error) => {
    assert.equal(error.operation, 1);
    assert.equal(error.code, "invalid_operation");
    return true;
  });
  assert.throws(() => validatePatch([{ op: "copy", path: "/a" }]), (error) => {
    assert.equal(error.code, "invalid_operation");
    return true;
  });
  assert.throws(() => validatePatch([{ op: "test", path: "no-slash", value: 1 }]), SyntaxError);
});

/* ------------------------------------------------------------------ */
/* Diffing                                                             */
/* ------------------------------------------------------------------ */

test("generatePatch: identical documents produce no operations", () => {
  assert.deepEqual(generatePatch({ a: [1, { b: 2 }] }, { a: [1, { b: 2 }] }), []);
  assert.deepEqual(generatePatch(null, null), []);
});

test("generatePatch: object members are added, removed and replaced individually", () => {
  assert.deepEqual(generatePatch({ a: 1, b: 2 }, { b: 3, c: 4 }), [
    { op: "remove", path: "/a" },
    { op: "replace", path: "/b", value: 3 },
    { op: "add", path: "/c", value: 4 },
  ]);
});

test("generatePatch: a type change replaces the value in place", () => {
  assert.deepEqual(generatePatch({ a: { b: 1 } }, { a: [1] }), [{ op: "replace", path: "/a", value: [1] }]);
  assert.deepEqual(generatePatch(1, "1"), [{ op: "replace", path: "", value: "1" }]);
  assert.deepEqual(generatePatch(null, { a: 1 }), [{ op: "replace", path: "", value: { a: 1 } }]);
});

test("generatePatch: an insertion at the front of an array is one add", () => {
  assert.deepEqual(generatePatch([1, 2, 3], [0, 1, 2, 3]), [{ op: "add", path: "/0", value: 0 }]);
  assert.deepEqual(generatePatch([1, 2, 3], [1, 2, 3, 4]), [{ op: "add", path: "/3", value: 4 }]);
});

test("generatePatch: a deletion in the middle of an array is one remove", () => {
  assert.deepEqual(generatePatch([1, 2, 3], [1, 3]), [{ op: "remove", path: "/1" }]);
  assert.deepEqual(generatePatch(["a", "b", "c", "d"], ["b", "d"]), [
    { op: "remove", path: "/2" },
    { op: "remove", path: "/0" },
  ]);
});

test("generatePatch: nested changes inside aligned array items recurse", () => {
  const before = [{ id: 1, name: "one" }, { id: 2, name: "two" }];
  const after = [{ id: 1, name: "uno" }, { id: 2, name: "two" }, { id: 3, name: "three" }];
  assert.deepEqual(generatePatch(before, after), [
    { op: "replace", path: "/0/name", value: "uno" },
    { op: "add", path: "/2", value: { id: 3, name: "three" } },
  ]);
});

test("generatePatch: the produced patch applies back to the target document", () => {
  const cases = [
    [{ a: 1 }, { a: 1 }],
    [{ a: 1, b: [1, 2, 3] }, { b: [0, 1, 3], a: 1, c: { d: null } }],
    [{ list: [{ x: 1 }, { x: 2 }, { x: 3 }] }, { list: [{ x: 3 }, { x: 1 }] }],
    [{ list: [1, 2, 3, 4] }, { list: [4, 3, 2, 1] }],
    [{ deep: { deeper: { deepest: [true, false] } } }, { deep: { deeper: { deepest: [false, true, null] } } }],
    [{ "a/b": { "c~d": 1 } }, { "a/b": { "c~d": [1, 2], "e/f": "x" } }],
    [{}, { filled: { with: ["things", 1, null] } }],
    [{ filled: { with: ["things", 1, null] } }, {}],
    [[1, 2, 3], [3, 2, 1]],
    ["text", ["text"]],
    [{ n: 1 }, { n: 1.5 }],
    [{ a: [1, 2] }, { a: [] }],
    [{ a: [] }, { a: [1, 2] }],
  ];

  for (const [before, after] of cases) {
    const patch = generatePatch(before, after);
    assert.equal(validatePatch(patch), true, `invalid patch for ${JSON.stringify(after)}`);
    assert.deepEqual(applyPatch(before, patch), after, `round trip failed for ${JSON.stringify(after)}`);
  }
});

test("generatePatch: produces a minimal patch for a large array with one edit", () => {
  const before = Array.from({ length: 200 }, (_, i) => ({ id: i }));
  const after = before.map((item, i) => (i === 137 ? { id: i, touched: true } : item));
  assert.deepEqual(generatePatch(before, after), [
    { op: "add", path: "/137/touched", value: true },
  ]);
});

/* ------------------------------------------------------------------ */
/* RFC 7396 — merge patch                                              */
/* ------------------------------------------------------------------ */

test("applyMergePatch: RFC 7396 Appendix A examples", () => {
  const cases = [
    [{ a: "b" }, { a: "c" }, { a: "c" }],
    [{ a: "b" }, { b: "c" }, { a: "b", b: "c" }],
    [{ a: "b" }, { a: null }, {}],
    [{ a: "b", b: "c" }, { a: null }, { b: "c" }],
    [{ a: ["b"] }, { a: "c" }, { a: "c" }],
    [{ a: "c" }, { a: ["b"] }, { a: ["b"] }],
    [{ a: { b: "c" } }, { a: { b: "d", c: null } }, { a: { b: "d" } }],
    [{ a: [{ b: "c" }] }, { a: [1] }, { a: [1] }],
    [["a", "b"], ["c", "d"], ["c", "d"]],
    [{ a: "b" }, ["c"], ["c"]],
    [{ a: "foo" }, null, null],
    [{ a: "foo" }, "bar", "bar"],
    [{ e: null }, { a: 1 }, { e: null, a: 1 }],
    [[1, 2], { a: "b", c: null }, { a: "b" }],
    [{}, { a: { bb: { ccc: null } } }, { a: { bb: {} } }],
  ];

  for (const [target, patch, expected] of cases) {
    assert.deepEqual(applyMergePatch(target, patch), expected);
  }
});

test("applyMergePatch: neither argument is mutated", () => {
  const target = { a: { b: 1 }, keep: true };
  const patch = { a: { c: 2 }, keep: null };
  const result = applyMergePatch(target, patch);
  assert.deepEqual(target, { a: { b: 1 }, keep: true });
  assert.deepEqual(patch, { a: { c: 2 }, keep: null });
  assert.deepEqual(result, { a: { b: 1, c: 2 } });
  result.a.b = 99;
  assert.equal(target.a.b, 1);
});

test("generateMergePatch: equal documents give an empty patch", () => {
  assert.deepEqual(generateMergePatch({ a: [1, { b: 2 }] }, { a: [1, { b: 2 }] }), {});
});

test("generateMergePatch: deletions become null and additions become values", () => {
  assert.deepEqual(generateMergePatch({ a: 1, b: 2 }, { b: 2, c: 3 }), { a: null, c: 3 });
  assert.deepEqual(generateMergePatch({ a: { b: 1, c: 2 } }, { a: { b: 1 } }), { a: { c: null } });
});

test("generateMergePatch: the produced patch applies back to the target document", () => {
  const cases = [
    [{ a: 1, b: { c: 2, d: 3 } }, { a: 1, b: { c: 9 } }],
    [{ a: 1 }, { a: 1, b: 2 }],
    [{ a: 1, b: 2 }, { a: 1 }],
    [{ a: [1, 2] }, { a: [1, 2, 3] }],
    [{ a: { b: 1 } }, { a: "flat" }],
    [{ a: "flat" }, { a: { b: 1 } }],
    [{ a: 1 }, {}],
    [{}, { a: 1 }],
  ];

  for (const [before, after] of cases) {
    assert.deepEqual(applyMergePatch(before, generateMergePatch(before, after)), after);
  }
});

test("generateMergePatch: equal non-objects still need the value itself", () => {
  assert.deepEqual(generateMergePatch([1, 2], [1, 2]), [1, 2]);
  assert.equal(generateMergePatch("a", "a"), "a");
  assert.deepEqual(applyMergePatch([1, 2], generateMergePatch([1, 2], [1, 2])), [1, 2]);
});

test("generateMergePatch: cannot create a member whose value is null (RFC 7396 limitation)", () => {
  // `null` in a merge patch means "delete", so this member is dropped instead.
  assert.deepEqual(applyMergePatch({ a: 1 }, generateMergePatch({ a: 1 }, { a: 1, b: null })), { a: 1 });
  // An existing null member survives because the patch never mentions it.
  assert.deepEqual(applyMergePatch({ e: null }, generateMergePatch({ e: null }, { e: null, a: 1 })), {
    e: null,
    a: 1,
  });
});

/* ------------------------------------------------------------------ */
/* Seeded property test                                                */
/* ------------------------------------------------------------------ */

test("generatePatch round-trips random documents (seeded)", () => {
  let seed = 20270101;
  const random = () => {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  };
  const keys = ["a", "b", "c", "x/y", "z~w", ""];
  const pick = (values) => values[Math.floor(random() * values.length)];

  function randomValue(depth) {
    const roll = random();
    if (depth <= 0 || roll < 0.35) return pick([0, 1, -2, 3.5, "s", "t", true, false, null]);
    if (roll < 0.65) {
      return Array.from({ length: Math.floor(random() * 4) }, () => randomValue(depth - 1));
    }
    const object = {};
    for (let i = 0, n = Math.floor(random() * 4); i < n; i++) object[pick(keys)] = randomValue(depth - 1);
    return object;
  }

  for (let round = 0; round < 2000; round++) {
    const before = randomValue(3);
    const after = randomValue(3);
    const patch = generatePatch(before, after);
    const snapshot = JSON.stringify(before);

    assert.equal(validatePatch(patch), true);
    assert.deepEqual(applyPatch(before, patch), after);
    assert.equal(JSON.stringify(before), snapshot, "the source document must be left alone");
  }
});

/* ------------------------------------------------------------------ */
/* deepEqual                                                           */
/* ------------------------------------------------------------------ */

test("deepEqual: follows JSON semantics", () => {
  assert.equal(deepEqual({ a: 1, b: [2, { c: 3 }] }, { b: [2, { c: 3 }], a: 1 }), true);
  assert.equal(deepEqual([1, 2], [2, 1]), false);
  assert.equal(deepEqual({ a: 1 }, { a: "1" }), false);
  assert.equal(deepEqual(null, {}), false);
  assert.equal(deepEqual([], {}), false);
  assert.equal(deepEqual({ a: undefined }, {}), false);
  assert.equal(deepEqual(0, -0), true);
  assert.equal(deepEqual(Number.NaN, Number.NaN), true);
});

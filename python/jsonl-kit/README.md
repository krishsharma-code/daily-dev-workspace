# jsonl-kit

JSON Lines (JSONL / NDJSON) done properly: stream it, survive a corrupt line,
de-duplicate it, write it atomically. One JSON value per line, UTF-8,
standard library only.

A JSON array has to be read whole before the first record is usable, and an
append means rewriting the file. JSON Lines puts one value on each line, so a
reader holds one record at a time, an append is one line, and `grep` still
works. The cost is that one bad line can kill a naive reader and take every
record after it down with it — which is the part this module fixes.

```python
from jsonl_kit import iter_jsonl, write_jsonl

records = list(iter_jsonl(['{"id": 1}\n', '{"id": 2}\n']))
# [{'id': 1}, {'id': 2}]

write_jsonl("people.jsonl", records)     # 2 — atomic, UTF-8, one per line
```

## API

| Name | Purpose |
| --- | --- |
| `dumps(record, *, sort_keys=False)` | One record to one line of JSON, no newline. Non-ASCII stays readable; `NaN` / `Infinity` are refused. |
| `loads(text)` | Parse one JSON value. Rejects the non-standard `NaN` / `Infinity` literals that Python's `json` accepts. |
| `parse_line(line, *, line_no=None)` | Parse exactly one line, dropping its line ending. A blank line is an error here. |
| `iter_jsonl(lines, *, strict=True, on_error=None, skip_blank=True)` | Yield the value on each line of any iterable of `str`. |
| `read_jsonl(path, *, compressed=None, encoding="utf-8", errors="strict", strict=True, on_error=None, skip_blank=True)` | Stream a `.jsonl` (or `.jsonl.gz`) file record by record. |
| `write_jsonl(path, records, *, compressed=None, atomic=True, encoding="utf-8", sort_keys=False)` | Write records as JSONL and return the count. Atomic by default. |
| `filter_jsonl(records, predicate, *, limit=None)` | Keep the records a predicate accepts; never reads past `limit`. |
| `dedupe_jsonl(records, key=None, *, keep="first")` | Yield each record once, identified by a field, fields, callable, or the whole record. |
| `select_fields(record, fields, *, missing="skip")` | Project a record to the fields you want, in your order. |
| `scan_jsonl(lines, *, skip_blank=True) -> ScanResult` | Count valid / invalid / blank lines and list the broken ones. |
| `JsonlError`, `JsonlParseError`, `MalformedLine`, `ScanResult` | Errors and result types. |

## A corrupt line, handled three ways

The line number in every message counts all lines of the source, blanks
included, so it matches what a text editor shows.

```python
lines = ['{"id": 1}\n', '{"id": 2\n', '{"id": 3}\n']

# 1. Strict (default): stop and say exactly where.
list(iter_jsonl(lines))
# jsonl_kit.JsonlParseError: line 2: Expecting ',' delimiter at column 9

# 2. Lenient: skip it, keep everything else, and be told what was dropped.
bad = []
kept = list(iter_jsonl(lines, strict=False, on_error=bad.append))
# kept == [{'id': 1}, {'id': 3}]
# bad[0].line_no == 2, bad[0].text == '{"id": 2', bad[0].message == "Expecting ',' delimiter at column 9"

# 3. Pre-flight: count before you import.
result = scan_jsonl(lines)
# result.total_lines == 3, result.valid_lines == 2, result.invalid_lines == 1, result.ok is False
```

`JsonlParseError` is a `ValueError`, and it carries `.line_no`, `.text` and
`.message` (the reason without the `line N:` prefix). `strict=False` with no
`on_error` skips bad lines silently — the callback is how you avoid that.

## Behaviour worth knowing

- **Blank lines.** Whitespace-only lines are skipped by default, which is what
  every real-world export needs. `skip_blank=False` makes a blank line an
  error like any other bad line.
- **Line endings.** A trailing `\r\n` is stripped, so a CRLF file reads the
  same as an LF one. The last line does not need a newline.
- **Only real JSON.** `NaN`, `Infinity` and `-Infinity` are rejected on read
  and refused on write (`allow_nan=False`), because they are not JSON and no
  other language's parser will take them.
- **Atomic writes.** With `atomic=True` the records go to a temporary file in
  the destination directory and are moved into place with `os.replace` only
  after the last record is written. A serialisation error, a full disk, or an
  exception thrown by the source iterable leaves the existing file untouched
  and no temp file behind. `atomic=False` writes in place.
- **Gzip by suffix.** A path ending in `.gz` is compressed (written) or
  decompressed (read) through `gzip`; `compressed=True` / `False` overrides the
  guess for a file with an unusual name.
- **Byte-stable output.** `sort_keys=True` makes the bytes depend only on the
  record set, so the file can be committed or diffed without noise.
- **Memory.** `read_jsonl`, `iter_jsonl`, `filter_jsonl` and
  `dedupe_jsonl(keep="first")` are generators: the dataset is never held in
  memory. The one exception is `dedupe_jsonl(keep="last")`, which has to buffer
  the stream to learn which occurrence survives; it then yields in the order
  of the surviving occurrences.
- **Any JSON value is a record.** Objects are the usual case, but a line may
  be an array, a number or `null` — JSON Lines allows any value per line.
- **`write_jsonl` does not create directories.** The destination directory
  must exist; a missing one raises `FileNotFoundError` before anything is
  written.
- **De-duplication keys.** A key may be unhashable (a list or a dict field):
  it is compared by its canonical JSON form, so `{"a": {"x": 1, "y": 2}}` and
  `{"a": {"y": 2, "x": 1}}` count as the same record. A missing key field
  raises `JsonlError` naming the field rather than a bare `KeyError`.

## Run the demo

```bash
cd python/jsonl-kit
python example.py
```

The demo parses a record, shows the same corrupt line handled strictly,
leniently and by `scan_jsonl`, runs a filter → de-duplicate → project pipeline,
then writes a `.jsonl` and a `.jsonl.gz` in a temporary directory, including a
failed write that leaves the previous file untouched. Nothing is left behind.

## Run the tests

```bash
cd python/jsonl-kit
python -m pytest
```

121 tests: every JSON value type, unicode, CRLF and missing trailing newline,
line numbering across blanks, strict and lenient paths with the error's line
number, text and message, `skip_blank=False`, `scan_jsonl` counts, gzip
detection and the `compressed` override, atomic replacement and temp-file
cleanup on failure, `sort_keys` stability, filter laziness and `limit`,
de-duplication by field / fields / callable / whole record with unhashable
values and `keep="last"`, field projection with `skip` / `null` / `raise`, and
the doctests in the module. `pytest` is needed only to run the suite.

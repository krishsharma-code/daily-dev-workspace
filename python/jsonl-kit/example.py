"""Runnable demo for jsonl_kit: parse, repair, transform, write.

    python example.py

Everything happens in a temporary directory that is removed afterwards, so the
demo leaves nothing behind and prints the same thing on every machine.
"""

import gzip
import pathlib
import tempfile

from jsonl_kit import (
    JsonlParseError,
    dedupe_jsonl,
    dumps,
    filter_jsonl,
    iter_jsonl,
    loads,
    read_jsonl,
    scan_jsonl,
    select_fields,
    write_jsonl,
)

RULE = "=" * 68


def section(title):
    print()
    print(title)
    print("-" * len(title))


def one_value_one_line():
    section("One value per line")
    record = {"id": 7, "name": "Asha", "city": "पुणे"}
    line = dumps(record)
    print(f"  record  {record}")
    print(f"  line    {line}")
    print(f"  again   {loads(line)}")
    print(f"  equal   {loads(line) == record}")


def a_corrupt_line():
    section("A corrupt line: strict, lenient, and a pre-flight scan")
    lines = [
        '{"id": 1, "name": "Asha"}\n',
        '{"id": 2, "name": "Ravi"\n',  # missing closing brace
        "\n",
        '{"id": 3, "name": "Meera"}\n',
    ]
    for number, line in enumerate(lines, start=1):
        print(f"  {number}: {line.rstrip()!r}")

    try:
        list(iter_jsonl(lines))
    except JsonlParseError as error:
        print(f"  strict  -> {error}")

    skipped = []
    kept = list(iter_jsonl(lines, strict=False, on_error=skipped.append))
    print(f"  lenient -> kept {len(kept)} records: {[r['id'] for r in kept]}")
    for item in skipped:
        print(f"    skipped line {item.line_no}: {item.message}")

    result = scan_jsonl(lines)
    print(
        f"  scan    -> {result.total_lines} lines, {result.valid_lines} valid, "
        f"{result.invalid_lines} invalid, {result.blank_lines} blank, "
        f"ok={result.ok}"
    )


def a_pipeline():
    section("A pipeline: filter -> de-duplicate -> project")
    records = [
        {"id": 1, "name": "Asha", "role": "admin", "email": "asha@example.com"},
        {"id": 2, "name": "Ravi", "role": "member"},
        {"id": 1, "name": "Asha (dup)", "role": "admin", "email": "asha@example.com"},
        {"id": 3, "name": "Meera", "role": "admin", "email": "meera@example.com"},
    ]
    admins = filter_jsonl(records, lambda r: r["role"] == "admin")
    unique = dedupe_jsonl(admins, "id")
    projected = [select_fields(r, ["id", "name", "email"], missing="null") for r in unique]
    for row in projected:
        print(f"  {row}")
    print(f"  {len(projected)} rows kept out of {len(records)}")


def writing_files(folder):
    section("Writing: atomic by default, gzip by suffix")
    path = folder / "people.jsonl"
    written = write_jsonl(path, [{"id": 2}, {"id": 1}], sort_keys=True)
    print(f"  wrote {written} records to {path.name}")
    print(f"  bytes   {path.read_text(encoding='utf-8')!r}")

    gz_path = folder / "people.jsonl.gz"
    write_jsonl(gz_path, [{"id": 3}])
    print(f"  gzip    {gz_path.name} is {gz_path.stat().st_size} bytes on disk")
    with gzip.open(gz_path, "rt", encoding="utf-8") as handle:
        print(f"  inside  {handle.read()!r}")
    print(f"  read    {list(read_jsonl(gz_path))}")

    print("  a failed write leaves the previous file untouched:")
    try:
        write_jsonl(path, [{"id": 9}, {"bad": float("nan")}])
    except ValueError as error:
        print(f"    {type(error).__name__}: {error}")
    print(f"    still   {path.read_text(encoding='utf-8')!r}")
    print(f"    folder  {sorted(item.name for item in folder.iterdir())}")


def main():
    print(RULE)
    print("jsonl-kit: stream one JSON value per line")
    print(RULE)
    one_value_one_line()
    a_corrupt_line()
    a_pipeline()
    with tempfile.TemporaryDirectory() as tmp:
        writing_files(pathlib.Path(tmp))
    print()
    print(RULE)
    print("Temporary files were cleaned up; nothing was written outside them.")
    print(RULE)


if __name__ == "__main__":
    main()

r"""JSON Lines (JSONL / NDJSON): one JSON value per line, streamed.

JSON Lines — also called NDJSON — stores one JSON value per line. That makes
a file streamable: a reader needs the memory of one record, an append never
rewrites the file, and ``grep`` still works. Logs, exports and datasets
therefore arrive as ``.jsonl`` rather than as one enormous JSON array.

    >>> from jsonl_kit import dumps, loads, iter_jsonl
    >>> dumps({"id": 1, "name": "Asha"})
    '{"id":1,"name":"Asha"}'
    >>> loads('{"id": 1}')
    {'id': 1}
    >>> list(iter_jsonl(['{"id": 1}\n', '{"id": 2}\n']))
    [{'id': 1}, {'id': 2}]

The format's one real hazard is a single corrupt line: a naive reader dies on
it and loses every record after it. :func:`iter_jsonl` reports the line number
and the column, or with ``strict=False`` skips the line and hands it to an
``on_error`` callback so nothing is lost silently.

    >>> lines = ['{"id": 1}\n', 'not json\n', '{"id": 3}\n']
    >>> bad = []
    >>> list(iter_jsonl(lines, strict=False, on_error=bad.append))
    [{'id': 1}, {'id': 3}]
    >>> bad[0].line_no, bad[0].text
    (2, 'not json')
    >>> try:
    ...     list(iter_jsonl(lines))
    ... except JsonlParseError as exc:
    ...     print(exc)
    line 2: Expecting value at column 1

Writing is atomic by default — the destination file appears only once every
record has been serialised, so an interrupted write cannot leave a half file
behind — and gzip is chosen from the ``.gz`` suffix.

    >>> import tempfile, pathlib
    >>> folder = pathlib.Path(tempfile.mkdtemp())
    >>> write_jsonl(folder / "people.jsonl", [{"id": 1}, {"id": 2}])
    2
    >>> list(read_jsonl(folder / "people.jsonl"))
    [{'id': 1}, {'id': 2}]

Standard library only. No dependency, no global state.
"""

from __future__ import annotations

import gzip
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "JsonlError",
    "JsonlParseError",
    "MalformedLine",
    "ScanResult",
    "dumps",
    "loads",
    "parse_line",
    "iter_jsonl",
    "read_jsonl",
    "write_jsonl",
    "filter_jsonl",
    "dedupe_jsonl",
    "select_fields",
    "scan_jsonl",
]


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


class JsonlError(ValueError):
    """Base class for everything this module raises on bad data."""


class JsonlParseError(JsonlError):
    """A line that is not a single valid JSON value.

    ``line_no`` is the 1-based line in the source (``None`` when the caller
    parsed a bare string), ``text`` is the offending line without its line
    ending, and ``message`` is the reason without the ``line N:`` prefix.
    """

    def __init__(
        self,
        message: str,
        *,
        line_no: int | None = None,
        text: str | None = None,
    ) -> None:
        self.message = message
        self.line_no = line_no
        self.text = text
        full = f"line {line_no}: {message}" if line_no is not None else message
        super().__init__(full)


@dataclass(frozen=True)
class MalformedLine:
    """A line that ``strict=False`` skipped, kept so the caller can log it."""

    line_no: int
    text: str
    message: str


@dataclass(frozen=True)
class ScanResult:
    """What :func:`scan_jsonl` found in a stream, without building records."""

    total_lines: int
    blank_lines: int
    valid_lines: int
    invalid_lines: int
    malformed: tuple[MalformedLine, ...] = ()

    @property
    def ok(self) -> bool:
        """``True`` when every non-blank line parsed."""
        return self.invalid_lines == 0


# --------------------------------------------------------------------------- #
# One value <-> one line
# --------------------------------------------------------------------------- #


def _reject_constant(token: str) -> Any:
    """Refuse the non-standard ``NaN`` / ``Infinity`` literals Python accepts."""
    raise ValueError(f"{token} is not valid JSON")


def loads(text: str) -> Any:
    """Parse one JSON value, rejecting the non-standard ``NaN``/``Infinity``.

    Unlike :func:`parse_line` this does not care about line endings, and it
    accepts leading and trailing whitespace the way ``json.loads`` does.

        >>> loads('{"a": [1, 2]}')
        {'a': [1, 2]}
        >>> loads('NaN')
        Traceback (most recent call last):
            ...
        ValueError: NaN is not valid JSON
    """
    return json.loads(text, parse_constant=_reject_constant)


def dumps(record: Any, *, sort_keys: bool = False) -> str:
    """Serialise one record to a single line of JSON, without a newline.

    ``ensure_ascii=False`` keeps non-ASCII text readable (the file is UTF-8),
    and ``allow_nan=False`` refuses ``float('nan')``, which would write a
    literal ``NaN`` that no other JSON parser accepts. Newlines inside strings
    are escaped by ``json``, so the result is always exactly one line.

        >>> dumps({"city": "पुणे"})
        '{"city":"पुणे"}'
        >>> dumps({"b": 1, "a": 2}, sort_keys=True)
        '{"a":2,"b":1}'
        >>> dumps({"x": float("nan")})
        Traceback (most recent call last):
            ...
        ValueError: Out of range float values are not JSON compliant: nan
    """
    return json.dumps(
        record,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
        sort_keys=sort_keys,
    )


def _parse_text(text: str, line_no: int | None) -> Any:
    """Parse already-stripped line text, turning every failure into our error."""
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise JsonlParseError(
            f"{exc.msg} at column {exc.colno}", line_no=line_no, text=text
        ) from None
    except ValueError as exc:
        # _reject_constant (NaN / Infinity) arrives here without a column.
        raise JsonlParseError(str(exc), line_no=line_no, text=text) from None


def parse_line(line: str, *, line_no: int | None = None) -> Any:
    r"""Parse exactly one line into a JSON value.

    Trailing ``\r``/``\n`` is dropped first. A blank line is an error rather
    than a skip — that decision belongs to :func:`iter_jsonl`.

        >>> parse_line('{"id": 1}\n')
        {'id': 1}
        >>> parse_line('  1  ')
        1
        >>> parse_line('1 2')
        Traceback (most recent call last):
            ...
        jsonl_kit.JsonlParseError: Extra data at column 3
        >>> parse_line('')
        Traceback (most recent call last):
            ...
        jsonl_kit.JsonlParseError: blank line is not a JSON value
    """
    if not isinstance(line, str):
        raise TypeError(f"line must be str, not {type(line).__name__}")
    text = line.rstrip("\r\n")
    if not text.strip():
        raise JsonlParseError("blank line is not a JSON value", line_no=line_no, text=text)
    return _parse_text(text, line_no)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


def _check_lines(lines: Any) -> None:
    if isinstance(lines, (str, bytes, bytearray)):
        raise TypeError(
            "expected an iterable of lines, not a single string; "
            "pass lines.splitlines() or wrap it in a list"
        )


def iter_jsonl(
    lines: Iterable[str],
    *,
    strict: bool = True,
    on_error: Callable[[MalformedLine], Any] | None = None,
    skip_blank: bool = True,
) -> Iterator[Any]:
    r"""Yield the JSON value on each line of ``lines``.

    ``lines`` is any iterable of ``str`` — a file object, ``str.splitlines()``,
    a socket wrapper. Line numbers in errors count every line, including
    blanks and skipped ones, so they match the file a text editor shows.

    * ``strict=True`` (default): the first bad line raises
      :class:`JsonlParseError`.
    * ``strict=False``: the bad line is skipped and, when ``on_error`` is
      given, described by a :class:`MalformedLine`. Nothing is recorded unless
      you pass ``on_error``.
    * ``skip_blank=True`` (default): whitespace-only lines are ignored. With
      ``skip_blank=False`` a blank line is an error like any other.

        >>> list(iter_jsonl(['{"a": 1}\n', '\n', '{"a": 2}\n']))
        [{'a': 1}, {'a': 2}]
        >>> list(iter_jsonl(['1\n', 'oops\n', '2\n'], strict=False))
        [1, 2]
        >>> list(iter_jsonl(['1\n', '\n'], skip_blank=False, strict=False))
        [1]
        >>> iter_jsonl('{"a": 1}')
        Traceback (most recent call last):
            ...
        TypeError: expected an iterable of lines, not a single string; pass lines.splitlines() or wrap it in a list
    """
    _check_lines(lines)
    return _iter_jsonl(
        lines, strict=strict, on_error=on_error, skip_blank=skip_blank
    )


def _iter_jsonl(
    lines: Iterable[str],
    *,
    strict: bool,
    on_error: Callable[[MalformedLine], Any] | None,
    skip_blank: bool,
) -> Iterator[Any]:
    for line_no, raw in enumerate(lines, start=1):
        if not isinstance(raw, str):
            raise TypeError(
                f"line {line_no} is {type(raw).__name__}, expected str "
                "(open the file in text mode)"
            )
        text = raw.rstrip("\r\n")
        if not text.strip():
            if skip_blank:
                continue
            error = JsonlParseError(
                "blank line is not a JSON value", line_no=line_no, text=text
            )
            if strict:
                raise error
            if on_error is not None:
                on_error(
                    MalformedLine(line_no=line_no, text=text, message=error.message)
                )
            continue
        try:
            yield _parse_text(text, line_no)
        except JsonlParseError as exc:
            if strict:
                raise
            if on_error is not None:
                on_error(MalformedLine(line_no=line_no, text=text, message=exc.message))


def _use_gzip(path: str | os.PathLike, compressed: bool | None) -> bool:
    if compressed is not None:
        return bool(compressed)
    return str(path).lower().endswith(".gz")


def read_jsonl(
    path: str | os.PathLike,
    *,
    compressed: bool | None = None,
    encoding: str = "utf-8",
    errors: str = "strict",
    strict: bool = True,
    on_error: Callable[[MalformedLine], Any] | None = None,
    skip_blank: bool = True,
) -> Iterator[Any]:
    """Stream the records of a ``.jsonl`` file, one at a time.

    A path ending in ``.gz`` is read through :mod:`gzip`; pass
    ``compressed=True``/``False`` to override that guess. The file is opened
    when iteration starts and closed when the generator is exhausted or closed
    (a ``with`` block around the loop is the tidiest way to be sure).

        >>> import tempfile, pathlib
        >>> folder = pathlib.Path(tempfile.mkdtemp())
        >>> _ = write_jsonl(folder / "log.jsonl", [{"n": 1}, {"n": 2}])
        >>> list(read_jsonl(folder / "log.jsonl"))
        [{'n': 1}, {'n': 2}]
        >>> _ = write_jsonl(folder / "log.jsonl.gz", [{"n": 3}])
        >>> list(read_jsonl(folder / "log.jsonl.gz"))     # suffix picks gzip
        [{'n': 3}]
    """
    path_str = os.fspath(path)
    opener = gzip.open if _use_gzip(path_str, compressed) else open
    with opener(path_str, "rt", encoding=encoding, errors=errors) as handle:
        yield from iter_jsonl(
            handle, strict=strict, on_error=on_error, skip_blank=skip_blank
        )


def scan_jsonl(lines: Iterable[str], *, skip_blank: bool = True) -> ScanResult:
    r"""Count valid, invalid and blank lines without keeping the records.

    Useful as a pre-flight check on an export you are about to import: it
    tells you how many lines are broken and exactly where.

        >>> result = scan_jsonl(['{"a": 1}\n', '\n', 'nope\n', '{"a": 2}\n'])
        >>> result.total_lines, result.blank_lines, result.valid_lines, result.invalid_lines
        (4, 1, 2, 1)
        >>> result.ok
        False
        >>> result.malformed[0].line_no
        3
    """
    _check_lines(lines)
    total = blank = valid = 0
    malformed: list[MalformedLine] = []
    for line_no, raw in enumerate(lines, start=1):
        if not isinstance(raw, str):
            raise TypeError(f"line {line_no} is {type(raw).__name__}, expected str")
        total += 1
        text = raw.rstrip("\r\n")
        if not text.strip():
            if skip_blank:
                blank += 1
                continue
        try:
            parse_line(text, line_no=line_no)
        except JsonlParseError as exc:
            malformed.append(MalformedLine(line_no=line_no, text=text, message=exc.message))
        else:
            valid += 1
    return ScanResult(
        total_lines=total,
        blank_lines=blank,
        valid_lines=valid,
        invalid_lines=len(malformed),
        malformed=tuple(malformed),
    )


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #


def write_jsonl(
    path: str | os.PathLike,
    records: Iterable[Any],
    *,
    compressed: bool | None = None,
    atomic: bool = True,
    encoding: str = "utf-8",
    sort_keys: bool = False,
) -> int:
    r"""Write ``records`` as one JSON value per line; return how many.

    With ``atomic=True`` (the default) the records go to a temporary file in
    the destination directory and are moved into place with :func:`os.replace`
    only after the last record is written, so a crash, a disk-full error or a
    serialisation error leaves any existing file untouched. ``records`` may be
    any iterable, including the generator from :func:`read_jsonl` — the whole
    dataset is never held in memory.

    A ``.gz`` suffix compresses the output; pass ``compressed`` to override.
    ``sort_keys`` makes the output byte-stable for a given record set, which
    is what you want when the file is committed or diffed.

        >>> import tempfile, pathlib
        >>> path = pathlib.Path(tempfile.mkdtemp()) / "out.jsonl"
        >>> write_jsonl(path, [{"id": 2}, {"id": 1}], sort_keys=True)
        2
        >>> path.read_text(encoding="utf-8")
        '{"id":2}\n{"id":1}\n'
        >>> write_jsonl(path, [{"ok": 1}, {"bad": float("inf")}])
        Traceback (most recent call last):
            ...
        ValueError: Out of range float values are not JSON compliant: inf
        >>> path.read_text(encoding="utf-8")      # the old file is untouched
        '{"id":2}\n{"id":1}\n'
    """
    path_str = os.fspath(path)
    use_gzip = _use_gzip(path_str, compressed)
    written = 0

    def _dump_into(handle: Any) -> None:
        nonlocal written
        for record in records:
            handle.write(dumps(record, sort_keys=sort_keys))
            handle.write("\n")
            written += 1

    def _open(dest: str) -> Any:
        if use_gzip:
            return gzip.open(dest, "wt", encoding=encoding, newline="\n")
        return open(dest, "wt", encoding=encoding, newline="\n")

    if not atomic:
        with _open(path_str) as handle:
            _dump_into(handle)
        return written

    directory = os.path.dirname(os.path.abspath(path_str)) or "."
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".jsonl-", suffix=".tmp")
    os.close(fd)
    try:
        with _open(tmp_path) as handle:
            _dump_into(handle)
        os.replace(tmp_path, path_str)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return written


# --------------------------------------------------------------------------- #
# Transforming streams
# --------------------------------------------------------------------------- #


def filter_jsonl(
    records: Iterable[Any],
    predicate: Callable[[Any], Any],
    *,
    limit: int | None = None,
) -> Iterator[Any]:
    """Yield the records for which ``predicate(record)`` is truthy.

    ``limit`` stops after that many kept records; the rest of the stream is
    not even pulled, so a large file is not read past the point you need.

        >>> records = [{"n": 1}, {"n": 2}, {"n": 3}, {"n": 4}]
        >>> list(filter_jsonl(records, lambda r: r["n"] % 2 == 0))
        [{'n': 2}, {'n': 4}]
        >>> list(filter_jsonl(records, lambda r: r["n"] > 1, limit=1))
        [{'n': 2}]
        >>> list(filter_jsonl(records, lambda r: True, limit=0))
        []
    """
    if limit is not None and limit < 0:
        raise ValueError("limit must be >= 0 or None")
    kept = 0
    iterator = iter(records)
    while limit is None or kept < limit:
        try:
            record = next(iterator)
        except StopIteration:
            return
        if predicate(record):
            yield record
            kept += 1


def _hashable(value: Any) -> Any:
    """Return ``value`` if it can be a dict key, else a canonical JSON form."""
    try:
        hash(value)
    except TypeError:
        return ("\x00json", dumps(value, sort_keys=True))
    return value


def _key_maker(key: Any) -> Callable[[Any], Any]:
    if key is None:
        return _hashable
    if callable(key):
        return lambda record: _hashable(key(record))
    if isinstance(key, str):
        field = key

        def by_field(record: Any) -> Any:
            try:
                return _hashable(record[field])
            except (KeyError, IndexError, TypeError):
                raise JsonlError(f"record has no field {field!r}") from None

        return by_field
    if isinstance(key, Sequence) and not isinstance(key, (bytes, bytearray)):
        names = tuple(key)

        def by_fields(record: Any) -> Any:
            parts = []
            for name in names:
                try:
                    parts.append(_hashable(record[name]))
                except (KeyError, IndexError, TypeError):
                    raise JsonlError(f"record has no field {name!r}") from None
            return tuple(parts)

        return by_fields
    raise TypeError(
        "key must be None, a field name, a sequence of field names, or a callable"
    )


def dedupe_jsonl(
    records: Iterable[Any],
    key: str | Sequence[str] | Callable[[Any], Any] | None = None,
    *,
    keep: str = "first",
) -> Iterator[Any]:
    """Yield each record once, identified by ``key``.

    ``key`` is a field name, a sequence of field names, a callable, or ``None``
    for "the whole record". ``keep="first"`` (default) streams: a record is
    yielded the moment it is seen. ``keep="last"`` has to buffer the whole
    stream to know which occurrence survives, and yields in the order of the
    surviving occurrences.

        >>> records = [
        ...     {"id": 1, "v": "a"},
        ...     {"id": 2, "v": "b"},
        ...     {"id": 1, "v": "c"},
        ... ]
        >>> list(dedupe_jsonl(records, "id"))
        [{'id': 1, 'v': 'a'}, {'id': 2, 'v': 'b'}]
        >>> list(dedupe_jsonl(records, "id", keep="last"))
        [{'id': 2, 'v': 'b'}, {'id': 1, 'v': 'c'}]
        >>> list(dedupe_jsonl([{"a": 1}, {"a": 1}], ("a",)))
        [{'a': 1}]
    """
    if keep not in ("first", "last"):
        raise ValueError("keep must be 'first' or 'last'")
    make_key = _key_maker(key)
    if keep == "first":
        seen: set[Any] = set()
        for record in records:
            k = make_key(record)
            if k in seen:
                continue
            seen.add(k)
            yield record
        return

    buffered = list(records)
    keys = [make_key(record) for record in buffered]
    last_index: dict[Any, int] = {}
    for index, k in enumerate(keys):
        last_index[k] = index
    survivors = set(last_index.values())
    for index, record in enumerate(buffered):
        if index in survivors:
            yield record


def select_fields(
    record: Mapping[str, Any],
    fields: Sequence[str],
    *,
    missing: str = "skip",
) -> dict[str, Any]:
    """Return a new dict holding only ``fields``, in the order given.

    ``missing`` decides what happens when a field is absent from the record:
    ``"skip"`` (default) omits it, ``"null"`` writes ``None`` so the column
    exists, ``"raise"`` raises :class:`KeyError`.

        >>> select_fields({"id": 1, "name": "Asha", "age": 30}, ["name", "id"])
        {'name': 'Asha', 'id': 1}
        >>> select_fields({"id": 1}, ["id", "email"])
        {'id': 1}
        >>> select_fields({"id": 1}, ["id", "email"], missing="null")
        {'id': 1, 'email': None}
    """
    if not isinstance(record, Mapping):
        raise TypeError(f"record must be a mapping, not {type(record).__name__}")
    if missing not in ("skip", "null", "raise"):
        raise ValueError("missing must be 'skip', 'null' or 'raise'")
    out: dict[str, Any] = {}
    for name in fields:
        if name in record:
            out[name] = record[name]
        elif missing == "null":
            out[name] = None
        elif missing == "raise":
            raise KeyError(name)
    return out

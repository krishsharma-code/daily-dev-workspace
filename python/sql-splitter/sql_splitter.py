"""Split a SQL script into individual statements.

A migration runner, a psql-style client, or a lint pass needs one statement at
a time -- and ``source.split(";")`` is wrong the moment a semicolon appears
inside a string literal, a comment, or a PostgreSQL function body. This module
scans the script once, understands quoting and comments, and returns
:class:`Statement` objects carrying the statement text plus its position in the
source.

What is understood, by dialect:

===========  ===============================================================
dialect      quoting, comments and separators
===========  ===============================================================
``generic``  ``'...'``, ``"..."``, `` `...` ``, ``--`` and ``/* ... */``
``mysql``    the above, plus ``#`` comments, backslash escapes, flat ``/* */``
``postgres`` the above, plus ``$tag$ ... $tag$`` bodies, nested ``/* */``
``tsql``     the above, plus ``[...]`` identifiers, ``GO`` batches, nested ``/* */``
===========  ===============================================================

Every dialect also accepts doubled quotes (``'It''s'``) as an escape.

    >>> from sql_splitter import split, statements

    >>> statements("SELECT 1; SELECT 2;")
    ['SELECT 1', 'SELECT 2']

    >>> statements("INSERT INTO t VALUES ('a;b');")   # the ';' is quoted
    ["INSERT INTO t VALUES ('a;b')"]

    >>> statements("SELECT 1 -- trailing; comment\\n; SELECT 2;")
    ['SELECT 1', 'SELECT 2']

Statements carry their position, so a caller can report a failure against the
right line of the original file::

    >>> [ (s.start, s.end, s.line, s.terminated) for s in split("SELECT 1;\\nSELECT 2") ]
    [(0, 8, 1, True), (10, 18, 2, False)]

Nothing here touches the network or the filesystem, and ``split`` never
mutates its argument.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import List, Tuple

__all__ = ["SqlError", "Statement", "split", "statements"]

#: Dialects :func:`split` understands.
DIALECTS = ("generic", "mysql", "postgres", "tsql")

_WS = " \t\r\n\f\v"
_QUOTES = "';\"`"

# A ``GO`` batch separator sits alone on its line, optionally indented and
# optionally followed by a ``--`` comment. ``GO 5`` (repeat count) is a sqlcmd
# feature, not part of the script, so the repeat count is not matched.
_GO_RE = re.compile(r"(?i:GO)[ \t]*(?:--[^\n]*)?(?=\r?\n|\Z)")

# ``$$`` or ``$tag$`` opening a PostgreSQL dollar-quoted body.
_DOLLAR_TAG_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")

# Kinds of segment produced by the scanner.
_WS_SEG = "ws"
_COMMENT = "comment"
_STRING = "string"
_CODE = "code"
_TERMINATOR = "terminator"

Segment = Tuple[str, int, int]


class SqlError(ValueError):
    """Raised for a script that cannot be split: an unterminated quote,
    comment or dollar-quoted body.

    The offending construct is reported by ``message``, ``position`` (offset
    into the source), ``line`` and ``column`` (both 1-based), so a caller can
    point at it::

        >>> try:
        ...     split("SELECT 'abc;")
        ... except SqlError as exc:
        ...     print(exc)
        unterminated string literal at line 1, column 8
    """

    def __init__(self, message: str, position: int, source: str) -> None:
        self.message = message
        self.position = position
        self.line = source.count("\n", 0, position) + 1
        line_start = source.rfind("\n", 0, position) + 1
        self.column = position - line_start + 1
        super().__init__(
            f"{message} at line {self.line}, column {self.column}"
        )


@dataclass(frozen=True)
class Statement:
    """One statement of a script.

    ``sql`` is the statement text with surrounding whitespace removed (and,
    when ``strip_comments`` is on, comments removed). ``start`` and ``end`` are
    offsets into the original source: ``source[start:end]`` spans the statement
    from its first to its last significant character. ``line`` is the 1-based
    line of ``start``. ``terminated`` says whether a ``;`` or ``GO`` closed it.
    """

    sql: str
    start: int
    end: int
    line: int
    terminated: bool


def split(
    source: str,
    *,
    dialect: str = "generic",
    strip_comments: bool = True,
) -> List[Statement]:
    """Split ``source`` into statements.

    ``dialect`` selects the quoting and comment rules (see the module
    docstring); ``strip_comments`` keeps comments out of ``Statement.sql``
    when true. A statement that holds only whitespace and comments is not a
    statement and is dropped, so a trailing ``;`` or a closing ``-- done``
    line never produces an empty entry.

        >>> split("SELECT 1;")
        [Statement(sql='SELECT 1', start=0, end=8, line=1, terminated=True)]

        >>> split("  -- nothing to do here  ")
        []
    """
    if not isinstance(source, str):
        raise TypeError(f"source must be a str, not {type(source).__name__}")
    if dialect not in DIALECTS:
        raise ValueError(
            f"unknown dialect {dialect!r}; expected one of {', '.join(DIALECTS)}"
        )
    if not isinstance(strip_comments, bool):
        raise TypeError("strip_comments must be a bool")

    segments = _scan(source, dialect)
    newlines = [index for index, char in enumerate(source) if char == "\n"]

    result: List[Statement] = []
    pending: List[Segment] = []

    def flush(terminated: bool) -> None:
        statement = _build(source, pending, terminated, strip_comments, newlines)
        if statement is not None:
            result.append(statement)
        pending.clear()

    for segment in segments:
        if segment[0] == _TERMINATOR:
            flush(True)
        else:
            pending.append(segment)
    flush(False)

    return result


def statements(
    source: str,
    *,
    dialect: str = "generic",
    strip_comments: bool = True,
) -> List[str]:
    """Just the statement texts, in order -- ``[s.sql for s in split(...)]``.

        >>> statements("CREATE TABLE t (id int);\\nDROP TABLE t;")
        ['CREATE TABLE t (id int)', 'DROP TABLE t']
    """
    return [
        statement.sql
        for statement in split(
            source, dialect=dialect, strip_comments=strip_comments
        )
    ]


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------


def _scan(source: str, dialect: str) -> List[Segment]:
    """Break ``source`` into non-overlapping, contiguous segments.

    Every character of the source lands in exactly one segment, so the
    segments can be reassembled into the original text.
    """
    segments: List[Segment] = []
    nested_comments = dialect in ("postgres", "tsql")
    length = len(source)
    index = 0

    while index < length:
        char = source[index]

        if char in _WS:
            end = index + 1
            while end < length and source[end] in _WS:
                end += 1
            segments.append((_WS_SEG, index, end))
            index = end
            continue

        if char == "-" and source.startswith("--", index):
            end = source.find("\n", index)
            end = length if end < 0 else end
            segments.append((_COMMENT, index, end))
            index = end
            continue

        if char == "#" and dialect == "mysql":
            end = source.find("\n", index)
            end = length if end < 0 else end
            segments.append((_COMMENT, index, end))
            index = end
            continue

        if char == "/" and source.startswith("/*", index):
            end = _scan_block_comment(source, index, nested_comments)
            segments.append((_COMMENT, index, end))
            index = end
            continue

        if char == "'":
            end = _scan_quoted(
                source, index, "'", backslash=(dialect == "mysql"),
                label="string literal",
            )
            segments.append((_STRING, index, end))
            index = end
            continue

        if char == '"':
            end = _scan_quoted(
                source, index, '"', backslash=(dialect == "mysql"),
                label="quoted identifier",
            )
            segments.append((_STRING, index, end))
            index = end
            continue

        if char == "`":
            end = _scan_quoted(
                source, index, "`", backslash=False, label="quoted identifier"
            )
            segments.append((_STRING, index, end))
            index = end
            continue

        if char == "[" and dialect == "tsql":
            end = _scan_quoted(
                source, index, "]", backslash=False, opening="[",
                label="bracketed identifier",
            )
            segments.append((_STRING, index, end))
            index = end
            continue

        if char == "$" and dialect == "postgres":
            tag = _DOLLAR_TAG_RE.match(source, index)
            if tag is not None:
                close = source.find(tag.group(0), tag.end())
                if close < 0:
                    raise SqlError(
                        "unterminated dollar-quoted string", index, source
                    )
                end = close + len(tag.group(0))
                segments.append((_STRING, index, end))
                index = end
                continue
            # ``$1`` or a lone ``$``: ordinary code.
            segments.append((_CODE, index, index + 1))
            index += 1
            continue

        if char == ";":
            segments.append((_TERMINATOR, index, index + 1))
            index += 1
            continue

        if dialect == "tsql" and _is_batch_separator(source, index):
            end = _GO_RE.match(source, index).end()
            segments.append((_TERMINATOR, index, end))
            index = end
            continue

        end = index + 1
        while end < length and not _stops_run(source, end, dialect):
            end += 1
        segments.append((_CODE, index, end))
        index = end

    return segments


def _scan_quoted(
    source: str,
    start: int,
    close: str,
    *,
    backslash: bool,
    opening: str = "",
    label: str,
) -> int:
    """Return the index just past the closing delimiter.

    ``start`` points at the opening delimiter. A doubled ``close`` is an
    escaped delimiter; with ``backslash`` a backslash escapes the next
    character (MySQL's default).
    """
    length = len(source)
    index = start + 1
    while index < length:
        char = source[index]
        if backslash and char == "\\":
            index += 2
            continue
        if char == close:
            if index + 1 < length and source[index + 1] == close:
                index += 2
                continue
            return index + 1
        index += 1
    raise SqlError(f"unterminated {label}", start, source)


def _scan_block_comment(source: str, start: int, nested: bool) -> int:
    """Return the index just past ``*/`` for the comment opening at ``start``."""
    length = len(source)
    depth = 1
    index = start + 2
    while index < length:
        if nested and source.startswith("/*", index):
            depth += 1
            index += 2
            continue
        if source.startswith("*/", index):
            depth -= 1
            index += 2
            if depth == 0:
                return index
            continue
        index += 1
    raise SqlError("unterminated block comment", start, source)


def _is_batch_separator(source: str, index: int) -> bool:
    """True when ``GO`` at ``index`` starts a line of its own (T-SQL)."""
    line_start = source.rfind("\n", 0, index) + 1
    if source[line_start:index].strip():
        return False
    return _GO_RE.match(source, index) is not None


def _stops_run(source: str, index: int, dialect: str) -> bool:
    """True when the character at ``index`` may begin a new segment."""
    char = source[index]
    if char in _WS or char in _QUOTES or char == ";":
        return True
    if char == "-" and source.startswith("--", index):
        return True
    if char == "/" and source.startswith("/*", index):
        return True
    if char == "#" and dialect == "mysql":
        return True
    if char == "$" and dialect == "postgres":
        return True
    if char == "[" and dialect == "tsql":
        return True
    return False


# ---------------------------------------------------------------------------
# Assembling statements
# ---------------------------------------------------------------------------


def _build(
    source: str,
    segments: List[Segment],
    terminated: bool,
    strip_comments: bool,
    newlines: List[int],
) -> "Statement | None":
    """Turn the segments of one statement into a :class:`Statement`."""
    if not any(kind in (_CODE, _STRING) for kind, _, _ in segments):
        return None  # whitespace and comments only: not a statement

    pieces = []
    for kind, start, end in segments:
        if kind == _COMMENT and strip_comments:
            # A space, not nothing: ``1/*x*/+2`` must not become ``1+2``
            # glued from two different tokens.
            pieces.append(" ")
        else:
            pieces.append(source[start:end])

    significant = [
        segment
        for segment in segments
        if segment[0] != _WS_SEG
        and not (segment[0] == _COMMENT and strip_comments)
    ]
    start = significant[0][1]
    end = significant[-1][2]

    return Statement(
        sql="".join(pieces).strip(),
        start=start,
        end=end,
        line=bisect.bisect_left(newlines, start) + 1,
        terminated=terminated,
    )

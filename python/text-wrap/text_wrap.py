"""Terminal-aware text layout: display width, word wrapping, and truncation.

Standard library only. No ``wcwidth``, no ``textwrap`` surprises.

``len()`` counts code points; a terminal counts *columns*. Those disagree the
moment a string contains a CJK character (2 columns), a combining accent
(0 columns), an emoji (2 columns), or an ANSI colour escape (0 columns). Every
function here measures and cuts in columns, so output lines line up on screen
and truncation never splits a wide character in half or leaks an escape code.

    >>> display_width("\x1b[31mred\x1b[0m")
    3
    >>> wrap("one two three four", 9)
    ['one two', 'three', 'four']
    >>> truncate("\u65e5\u672c\u8a9e\u30c6\u30ad\u30b9\u30c8", 7)
    '\u65e5\u672c\u8a9e\u2026'

Wrapping is ANSI-aware in both directions: styles that are open when a line
breaks are re-opened at the start of the next line and closed at the end of
every line, so a coloured word can never bleed colour into the rest of your
output.

Known limits, stated plainly:

* Column width follows Unicode's East Asian Width property: ``W`` and ``F``
  characters are 2 columns, everything else 1. That is right for CJK and for
  most emoji. It does not implement grapheme clustering, so a ZWJ sequence
  such as a family emoji measures as the sum of its parts, and emoji whose
  East Asian Width is ``N`` but which render double-width in some terminals
  measure as 1. Ambiguous-width characters count as 1, which is the default in
  most terminals outside East Asia.
* Control characters measure 0 columns. Call ``str.expandtabs()`` yourself if
  you want tabs rendered as spaces before wrapping.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, Iterator, List, Tuple

__all__ = ["display_width", "wrap", "fill", "truncate"]

# An ANSI escape sequence: CSI (colour, cursor), OSC (hyperlinks, titles), or a
# two-character escape. All of them are zero columns wide.
_ANSI_RE = re.compile(
    r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)

# SGR parameters that switch something *off*, mapped to the state slot they
# clear. Replaying a "off" code after a re-opened style would undo that style,
# so the state machine applies them instead of storing them.
_SGR_RESET_SLOTS = {
    22: ("intensity",),
    23: ("italic",),
    24: ("underline",),
    25: ("blink",),
    27: ("reverse",),
    28: ("conceal",),
    29: ("strike",),
    39: ("fg",),
    49: ("bg",),
}

# Zero-width code points that are not combining marks by category.
_ZERO_WIDTH = {"\u200b", "\u200c", "\u200d", "\ufeff"}


# ---------------------------------------------------------------------------
# Width
# ---------------------------------------------------------------------------


def _char_width(char: str) -> int:
    """Columns taken by one code point (escape sequences excluded)."""
    if char in _ZERO_WIDTH:
        return 0
    codepoint = ord(char)
    if codepoint < 32 or codepoint == 127:
        return 0  # control characters do not advance the cursor
    if unicodedata.combining(char):
        return 0
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def _tokenize(text: str) -> Iterator[Tuple[str, str, int]]:
    """Yield ``(kind, value, width)`` where kind is ``"esc"`` or ``"ch"``."""
    position = 0
    for match in _ANSI_RE.finditer(text):
        for char in text[position : match.start()]:
            yield ("ch", char, _char_width(char))
        yield ("esc", match.group(), 0)
        position = match.end()
    for char in text[position:]:
        yield ("ch", char, _char_width(char))


def display_width(text: str) -> int:
    """Number of terminal columns ``text`` occupies.

    ANSI escape sequences, combining marks and control characters count 0;
    East Asian wide and fullwidth characters count 2.

    >>> display_width("abc")
    3
    >>> display_width("日本語")
    6
    >>> display_width("e\u0301")          # e + combining acute
    1
    >>> display_width("\x1b[1;31mbold\x1b[0m")
    4
    """
    if not isinstance(text, str):
        raise TypeError(f"display_width() needs a str, got {type(text).__name__}")
    return sum(width for _, _, width in _tokenize(text))


# ---------------------------------------------------------------------------
# SGR state (so styles survive a line break)
# ---------------------------------------------------------------------------


def _sgr_atoms(params: str) -> List[str]:
    """Split SGR parameters into atoms, keeping extended colours together.

    ``"1;38;5;196"`` becomes ``["1", "38;5;196"]``: the ``38`` (and ``48``)
    introducer swallows the parameters that belong to it, so a replay never
    emits a truncated colour specification.
    """
    parts = params.split(";") if params else ["0"]
    atoms: List[str] = []
    index = 0
    while index < len(parts):
        part = parts[index]
        number = int(part) if part.isdigit() else 0
        if number in (38, 48):
            if index + 1 < len(parts) and parts[index + 1] == "5":
                take = 3  # 38;5;n
            elif index + 1 < len(parts) and parts[index + 1] == "2":
                take = 5  # 38;2;r;g;b
            else:
                take = 1
            atoms.append(";".join(parts[index : index + take]))
            index += take
            continue
        atoms.append(part or "0")
        index += 1
    return atoms


def _sgr_slot(atom: str) -> str:
    """Which state slot an atom occupies — one live value per slot."""
    number = int(atom.split(";")[0]) if atom.split(";")[0].isdigit() else 0
    if number in (1, 2, 21):
        return "intensity"
    if number == 3:
        return "italic"
    if number in (4, 21):
        return "underline"
    if number in (5, 6):
        return "blink"
    if number == 7:
        return "reverse"
    if number == 8:
        return "conceal"
    if number == 9:
        return "strike"
    if number in (38,) or 30 <= number <= 37 or 90 <= number <= 97:
        return "fg"
    if number in (48,) or 40 <= number <= 47 or 100 <= number <= 107:
        return "bg"
    if 10 <= number <= 19:
        return "font"
    return f"other:{atom}"


def _apply_sgr(state: Dict[str, str], sequence: str) -> None:
    """Update the live style state with one escape sequence."""
    if not sequence.endswith("m") or not sequence.startswith("\x1b["):
        return  # not SGR: zero width, nothing to replay
    atoms = _sgr_atoms(sequence[2:-1])
    for atom in atoms:
        number = int(atom.split(";")[0]) if atom.split(";")[0].isdigit() else 0
        if number == 0:
            state.clear()
            continue
        if number in _SGR_RESET_SLOTS:
            for slot in _SGR_RESET_SLOTS[number]:
                state.pop(slot, None)
            continue
        state[_sgr_slot(atom)] = atom


def _replay(state: Dict[str, str]) -> str:
    """Escape sequences that re-open every live style, in the order set."""
    return "".join(f"\x1b[{atom}m" for atom in state.values())


# ---------------------------------------------------------------------------
# Wrapping
# ---------------------------------------------------------------------------


def _split_words(tokens: List[Tuple[str, str, int]]) -> List[List[Tuple[str, str, int]]]:
    """Group tokens into words; whitespace is dropped, escapes stay attached.

    An escape that follows a space belongs to the next word, so a style opened
    just before a word travels with that word when it moves to a new line.
    """
    words: List[List[Tuple[str, str, int]]] = []
    current: List[Tuple[str, str, int]] = []
    for token in tokens:
        kind, value, _ = token
        if kind == "ch" and value.isspace():
            if current:
                words.append(current)
                current = []
            continue
        current.append(token)
    if current:
        words.append(current)
    return words


def _layout(
    tokens: List[Tuple[str, str, int]],
    width: int,
    initial_indent: str,
    subsequent_indent: str,
    break_long_words: bool,
) -> List[str]:
    words = _split_words(tokens)
    if not words:
        return []

    lines: List[str] = []
    state: Dict[str, str] = {}
    line: List[str] = []
    line_width = 0
    indent_width = 0
    has_word = False

    def start_line(first: bool) -> None:
        nonlocal line, line_width, indent_width, has_word
        prefix = initial_indent if first else subsequent_indent
        line = []
        for kind, value, _ in _tokenize(prefix):
            if kind == "esc":
                _apply_sgr(state, value)
            line.append(value)
        indent_width = display_width(prefix)
        line_width = indent_width
        has_word = False
        if state:
            line.append(_replay(state))

    def flush() -> None:
        text = "".join(line)
        if state and not text.endswith("\x1b[0m"):
            text += "\x1b[0m"
        lines.append(text)

    def emit_word(word: List[Tuple[str, str, int]]) -> None:
        nonlocal line_width
        for kind, value, char_width in word:
            if kind == "esc":
                _apply_sgr(state, value)
            else:
                line_width += char_width
            line.append(value)

    def emit_broken(word: List[Tuple[str, str, int]]) -> None:
        """Place a word wider than the line, breaking it at the column edge."""
        nonlocal line_width
        for kind, value, char_width in word:
            if kind == "esc":
                _apply_sgr(state, value)
                line.append(value)
                continue
            if line_width + char_width > width and line_width > indent_width:
                flush()
                start_line(False)
            line.append(value)
            line_width += char_width

    start_line(True)
    for word in words:
        word_width = sum(char_width for _, _, char_width in word)
        if has_word and line_width + 1 + word_width > width:
            flush()
            start_line(False)
        if has_word:
            line.append(" ")
            line_width += 1
        if line_width + word_width <= width:
            emit_word(word)
        elif break_long_words:
            emit_broken(word)
        else:
            emit_word(word)  # overflow the line rather than split the word
        has_word = True

    flush()
    return lines


def wrap(
    text: str,
    width: int,
    *,
    initial_indent: str = "",
    subsequent_indent: str = "",
    break_long_words: bool = True,
) -> List[str]:
    """Wrap ``text`` into lines of at most ``width`` terminal columns.

    * Explicit newlines in the input break paragraphs; blank lines are kept as
      empty strings. Whitespace *inside* a paragraph collapses to one space.
    * ``initial_indent`` prefixes the first line of the result and
      ``subsequent_indent`` every line after it, including the first line of a
      later paragraph. Both count towards ``width``.
    * ``break_long_words`` (default) splits a word that cannot fit on a line of
      its own. With ``False`` such a word overflows its line instead, which is
      what you want for URLs and hashes you intend to copy.
    * ANSI styles open at a line break are re-opened on the next line, and every
      line ends with a reset if a style was still open.

    >>> wrap("one two three four", 9)
    ['one two', 'three', 'four']
    >>> wrap("abcdefghij", 4)
    ['abcd', 'efgh', 'ij']
    >>> wrap("abcdefghij", 4, break_long_words=False)
    ['abcdefghij']
    >>> wrap("a b\\nc", 10, subsequent_indent="  ")
    ['a b', '  c']

    Raises ``ValueError`` if ``width`` is not a positive integer, or if an
    indent is at least as wide as ``width`` (no room would be left for text).
    """
    if not isinstance(text, str):
        raise TypeError(f"wrap() needs a str, got {type(text).__name__}")
    if isinstance(width, bool) or not isinstance(width, int):
        raise TypeError(f"width must be an int, got {type(width).__name__}")
    if width < 1:
        raise ValueError(f"width must be at least 1, got {width}")
    for name, indent in (("initial_indent", initial_indent), ("subsequent_indent", subsequent_indent)):
        if not isinstance(indent, str):
            raise TypeError(f"{name} must be a str, got {type(indent).__name__}")
        if display_width(indent) >= width:
            raise ValueError(
                f"{name} is {display_width(indent)} columns wide, "
                f"leaving nothing of a {width}-column line for text"
            )

    lines: List[str] = []
    started = False
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        # Only the very first line of the output gets initial_indent; every
        # line after it — including the first line of a later paragraph — gets
        # subsequent_indent, so an indented block stays aligned.
        lines.extend(
            _layout(
                list(_tokenize(paragraph)),
                width,
                initial_indent if not started else subsequent_indent,
                subsequent_indent,
                break_long_words,
            )
        )
        started = True
    return lines


def fill(text: str, width: int, **kwargs) -> str:
    """``wrap()`` joined with newlines — the usual way to print wrapped text.

    >>> print(fill("one two three four", 9))
    one two
    three
    four
    """
    return "\n".join(wrap(text, width, **kwargs))


# ---------------------------------------------------------------------------
# Truncation
# ---------------------------------------------------------------------------


def _take_head(tokens: List[Tuple[str, str, int]], columns: int) -> str:
    """First ``columns`` columns of tokens, escapes included, escapes never cut."""
    out: List[str] = []
    used = 0
    for kind, value, char_width in tokens:
        if kind == "esc":
            if used < columns:
                out.append(value)
            continue
        if used + char_width > columns:
            break
        out.append(value)
        used += char_width
    return "".join(out)


def _take_tail(tokens: List[Tuple[str, str, int]], columns: int) -> str:
    """Last ``columns`` columns of tokens."""
    out: List[str] = []
    used = 0
    for kind, value, char_width in reversed(tokens):
        if kind == "esc":
            if used < columns:
                out.append(value)
            continue
        if used + char_width > columns:
            break
        out.append(value)
        used += char_width
    return "".join(reversed(out))


def truncate(
    text: str,
    width: int,
    *,
    ellipsis: str = "\u2026",
    position: str = "end",
) -> str:
    """Cut ``text`` to at most ``width`` columns, marking the cut with ``ellipsis``.

    ``position`` decides which part survives: ``"end"`` keeps the beginning
    (``"a long sente…"``), ``"start"`` keeps the end (``"…ng sentence"``), and
    ``"middle"`` keeps both ends, which is what file paths and IDs want.

    Cutting happens on whole characters, so a wide character is never halved,
    and ANSI escapes stay attached to the text they colour. If anything was cut
    from styled text, a reset is appended so the style cannot bleed into
    whatever is printed next.

    >>> truncate("abcdefghij", 6)
    'abcde…'
    >>> truncate("abcdefghij", 6, position="start")
    '…fghij'
    >>> truncate("abcdefghij", 7, position="middle")
    'abc…hij'
    >>> truncate("short", 10)
    'short'

    Returns ``text`` unchanged when it already fits. Raises ``ValueError`` for
    a negative ``width`` or an unknown ``position``.
    """
    if not isinstance(text, str):
        raise TypeError(f"truncate() needs a str, got {type(text).__name__}")
    if isinstance(width, bool) or not isinstance(width, int):
        raise TypeError(f"width must be an int, got {type(width).__name__}")
    if width < 0:
        raise ValueError(f"width must not be negative, got {width}")
    if position not in ("end", "start", "middle"):
        raise ValueError(f"position must be 'end', 'start' or 'middle', got {position!r}")
    if not isinstance(ellipsis, str):
        raise TypeError(f"ellipsis must be a str, got {type(ellipsis).__name__}")

    tokens = list(_tokenize(text))
    total = sum(char_width for _, _, char_width in tokens)
    if total <= width:
        return text
    if width == 0:
        return ""

    ellipsis_tokens = list(_tokenize(ellipsis))
    ellipsis_width = sum(char_width for _, _, char_width in ellipsis_tokens)
    if ellipsis_width >= width:
        return _take_head(ellipsis_tokens, width)

    keep = width - ellipsis_width
    styled = any(kind == "esc" and value.endswith("m") for kind, value, _ in tokens)

    if position == "end":
        result = _take_head(tokens, keep) + ellipsis
    elif position == "start":
        result = ellipsis + _take_tail(tokens, keep)
    else:
        head_columns = (keep + 1) // 2
        tail_columns = keep - head_columns
        result = _take_head(tokens, head_columns) + ellipsis + _take_tail(tokens, tail_columns)

    if styled and not result.endswith("\x1b[0m"):
        result += "\x1b[0m"
    return result

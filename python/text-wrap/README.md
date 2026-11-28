# text-wrap

Measure, wrap, and truncate text in **terminal columns** instead of code points.
Standard library only — no `wcwidth`, and `textwrap` left alone.

`len()` counts characters; a terminal counts columns. Those disagree the moment
a string contains a CJK character (2 columns), a combining accent (0), an emoji
(2), or an ANSI colour escape (0). This module measures and cuts in columns, so
boxed output stays aligned, wrapped lines never overrun the terminal, and
truncated text never ends in half a wide character or a dangling colour code.

```python
from text_wrap import display_width, wrap, fill, truncate

display_width("\x1b[31mred\x1b[0m")   # 3   — escapes take no space
display_width("日本語")                # 6   — not 3
display_width("cafe\u0301")            # 4   — the accent adds nothing

wrap("one two three four", 9)          # ['one two', 'three', 'four']
fill("one two three four", 9)          # 'one two\nthree\nfour'

truncate("Refactor the payment pipeline", 20)                     # 'Refactor the paymen…'
truncate("Refactor the payment pipeline", 20, position="start")   # '…he payment pipeline'
truncate("Refactor the payment pipeline", 20, position="middle")  # 'Refactor t… pipeline'
```

## API

| Name | Purpose |
| --- | --- |
| `display_width(text)` | Columns `text` occupies: ANSI escapes, combining marks and control characters 0, East Asian wide/fullwidth 2, everything else 1. |
| `wrap(text, width, *, initial_indent="", subsequent_indent="", break_long_words=True)` | Lines of at most `width` columns. |
| `fill(text, width, **kwargs)` | `wrap()` joined with newlines. |
| `truncate(text, width, *, ellipsis="…", position="end")` | Cut to `width` columns, keeping the `end`, `start`, or `middle`. |

### `wrap`

- Words are packed greedily: a word joins the line whenever it still fits.
- Explicit `\n` breaks paragraphs; blank lines come back as `""`. Whitespace
  *inside* a paragraph collapses to a single space, and trailing whitespace is
  dropped.
- `initial_indent` prefixes the first line of the result, `subsequent_indent`
  every line after it — including the first line of a later paragraph, so an
  indented block stays aligned. Both count towards `width`.
- `break_long_words=True` (default) splits a word that cannot fit on a line of
  its own. Set it to `False` for URLs, hashes and IDs you intend to copy: the
  word overflows its line rather than being broken.
- A style that is open at a line break is re-opened on the next line, and every
  line ends with a reset if a style was still open. Colour cannot bleed.

### `truncate`

- Returns `text` unchanged, byte for byte, when it already fits.
- Cuts on whole characters: with four columns of room, `"日本語テキスト"` becomes
  `"日…"` — one wide glyph plus the ellipsis, never half a glyph.
- `position="middle"` keeps both ends — the useful one for file paths and IDs.
- An `ellipsis` wider than `width` is itself cut down to fit.
- ANSI escapes travel with the text they colour, and a reset is appended when
  styled text was cut, so nothing leaks into the next `print()`.

## Errors

| Case | Raised |
| --- | --- |
| `width` not an `int`, or a `bool` | `TypeError` |
| `width` below 1 in `wrap` / below 0 in `truncate` | `ValueError` |
| An indent at least as wide as `width` | `ValueError` |
| `position` not `"end"`, `"start"` or `"middle"` | `ValueError` |
| `text`, `indent` or `ellipsis` not a `str` | `TypeError` |

## Known limits

Stated rather than hidden:

- Width follows Unicode's East Asian Width property: `W` and `F` are 2 columns,
  everything else 1. That is right for CJK and most emoji. It is **not**
  grapheme clustering: a ZWJ sequence such as a family emoji measures as the
  sum of its parts, and emoji whose property is `N` but which some terminals
  draw double-wide measure as 1.
- Ambiguous-width characters count as 1, the default outside East Asia.
- Control characters, tabs included, measure 0 columns. Call
  `str.expandtabs()` before wrapping if you want tabs rendered as spaces.
- Wrapping never re-flows a word across a hyphen, and it does not justify text.

## Layout

```
python/text-wrap/
├── README.md
├── text_wrap.py           # implementation
├── example.py             # runnable demo
├── conftest.py            # makes the module importable in tests
└── tests/
    ├── test_display_width.py   # what counts as a column
    ├── test_wrap.py            # wrapping, indents, long words, styles
    ├── test_truncate.py        # three positions, wide chars, styles
    └── test_docstrings.py      # the docstring examples, run as tests
```

## Run the demo

```bash
cd python/text-wrap
python example.py
```

It prints a table of `len()` versus columns for CJK, combining marks, emoji and
ANSI colour; a 40-column box drawn with wrapped text; the same text indented;
a long URL with word-breaking on and off; all three truncation positions; and
the error message for each kind of bad input.

## Run the tests

```bash
cd python/text-wrap
python -m pytest
```

134 tests, `pytest` needed only to run them. They cover the column arithmetic
for ASCII, CJK, fullwidth Latin, Hangul, combining marks, zero-width characters,
control characters, emoji and six kinds of escape sequence; greedy packing at
the exact-fit boundary; blank lines and whitespace collapsing; indents counted
against the budget; long words broken and left whole; that no line ever exceeds
`width` and no character is lost when a word is broken; style re-opening,
replay after a mid-text reset, and extended-colour sequences never split; every
`truncate` position including the ellipsis-wider-than-`width` case; that a wide
character is never halved; and every documented error path.

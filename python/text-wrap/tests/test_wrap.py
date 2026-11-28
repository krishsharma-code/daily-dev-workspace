"""Tests for wrap() and fill(): word wrapping in terminal columns."""

import pytest

from text_wrap import display_width, fill, wrap

RED = "\x1b[31m"
BOLD = "\x1b[1m"
RESET = "\x1b[0m"


# --------------------------------------------------------------------------
# Plain text
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, width, expected",
    [
        ("one two three four", 9, ["one two", "three", "four"]),
        ("one two three", 100, ["one two three"]),
        ("abcdefghij", 4, ["abcd", "efgh", "ij"]),
        ("a", 1, ["a"]),
        ("aaa bb", 3, ["aaa", "bb"]),
        # Greedy packing: a word joins the line when it still fits exactly.
        ("ab cd", 5, ["ab cd"]),
        ("ab cd", 4, ["ab", "cd"]),
        # Runs of whitespace collapse to a single space.
        ("a    b\t\tc", 20, ["a b c"]),
        # Trailing whitespace is dropped.
        ("a b   ", 20, ["a b"]),
    ],
)
def test_wrap_plain_text(text, width, expected):
    assert wrap(text, width) == expected


def test_wrap_keeps_blank_lines():
    assert wrap("a\n\nb", 10) == ["a", "", "b"]
    assert wrap("a\n   \nb", 10) == ["a", "", "b"]


def test_wrap_empty_string_returns_one_empty_line():
    assert wrap("", 10) == [""]
    assert fill("", 10) == ""


def test_fill_joins_lines():
    assert fill("one two three four", 9) == "one two\nthree\nfour"


# --------------------------------------------------------------------------
# Indents
# --------------------------------------------------------------------------


def test_initial_indent_applies_to_first_line_only():
    assert wrap("a b c", 6, initial_indent="> ") == ["> a b", "c"]


def test_subsequent_indent_applies_to_later_lines():
    assert wrap("a b c d", 5, subsequent_indent="  ") == ["a b c", "  d"]


def test_indents_apply_across_paragraphs():
    # Every line after the first — including the first line of the next
    # paragraph — carries subsequent_indent, so an indented block stays aligned.
    assert wrap("a b\nc", 10, subsequent_indent="  ") == ["a b", "  c"]


def test_both_indents_count_towards_width():
    lines = wrap("aaa bbb ccc ddd", 8, initial_indent=">> ", subsequent_indent=">> ")
    assert lines[0] == ">> aaa"
    for line in lines:
        assert display_width(line) <= 8


# --------------------------------------------------------------------------
# Long words
# --------------------------------------------------------------------------


def test_long_word_is_broken_by_default():
    assert wrap("abcdefghij", 4) == ["abcd", "efgh", "ij"]


def test_long_word_overflows_when_breaking_is_disabled():
    url = "https://example.com/a/very/long/path"
    assert wrap(url, 10, break_long_words=False) == [url]


def test_long_word_starts_on_a_fresh_line():
    assert wrap("ab abcdefgh", 5) == ["ab", "abcde", "fgh"]


def test_long_word_after_indent_respects_the_indent():
    assert wrap("ab cdefghij", 6, subsequent_indent="  ") == ["ab", "  cdef", "  ghij"]


# --------------------------------------------------------------------------
# Wide characters
# --------------------------------------------------------------------------


def test_wide_characters_count_two_columns():
    assert wrap("日本語 テキスト", 7) == ["日本語", "テキス", "ト"]


def test_wide_text_never_exceeds_width():
    text = "日本語のテキストを折り返します"
    for width in range(2, 12):
        for line in wrap(text, width):
            assert display_width(line) <= width


def test_combining_marks_do_not_count():
    text = "cafe\u0301 au lait"
    assert wrap(text, 12) == ["cafe\u0301 au lait"]
    assert display_width(wrap(text, 8)[0]) <= 8


# --------------------------------------------------------------------------
# ANSI styles
# --------------------------------------------------------------------------


def test_every_line_closes_an_open_style():
    lines = wrap(RED + "red red" + RESET, 5)
    assert lines == [RED + "red" + RESET, RED + "red" + RESET]


def test_style_is_reopened_on_the_next_line():
    lines = wrap(RED + "aaaa bbbb cccc" + RESET, 4)
    assert len(lines) == 3
    assert all(line.startswith(RED) for line in lines)
    assert all(line.endswith(RESET) for line in lines)
    # The visible text is what the caller wrote, no escape codes counted.
    assert [display_width(line) for line in lines] == [4, 4, 4]


def test_style_reopening_preserves_multiple_attributes():
    lines = wrap(BOLD + RED + "one two" + RESET, 3)
    assert lines[0].endswith(RESET)
    assert lines[1].startswith(BOLD + RED)


def test_reset_inside_the_text_clears_the_replay_state():
    # The style is closed after "red", so the second line must not re-open it.
    lines = wrap(RED + "red" + RESET + " plain", 5)
    assert lines == [RED + "red" + RESET, "plain"]


def test_escape_sequences_are_never_split():
    lines = wrap("\x1b[1;38;5;196mabcd\x1b[0m", 2)
    # The replay may re-emit one sequence per attribute, but it must carry both
    # the bold and the extended colour, and it must be whole sequences.
    assert lines[0] == "\x1b[1;38;5;196mab\x1b[0m"
    assert lines[1].endswith("cd\x1b[0m")
    assert "\x1b[1m" in lines[1] and "\x1b[38;5;196m" in lines[1]
    assert display_width(lines[1]) == 2


def test_wrapping_styled_text_keeps_the_visible_text_intact():
    text = RED + "hello world" + RESET
    joined = "".join(wrap(text, 5))
    stripped = joined.replace(RED, "").replace(RESET, "").replace(" ", "")
    assert stripped == "helloworld"


# --------------------------------------------------------------------------
# Contract: width and content
# --------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1, 2, 3, 5, 8, 13, 21])
def test_no_line_exceeds_width(width):
    text = "the quick brown fox jumps over the lazy dog"
    for line in wrap(text, width):
        assert display_width(line) <= width


@pytest.mark.parametrize("width", [7, 11, 20])
def test_wrapping_preserves_every_word(width):
    text = "alpha beta gamma delta epsilon"
    words = " ".join(wrap(text, width)).split()
    assert words == text.split()


@pytest.mark.parametrize("width", [2, 3, 4])
def test_narrow_wrapping_preserves_every_character(width):
    # Narrower than the longest word, so words are broken: no character may be
    # lost or duplicated by the break.
    text = "alpha beta gamma"
    joined = "".join(wrap(text, width)).replace(" ", "")
    assert joined == text.replace(" ", "")


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


@pytest.mark.parametrize("width", [0, -1, -100])
def test_non_positive_width_is_rejected(width):
    with pytest.raises(ValueError):
        wrap("abc", width)


@pytest.mark.parametrize("width", [True, False, 4.0, "4", None])
def test_non_integer_width_is_rejected(width):
    with pytest.raises(TypeError):
        wrap("abc", width)


@pytest.mark.parametrize("text", [None, 3, b"abc"])
def test_non_string_text_is_rejected(text):
    with pytest.raises(TypeError):
        wrap(text, 10)


def test_indent_wider_than_width_is_rejected():
    with pytest.raises(ValueError):
        wrap("abc", 4, initial_indent="     ")
    with pytest.raises(ValueError):
        wrap("abc", 4, subsequent_indent="日本語")


def test_non_string_indent_is_rejected():
    with pytest.raises(TypeError):
        wrap("abc", 10, initial_indent=2)

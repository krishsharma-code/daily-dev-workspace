"""Tests for truncate(): cutting text to a column budget."""

import pytest

from text_wrap import display_width, truncate

RED = "\x1b[31m"
RESET = "\x1b[0m"


# --------------------------------------------------------------------------
# Fitting text is returned untouched
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, width",
    [
        ("abc", 3),
        ("abc", 10),
        ("", 0),
        ("", 5),
        ("日本語", 6),
        ("e\u0301", 1),
    ],
)
def test_text_that_fits_is_unchanged(text, width):
    assert truncate(text, width) == text


def test_styled_text_that_fits_is_unchanged_byte_for_byte():
    text = RED + "abc" + RESET
    assert truncate(text, 3) == text


# --------------------------------------------------------------------------
# Positions
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "width, position, expected",
    [
        (6, "end", "abcde\u2026"),
        (6, "start", "\u2026fghij"),
        (7, "middle", "abc\u2026hij"),
        (6, "middle", "abc\u2026ij"),
        (5, "middle", "ab\u2026ij"),
        (1, "end", "\u2026"),
    ],
)
def test_truncate_positions(width, position, expected):
    assert truncate("abcdefghij", width, position=position) == expected


def test_default_position_is_end():
    assert truncate("abcdefghij", 6) == truncate("abcdefghij", 6, position="end")


def test_custom_ellipsis():
    assert truncate("abcdefghij", 5, ellipsis="...") == "ab..."
    assert truncate("abcdefghij", 5, ellipsis="...", position="start") == "...ij"


def test_ellipsis_wider_than_width_is_itself_cut():
    assert truncate("abcdefghij", 2, ellipsis="...") == ".."
    assert truncate("abcdefghij", 1, ellipsis="...") == "."


def test_zero_width_returns_empty_string():
    assert truncate("abcdef", 0) == ""
    assert truncate(RED + "abcdef" + RESET, 0) == ""


# --------------------------------------------------------------------------
# Wide characters and combining marks
# --------------------------------------------------------------------------


def test_wide_characters_are_never_halved():
    # 3 columns of room: one 2-column character plus the ellipsis.
    assert truncate("日本語テキスト", 4) == "日\u2026"
    assert truncate("日本語テキスト", 7) == "日本語\u2026"
    assert truncate("日本語テキスト", 6, position="start") == "\u2026スト"


def test_combining_marks_stay_with_their_base():
    assert truncate("cafe\u0301 au lait", 5) == "cafe\u0301\u2026"


@pytest.mark.parametrize("width", [2, 3, 4, 5, 6, 9])
@pytest.mark.parametrize("position", ["end", "start", "middle"])
def test_result_never_exceeds_width(width, position):
    text = "日本語 abc テキスト"
    assert display_width(truncate(text, width, position=position)) <= width


# --------------------------------------------------------------------------
# ANSI styles
# --------------------------------------------------------------------------


def test_style_does_not_leak_past_the_ellipsis():
    result = truncate(RED + "abcdefghij" + RESET, 6)
    assert result == RED + "abcde\u2026" + RESET
    assert display_width(result) == 6


def test_unstyled_text_gains_no_reset():
    assert "\x1b[0m" not in truncate("abcdefghij", 6)


def test_start_truncation_keeps_the_trailing_reset():
    result = truncate(RED + "abcdefghij" + RESET, 6, position="start")
    assert result.endswith(RESET)
    assert display_width(result) == 6


def test_middle_truncation_keeps_both_ends():
    result = truncate(RED + "abcdefghij" + RESET, 7, position="middle")
    assert result == RED + "abc\u2026hij" + RESET


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


def test_negative_width_is_rejected():
    with pytest.raises(ValueError):
        truncate("abc", -1)


@pytest.mark.parametrize("position", ["left", "right", "", None])
def test_unknown_position_is_rejected(position):
    with pytest.raises(ValueError):
        truncate("abc", 2, position=position)


@pytest.mark.parametrize("width", [True, 4.0, "4"])
def test_non_integer_width_is_rejected(width):
    with pytest.raises(TypeError):
        truncate("abc", width)


def test_non_string_arguments_are_rejected():
    with pytest.raises(TypeError):
        truncate(None, 3)
    with pytest.raises(TypeError):
        truncate("abc", 3, ellipsis=1)

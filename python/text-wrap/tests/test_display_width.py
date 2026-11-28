"""Tests for display_width: what a terminal actually counts."""

import pytest

from text_wrap import display_width

RED = "\x1b[31m"
RESET = "\x1b[0m"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("", 0),
        ("abc", 3),
        ("a b", 3),
        ("hello, world", 12),
        # East Asian wide and fullwidth characters take two columns.
        ("日本語", 6),
        ("テキスト", 8),
        ("한국어", 6),
        ("Ｈｅｌｌｏ", 10),  # fullwidth Latin
        ("a日b", 4),
        # Combining marks add no width.
        ("e\u0301", 1),
        ("a\u0308\u0304", 1),
        ("cafe\u0301 au lait", 12),
        # Zero-width characters.
        ("a\u200bb", 2),
        ("a\ufeffb", 2),
        # Control characters do not advance the cursor.
        ("a\tb", 2),
        ("a\x00b", 2),
        # Emoji with East Asian Width W.
        ("👍", 2),
        ("a👍b", 4),
    ],
)
def test_display_width_of_plain_text(text, expected):
    assert display_width(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        (RED + "red" + RESET, 3),
        (RED + "red", 3),
        ("\x1b[1;31mbold red\x1b[0m", 8),
        ("\x1b[2Jcleared", 7),
        ("\x1b]8;;https://example.com\x07link\x1b]8;;\x07", 4),
        ("\x1b]0;title\x1b\\text", 4),
    ],
)
def test_display_width_ignores_ansi_escapes(text, expected):
    assert display_width(text) == expected


def test_display_width_matches_len_for_plain_ascii():
    for text in ("", "a", "hello world", "  spaced  out  "):
        assert display_width(text) == len(text)


def test_display_width_of_wide_text_is_not_len():
    text = "日本語"
    assert display_width(text) == 6 != len(text)


def test_display_width_rejects_non_strings():
    for value in (None, 3, b"abc", ["a"]):
        with pytest.raises(TypeError):
            display_width(value)


def test_display_width_is_additive_for_plain_text():
    assert display_width("ab") + display_width("日") == display_width("ab日")

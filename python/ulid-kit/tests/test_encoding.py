"""Tests for Crockford base32 encoding and decoding."""

import pytest

from ulid_kit import ENCODING, MAX_ULID, MAX_VALUE, MIN_ULID, Ulid, UlidError


# --------------------------------------------------------------------------
# The alphabet
# --------------------------------------------------------------------------


def test_alphabet_is_crockford_base32():
    assert len(ENCODING) == 32
    assert len(set(ENCODING)) == 32
    assert ENCODING[:10] == "0123456789"
    # Crockford removes I, L, O and U to avoid misreads.
    for letter in "ILOU":
        assert letter not in ENCODING


def test_bounds_are_the_extremes_of_the_value_space():
    assert MIN_ULID == "0" * 26
    assert Ulid.parse(MIN_ULID).value == 0
    assert Ulid.parse(MAX_ULID).value == MAX_VALUE
    assert len(MAX_ULID) == 26


# --------------------------------------------------------------------------
# Known vectors
# --------------------------------------------------------------------------


def test_spec_example_string_roundtrips():
    # The canonical example from the ULID specification.
    ulid = Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert ulid.text == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert Ulid(ulid.value).text == "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    # Its timestamp is 2016-07-30, when the specification was written.
    assert ulid.datetime.year == 2016


def test_spec_monotonicity_vector():
    # From the specification's monotonicity section: adding one to the 80-bit
    # random part carries across the last two base32 characters, Z -> 0 and
    # R -> S.
    ulid = Ulid.parse("01BX5ZZKBKACTAV9WEVGEMMVRZ")
    assert ulid.randomness == bytes.fromhex("5334ada78edc1d4a6f1f")
    assert Ulid(ulid.value + 1).text == "01BX5ZZKBKACTAV9WEVGEMMVS0"


def test_max_ulid_timestamp_is_the_48_bit_ceiling():
    # The specification states the largest valid ULID is 7ZZZZZZZZZZZZZZZZZZZZZZZZZ.
    assert Ulid.parse(MAX_ULID).timestamp_ms == (1 << 48) - 1


def test_encoding_zero_and_max():
    assert Ulid(0).text == MIN_ULID
    assert Ulid(MAX_VALUE).text == MAX_ULID


def test_timestamp_prefix_is_the_timestamp_field():
    # 1 ms is the smallest non-zero timestamp: last timestamp character is 1.
    assert Ulid(1 << 80).text == "0000000001" + "0" * 16


@pytest.mark.parametrize(
    "value",
    [0, 1, 31, 32, 33, 12345, 1 << 64, (1 << 128) - 2, MAX_VALUE],
)
def test_encode_decode_roundtrip(value):
    assert Ulid(value).value == value
    assert Ulid.parse(Ulid(value).text) == Ulid(value)


# --------------------------------------------------------------------------
# Text handling
# --------------------------------------------------------------------------


def test_lowercase_is_accepted():
    assert Ulid.parse("01arz3ndektsv4rrffq69g5fav").text == "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def test_surrounding_whitespace_is_ignored():
    assert Ulid.parse("  01ARZ3NDEKTSV4RRFFQ69G5FAV\n").text == (
        "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    )


def test_parsing_a_ulid_returns_it_unchanged():
    ulid = Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert Ulid.parse(ulid) is ulid


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, message",
    [
        ("01ARZ3NDEKTSV4RRFFQ69G5FA", "exactly 26 characters, got 25"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAVV", "exactly 26 characters, got 27"),
        ("", "exactly 26 characters, got 0"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FA-", "invalid character '-' at position 25"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FA!", "invalid character '!' at position 25"),
        ("81ARZ3NDEKTSV4RRFFQ69G5FAV", "overflows 128 bits"),
        ("Z1ARZ3NDEKTSV4RRFFQ69G5FAV", "overflows 128 bits"),
    ],
)
def test_bad_text_raises_with_a_reason(text, message):
    with pytest.raises(UlidError) as excinfo:
        Ulid.parse(text)
    assert message in str(excinfo.value)


@pytest.mark.parametrize("letter, folded", [("I", "1"), ("L", "1"), ("O", "0"), ("U", "V")])
def test_excluded_letters_are_named_and_mapped(letter, folded):
    text = "01ARZ3NDEKTSV4RRFFQ69G5FA" + letter
    with pytest.raises(UlidError) as excinfo:
        Ulid.parse(text)
    message = str(excinfo.value)
    assert f"invalid character {letter!r}" in message
    assert f"Crockford base32 writes that as {folded!r}" in message


@pytest.mark.parametrize("value", [None, 123, 1.5, b"01ARZ3NDEKTSV4RRFFQ69G5FAV", ["x"]])
def test_non_string_input_is_refused(value):
    with pytest.raises(UlidError) as excinfo:
        Ulid.parse(value)
    assert "must be a str" in str(excinfo.value)


def test_ulid_error_is_a_value_error():
    # One `except ValueError` catches every refusal in this module.
    assert issubclass(UlidError, ValueError)

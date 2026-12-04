"""Tests for the Ulid value object: properties, ordering and conversions."""

import copy
import pickle
import uuid
from datetime import datetime, timezone

import pytest

from ulid_kit import MAX_VALUE, Ulid, UlidError, is_valid


def make(timestamp_ms, randomness=b"\x00" * 10):
    return Ulid((timestamp_ms << 80) | int.from_bytes(randomness, "big"))


# --------------------------------------------------------------------------
# Properties
# --------------------------------------------------------------------------


def test_text_is_uppercase_and_26_characters():
    ulid = make(1_700_000_000_000, b"\xff" * 10)
    assert ulid.text == str(ulid)
    assert ulid.text.isupper() or ulid.text.isdigit()
    assert len(ulid.text) == 26


def test_timestamp_and_datetime_agree():
    ulid = make(1_700_000_000_000)
    assert ulid.timestamp_ms == 1_700_000_000_000
    assert ulid.datetime == datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)
    assert ulid.datetime.tzinfo is timezone.utc


def test_epoch_ulid_decodes_to_1970():
    assert Ulid(0).datetime == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert Ulid(0).timestamp_ms == 0


def test_randomness_is_ten_bytes_from_the_low_bits():
    payload = bytes(range(10))
    ulid = make(1234, payload)
    assert ulid.randomness == payload
    assert len(ulid.randomness) == 10
    assert ulid.value & ((1 << 80) - 1) == int.from_bytes(payload, "big")


def test_randomness_of_max_value_is_all_ones():
    assert Ulid(MAX_VALUE).randomness == b"\xff" * 10


def test_repr_shows_the_text():
    assert repr(Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAV")) == (
        "Ulid('01ARZ3NDEKTSV4RRFFQ69G5FAV')"
    )


# --------------------------------------------------------------------------
# Construction guards
# --------------------------------------------------------------------------


@pytest.mark.parametrize("value", [-1, MAX_VALUE + 1, 1 << 200])
def test_out_of_range_value_is_refused(value):
    with pytest.raises(UlidError) as excinfo:
        Ulid(value)
    assert "128 bits" in str(excinfo.value)


@pytest.mark.parametrize("value", [True, False, "1", 1.0, None])
def test_non_int_value_is_refused(value):
    with pytest.raises(UlidError) as excinfo:
        Ulid(value)
    assert "must be an int" in str(excinfo.value)


# --------------------------------------------------------------------------
# Ordering, equality, hashing
# --------------------------------------------------------------------------


def test_order_follows_time_then_randomness():
    early = make(1000, b"\xff" * 10)
    late = make(1001, b"\x00" * 10)
    assert early < late
    assert late > early
    assert early <= early
    assert early >= early


def test_ordering_matches_plain_string_sorting():
    ulids = [make(1000 + i, bytes([i]) * 10) for i in range(12)]
    assert sorted(ulids) == ulids
    assert sorted(u.text for u in ulids) == [u.text for u in ulids]


def test_equality_is_by_value():
    a = Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAV")
    b = Ulid.parse("01arz3ndektsv4rrffq69g5fav")
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1


def test_comparison_with_other_types_is_not_supported():
    ulid = make(1000)
    assert (ulid == ulid.text) is False
    assert (ulid != ulid.text) is True
    with pytest.raises(TypeError):
        ulid < ulid.text  # noqa: B015  - the TypeError is the point


def test_ulid_is_usable_as_a_dict_key():
    ulid = make(1000)
    assert {ulid: "value"}[Ulid.parse(ulid.text)] == "value"


# --------------------------------------------------------------------------
# UUID interop
# --------------------------------------------------------------------------


def test_uuid_roundtrip_keeps_every_bit():
    ulid = make(1_700_000_000_000, b"\xde\xad\xbe\xef\x00\x01\x02\x03\x04\x05")
    as_uuid = ulid.to_uuid()
    assert as_uuid.int == ulid.value
    assert Ulid.from_uuid(as_uuid) == ulid
    assert Ulid.from_uuid(as_uuid).text == ulid.text


def test_uuid_and_ulid_share_the_same_string_shape():
    ulid = make(1_700_000_000_000)
    assert len(str(ulid.to_uuid())) == 36


def test_from_uuid_rejects_non_uuid():
    with pytest.raises(UlidError) as excinfo:
        Ulid.from_uuid("3f2504e0-4f89-11d3-9a0c-0305e82c3301")
    assert "uuid.UUID" in str(excinfo.value)


# --------------------------------------------------------------------------
# Validation and copying
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("01ARZ3NDEKTSV4RRFFQ69G5FAV", True),
        ("01arz3ndektsv4rrffq69g5fav", True),
        ("01ARZ3NDEKTSV4RRFFQ69G5FA", False),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAI", False),
        ("81ARZ3NDEKTSV4RRFFQ69G5FAV", False),
        (None, False),
        (42, False),
    ],
)
def test_is_valid(value, expected):
    assert is_valid(value) is expected
    assert Ulid.is_valid(value) is expected


def test_is_valid_accepts_a_parsed_ulid():
    ulid = make(1000)
    assert is_valid(ulid) is True


def test_pickle_and_copy_preserve_value():
    ulid = make(1_700_000_000_000, b"\x11" * 10)
    assert pickle.loads(pickle.dumps(ulid)) == ulid
    assert copy.deepcopy(ulid) == ulid


def test_timestamp_is_exactly_the_high_48_bits():
    ulid = make((1 << 48) - 1, b"\xff" * 10)
    assert ulid.timestamp_ms == (1 << 48) - 1
    assert ulid.text == "7ZZZZZZZZZZZZZZZZZZZZZZZZZ"


def test_datetime_works_up_to_the_year_9999():
    last_ms = 253402300799999  # 9999-12-31T23:59:59.999Z
    assert make(last_ms).datetime == datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=timezone.utc)


def test_datetime_beyond_the_year_9999_explains_itself():
    ulid = make(253402300800000)
    assert ulid.timestamp_ms == 253402300800000
    with pytest.raises(UlidError) as excinfo:
        ulid.datetime
    assert "past the year 9999" in str(excinfo.value)
    assert "use .timestamp_ms" in str(excinfo.value)

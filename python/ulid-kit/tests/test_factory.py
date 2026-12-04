"""Tests for new() and UlidFactory: timestamp handling and monotonicity."""

from datetime import datetime, timedelta, timezone

import pytest

from ulid_kit import MAX_ULID, MAX_TIMESTAMP_MS, Ulid, UlidError, UlidFactory, new


def fixed_clock(*values):
    """A clock that yields the given milliseconds, repeating the last value."""
    queue = list(values)

    def clock():
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return clock


# --------------------------------------------------------------------------
# new()
# --------------------------------------------------------------------------


def test_new_is_deterministic_when_everything_is_given():
    text = new(timestamp=1469918176385, randomness=b"\x00" * 10)
    assert text == "01ARYZ6S410000000000000000"
    assert len(text) == 26
    assert Ulid.parse(text).timestamp_ms == 1469918176385


def test_new_accepts_a_datetime():
    moment = datetime(2016, 7, 30, 22, 36, 16, 385000, tzinfo=timezone.utc)
    assert new(timestamp=moment, randomness=b"\x00" * 10) == new(
        timestamp=1469918176385, randomness=b"\x00" * 10
    )


def test_new_treats_a_naive_datetime_as_utc():
    aware = datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)
    naive = aware.replace(tzinfo=None)
    assert new(timestamp=naive, randomness=b"\x00" * 10) == new(
        timestamp=aware, randomness=b"\x00" * 10
    )


def test_new_converts_an_offset_datetime_correctly():
    ist = timezone(timedelta(hours=5, minutes=30))
    moment = datetime(2023, 11, 15, 3, 43, 20, tzinfo=ist)
    assert Ulid.parse(new(timestamp=moment)).timestamp_ms == 1_700_000_000_000


def test_new_without_arguments_looks_like_now():
    before = datetime.now(timezone.utc).timestamp() * 1000
    ulid = Ulid.parse(new())
    after = datetime.now(timezone.utc).timestamp() * 1000
    assert before - 1000 <= ulid.timestamp_ms <= after + 1000
    assert ulid.text[0] in "01234567"


def test_new_ids_differ():
    ids = {new() for _ in range(200)}
    assert len(ids) == 200


@pytest.mark.parametrize(
    "randomness, message",
    [
        (b"\x00" * 9, "exactly 10 bytes, got 9"),
        (b"\x00" * 11, "exactly 10 bytes, got 11"),
        ("0123456789", "must be bytes"),
        (0, "must be bytes"),
    ],
)
def test_new_rejects_bad_randomness(randomness, message):
    with pytest.raises(UlidError) as excinfo:
        new(timestamp=1000, randomness=randomness)
    assert message in str(excinfo.value)


def test_new_accepts_bytearray_randomness():
    assert new(timestamp=1000, randomness=bytearray(b"\x00" * 10)) == new(
        timestamp=1000, randomness=b"\x00" * 10
    )


@pytest.mark.parametrize(
    "timestamp, message",
    [
        (-1, "before the Unix epoch"),
        (MAX_TIMESTAMP_MS + 1, "exceeds the 48-bit field"),
        (1.5, "must be an int"),
        ("1469918176385", "must be an int"),
        (True, "not bool"),
    ],
)
def test_new_rejects_bad_timestamps(timestamp, message):
    with pytest.raises(UlidError) as excinfo:
        new(timestamp=timestamp, randomness=b"\x00" * 10)
    assert message in str(excinfo.value)


def test_last_representable_timestamp_works():
    text = new(timestamp=MAX_TIMESTAMP_MS, randomness=b"\xff" * 10)
    assert text == MAX_ULID


# --------------------------------------------------------------------------
# UlidFactory: monotonicity
# --------------------------------------------------------------------------


def test_factory_ids_increase_within_one_millisecond():
    factory = UlidFactory(clock=fixed_clock(1000), rng=lambda n: b"\x00" * n)
    ids = [factory.new() for _ in range(5)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 5
    assert [Ulid.parse(i).randomness[-1] for i in ids] == [0, 1, 2, 3, 4]


def test_factory_redraws_randomness_when_the_millisecond_changes():
    factory = UlidFactory(clock=fixed_clock(1000, 1001), rng=lambda n: b"\xff" * n)
    first = Ulid.parse(factory.new())
    second = Ulid.parse(factory.new())
    assert first.timestamp_ms == 1000
    assert second.timestamp_ms == 1001
    assert second.randomness == b"\xff" * 10


def test_factory_clamps_a_clock_that_steps_backwards():
    factory = UlidFactory(clock=fixed_clock(2000, 1500, 1500), rng=lambda n: b"\x00" * n)
    first = Ulid.parse(factory.new())
    second = Ulid.parse(factory.new())
    third = Ulid.parse(factory.new())
    assert first.timestamp_ms == 2000
    assert second.timestamp_ms == 2000  # not 1500: monotonic wins over the clock
    assert third.timestamp_ms == 2000
    assert first < second < third


def test_factory_fails_when_randomness_overflows():
    # The specification says to fail rather than borrow a millisecond.
    factory = UlidFactory(clock=fixed_clock(1000), rng=lambda n: b"\xff" * n)
    first = Ulid.parse(factory.new())
    assert first.randomness == b"\xff" * 10
    with pytest.raises(UlidError) as excinfo:
        factory.new()
    assert "randomness exhausted for timestamp 1000 ms" in str(excinfo.value)


def test_factory_last_representable_millisecond_then_fails():
    factory = UlidFactory(
        clock=fixed_clock(MAX_TIMESTAMP_MS), rng=lambda n: b"\xff" * n
    )
    assert factory.new() == MAX_ULID
    with pytest.raises(UlidError):
        factory.new()


def test_factory_accepts_an_explicit_timestamp():
    factory = UlidFactory(clock=fixed_clock(5000), rng=lambda n: b"\x00" * n)
    assert Ulid.parse(factory.new(1000)).timestamp_ms == 1000
    # The next automatic id must still be monotonic against the explicit one.
    assert Ulid.parse(factory.new()).timestamp_ms == 5000


def test_factory_explicit_timestamp_is_still_monotonic():
    factory = UlidFactory(clock=fixed_clock(5000), rng=lambda n: b"\x00" * n)
    first = Ulid.parse(factory.new(1000))
    second = Ulid.parse(factory.new(1000))
    assert first < second
    assert second.timestamp_ms == 1000


def test_factory_new_ulid_returns_a_parsed_value():
    factory = UlidFactory(clock=fixed_clock(1000), rng=lambda n: b"\x00" * n)
    assert isinstance(factory.new_ulid(), Ulid)
    assert factory.new_ulid().timestamp_ms == 1000


@pytest.mark.parametrize(
    "value, message",
    [
        (1.5, "clock must return an int"),
        ("1000", "clock must return an int"),
        (True, "clock must return an int"),
        (-5, "before the Unix epoch"),
        (MAX_TIMESTAMP_MS + 1, "beyond the 48-bit timestamp field"),
    ],
)
def test_factory_rejects_a_bad_clock(value, message):
    factory = UlidFactory(clock=lambda: value)
    with pytest.raises(UlidError) as excinfo:
        factory.new()
    assert message in str(excinfo.value)


def test_factory_uses_the_system_clock_by_default():
    factory = UlidFactory(rng=lambda n: b"\x00" * n)
    ulid = Ulid.parse(factory.new())
    assert abs(ulid.datetime.timestamp() - datetime.now(timezone.utc).timestamp()) < 60


def test_factory_batch_sorts_in_creation_order():
    ticks = iter([1000] * 4 + [1001] * 4)
    factory = UlidFactory(clock=lambda: next(ticks), rng=lambda n: b"\x7f" * n)
    ids = [factory.new() for _ in range(8)]
    assert ids == sorted(ids)
    assert len(set(ids)) == 8

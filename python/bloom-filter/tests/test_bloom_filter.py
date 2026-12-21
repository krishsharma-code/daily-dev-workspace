"""Tests for bloom_filter: sizing, membership, union, occupancy, persistence."""

from __future__ import annotations

import hashlib
import math
import os
import struct
import subprocess
import sys

import pytest

from bloom_filter import (
    BloomError,
    BloomFilter,
    Plan,
    ScalableBloomFilter,
    plan,
)

MODULE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def handcrafted(bits, hashes, expected, rate, body):
    """A payload with a valid checksum, so the header checks are what fail."""
    blob = struct.pack(">4sQHId", b"BLM1", bits, hashes, expected, rate) + body
    return blob + hashlib.blake2b(blob, digest_size=8).digest()


# --------------------------------------------------------------------------
# sizing
# --------------------------------------------------------------------------
def test_plan_matches_the_optimum_formula():
    sizing = plan(10_000, 0.01)
    assert isinstance(sizing, Plan)
    assert sizing.bits == 95_851
    assert sizing.hashes == 7
    assert sizing.expected_items == 10_000
    assert sizing.false_positive_rate == 0.01


def test_plan_size_bytes_rounds_up():
    sizing = plan(1000, 0.01)
    assert sizing.bits == 9586
    assert sizing.size_bytes == math.ceil(9586 / 8)


def test_plan_bits_per_item_tracks_the_error_target():
    strict = plan(1000, 0.001)
    loose = plan(1000, 0.1)
    assert strict.bits_per_item > loose.bits_per_item
    assert round(loose.bits_per_item, 2) == 4.79


def test_plan_always_has_at_least_one_bit_and_one_hash():
    assert plan(1, 0.999_999).bits >= 1
    assert plan(1, 0.999_999).hashes >= 1


@pytest.mark.parametrize("bad", [0, -1, -1000])
def test_plan_rejects_non_positive_capacity(bad):
    with pytest.raises(BloomError, match="expected_items must be at least 1"):
        plan(bad, 0.01)


@pytest.mark.parametrize("bad", [0, 1, 1.5, -0.01, 2])
def test_plan_rejects_out_of_range_rates(bad):
    with pytest.raises(BloomError, match="between 0 and 1 exclusive"):
        plan(100, bad)


@pytest.mark.parametrize("bad", [10.0, "100", None, True])
def test_plan_rejects_non_integer_capacity(bad):
    with pytest.raises(BloomError, match="expected_items must be an int"):
        plan(bad, 0.01)


@pytest.mark.parametrize("bad", ["0.01", None, True])
def test_plan_rejects_non_numeric_rate(bad):
    with pytest.raises(BloomError, match="false_positive_rate must be a number"):
        plan(100, bad)


def test_bloom_error_is_a_value_error():
    assert issubclass(BloomError, ValueError)
    with pytest.raises(ValueError):
        plan(0, 0.01)


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------
def test_fresh_filter_is_empty():
    bf = BloomFilter(500, 0.01)
    assert bf.bits_set == 0
    assert bf.fill_ratio == 0.0
    assert bf.estimated_items == 0.0
    assert "anything" not in bf


def test_properties_expose_the_plan():
    bf = BloomFilter(100, 0.05)
    assert (bf.bits, bf.hashes) == (624, 4)
    assert bf.expected_items == 100
    assert bf.false_positive_rate == 0.05


def test_len_is_the_bit_width():
    bf = BloomFilter(100, 0.05)
    assert len(bf) == bf.bits == 624


def test_from_capacity_matches_the_constructor():
    assert BloomFilter.from_capacity(50, 0.02).bits == BloomFilter(50, 0.02).bits


# --------------------------------------------------------------------------
# membership
# --------------------------------------------------------------------------
def test_no_false_negatives():
    keys = [f"user:{index}" for index in range(5000)]
    bf = BloomFilter(len(keys), 0.01)
    for key in keys:
        bf.add(key)
    assert all(key in bf for key in keys)


def test_add_reports_novelty_then_nothing():
    bf = BloomFilter(100, 0.01)
    assert bf.add("alpha") is True
    assert bf.add("alpha") is False
    assert bf.add(b"alpha") is False  # bytes and str of the same text are one key


def test_add_many_counts_only_new_keys():
    bf = BloomFilter(100, 0.01)
    assert bf.add_many(["a", "b", "c", "a", "b"]) == 3


def test_add_many_accepts_a_generator():
    bf = BloomFilter(100, 0.01)
    assert bf.add_many(str(index) for index in range(10)) == 10


def test_str_and_bytes_keys_agree():
    bf = BloomFilter(100, 0.01)
    bf.add("café")
    assert "café" in bf
    assert "café".encode("utf-8") in bf
    assert b"cafe" not in bf


def test_bytearray_and_memoryview_keys_are_accepted():
    bf = BloomFilter(100, 0.01)
    bf.add(bytearray(b"raw"))
    assert memoryview(b"raw") in bf


@pytest.mark.parametrize("bad", [42, 3.5, None, ["a"], {"a": 1}])
def test_non_text_keys_are_refused(bad):
    bf = BloomFilter(100, 0.01)
    with pytest.raises(BloomError, match="key must be str or bytes"):
        bf.add(bad)
    with pytest.raises(BloomError, match="key must be str or bytes"):
        bad in bf


def test_might_contain_mirrors_the_in_operator():
    bf = BloomFilter(100, 0.01)
    bf.add("present")
    assert bf.might_contain("present") is True
    assert bf.might_contain("absent") is False


def test_measured_false_positive_rate_stays_near_the_design():
    bf = BloomFilter(2000, 0.01)
    members = [f"member-{index}" for index in range(2000)]
    bf.add_many(members)
    strangers = [f"stranger-{index}" for index in range(20_000)]
    false_positives = sum(1 for key in strangers if key in bf)
    assert false_positives <= 0.02 * len(strangers)  # design rate, with slack


def test_members_are_never_reported_absent_after_many_adds():
    bf = BloomFilter(50, 0.05)
    keys = [f"k{index}" for index in range(50)]
    bf.add_many(keys)
    assert all(key in bf for key in keys)


# --------------------------------------------------------------------------
# hashing
# --------------------------------------------------------------------------
def test_bit_positions_stay_inside_the_array():
    from bloom_filter import _positions

    for index in range(500):
        for position in _positions(f"key-{index}".encode(), 957, 7):
            assert 0 <= position < 957


def test_positions_count_matches_the_hash_count():
    from bloom_filter import _positions

    assert len(_positions(b"abc", 1024, 9)) == 9


def test_hashing_ignores_the_process_hash_seed():
    """A filter must serialise the same bits under a different PYTHONHASHSEED."""
    script = (
        "import sys; from bloom_filter import BloomFilter;"
        "bf = BloomFilter(200, 0.01); bf.add_many(['a', 'b', 'c']);"
        "sys.stdout.write(bf.to_bytes().hex())"
    )
    outputs = []
    for seed in ("0", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=MODULE_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        outputs.append(result.stdout.strip())
    assert outputs[0] == outputs[1]
    assert len(outputs[0]) > 100


# --------------------------------------------------------------------------
# union
# --------------------------------------------------------------------------
def test_union_contains_both_sides():
    left = BloomFilter(1000, 0.01)
    right = BloomFilter(1000, 0.01)
    left.add_many(f"left-{index}" for index in range(100))
    right.add_many(f"right-{index}" for index in range(100))
    merged = left.union(right)
    assert all(f"left-{index}" in merged for index in range(100))
    assert all(f"right-{index}" in merged for index in range(100))


def test_union_leaves_the_inputs_untouched():
    left = BloomFilter(100, 0.01)
    right = BloomFilter(100, 0.01)
    left.add("a")
    right.add("b")
    before_left = left.bits_set
    before_right = right.bits_set
    merged = left.union(right)
    assert (left.bits_set, right.bits_set) == (before_left, before_right)
    assert merged.bits_set >= max(before_left, before_right)


def test_union_requires_matching_geometry():
    with pytest.raises(BloomError, match="must share a geometry"):
        BloomFilter(100, 0.01).union(BloomFilter(200, 0.01))


def test_union_requires_a_filter():
    with pytest.raises(BloomError, match="cannot union with str"):
        BloomFilter(100, 0.01).union("not a filter")


def test_union_of_identical_filters_is_itself():
    bf = BloomFilter(100, 0.01)
    bf.add_many(["a", "b", "c"])
    assert bf.union(bf.copy()) == bf


# --------------------------------------------------------------------------
# occupancy estimates
# --------------------------------------------------------------------------
def test_estimated_items_tracks_the_real_count():
    bf = BloomFilter(1000, 0.01)
    bf.add_many(f"item-{index}" for index in range(500))
    assert 450 <= bf.estimated_items <= 510


def test_estimated_items_is_infinite_once_saturated():
    bf = BloomFilter(1, 0.5)  # two bits, one hash
    bf.add("a")
    bf.add("b")
    bf.add("c")
    assert bf.fill_ratio == 1.0
    assert bf.estimated_items == math.inf


def test_estimated_false_positive_rate_follows_occupancy():
    bf = BloomFilter(1000, 0.01)
    bf.add_many(f"item-{index}" for index in range(200))
    assert bf.estimated_false_positive_rate == pytest.approx(
        bf.fill_ratio**bf.hashes
    )


def test_bits_set_matches_a_manual_recount_after_every_operation():
    def recount(bloom):
        return sum(bin(byte).count("1") for byte in bloom._data)

    bf = BloomFilter(200, 0.01)
    bf.add_many(f"key-{index}" for index in range(100))
    assert bf.bits_set == recount(bf)

    clone = bf.copy()
    clone.add("only-in-the-clone")
    assert clone.bits_set == recount(clone)
    assert bf.bits_set == recount(bf)

    merged = bf.union(clone)
    assert merged.bits_set == recount(merged)

    restored = BloomFilter.from_bytes(merged.to_bytes())
    assert restored.bits_set == recount(restored)

    bf.clear()
    assert bf.bits_set == 0


def test_bits_set_does_not_double_count_a_repeated_key():
    bf = BloomFilter(100, 0.01)
    bf.add("once")
    after_first = bf.bits_set
    bf.add("once")
    assert bf.bits_set == after_first


def test_fill_ratio_rises_with_inserts():
    bf = BloomFilter(1000, 0.01)
    empty = bf.fill_ratio
    bf.add_many(f"item-{index}" for index in range(300))
    assert bf.fill_ratio > empty
    assert 0.0 < bf.fill_ratio < 1.0


# --------------------------------------------------------------------------
# serialisation
# --------------------------------------------------------------------------
def test_round_trip_preserves_membership_and_geometry():
    bf = BloomFilter(500, 0.01)
    keys = [f"key-{index}" for index in range(200)]
    bf.add_many(keys)
    restored = BloomFilter.from_bytes(bf.to_bytes())
    assert restored == bf
    assert (restored.bits, restored.hashes) == (bf.bits, bf.hashes)
    assert restored.expected_items == bf.expected_items
    assert restored.false_positive_rate == bf.false_positive_rate
    assert all(key in restored for key in keys)


def test_round_trip_is_stable_byte_for_byte():
    bf = BloomFilter(100, 0.01)
    bf.add("stable")
    once = BloomFilter.from_bytes(bf.to_bytes())
    assert once.to_bytes() == bf.to_bytes()


def test_snapshot_is_not_aliased_to_the_filter():
    bf = BloomFilter(100, 0.01)
    bf.add("before")
    snapshot = bf.to_bytes()
    bf.add("after")
    assert BloomFilter.from_bytes(snapshot).might_contain("after") is False


def test_truncated_payload_is_refused():
    bf = BloomFilter(100, 0.01)
    payload = bf.to_bytes()
    with pytest.raises(BloomError, match="too short"):
        BloomFilter.from_bytes(payload[:6])


def test_corrupt_payload_fails_its_checksum():
    bf = BloomFilter(100, 0.01)
    payload = bytearray(bf.to_bytes())
    payload[-1] ^= 0xFF
    with pytest.raises(BloomError, match="checksum"):
        BloomFilter.from_bytes(bytes(payload))


def test_unknown_format_marker_is_refused():
    bf = BloomFilter(100, 0.01)
    payload = b"XXXX" + bf.to_bytes()[4:]
    with pytest.raises(BloomError, match="unknown format marker"):
        BloomFilter.from_bytes(payload)


def test_body_length_must_match_the_declared_width():
    payload = handcrafted(64, 3, 10, 0.1, b"\x00" * 4)  # 64 bits needs 8 bytes
    with pytest.raises(BloomError, match="header declares"):
        BloomFilter.from_bytes(payload)


def test_header_with_zero_hashes_is_refused():
    payload = handcrafted(8, 0, 10, 0.1, b"\x00")
    with pytest.raises(BloomError, match="empty filter"):
        BloomFilter.from_bytes(payload)


def test_header_with_zero_capacity_is_refused():
    payload = handcrafted(8, 1, 0, 0.1, b"\x00")
    with pytest.raises(BloomError, match="header is invalid"):
        BloomFilter.from_bytes(payload)


def test_header_with_bad_rate_is_refused():
    payload = handcrafted(8, 1, 10, 1.5, b"\x00")
    with pytest.raises(BloomError, match="header is invalid"):
        BloomFilter.from_bytes(payload)


@pytest.mark.parametrize("bad", ["text", 12, None])
def test_from_bytes_rejects_non_bytes(bad):
    with pytest.raises(BloomError, match="payload must be bytes"):
        BloomFilter.from_bytes(bad)


def test_from_bytes_accepts_bytearray():
    bf = BloomFilter(100, 0.01)
    bf.add("copy-me")
    assert "copy-me" in BloomFilter.from_bytes(bytearray(bf.to_bytes()))


# --------------------------------------------------------------------------
# copy, clear, equality, repr
# --------------------------------------------------------------------------
def test_copy_is_independent():
    bf = BloomFilter(100, 0.01)
    bf.add("shared")
    clone = bf.copy()
    clone.add("clone-only")
    assert "clone-only" in clone
    assert "clone-only" not in bf
    assert "shared" in clone


def test_clear_keeps_the_geometry():
    bf = BloomFilter(100, 0.01)
    bf.add_many(["a", "b", "c"])
    bits, hashes = bf.bits, bf.hashes
    bf.clear()
    assert (bf.bits, bf.hashes) == (bits, hashes)
    assert bf.bits_set == 0
    assert "a" not in bf


def test_equality_compares_geometry_and_contents():
    left = BloomFilter(100, 0.01)
    right = BloomFilter(100, 0.01)
    assert left == right
    left.add("a")
    assert left != right
    right.add("a")
    assert left == right
    assert left != BloomFilter(200, 0.01)


def test_equality_with_another_type_is_false_not_an_error():
    assert (BloomFilter(100, 0.01) == "filter") is False


def test_repr_shows_the_shape():
    bf = BloomFilter(100, 0.01)
    bf.add("x")
    text = repr(bf)
    assert text.startswith("BloomFilter(bits=")
    assert "hashes=" in text and "items~" in text


# --------------------------------------------------------------------------
# scalable filter
# --------------------------------------------------------------------------
def test_scalable_has_no_false_negatives_while_growing():
    sbf = ScalableBloomFilter(initial_capacity=100)
    keys = [f"key-{index}" for index in range(5000)]
    sbf.add_many(keys)
    assert len(sbf.filters) > 1
    assert all(key in sbf for key in keys)


def test_scalable_slices_grow_in_capacity_and_tighten():
    sbf = ScalableBloomFilter(initial_capacity=50, growth=4.0, ratio=0.5)
    sbf.add_many(f"k{index}" for index in range(5000))
    capacities = [bloom.expected_items for bloom in sbf.filters]
    rates = [bloom.false_positive_rate for bloom in sbf.filters]
    assert capacities == sorted(capacities)
    assert capacities[-1] > capacities[0]
    assert rates == sorted(rates, reverse=True)


def test_scalable_bound_is_the_geometric_sum():
    sbf = ScalableBloomFilter(initial_false_positive_rate=0.01, ratio=0.5)
    assert sbf.bound_false_positive_rate == pytest.approx(0.02)


def test_scalable_error_rate_stays_under_the_bound():
    sbf = ScalableBloomFilter(initial_capacity=200, initial_false_positive_rate=0.01)
    sbf.add_many(f"member-{index}" for index in range(3000))
    strangers = [f"stranger-{index}" for index in range(10_000)]
    false_positives = sum(1 for key in strangers if key in sbf)
    assert false_positives <= 2 * sbf.bound_false_positive_rate * len(strangers)


def test_scalable_add_reports_novelty():
    sbf = ScalableBloomFilter(initial_capacity=100)
    assert sbf.add("once") is True
    assert sbf.add("once") is False


def test_scalable_add_many_counts_new_keys():
    sbf = ScalableBloomFilter(initial_capacity=1000, initial_false_positive_rate=0.001)
    assert sbf.add_many(["a", "b", "a"]) == 2


def test_scalable_estimated_items_is_near_the_real_count():
    sbf = ScalableBloomFilter(initial_capacity=200, initial_false_positive_rate=0.001)
    sbf.add_many(f"item-{index}" for index in range(1000))
    assert 900 <= sbf.estimated_items <= 1060


def test_scalable_bits_is_the_sum_of_its_slices():
    sbf = ScalableBloomFilter(initial_capacity=50)
    sbf.add_many(f"k{index}" for index in range(500))
    assert sbf.bits == sum(bloom.bits for bloom in sbf.filters)


def test_scalable_filters_property_is_a_snapshot_tuple():
    sbf = ScalableBloomFilter()
    assert isinstance(sbf.filters, tuple)
    assert len(sbf.filters) == 1


def test_scalable_might_contain_mirrors_in():
    sbf = ScalableBloomFilter(initial_capacity=100)
    sbf.add("here")
    assert sbf.might_contain("here") is True
    assert sbf.might_contain("gone") is False


@pytest.mark.parametrize("kwargs", [{"initial_capacity": 0}, {"initial_capacity": -5}])
def test_scalable_rejects_bad_capacity(kwargs):
    with pytest.raises(BloomError, match="initial_capacity must be at least 1"):
        ScalableBloomFilter(**kwargs)


@pytest.mark.parametrize("rate", [0, 1, -0.1, 2.0])
def test_scalable_rejects_bad_rate(rate):
    with pytest.raises(BloomError, match="between 0 and 1 exclusive"):
        ScalableBloomFilter(initial_false_positive_rate=rate)


@pytest.mark.parametrize("growth", [1.0, 0.5, 0, -2])
def test_scalable_rejects_growth_at_or_below_one(growth):
    with pytest.raises(BloomError, match="growth must be greater than 1"):
        ScalableBloomFilter(growth=growth)


@pytest.mark.parametrize("ratio", [0, 1.0, 1.5, -0.2])
def test_scalable_rejects_ratio_outside_the_open_unit_interval(ratio):
    with pytest.raises(BloomError, match="ratio must be between 0 and 1"):
        ScalableBloomFilter(ratio=ratio)


def test_scalable_repr_reports_slices():
    sbf = ScalableBloomFilter(initial_capacity=100)
    sbf.add_many(f"k{index}" for index in range(300))
    text = repr(sbf)
    assert text.startswith("ScalableBloomFilter(slices=")
    assert "fp<=" in text

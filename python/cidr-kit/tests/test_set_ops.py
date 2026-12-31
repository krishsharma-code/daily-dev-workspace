"""Tests for collapse, exclude and range_to_cidrs."""

import pytest

from cidr_kit import Cidr, CidrError, collapse, exclude, range_to_cidrs


def as_text(blocks):
    return [str(b) for b in blocks]


# --------------------------------------------------------------------------
# collapse
# --------------------------------------------------------------------------


def test_collapse_empty():
    assert collapse([]) == []


def test_collapse_single_block():
    assert as_text(collapse(["10.0.0.0/8"])) == ["10.0.0.0/8"]


def test_collapse_merges_two_siblings():
    assert as_text(collapse(["10.0.0.0/25", "10.0.0.128/25"])) == ["10.0.0.0/24"]


def test_collapse_merges_four_siblings_into_a_parent():
    blocks = ["10.0.0.0/26", "10.0.0.64/26", "10.0.0.128/26", "10.0.0.192/26"]
    assert as_text(collapse(blocks)) == ["10.0.0.0/24"]


def test_collapse_merges_across_levels():
    blocks = ["10.0.0.0/25", "10.0.0.128/26", "10.0.0.192/26", "10.0.1.0/24"]
    assert as_text(collapse(blocks)) == ["10.0.0.0/23"]


def test_collapse_drops_duplicates_and_contained_blocks():
    blocks = ["10.0.0.0/24", "10.0.0.0/24", "10.0.0.0/25", "10.0.0.128/25", "10.0.0.7/32"]
    assert as_text(collapse(blocks)) == ["10.0.0.0/24"]


def test_collapse_keeps_blocks_that_are_not_adjacent():
    blocks = ["10.0.0.0/24", "10.0.2.0/24"]
    assert as_text(collapse(blocks)) == ["10.0.0.0/24", "10.0.2.0/24"]


def test_collapse_sorts_and_accepts_objects():
    blocks = [Cidr.parse("192.168.0.0/16"), Cidr.parse("10.0.0.0/8")]
    assert as_text(collapse(blocks)) == ["10.0.0.0/8", "192.168.0.0/16"]


def test_collapse_reaches_the_whole_space():
    blocks = ["0.0.0.0/1", "128.0.0.0/1"]
    assert as_text(collapse(blocks)) == ["0.0.0.0/0"]


def test_collapse_never_returns_overlapping_blocks():
    blocks = collapse(
        [
            "10.0.0.0/24",
            "10.0.1.0/24",
            "10.0.2.0/23",
            "10.0.4.0/22",
            "10.0.8.0/21",
            "10.0.0.0/21",
        ]
    )
    assert as_text(blocks) == ["10.0.0.0/20"]
    for left, right in zip(blocks, blocks[1:]):
        assert left.overlaps(right) is False


def test_collapse_rejects_bad_input():
    with pytest.raises(CidrError):
        collapse(["10.0.0.0/8", "nope"])


# --------------------------------------------------------------------------
# exclude
# --------------------------------------------------------------------------


def test_exclude_one_half():
    assert as_text(exclude("10.0.0.0/24", ["10.0.0.128/25"])) == ["10.0.0.0/25"]


def test_exclude_nothing_returns_the_base():
    assert as_text(exclude("10.0.0.0/24", [])) == ["10.0.0.0/24"]


def test_exclude_everything_returns_empty():
    assert exclude("10.0.0.0/24", ["10.0.0.0/24"]) == []
    assert exclude("10.0.0.0/24", ["10.0.0.0/23"]) == []


def test_exclude_ignores_blocks_outside_the_base():
    assert as_text(exclude("10.0.0.0/24", ["192.168.0.0/16"])) == ["10.0.0.0/24"]


def test_exclude_a_single_host_from_the_middle():
    result = exclude("10.0.0.0/24", ["10.0.0.100/32"])
    assert as_text(result) == [
        "10.0.0.0/26",
        "10.0.0.64/27",
        "10.0.0.96/30",
        "10.0.0.101/32",
        "10.0.0.102/31",
        "10.0.0.104/29",
        "10.0.0.112/28",
        "10.0.0.128/25",
    ]
    assert sum(b.num_addresses for b in result) == 255
    assert all(not b.contains("10.0.0.100") for b in result)


def test_exclude_multiple_holes_is_sorted_and_minimal():
    result = exclude(
        "10.0.0.0/24",
        ["10.0.0.64/26", "10.0.0.200/32", "10.0.0.0/26"],
    )
    assert as_text(result) == [
        "10.0.0.128/26",
        "10.0.0.192/29",
        "10.0.0.201/32",
        "10.0.0.202/31",
        "10.0.0.204/30",
        "10.0.0.208/28",
        "10.0.0.224/27",
    ]
    for left, right in zip(result, result[1:]):
        assert left.overlaps(right) is False
    # Nothing returned may touch a removed block.
    for hole in ("10.0.0.64/26", "10.0.0.200/32", "10.0.0.0/26"):
        assert all(not b.overlaps(hole) for b in result)


def test_exclude_accepts_cidr_objects():
    base = Cidr.parse("10.0.0.0/24")
    hole = Cidr.parse("10.0.0.0/25")
    assert as_text(exclude(base, [hole])) == ["10.0.0.128/25"]


def test_exclude_rejects_bad_input():
    with pytest.raises(CidrError):
        exclude("10.0.0.0/24", ["nope"])
    with pytest.raises(CidrError):
        exclude("nope", [])


# --------------------------------------------------------------------------
# range_to_cidrs
# --------------------------------------------------------------------------


def test_range_of_a_single_host():
    assert as_text(range_to_cidrs("10.0.0.5", "10.0.0.5")) == ["10.0.0.5/32"]


def test_range_of_a_whole_block():
    assert as_text(range_to_cidrs("192.168.1.0", "192.168.1.255")) == ["192.168.1.0/24"]


def test_range_that_is_not_aligned():
    assert as_text(range_to_cidrs("192.168.10.5", "192.168.10.20")) == [
        "192.168.10.5/32",
        "192.168.10.6/31",
        "192.168.10.8/29",
        "192.168.10.16/30",
        "192.168.10.20/32",
    ]


def test_range_of_the_whole_space():
    assert as_text(range_to_cidrs("0.0.0.0", "255.255.255.255")) == ["0.0.0.0/0"]


def test_range_to_cidrs_covers_every_address_exactly_once():
    start, end = "172.16.5.3", "172.16.7.200"
    blocks = range_to_cidrs(start, end)
    assert blocks[0].network_address == start
    assert blocks[-1].broadcast_address == end
    for left, right in zip(blocks, blocks[1:]):
        assert left.broadcast + 1 == right.network
    assert sum(b.num_addresses for b in blocks) == (Cidr.parse(end).network - Cidr.parse(start).network + 1)


def test_range_with_start_after_end_is_rejected():
    with pytest.raises(CidrError):
        range_to_cidrs("10.0.0.10", "10.0.0.1")


def test_range_rejects_bad_addresses():
    with pytest.raises(CidrError):
        range_to_cidrs("10.0.0.0", "nope")
    with pytest.raises(CidrError):
        range_to_cidrs("10.0.0.0/8", "10.0.0.9")

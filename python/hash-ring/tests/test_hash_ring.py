"""Tests for hash_ring: ring geometry, lookup, weights, rebalancing, errors."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from hash_ring import (
    DEFAULT_REPLICAS,
    RING_SIZE,
    HashRing,
    HashRingError,
    Rebalance,
    default_hasher,
)

MODULE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = [f"user:{index}" for index in range(20_000)]


def node_label(node, index=0):
    return b"node\x00" + node.encode("utf-8") + b"#" + str(index).encode("ascii")


def key_label(key):
    return b"key\x00" + key.encode("utf-8")


def table_hasher(table, default=0):
    """A hasher with hand-picked positions, for boundary tests."""

    def hasher(data):
        return table.get(data, default)

    return hasher


# --------------------------------------------------------------------------
# construction and geometry
# --------------------------------------------------------------------------
def test_default_replicas_place_160_points_per_node():
    ring = HashRing(["a", "b"])
    assert ring.replicas == DEFAULT_REPLICAS == 160
    assert ring.node_count == 2
    assert ring.point_count == 320
    assert ring.point_count_for("a") == 160
    assert ring.point_count_for("b") == 160


def test_custom_replicas_scale_every_node():
    ring = HashRing(["a", "b", "c"], replicas=4)
    assert ring.point_count == 12
    assert ring.point_count_for("c") == 4


def test_nodes_are_reported_sorted():
    ring = HashRing(["zeta", "alpha", "mid"])
    assert ring.nodes == ("alpha", "mid", "zeta")


def test_points_are_sorted_and_in_range():
    ring = HashRing(["a", "b", "c"], replicas=50)
    positions = [position for position, _ in ring.points]
    assert positions == sorted(positions)
    assert len(positions) == 150
    assert all(0 <= position < RING_SIZE for position in positions)
    assert {owner for _, owner in ring.points} == {"a", "b", "c"}


def test_ring_accepts_a_weight_mapping():
    ring = HashRing({"big": 2, "small": 1})
    assert ring.point_count_for("big") == 320
    assert ring.point_count_for("small") == 160
    assert ring.weight("big") == 2.0
    assert ring.weight("small") == 1.0


def test_weights_round_to_at_least_one_point():
    ring = HashRing({"tiny": 0.001}, replicas=1)
    assert ring.point_count_for("tiny") == 1


def test_share_sums_to_one():
    ring = HashRing({"a": 1, "b": 2, "c": 3})
    shares = [ring.share(node) for node in ring.nodes]
    assert sum(shares) == pytest.approx(1.0)
    assert ring.share("c") == pytest.approx(3 * 160 / ring.point_count)


def test_empty_ring_has_no_points():
    ring = HashRing()
    assert ring.node_count == 0
    assert ring.point_count == 0
    assert ring.points == ()
    assert ring.nodes == ()
    assert ring.get_node("anything") is None
    assert ring.get_nodes("anything", n=3) == ()


def test_repr_names_the_nodes_and_point_count():
    text = repr(HashRing(["a", "b"], replicas=8))
    assert text == "HashRing(nodes=['a', 'b'], replicas=8, points=16)"


# --------------------------------------------------------------------------
# parameter refusals
# --------------------------------------------------------------------------
@pytest.mark.parametrize("replicas", [0, -1, -160, True, False, 1.5, "10", None])
def test_bad_replicas_are_refused(replicas):
    with pytest.raises(HashRingError):
        HashRing(["a"], replicas=replicas)


def test_non_callable_hasher_is_refused():
    with pytest.raises(HashRingError, match="hasher must be callable"):
        HashRing(["a"], hasher="not callable")


@pytest.mark.parametrize("node", ["", 123, None, b"bytes", ["a"]])
def test_bad_node_names_are_refused(node):
    with pytest.raises(HashRingError):
        HashRing([node])


@pytest.mark.parametrize("weight", [0, -1, -0.5, float("inf"), float("nan"), True, "2", None])
def test_bad_weights_are_refused(weight):
    with pytest.raises(HashRingError):
        HashRing({"a": weight})


def test_duplicate_nodes_are_refused():
    with pytest.raises(HashRingError, match="already in ring"):
        HashRing(["a", "a"])
    ring = HashRing(["a"])
    with pytest.raises(HashRingError, match="already in ring"):
        ring.add_node("a")
    assert ring.node_count == 1


def test_removing_an_unknown_node_is_refused():
    ring = HashRing(["a"])
    with pytest.raises(HashRingError, match="node not in ring"):
        ring.remove_node("ghost")


def test_inspecting_an_unknown_node_is_refused():
    ring = HashRing(["a"])
    for call in (ring.weight, ring.share, ring.point_count_for):
        with pytest.raises(HashRingError, match="node not in ring"):
            call("ghost")


def test_bad_key_types_are_refused():
    ring = HashRing(["a"])
    for key in (42, None, 3.5, ["user:1"]):
        with pytest.raises(HashRingError, match="key must be str or bytes"):
            ring.get_node(key)


def test_bad_n_is_refused():
    ring = HashRing(["a", "b"])
    for n in (0, -1, True, 1.5, "2", None):
        with pytest.raises(HashRingError, match="n must be"):
            ring.get_nodes("k", n=n)


# --------------------------------------------------------------------------
# lookup
# --------------------------------------------------------------------------
def test_get_node_matches_the_first_clockwise_point():
    ring = HashRing(["a", "b", "c"], replicas=40)
    positions = [position for position, _ in ring.points]
    owners = [owner for _, owner in ring.points]
    for key in ("user:1", "user:2", "order:77", b"raw-bytes"):
        wanted = ring.hash_key(key)
        expected = None
        for position, owner in zip(positions, owners):
            if position >= wanted:
                expected = owner
                break
        if expected is None:
            expected = owners[0]
        assert ring.get_node(key) == expected


def test_str_and_bytes_keys_are_the_same_key():
    ring = HashRing(["a", "b", "c"])
    assert ring.hash_key("user:42") == ring.hash_key(b"user:42")
    assert ring.get_node("user:42") == ring.get_node(b"user:42")
    assert ring.get_node(bytearray(b"user:42")) == ring.get_node("user:42")


def test_lookup_is_independent_of_insertion_order():
    forward = HashRing(["a", "b", "c", "d"], replicas=30)
    backward = HashRing(["d", "c", "b", "a"], replicas=30)
    assert forward.points == backward.points
    for key in KEYS[:500]:
        assert forward.get_node(key) == backward.get_node(key)


def test_lookup_uses_the_boundaries_correctly():
    table = {
        node_label("a"): 100,
        node_label("b"): 200,
        key_label("low"): 99,
        key_label("at-a"): 100,
        key_label("between"): 150,
        key_label("at-b"): 200,
        key_label("high"): 201,
    }
    ring = HashRing(["a", "b"], replicas=1, hasher=table_hasher(table))
    assert ring.get_node("low") == "a"        # wraps past the last point
    assert ring.get_node("at-a") == "a"       # exactly on a point: that point wins
    assert ring.get_node("between") == "b"
    assert ring.get_node("at-b") == "b"
    assert ring.get_node("high") == "a"       # past the last point: wrap to 0


def test_get_nodes_walks_clockwise_collecting_distinct_nodes():
    table = {
        node_label("a"): 10,
        node_label("b"): 20,
        node_label("c"): 30,
        key_label("k"): 15,
    }
    ring = HashRing(["a", "b", "c"], replicas=1, hasher=table_hasher(table))
    assert ring.get_node("k") == "b"
    assert ring.get_nodes("k", n=1) == ("b",)
    assert ring.get_nodes("k", n=2) == ("b", "c")
    assert ring.get_nodes("k", n=3) == ("b", "c", "a")


def test_get_nodes_never_repeats_a_node_even_with_many_points():
    ring = HashRing(["a", "b", "c"], replicas=64)
    for key in KEYS[:200]:
        replicas = ring.get_nodes(key, n=3)
        assert len(replicas) == 3
        assert len(set(replicas)) == 3
        assert replicas[0] == ring.get_node(key)
        assert set(replicas) == {"a", "b", "c"}


def test_get_nodes_returns_every_node_when_n_is_too_large():
    ring = HashRing(["a", "b"], replicas=8)
    chosen = ring.get_nodes("user:1", n=50)
    assert len(chosen) == 2
    assert set(chosen) == {"a", "b"}


def test_get_nodes_on_a_single_node_ring():
    ring = HashRing(["only"], replicas=8)
    assert ring.get_nodes("user:1", n=5) == ("only",)


# --------------------------------------------------------------------------
# distribution
# --------------------------------------------------------------------------
def test_equal_weights_give_roughly_equal_load():
    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    counts = ring.load(KEYS)
    assert sum(counts.values()) == len(KEYS)
    for node, count in counts.items():
        assert 0.25 < count / len(KEYS) < 0.42, (node, count)


def test_weights_shift_load_in_proportion():
    ring = HashRing({"big": 2.0, "small": 1.0})
    counts = ring.load(KEYS)
    assert counts["big"] + counts["small"] == len(KEYS)
    assert 0.58 < counts["big"] / len(KEYS) < 0.72
    assert 0.28 < counts["small"] / len(KEYS) < 0.42


def test_partition_groups_keys_and_keeps_order():
    ring = HashRing(["a", "b", "c"])
    groups = ring.partition(KEYS[:500])
    assert set(groups) == {"a", "b", "c"}
    flat = [key for group in groups.values() for key in group]
    assert sorted(flat) == sorted(KEYS[:500])
    for node, group in groups.items():
        assert group == [key for key in KEYS[:500] if ring.get_node(key) == node]
    assert sum(len(group) for group in groups.values()) == 500


def test_load_and_partition_include_idle_nodes():
    ring = HashRing(["a", "b", "c"])
    counts = ring.load(["user:1"])
    assert set(counts) == {"a", "b", "c"}
    assert sum(counts.values()) == 1
    groups = ring.partition([])
    assert groups == {"a": [], "b": [], "c": []}


# --------------------------------------------------------------------------
# membership changes
# --------------------------------------------------------------------------
def test_adding_a_node_moves_only_about_its_own_share():
    before = HashRing(["n1", "n2", "n3", "n4"])
    after = before.copy()
    added = after.add_node("n5")
    assert added == 160
    report = before.compare(after, KEYS)
    assert report.total == len(KEYS)
    assert 0.15 < report.moved_fraction < 0.27
    assert set(report.gained) == {"n5"}
    assert sum(report.gained.values()) == report.moved == sum(report.lost.values())
    assert "n5" not in report.lost


def test_removing_a_node_moves_exactly_the_keys_it_owned():
    before = HashRing(["n1", "n2", "n3", "n4", "n5"])
    owned = before.load(KEYS)["n3"]
    after = before.copy()
    removed = after.remove_node("n3")
    assert removed == 160
    report = before.compare(after, KEYS)
    assert report.moved == owned
    assert report.lost == {"n3": owned}
    assert "n3" not in report.gained
    for key in KEYS[:2000]:
        if before.get_node(key) != "n3":
            assert after.get_node(key) == before.get_node(key)


def test_removing_a_node_empties_its_points():
    ring = HashRing(["a", "b", "c"], replicas=10)
    ring.remove_node("b")
    assert "b" not in ring
    assert ring.nodes == ("a", "c")
    assert ring.point_count == 20
    assert all(owner != "b" for _, owner in ring.points)
    assert all(ring.get_node(key) in {"a", "c"} for key in KEYS[:1000])


def test_re_adding_a_node_restores_the_same_layout():
    original = HashRing(["a", "b", "c"], replicas=32)
    ring = original.copy()
    ring.remove_node("b")
    ring.add_node("b")
    assert ring.points == original.points
    assert all(ring.get_node(key) == original.get_node(key) for key in KEYS[:1000])


def test_remove_then_readd_with_a_new_weight_changes_the_points():
    ring = HashRing(["a", "b"], replicas=10)
    ring.remove_node("b")
    ring.add_node("b", weight=3)
    assert ring.point_count_for("b") == 30
    assert ring.point_count == 40


def test_the_last_node_can_be_removed():
    ring = HashRing(["only"], replicas=8)
    ring.remove_node("only")
    assert ring.node_count == 0
    assert ring.get_node("user:1") is None
    ring.add_node("again")
    assert ring.get_node("user:1") is not None


def test_compare_rejects_a_non_ring():
    ring = HashRing(["a"])
    with pytest.raises(HashRingError, match="must be a HashRing"):
        ring.compare({"a": 1}, KEYS[:10])


def test_compare_with_no_keys_reports_nothing_moved():
    ring = HashRing(["a", "b"])
    report = ring.compare(ring.copy(), [])
    assert report.total == 0
    assert report.moved == 0
    assert report.moved_fraction == 0.0
    assert report.moved_percent == 0.0


def test_compare_of_a_ring_with_itself_moves_nothing():
    ring = HashRing(["a", "b", "c"])
    report = ring.compare(ring.copy(), KEYS[:5000])
    assert report.moved == 0
    assert report.gained == {}
    assert report.lost == {}


def test_compare_into_an_empty_ring_counts_every_key_as_lost():
    before = HashRing(["a", "b"])
    report = before.compare(HashRing(), KEYS[:100])
    assert report.moved == 100
    assert report.moved_fraction == 1.0
    assert report.moved_percent == 100.0
    assert report.gained == {}
    assert sum(report.lost.values()) == 100


def test_rebalance_percent_is_the_fraction_times_a_hundred():
    report = Rebalance(total=200, moved=50, gained={}, lost={})
    assert report.moved_fraction == 0.25
    assert report.moved_percent == 25.0


def test_copy_is_independent_of_the_original():
    original = HashRing(["a", "b", "c"], replicas=16)
    clone = original.copy()
    assert clone.points == original.points
    clone.remove_node("a")
    clone.add_node("d", weight=2)
    assert original.nodes == ("a", "b", "c")
    assert original.point_count == 48
    assert clone.nodes == ("b", "c", "d")
    assert clone.point_count == 16 + 16 + 32


def test_copy_keeps_the_hasher_and_replicas():
    ring = HashRing(["a"], replicas=7, hasher=default_hasher)
    clone = ring.copy()
    assert clone.replicas == 7
    assert clone.points == ring.points
    assert clone.hash_key("user:1") == ring.hash_key("user:1")


# --------------------------------------------------------------------------
# hashing
# --------------------------------------------------------------------------
def test_default_hasher_is_a_stable_64_bit_integer():
    first = default_hasher(b"node\x00a#0")
    assert isinstance(first, int)
    assert 0 <= first < RING_SIZE
    assert first == default_hasher(b"node\x00a#0")
    assert first != default_hasher(b"node\x00a#1")


def test_default_hasher_refuses_non_bytes():
    with pytest.raises(HashRingError, match="hasher expects bytes"):
        default_hasher("node")


def test_hasher_returning_a_non_integer_is_refused():
    with pytest.raises(HashRingError, match="hasher must return an int"):
        HashRing(["a"], replicas=1, hasher=lambda data: "not an int")
    def key_only_hasher(data):
        return "not an int" if data.startswith(b"key\x00") else 7

    ring = HashRing(["a"], replicas=1, hasher=key_only_hasher)
    with pytest.raises(HashRingError, match="hasher must return an int"):
        ring.hash_key("k")


def test_hasher_returning_a_boolean_is_refused():
    with pytest.raises(HashRingError, match="hasher must return an int"):
        HashRing(["a"], replicas=1, hasher=lambda data: True)


def test_a_wide_custom_hasher_is_masked_to_the_ring():
    ring = HashRing(["a"], replicas=1, hasher=lambda data: 1 << 70)
    assert ring.hash_key("k") == 0
    assert ring.points[0][0] == 0


def test_a_custom_hasher_drives_the_lookup():
    ring = HashRing(["a", "b"], replicas=1, hasher=lambda data: 5)
    assert ring.point_count == 2
    assert ring.get_node("anything") == "a"


def test_key_hashes_differ_from_node_point_positions():
    ring = HashRing(["a", "b"], replicas=8)
    point_positions = {position for position, _ in ring.points}
    for key in KEYS[:1000]:
        assert ring.hash_key(key) not in point_positions


def test_membership_test_accepts_only_known_node_names():
    ring = HashRing(["a", "b"])
    assert "a" in ring
    assert "c" not in ring
    assert 1 not in ring
    assert None not in ring


def test_lookup_is_identical_under_different_hash_seeds():
    script = (
        "import sys; sys.path.insert(0, %r);"
        "from hash_ring import HashRing;"
        "ring = HashRing(['cache-a', 'cache-b', 'cache-c']);"
        "print(','.join(ring.get_node('user:%%d' %% i) for i in range(50)))"
    ) % MODULE_DIR
    outputs = []
    for seed in ("0", "1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        outputs.append(result.stdout.strip())
    assert len(set(outputs)) == 1
    assert outputs[0].count("cache-") == 50

"""Tests for hash_ring: mapping, balance, remapping cost and edge cases."""

import random

import pytest

from hash_ring import (
    DEFAULT_REPLICAS,
    EmptyRingError,
    HashRing,
    default_hash,
    moved_keys,
)

KEYS = ["key-%d" % i for i in range(5000)]


def ring_of(*names, **kwargs):
    return HashRing(names, **kwargs)


# ------------------------------------------------------------------ hashing


def test_default_hash_is_64_bit_and_deterministic():
    value = default_hash(b"user:42")
    assert 0 <= value < 2**64
    assert value == default_hash(b"user:42")
    assert value != default_hash(b"user:43")


def test_default_hash_does_not_use_python_hash():
    # hash() is salted per process; the ring must not inherit that.
    assert default_hash(b"cache-a") != hash("cache-a")


# -------------------------------------------------------------- basic lookup


def test_key_maps_to_one_of_the_nodes():
    ring = ring_of("a", "b", "c")
    assert ring.get("user:1") in {"a", "b", "c"}


def test_same_key_always_maps_to_the_same_node():
    ring = ring_of("a", "b", "c")
    owners = {ring.get("user:1") for _ in range(50)}
    assert len(owners) == 1


def test_two_rings_with_the_same_nodes_agree():
    first = ring_of("a", "b", "c")
    second = ring_of("a", "b", "c")
    assert [first.get(k) for k in KEYS] == [second.get(k) for k in KEYS]


def test_insertion_order_does_not_change_the_mapping():
    forward = ring_of("a", "b", "c")
    backward = ring_of("c", "b", "a")
    assert [forward.get(k) for k in KEYS] == [backward.get(k) for k in KEYS]


def test_bytes_and_str_keys_are_the_same_key():
    ring = ring_of("a", "b", "c")
    assert ring.get("user:1") == ring.get(b"user:1")


def test_non_string_keys_are_stringified():
    ring = ring_of("a", "b", "c")
    assert ring.get(42) == ring.get("42")


def test_get_many_matches_get_one_at_a_time():
    ring = ring_of("a", "b", "c")
    assert ring.get_many(KEYS[:100]) == {k: ring.get(k) for k in KEYS[:100]}


# ------------------------------------------------------------------- balance


def test_a_single_node_owns_every_key():
    ring = ring_of("only")
    assert {ring.get(k) for k in KEYS} == {"only"}


def test_all_nodes_receive_keys():
    ring = ring_of("a", "b", "c", "d")
    assert all(count > 0 for count in ring.distribution(KEYS).values())


def test_distribution_is_reasonably_even():
    ring = ring_of("a", "b", "c", "d")
    assert ring.imbalance(KEYS) < 1.35


def test_more_virtual_nodes_even_out_the_split():
    coarse = ring_of("a", "b", "c", "d", replicas=1)
    fine = ring_of("a", "b", "c", "d", replicas=500)
    assert fine.imbalance(KEYS) < coarse.imbalance(KEYS)


def test_weights_scale_a_node_share():
    ring = HashRing({"small": 1, "big": 3})
    counts = ring.distribution(KEYS)
    ratio = counts["big"] / counts["small"]
    assert 2.4 < ratio < 3.7


def test_distribution_lists_every_node_including_empty_ones():
    ring = ring_of("a", "b")
    assert set(ring.distribution([]).keys()) == {"a", "b"}
    assert ring.distribution([]) == {"a": 0, "b": 0}


def test_imbalance_of_no_keys_is_one():
    assert ring_of("a", "b").imbalance([]) == 1.0


# ----------------------------------------------------------- remapping cost


def test_adding_a_node_moves_only_its_share_of_keys():
    before = ring_of("a", "b", "c", "d")
    after = ring_of("a", "b", "c", "d", "e")
    fraction = len(moved_keys(before, after, KEYS)) / len(KEYS)
    assert 0.13 < fraction < 0.27  # ideally 1/5


def test_keys_moved_by_adding_a_node_all_land_on_it():
    before = ring_of("a", "b", "c")
    after = ring_of("a", "b", "c", "d")
    assert {after.get(k) for k in moved_keys(before, after, KEYS)} == {"d"}


def test_removing_a_node_moves_only_its_keys():
    before = ring_of("a", "b", "c", "d")
    after = ring_of("a", "b", "c")
    moved = moved_keys(before, after, KEYS)
    assert {before.get(k) for k in moved} == {"d"}
    assert len(moved) / len(KEYS) < 0.4


def test_removing_then_re_adding_a_node_restores_every_key():
    ring = ring_of("a", "b", "c")
    baseline = [ring.get(k) for k in KEYS]
    ring.remove_node("b")
    ring.add_node("b")
    assert [ring.get(k) for k in KEYS] == baseline


def test_moved_keys_is_empty_for_identical_rings():
    assert moved_keys(ring_of("a", "b"), ring_of("a", "b"), KEYS) == []


# ----------------------------------------------------------------- replicas


def test_replicas_are_distinct_nodes_starting_with_the_owner():
    ring = ring_of("a", "b", "c", "d")
    for key in KEYS[:200]:
        picked = ring.replicas_for(key, 3)
        assert picked[0] == ring.get(key)
        assert len(set(picked)) == 3


def test_replicas_are_stable_across_rings():
    assert ring_of("a", "b", "c").replicas_for("k", 3) == ring_of(
        "a", "b", "c"
    ).replicas_for("k", 3)


def test_replicas_never_return_more_nodes_than_exist():
    ring = ring_of("a", "b")
    picked = ring.replicas_for("key", 5)
    assert sorted(picked) == ["a", "b"]


def test_replicas_rotate_with_the_key():
    ring = ring_of("a", "b", "c", "d", "e")
    orders = {tuple(ring.replicas_for(k, 3)) for k in KEYS}
    assert len(orders) > 1


def test_replicas_rejects_a_bad_count():
    ring = ring_of("a", "b")
    with pytest.raises(ValueError):
        ring.replicas_for("k", 0)
    with pytest.raises(TypeError):
        ring.replicas_for("k", 1.5)


# ----------------------------------------------------------- ring structure


def test_len_contains_and_iter_describe_the_nodes():
    ring = ring_of("b", "a")
    assert len(ring) == 2
    assert "a" in ring and "z" not in ring
    assert list(ring) == ["a", "b"]
    assert ring.nodes() == ["a", "b"]


def test_vnode_count_matches_replicas_times_weight():
    ring = HashRing({"a": 1, "b": 2}, replicas=10)
    assert ring.vnode_count == 30
    assert len(ring.points) == 30
    assert ring.points == tuple(sorted(ring.points))


def test_default_replicas_is_used():
    assert ring_of("a").replicas == DEFAULT_REPLICAS


def test_add_node_returns_the_point_count():
    ring = ring_of()
    assert ring.add_node("a", 2) == 2 * DEFAULT_REPLICAS


def test_repr_mentions_nodes_and_points():
    text = repr(ring_of("a", "b"))
    assert "nodes=2" in text and "points=" in text


def test_weights_are_reported():
    ring = HashRing({"a": 1, "b": 2.5})
    assert ring.weights() == {"a": 1.0, "b": 2.5}
    assert ring.weight_of("b") == 2.5
    with pytest.raises(KeyError):
        ring.weight_of("zzz")


def test_small_weights_still_get_one_virtual_node():
    ring = HashRing({"tiny": 0.001}, replicas=10)
    assert ring.vnode_count == 1


def test_set_weight_rebalances_and_moves_keys():
    ring = ring_of("a", "b", "c")
    before = {k: ring.get(k) for k in KEYS}
    ring.set_weight("a", 3)
    assert ring.weight_of("a") == 3
    after = {k: ring.get(k) for k in KEYS}
    assert sum(1 for k in KEYS if before[k] != after[k]) > 0
    assert ring.distribution(KEYS)["a"] > ring.distribution(KEYS)["c"]


# ------------------------------------------------------------ add / remove


def test_removing_a_node_takes_its_points_with_it():
    ring = ring_of("a", "b")
    assert ring.remove_node("b") == DEFAULT_REPLICAS
    assert list(ring) == ["a"]
    assert ring.vnode_count == DEFAULT_REPLICAS


def test_removing_an_unknown_node_raises():
    ring = ring_of("a")
    with pytest.raises(KeyError):
        ring.remove_node("b")
    assert ring.discard_node("b") is False
    assert ring.discard_node("a") is True


def test_adding_a_duplicate_node_raises():
    ring = ring_of("a")
    with pytest.raises(ValueError):
        ring.add_node("a")


def test_emptying_the_ring_makes_lookups_raise():
    ring = ring_of("a", "b")
    ring.remove_node("a")
    ring.remove_node("b")
    assert len(ring) == 0 and ring.vnode_count == 0
    with pytest.raises(EmptyRingError):
        ring.get("k")
    with pytest.raises(EmptyRingError):
        ring.replicas_for("k", 1)
    assert ring.distribution([]) == {}
    assert ring.imbalance([]) == 1.0


def test_a_fresh_ring_has_no_nodes():
    ring = HashRing()
    assert len(ring) == 0 and list(ring) == []


# --------------------------------------------------------------- validation


def test_replicas_are_validated():
    with pytest.raises(ValueError):
        HashRing(["a"], replicas=0)
    with pytest.raises(TypeError):
        HashRing(["a"], replicas="many")


def test_node_names_are_validated():
    ring = ring_of()
    with pytest.raises(TypeError):
        ring.add_node(7)
    with pytest.raises(ValueError):
        ring.add_node("")
    with pytest.raises(ValueError):
        ring.add_node("bad\x00name")


def test_weights_are_validated():
    ring = ring_of()
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            ring.add_node("a", bad)
    with pytest.raises(TypeError):
        ring.add_node("a", "heavy")
    with pytest.raises(TypeError):
        ring.add_node("a", True)


def test_node_tuples_must_be_pairs():
    with pytest.raises(ValueError):
        HashRing([("a", 1, 2)])


def test_a_plain_list_of_tuples_is_accepted():
    ring = HashRing([("a", 1), ("b", 2)], replicas=10)
    assert ring.weights() == {"a": 1.0, "b": 2.0}
    assert ring.vnode_count == 30


# ---------------------------------------------------------- custom hashing


def test_a_custom_hash_function_is_used():
    ring = HashRing(["a", "b"], hash_fn=lambda data: len(data) % 7)
    assert ring.get("x") in {"a", "b"}


def test_colliding_virtual_nodes_still_own_keys():
    # Every virtual node lands on the same point: the ring must not lose
    # nodes or crash, and must keep answering deterministically.
    flat = lambda data: 0  # noqa: E731
    ring = HashRing(["a", "b", "c"], replicas=3, hash_fn=flat)
    assert ring.vnode_count == 9
    assert ring.get("anything") == "a"
    assert ring.replicas_for("anything", 3) == ["a", "b", "c"]

    ring.remove_node("a")
    assert ring.get("anything") == "b"
    assert ring.vnode_count == 6


def test_removing_a_colliding_node_keeps_the_others():
    ring = HashRing(["a", "b"], replicas=2, hash_fn=lambda data: 0)
    ring.remove_node("b")
    assert ring.get("k") == "a"
    assert ring.vnode_count == 2


# ------------------------------------------------------------- randomised


def test_random_rings_agree_with_a_brute_force_scan():
    """Look up each key by walking the sorted points, not by bisect."""
    rng = random.Random(20261218)
    for _ in range(20):
        names = ["n%d" % i for i in range(rng.randint(1, 6))]
        ring = HashRing(names, replicas=rng.choice([1, 4, 50]))
        points = list(ring.points)
        for key in (rng.randrange(10**6) for _ in range(30)):
            hashed = default_hash(str(key).encode("utf-8"))
            point = next((p for p in points if p >= hashed), points[0])
            expected = [n for n in names if point in ring._node_points[n]]
            assert ring.get(key) in expected

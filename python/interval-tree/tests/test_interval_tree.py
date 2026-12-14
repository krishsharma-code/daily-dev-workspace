"""Tests for interval_tree: half-open semantics, queries, merges and gaps."""

from datetime import date, datetime, timedelta

import pytest

from interval_tree import (
    Interval,
    IntervalTree,
    covered_length,
    find_gaps,
    merge_intervals,
)


def pairs(intervals):
    """Boundaries only, for readable assertions."""
    return [(iv.start, iv.end) for iv in intervals]


# --------------------------------------------------------------- Interval


def test_interval_rejects_empty_and_backwards_ranges():
    with pytest.raises(ValueError):
        Interval(5, 5)
    with pytest.raises(ValueError):
        Interval(9, 4)


def test_interval_duration_and_tuple():
    iv = Interval(9, 12, "standup")
    assert iv.duration == 3
    assert iv.as_tuple() == (9, 12)
    assert iv.payload == "standup"


def test_touching_intervals_do_not_overlap():
    assert not Interval(9, 10).overlaps(Interval(10, 11))
    assert Interval(9, 11).overlaps(Interval(10, 12))


def test_contains_point_is_half_open():
    iv = Interval(9, 10)
    assert iv.contains_point(9)
    assert not iv.contains_point(10)


def test_contains_interval():
    outer = Interval(9, 18)
    assert outer.contains(Interval(9, 18))
    assert outer.contains(Interval(12, 13))
    assert not outer.contains(Interval(8, 12))


def test_intersection_returns_shared_range_or_none():
    assert Interval(9, 12).intersection(Interval(11, 14)) == Interval(11, 12)
    assert Interval(9, 12).intersection(Interval(12, 14)) is None
    assert Interval(9, 12).intersection(Interval(20, 22)) is None


def test_clip_keeps_payload_and_drops_misses():
    iv = Interval(9, 18, "room-a")
    assert iv.clip(12, 20) == Interval(12, 18, "room-a")
    assert iv.clip(20, 22) is None


def test_interval_hash_ignores_unhashable_payload():
    # Boundaries identify the range, so an unhashable payload never blocks use in a set.
    assert hash(Interval(1, 2, {"a": 1})) == hash(Interval(1, 2, {"a": 2}))
    assert len({Interval(1, 2), Interval(1, 2)}) == 1


# ------------------------------------------------------------------ adding


def test_add_accepts_interval_pair_and_three_values():
    tree = IntervalTree()
    tree.add(Interval(1, 3, "a"))
    tree.add(4, 6, "b")
    tree.add((8, 9))
    assert pairs(tree) == [(1, 3), (4, 6), (8, 9)]
    assert len(tree) == 3
    assert tree.to_list()[2].payload is None


def test_extend_and_sorted_iteration():
    tree = IntervalTree([(5, 7), (1, 2), (3, 4)])
    assert pairs(tree) == [(1, 2), (3, 4), (5, 7)]
    assert pairs(list(tree)) == [(1, 2), (3, 4), (5, 7)]


def test_constructor_without_intervals_is_empty():
    tree = IntervalTree()
    assert len(tree) == 0
    assert not tree
    assert tree.overlapping(0, 10) == []
    assert tree.gaps(0, 10) == [Interval(0, 10)]


def test_equal_starts_are_ordered_by_end():
    tree = IntervalTree([(5, 9), (5, 7), (5, 8)])
    assert pairs(tree) == [(5, 7), (5, 8), (5, 9)]


def test_duplicates_are_all_kept():
    tree = IntervalTree([(1, 2, "x"), (1, 2, "y")])
    assert len(tree) == 2
    assert [iv.payload for iv in tree.overlapping(1, 2)] == ["x", "y"]


def test_add_returns_the_stored_interval():
    tree = IntervalTree()
    assert tree.add(1, 2, "p") == Interval(1, 2, "p")


# ----------------------------------------------------------------- queries


def test_overlapping_skips_touching_neighbours():
    tree = IntervalTree([(9, 10), (10, 11), (11, 12)])
    assert pairs(tree.overlapping(10, 11)) == [(10, 11)]
    assert pairs(tree.overlapping(9, 11)) == [(9, 10), (10, 11)]


def test_overlapping_single_argument_is_a_stabbing_query():
    tree = IntervalTree([(9, 12, "a"), (12, 14, "b")])
    assert [iv.payload for iv in tree.overlapping(11)] == ["a"]
    assert [iv.payload for iv in tree.overlapping(12)] == ["b"]
    assert tree.overlapping(9) == tree.at(9)


def test_overlapping_accepts_an_interval():
    tree = IntervalTree([(1, 5), (6, 9)])
    assert pairs(tree.overlapping(Interval(4, 7))) == [(1, 5), (6, 9)]


def test_query_outside_everything_is_empty():
    tree = IntervalTree([(10, 12)])
    assert tree.overlapping(0, 5) == []
    assert tree.overlapping(12, 20) == []
    assert tree.at(12) == []


def test_query_returns_sorted_results_with_contained_intervals():
    tree = IntervalTree([(1, 100), (2, 3), (4, 5), (6, 7)])
    assert pairs(tree.overlapping(2, 7)) == [(1, 100), (2, 3), (4, 5), (6, 7)]


def test_enclosing_only_returns_outer_intervals():
    tree = IntervalTree([(1, 100), (2, 3), (4, 50)])
    assert pairs(tree.enclosing(4, 10)) == [(1, 100), (4, 50)]
    assert pairs(tree.enclosing(4, 4)) == [(1, 100), (4, 50)]


def test_contains_protocol_is_point_membership():
    tree = IntervalTree([(9, 10)])
    assert 9 in tree
    assert 10 not in tree
    assert 20 not in tree


def test_bounds_and_empty_bounds():
    tree = IntervalTree([(9, 10), (14, 18), (11, 12)])
    assert tree.bounds() == (9, 18)
    with pytest.raises(ValueError):
        IntervalTree().bounds()


def test_query_rejects_empty_window():
    tree = IntervalTree([(1, 2)])
    with pytest.raises(ValueError):
        tree.overlapping(5, 5)


def test_repr_lists_intervals():
    assert repr(IntervalTree([(1, 2)])) == "IntervalTree([Interval(start=1, end=2, payload=None)])"


# ---------------------------------------------------------------- mutation


def test_remove_by_boundaries_returns_count():
    tree = IntervalTree([(1, 2), (1, 2), (3, 4)])
    assert tree.remove(1, 2) == 2
    assert pairs(tree) == [(3, 4)]
    assert tree.remove(9, 10) == 0


def test_remove_by_interval_matches_payload():
    tree = IntervalTree([(1, 2, "x"), (1, 2, "y")])
    assert tree.remove(Interval(1, 2, "x")) == 1
    assert [iv.payload for iv in tree] == ["y"]


def test_remove_can_filter_by_payload():
    tree = IntervalTree([(1, 2, "x"), (1, 2, "y")])
    assert tree.remove(1, 2, "y") == 1
    assert [iv.payload for iv in tree] == ["x"]


def test_discard_reports_whether_anything_went():
    tree = IntervalTree([(1, 2)])
    assert tree.discard(1, 2) is True
    assert tree.discard(1, 2) is False


def test_queries_stay_correct_after_mutation():
    tree = IntervalTree([(1, 5), (10, 15)])
    assert pairs(tree.overlapping(0, 20)) == [(1, 5), (10, 15)]
    tree.add(6, 7)
    tree.remove(1, 5)
    assert pairs(tree.overlapping(0, 20)) == [(6, 7), (10, 15)]
    assert pairs(tree.gaps(0, 20)) == [(0, 6), (7, 10), (15, 20)]


def test_clear_empties_the_tree():
    tree = IntervalTree([(1, 2)])
    tree.clear()
    assert len(tree) == 0
    assert tree.overlapping(0, 10) == []


# ------------------------------------------------------------ merge and gaps


def test_merge_intervals_collapses_overlaps():
    assert pairs(merge_intervals([(1, 5), (3, 8), (10, 12)])) == [(1, 8), (10, 12)]


def test_merge_intervals_can_join_touching_ranges():
    assert pairs(merge_intervals([(1, 3), (3, 5)], touching=True)) == [(1, 5)]
    assert pairs(merge_intervals([(1, 3), (3, 5)])) == [(1, 3), (3, 5)]


def test_merge_intervals_swallows_nested_ranges():
    assert pairs(merge_intervals([(1, 100), (10, 20)])) == [(1, 100)]


def test_tree_merge_overlaps_drops_payloads():
    tree = IntervalTree([(1, 4, "a"), (3, 6, "b")])
    merged = tree.merge_overlaps()
    assert pairs(merged) == [(1, 6)]
    assert merged[0].payload is None


def test_gaps_between_and_around_intervals():
    assert pairs(find_gaps([(2, 4), (6, 8)], 0, 10)) == [(0, 2), (4, 6), (8, 10)]


def test_gaps_handles_overlapping_and_out_of_window_intervals():
    assert pairs(find_gaps([(0, 5), (3, 7), (-4, 1), (20, 30)], 0, 10)) == [(7, 10)]


def test_gaps_of_a_fully_covered_window_is_empty():
    assert find_gaps([(0, 10)], 0, 10) == []


def test_gaps_with_no_intervals_is_the_whole_window():
    assert find_gaps([], 3, 5) == [Interval(3, 5)]


def test_gaps_rejects_empty_window():
    with pytest.raises(ValueError):
        find_gaps([], 5, 5)


def test_covered_length_counts_overlaps_once():
    assert covered_length([(1, 5), (3, 7)]) == 6
    assert covered_length([(1, 5), (5, 7)]) == 6
    assert covered_length([(1, 5)], 3, 100) == 2


def test_tree_covered_length_with_and_without_window():
    tree = IntervalTree([(1, 5), (3, 7), (10, 12)])
    assert tree.covered_length() == 8
    assert tree.covered_length(0, 6) == 5


def test_covered_length_of_empty_input_is_zero():
    assert covered_length([]) == 0


# --------------------------------------------------------------- other types


def test_datetime_intervals_behave_like_numbers():
    day = date(2026, 12, 14)
    tree = IntervalTree(
        [
            (day, day + timedelta(days=3), "sprint"),
            (day + timedelta(days=5), day + timedelta(days=9), "next"),
        ]
    )
    hits = tree.overlapping(day + timedelta(days=2), day + timedelta(days=6))
    assert [iv.payload for iv in hits] == ["sprint", "next"]
    assert pairs(tree.gaps(day, day + timedelta(days=12))) == [
        (day + timedelta(days=3), day + timedelta(days=5)),
        (day + timedelta(days=9), day + timedelta(days=12)),
    ]


def test_datetime_durations_are_timedeltas():
    start = datetime(2026, 12, 14, 9, 0)
    tree = IntervalTree([(start, start + timedelta(hours=2))])
    assert tree.covered_length() == timedelta(hours=2)
    assert tree.gaps(start, start + timedelta(hours=3)) == [
        Interval(start + timedelta(hours=2), start + timedelta(hours=3))
    ]


def test_strings_work_as_boundaries():
    tree = IntervalTree([("a", "c"), ("m", "p")])
    assert pairs(tree.overlapping("b", "n")) == [("a", "c"), ("m", "p")]


def test_float_boundaries():
    tree = IntervalTree([(0.0, 0.5), (0.5, 1.0)])
    assert len(tree.overlapping(0.25, 0.75)) == 2
    assert tree.covered_length() == 1.0


# ------------------------------------------------------------ random oracle


def brute_overlaps(items, qs, qe):
    return sorted(
        [(s, e) for s, e in items if s < qe and qs < e],
    )


def test_random_trees_match_brute_force():
    import random

    rng = random.Random(20261214)
    for _ in range(40):
        raw = []
        for _ in range(rng.randint(0, 30)):
            s = rng.randint(0, 40)
            raw.append((s, s + rng.randint(1, 6)))
        tree = IntervalTree(raw)
        for _ in range(25):
            qs = rng.randint(-2, 44)
            qe = qs + rng.randint(1, 8)
            expected = brute_overlaps(raw, qs, qe)
            assert pairs(tree.overlapping(qs, qe)) == expected
            for point in range(qs, qe + 1):
                expected_at = sorted([(s, e) for s, e in raw if s <= point < e])
                assert pairs(tree.at(point)) == expected_at

# interval-tree

An interval index for the question every booking system, shift planner and
report builder ends up asking: **what overlaps this range?** Answers in
`O(log n + k)` — logarithmic search plus the k hits — instead of scanning every
stored range. Pure standard library.

```python
from datetime import datetime
from interval_tree import Interval, IntervalTree

tree = IntervalTree([(9, 11, "aurora"), (13, 14, "basalt"), (16, 17, "coral")])

tree.overlapping(10, 13)      # [Interval(9, 11, 'aurora')]
tree.at(14)                   # []            — 14:00 is exactly when basalt ends
tree.gaps(9, 18)              # [11-13, 14-16, 17-18]
tree.covered_length()         # 4             — overlaps counted once
```

## Half-open, always

Every interval is `[start, end)`: the start is inside, the end is not. That is
the convention Python slicing, `datetime` ranges and calendar APIs already use,
and it means back-to-back bookings — `[9, 11)` and `[11, 13)` — do **not**
overlap. Ask for `overlapping(10, 11)` and you get exactly the first one; ask
for `overlapping(9, 11)` and you get both, because the second is touched at its
start only.

`Interval(5, 5)` raises: an empty range can never be usefully stored, and
silently keeping one is how off-by-one bugs get born.

## API

| Name | Purpose |
| --- | --- |
| `Interval(start, end, payload=None)` | One half-open range; validates `start < end`. |
| `IntervalTree(intervals=None)` | Build from `Interval` objects or `(start, end)` / `(start, end, payload)` tuples. |
| `tree.add(start, end, payload=None)` | Insert one; also accepts an `Interval`. Returns the stored interval. |
| `tree.extend(intervals)` | Insert many. |
| `tree.overlapping(start, end)` | Intervals sharing any point with the query. One argument = stabbing query. Accepts an `Interval` too. |
| `tree.at(point)` | Intervals where `start <= point < end`. |
| `tree.enclosing(start, end)` | Intervals that fully contain the query — the outer bookings. |
| `tree.gaps(start, end)` | The uncovered stretches inside a window: free slots. |
| `tree.covered_length(start=None, end=None)` | Covered measure, overlaps counted once. |
| `tree.merge_overlaps(touching=False)` | This tree as sorted, disjoint ranges. |
| `tree.remove(start, end, payload=...)` | Remove matches, returns the count. `discard` returns a bool. |
| `tree.bounds()` | `(earliest start, latest end)`; raises when empty. |
| `tree.to_list()` / `len(tree)` / `iter(tree)` / `point in tree` | Sorted view, size, iteration, point membership. |
| `merge_intervals(intervals, touching=False)` | Union of a plain list of ranges. |
| `find_gaps(intervals, start, end)` | Free stretches in a window, without building a tree. |
| `covered_length(intervals, start=None, end=None)` | One-shot covered measure. |

`Interval` also carries `duration`, `overlaps`, `contains_point`, `contains`,
`intersection`, `clip` and `as_tuple`.

Results come back sorted by start, then end, so a caller can print a schedule
directly. Duplicate ranges are all kept — two bookings of the same slot are two
bookings, and `remove` tells you how many it dropped.

## Any comparable type

`int`, `float`, `Decimal`, `datetime`, `date` and even `str` work as boundaries,
because nothing but `<`, `<=` and `-` is ever used:

```python
from datetime import date, timedelta

day = date(2026, 12, 14)
tree = IntervalTree([(day, day + timedelta(days=3), "sprint")])
tree.covered_length()          # timedelta(days=3)
tree.gaps(day, day + timedelta(days=5))
```

All intervals in one tree must share a type that compares with itself; mixing
`int` and `str` raises the usual `TypeError` from the comparison.

Payloads are carried untouched and never compared during a query, so a dict or
a dataclass record is fine. `Interval` hashes on its boundaries alone, so an
unhashable payload never stops you using intervals in a set.

## How it works

Intervals are kept in a list sorted by `(start, end)`, with a parallel list of
starts for `bisect`, and a segment tree over the maximum `end` in each block.
A query finds the last interval that could start before the range ends, then
walks the segment tree skipping any block whose highest `end` cannot reach the
query start. Nothing is rebalanced and nothing is rebuilt per query: the
segment tree is marked stale on insert or removal and rebuilt in one pass the
next time it is needed, so bulk construction is a single linear pass.

## Running

```bash
cd python/interval-tree
python example.py        # booking conflicts, free slots, per-room busy time
python -m pytest         # 47 tests
```

The suite covers the half-open boundaries, nested and duplicate intervals,
mutation followed by queries, gaps and merges, `date`/`datetime`/`str`/`float`
boundaries, and a seeded randomised check of 40 trees against a brute-force
scan of the same data.

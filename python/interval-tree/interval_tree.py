"""Interval index: answer "what overlaps this range?" in O(log n + k).

Every interval is half-open, ``[start, end)`` — the same convention as Python
slicing, ``datetime`` ranges and most booking systems, so two intervals that
merely touch (``[9, 10)`` and ``[10, 11)``) do not overlap.

    from interval_tree import IntervalTree
    tree = IntervalTree([(9, 11, "standup"), (13, 14, "lunch")])
    tree.overlapping(10, 13)   # [Interval(9, 11, 'standup')]
    tree.gaps(9, 17)           # [Interval(11, 13), Interval(14, 17)]

Standard library only. Start and end may be any mutually comparable type:
``int``, ``float``, ``Decimal``, ``datetime``, ``date``, even strings.

Implementation: intervals are kept sorted by ``(start, end)`` and queries walk a
segment tree of the maximum ``end`` in each range, so a query skips every block
of intervals that finish before the query starts instead of scanning them. The
index rebuilds lazily, so bulk construction costs one pass.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, List, Optional, Tuple

__all__ = [
    "Interval",
    "IntervalTree",
    "merge_intervals",
    "find_gaps",
    "covered_length",
]

_MISSING = object()


def _key(interval: "Interval") -> Tuple[Any, Any]:
    """Sort key for intervals: start, then end. Payload is never compared."""
    return (interval.start, interval.end)


@dataclass(frozen=True)
class Interval:
    """A half-open range ``[start, end)`` with an optional payload.

    ``payload`` is carried around untouched — an id, a name, the original
    record. It is ignored for ordering, equality only applies to the payload
    when you ask for it, and it is never compared during a query.
    """

    start: Any
    end: Any
    payload: Any = None

    def __post_init__(self) -> None:
        if not self.start < self.end:
            raise ValueError(
                f"interval needs start < end, got [{self.start!r}, {self.end!r})"
            )

    def __hash__(self) -> int:
        # Payloads may be unhashable (dicts, lists); boundaries identify the range.
        return hash((self.start, self.end))

    @property
    def duration(self) -> Any:
        """``end - start``, in whatever unit the two values subtract to."""
        return self.end - self.start

    def overlaps(self, other: "Interval") -> bool:
        """True when the two half-open ranges share at least one point."""
        return self.start < other.end and other.start < self.end

    def contains_point(self, point: Any) -> bool:
        """True when ``start <= point < end``."""
        return self.start <= point < self.end

    def contains(self, other: "Interval") -> bool:
        """True when ``other`` fits entirely inside this interval."""
        return self.start <= other.start and other.end <= self.end

    def intersection(self, other: "Interval") -> Optional["Interval"]:
        """The shared range, or ``None`` when they only touch or are disjoint."""
        start = max(self.start, other.start)
        end = min(self.end, other.end)
        if start < end:
            return Interval(start, end)
        return None

    def clip(self, start: Any, end: Any) -> Optional["Interval"]:
        """This interval trimmed to ``[start, end)``, or ``None`` if it misses."""
        lo = max(self.start, start)
        hi = min(self.end, end)
        if lo < hi:
            return Interval(lo, hi, self.payload)
        return None

    def as_tuple(self) -> Tuple[Any, Any]:
        return (self.start, self.end)


def _coerce(
    start: Any, end: Any = None, payload: Any = None
) -> Interval:
    """Accept an ``Interval``, a ``(start, end)`` pair, or two values."""
    if isinstance(start, Interval):
        if end is not None or payload is not None:
            raise TypeError("pass an Interval on its own, or start/end/payload")
        return start
    if isinstance(start, tuple) and end is None and len(start) in (2, 3):
        if len(start) == 3:
            start, end, payload = start
        else:
            start, end = start
    if end is None:
        raise TypeError("need an Interval or a (start, end) pair")
    return Interval(start, end, payload)


class IntervalTree:
    """A mutable index of intervals supporting overlap and stabbing queries."""

    def __init__(self, intervals: Optional[Iterable[Any]] = None) -> None:
        self._items: List[Interval] = []
        self._keys: List[Tuple[Any, Any]] = []
        self._starts: List[Any] = []
        self._max_end: Optional[List[Any]] = None  # segment tree; None = stale
        self._size = 0
        if intervals is not None:
            self.extend(intervals)

    # ------------------------------------------------------------------ build

    def add(self, start: Any, end: Any = None, payload: Any = None) -> Interval:
        """Insert one interval; returns the stored ``Interval``."""
        interval = _coerce(start, end, payload)
        key = _key(interval)
        index = bisect_right(self._keys, key)
        self._keys.insert(index, key)
        self._items.insert(index, interval)
        self._starts.insert(index, interval.start)
        self._max_end = None
        return interval

    def extend(self, intervals: Iterable[Any]) -> None:
        """Insert many intervals. Accepts ``Interval`` objects or pairs."""
        for item in intervals:
            self.add(item)

    def remove(self, start: Any, end: Any = None, payload: Any = _MISSING) -> int:
        """Remove every interval matching the boundaries (and payload, if given).

        Returns how many were removed; removing something absent is not an
        error, so callers can stay idempotent. When an ``Interval`` is passed
        its payload is matched too, unless a payload is given explicitly.
        """
        if isinstance(start, Interval):
            if end is not None:
                raise TypeError("pass an Interval on its own, or start/end")
            target = start
            if payload is _MISSING:
                payload = target.payload
        else:
            target = _coerce(start, end)
        matches = [
            i
            for i, item in enumerate(self._items)
            if item.start == target.start
            and item.end == target.end
            and (payload is _MISSING or item.payload == payload)
        ]
        for i in reversed(matches):
            del self._items[i]
            del self._keys[i]
            del self._starts[i]
        if matches:
            self._max_end = None
        return len(matches)

    def discard(self, start: Any, end: Any = None, payload: Any = _MISSING) -> bool:
        """Remove one matching interval; ``True`` if anything was removed."""
        return self.remove(start, end, payload) > 0

    def clear(self) -> None:
        self._items.clear()
        self._keys.clear()
        self._starts.clear()
        self._max_end = None
        self._size = 0

    # ------------------------------------------------------------------ query

    def _ensure(self) -> None:
        if self._max_end is not None:
            return
        n = len(self._items)
        size = 1
        while size < n:
            size <<= 1
        tree: List[Any] = [None] * (2 * size)
        for i, interval in enumerate(self._items):
            tree[size + i] = interval.end
        for node in range(size - 1, 0, -1):
            left, right = tree[2 * node], tree[2 * node + 1]
            if left is None:
                tree[node] = right
            elif right is None:
                tree[node] = left
            else:
                tree[node] = left if left >= right else right
        self._size = size
        self._max_end = tree

    def _collect(self, limit: int, threshold: Any) -> List[Interval]:
        """Intervals among the first ``limit`` whose end is greater than ``threshold``.

        Leaves are visited in index order, so the result is already sorted.
        """
        self._ensure()
        if limit <= 0:
            return []
        tree = self._max_end
        size = self._size
        out: List[Interval] = []
        stack = [(1, 0, size)]
        while stack:
            node, lo, hi = stack.pop()
            if lo >= limit:
                continue
            highest = tree[node]
            if highest is None or not highest > threshold:
                continue
            if hi - lo == 1:
                out.append(self._items[lo])
                continue
            mid = (lo + hi) // 2
            stack.append((2 * node + 1, mid, hi))
            stack.append((2 * node, lo, mid))
        return out

    def overlapping(self, start: Any, end: Any = None) -> List[Interval]:
        """Every interval sharing at least one point with ``[start, end)``.

        With a single argument this is a stabbing query: ``tree.overlapping(10)``
        returns the intervals containing the point 10. Results are sorted by
        start, then end.
        """
        if isinstance(start, Interval):
            if end is not None:
                raise TypeError("pass an Interval on its own, or start/end")
            start, end = start.start, start.end
        if end is None:
            return self.at(start)
        if not start < end:
            raise ValueError(f"query needs start < end, got [{start!r}, {end!r})")
        return self._collect(bisect_left(self._starts, end), start)

    def at(self, point: Any) -> List[Interval]:
        """Intervals where ``start <= point < end`` — a point/stabbing query."""
        return self._collect(bisect_right(self._starts, point), point)

    def enclosing(self, start: Any, end: Any = None) -> List[Interval]:
        """Intervals that fully contain ``[start, end)`` — the outer bookings."""
        if isinstance(start, Interval):
            if end is not None:
                raise TypeError("pass an Interval on its own, or start/end")
            start, end = start.start, start.end
        if end is None:
            end = start
        candidates = self._items[: bisect_right(self._starts, start)]
        return [iv for iv in candidates if iv.end >= end]

    def merge_overlaps(self, *, touching: bool = False) -> List[Interval]:
        """This tree's intervals as a sorted list of disjoint ranges."""
        return merge_intervals(self._items, touching=touching)

    def gaps(self, start: Any, end: Any) -> List[Interval]:
        """The uncovered stretches inside ``[start, end)`` — free slots."""
        return find_gaps(self._items, start, end)

    def covered_length(self, start: Any = None, end: Any = None) -> Any:
        """Total covered measure, counting overlaps once.

        With no window this is the measure of the union of everything; with
        ``start``/``end`` it is the covered measure inside that window.
        """
        if start is None or end is None:
            merged = self.merge_overlaps()
        else:
            merged = _clip_merge(self._items, start, end)
        return sum((iv.duration for iv in merged), _zero_like(merged))

    def bounds(self) -> Tuple[Any, Any]:
        """``(earliest start, latest end)`` across the tree; raises when empty."""
        if not self._items:
            raise ValueError("empty interval tree has no bounds")
        return (self._items[0].start, max(iv.end for iv in self._items))

    def to_list(self) -> List[Interval]:
        """A copy of the stored intervals, sorted."""
        return list(self._items)

    # ------------------------------------------------------------- protocols

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def __iter__(self) -> Iterator[Interval]:
        return iter(list(self._items))

    def __contains__(self, point: Any) -> bool:
        """Point membership: ``10 in tree`` asks whether any interval covers 10."""
        return bool(self.at(point))

    def __repr__(self) -> str:
        return f"IntervalTree({self._items!r})"


def _zero_like(merged: List[Interval]) -> Any:
    """A zero of the right type for summing durations."""
    if merged:
        duration = merged[0].duration
        if isinstance(duration, (int, float)):
            return 0
        try:
            return duration - duration
        except TypeError:  # pragma: no cover - exotic types
            return 0
    return 0


def _clip_merge(intervals: List[Interval], start: Any, end: Any) -> List[Interval]:
    clipped = []
    for iv in intervals:
        piece = iv.clip(start, end)
        if piece is not None:
            clipped.append(piece)
    return merge_intervals(clipped)


def merge_intervals(
    intervals: Iterable[Any], *, touching: bool = False
) -> List[Interval]:
    """Union of intervals as a sorted list of disjoint ranges.

    Overlaps collapse; with ``touching=True`` adjacent ranges (``[9, 10)`` and
    ``[10, 11)``) collapse too. Payloads are dropped, because a merged range no
    longer belongs to a single record.
    """
    items = sorted((_coerce(iv) for iv in intervals), key=_key)
    merged: List[Interval] = []
    for iv in items:
        if not merged:
            merged.append(Interval(iv.start, iv.end))
            continue
        last = merged[-1]
        joins = last.end >= iv.start if touching else last.end > iv.start
        if joins:
            if iv.end > last.end:
                merged[-1] = Interval(last.start, iv.end)
        else:
            merged.append(Interval(iv.start, iv.end))
    return merged


def find_gaps(intervals: Iterable[Any], start: Any, end: Any) -> List[Interval]:
    """Uncovered stretches of ``[start, end)`` given a pile of intervals."""
    if not start < end:
        raise ValueError(f"window needs start < end, got [{start!r}, {end!r})")
    gaps: List[Interval] = []
    cursor = start
    for iv in _clip_merge([_coerce(item) for item in intervals], start, end):
        if iv.start > cursor:
            gaps.append(Interval(cursor, iv.start))
        cursor = max(cursor, iv.end)
    if cursor < end:
        gaps.append(Interval(cursor, end))
    return gaps


def covered_length(intervals: Iterable[Any], start: Any = None, end: Any = None) -> Any:
    """Measure covered at least once — ``len`` of the union, not of the list."""
    items = [_coerce(iv) for iv in intervals]
    if start is None or end is None:
        merged = merge_intervals(items)
    else:
        merged = _clip_merge(items, start, end)
    return sum((iv.duration for iv in merged), _zero_like(merged))

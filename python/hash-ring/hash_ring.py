"""Consistent hashing: a ring of virtual nodes that survives membership changes.

A plain ``hash(key) % len(servers)`` re-shuffles nearly every key when a server
is added or removed. A consistent-hash ring instead places each server at many
points around a circle and sends a key to the first point clockwise from it.
Adding or removing one server then moves only the keys that land on that
server's points — roughly ``1/N`` of the traffic for an ``N``-server ring.

Each server is given ``replicas`` virtual points (160 by default) so its keys
are spread around the circle instead of sitting in one arc. ``weight`` scales
that count, which is how a larger machine is given a larger share.

The ring is deterministic: the default hasher is BLAKE2b, not Python's salted
``hash()``, so the same nodes and keys map the same way in every process and on
every machine. Standard library only.

    >>> ring = HashRing(["cache-a", "cache-b", "cache-c"])
    >>> ring.node_count, ring.point_count
    (3, 480)
    >>> ring.get_node("user:42")
    'cache-a'
    >>> ring.get_nodes("user:42", n=2)
    ('cache-a', 'cache-c')
    >>> ring.get_node("user:42") in ring
    True
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Callable

__all__ = [
    "DEFAULT_REPLICAS",
    "RING_BITS",
    "RING_SIZE",
    "HashRing",
    "HashRingError",
    "Rebalance",
    "default_hasher",
]

RING_BITS = 64
RING_SIZE = 1 << RING_BITS
_MASK = RING_SIZE - 1
DEFAULT_REPLICAS = 160

# Domain-separation prefixes, so a key can never be confused with a virtual
# node label even if the caller passes a string that looks like one.
_KEY_PREFIX = b"key\x00"
_NODE_PREFIX = b"node\x00"


class HashRingError(ValueError):
    """Raised for bad ring parameters, bad nodes, bad weights and bad keys."""


def default_hasher(data: bytes) -> int:
    """Hash bytes to a 64-bit integer with BLAKE2b.

    Unlike ``hash()`` this is not salted per process, so ring membership is
    reproducible across restarts and machines.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise HashRingError(f"hasher expects bytes, got {type(data).__name__}")
    return int.from_bytes(hashlib.blake2b(bytes(data), digest_size=8).digest(), "big")


@dataclass(frozen=True)
class Rebalance:
    """How a set of keys redistributed between two rings."""

    total: int
    moved: int
    gained: dict[str, int]
    lost: dict[str, int]

    @property
    def moved_fraction(self) -> float:
        """Share of keys whose node changed, in ``0.0..1.0``."""
        return self.moved / self.total if self.total else 0.0

    @property
    def moved_percent(self) -> float:
        """Share of keys whose node changed, in ``0.0..100.0``."""
        return self.moved_fraction * 100.0


class HashRing:
    """A consistent-hash ring of named nodes, each held by virtual points.

    ``nodes`` may be an iterable of names (every weight is 1) or a mapping of
    name to weight. ``replicas`` is the number of virtual points a weight-1
    node gets; ``hasher`` maps ``bytes`` to an ``int`` and defaults to a
    64-bit BLAKE2b digest.
    """

    def __init__(
        self,
        nodes: Iterable[str] | Mapping[str, float] = (),
        *,
        replicas: int = DEFAULT_REPLICAS,
        hasher: Callable[[bytes], int] = default_hasher,
    ) -> None:
        if isinstance(replicas, bool) or not isinstance(replicas, int):
            raise HashRingError(f"replicas must be an int, got {type(replicas).__name__}")
        if replicas < 1:
            raise HashRingError(f"replicas must be at least 1, got {replicas}")
        if not callable(hasher):
            raise HashRingError("hasher must be callable")

        self._replicas = replicas
        self._hasher = hasher
        self._weights: dict[str, float] = {}
        self._point_counts: dict[str, int] = {}
        self._points: list[tuple[int, str]] = []
        self._positions: list[int] = []
        self._owners: list[str] = []

        if isinstance(nodes, Mapping):
            for name, weight in nodes.items():
                self.add_node(name, weight=weight)
        else:
            for name in nodes:
                self.add_node(name)

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    @staticmethod
    def _check_node(node: object) -> str:
        if not isinstance(node, str):
            raise HashRingError(f"node must be a str, got {type(node).__name__}")
        if not node:
            raise HashRingError("node must be a non-empty str")
        return node

    @staticmethod
    def _check_weight(weight: object) -> float:
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise HashRingError(f"weight must be a number, got {type(weight).__name__}")
        value = float(weight)
        if not (value > 0.0) or value == float("inf"):
            raise HashRingError(f"weight must be a finite number greater than 0, got {weight!r}")
        return value

    @staticmethod
    def _check_key(key: object) -> bytes:
        if isinstance(key, str):
            return key.encode("utf-8")
        if isinstance(key, (bytes, bytearray, memoryview)):
            return bytes(key)
        raise HashRingError(f"key must be str or bytes, got {type(key).__name__}")

    def _point_position(self, node: str, index: int) -> int:
        label = _NODE_PREFIX + node.encode("utf-8") + b"#" + str(index).encode("ascii")
        value = self._hasher(label)
        if isinstance(value, bool) or not isinstance(value, int):
            raise HashRingError(f"hasher must return an int, got {type(value).__name__}")
        return value & _MASK

    def add_node(self, node: str, weight: float = 1.0) -> int:
        """Add a node and return how many virtual points it was given.

        Raises :class:`HashRingError` if the node already exists or the weight
        is not a finite number greater than 0.
        """
        name = self._check_node(node)
        value = self._check_weight(weight)
        if name in self._weights:
            raise HashRingError(f"node already in ring: {name!r}")

        count = max(1, round(self._replicas * value))
        points = [(self._point_position(name, i), name) for i in range(count)]
        points.sort()
        self._weights[name] = value
        self._point_counts[name] = count
        self._points = sorted(self._points + points)
        self._reindex()
        return count

    def remove_node(self, node: str) -> int:
        """Remove a node and return how many virtual points it held.

        Raises :class:`HashRingError` if the node is not in the ring.
        """
        name = self._check_node(node)
        if name not in self._weights:
            raise HashRingError(f"node not in ring: {name!r}")
        count = self._point_counts.pop(name)
        del self._weights[name]
        self._points = [point for point in self._points if point[1] != name]
        self._reindex()
        return count

    def _reindex(self) -> None:
        self._positions = [position for position, _ in self._points]
        self._owners = [owner for _, owner in self._points]

    # ------------------------------------------------------------------
    # inspection
    # ------------------------------------------------------------------
    @property
    def replicas(self) -> int:
        """Virtual points per weight-1 node."""
        return self._replicas

    @property
    def nodes(self) -> tuple[str, ...]:
        """Node names, sorted."""
        return tuple(sorted(self._weights))

    @property
    def node_count(self) -> int:
        """Number of nodes."""
        return len(self._weights)

    @property
    def point_count(self) -> int:
        """Total virtual points on the ring."""
        return len(self._points)

    @property
    def points(self) -> tuple[tuple[int, str], ...]:
        """Every ``(position, node)`` virtual point, clockwise from 0."""
        return tuple(self._points)

    def weight(self, node: str) -> float:
        """The weight a node was added with."""
        self._require(node)
        return self._weights[node]

    def point_count_for(self, node: str) -> int:
        """How many virtual points a node holds."""
        self._require(node)
        return self._point_counts[node]

    def share(self, node: str) -> float:
        """Fraction of the ring's virtual points a node owns.

        With enough replicas this tracks ``weight / sum(weights)``.
        """
        self._require(node)
        return self._point_counts[node] / len(self._points)

    def _require(self, node: str) -> None:
        name = self._check_node(node)
        if name not in self._weights:
            raise HashRingError(f"node not in ring: {name!r}")

    def __contains__(self, node: object) -> bool:
        return isinstance(node, str) and node in self._weights

    def __repr__(self) -> str:
        return (
            f"HashRing(nodes={list(self.nodes)!r}, replicas={self._replicas}, "
            f"points={len(self._points)})"
        )

    # ------------------------------------------------------------------
    # lookup
    # ------------------------------------------------------------------
    def hash_key(self, key: str | bytes) -> int:
        """The ring position a key hashes to."""
        value = self._hasher(_KEY_PREFIX + self._check_key(key))
        if isinstance(value, bool) or not isinstance(value, int):
            raise HashRingError(f"hasher must return an int, got {type(value).__name__}")
        return value & _MASK

    def get_node(self, key: str | bytes) -> str | None:
        """The node that owns ``key``, or ``None`` if the ring is empty."""
        if not self._positions:
            return None
        index = bisect_left(self._positions, self.hash_key(key))
        if index == len(self._positions):
            index = 0
        return self._owners[index]

    def get_nodes(self, key: str | bytes, n: int = 1) -> tuple[str, ...]:
        """The first ``n`` distinct nodes clockwise from ``key``.

        Useful for replication: the first is the primary, the rest are
        replicas. Returns every node, in preference order, if ``n`` exceeds
        the node count, and ``()`` on an empty ring.
        """
        if isinstance(n, bool) or not isinstance(n, int):
            raise HashRingError(f"n must be an int, got {type(n).__name__}")
        if n < 1:
            raise HashRingError(f"n must be at least 1, got {n}")
        if not self._positions:
            return ()

        index = bisect_left(self._positions, self.hash_key(key))
        if index == len(self._positions):
            index = 0
        chosen: list[str] = []
        seen: set[str] = set()
        total = len(self._positions)
        for step in range(total):
            owner = self._owners[(index + step) % total]
            if owner not in seen:
                seen.add(owner)
                chosen.append(owner)
                if len(chosen) == n:
                    break
        return tuple(chosen)

    def partition(self, keys: Iterable[str | bytes]) -> dict[str, list[str | bytes]]:
        """Group keys by owning node, preserving input order per node."""
        result: dict[str, list[str | bytes]] = {name: [] for name in self.nodes}
        for key in keys:
            owner = self.get_node(key)
            if owner is not None:
                result[owner].append(key)
        return result

    def load(self, keys: Iterable[str | bytes]) -> dict[str, int]:
        """Count keys per node; every node appears, even at zero."""
        counts = {name: 0 for name in self.nodes}
        for key in keys:
            owner = self.get_node(key)
            if owner is not None:
                counts[owner] += 1
        return counts

    # ------------------------------------------------------------------
    # change
    # ------------------------------------------------------------------
    def compare(self, other: "HashRing", keys: Iterable[str | bytes]) -> Rebalance:
        """Measure how ``keys`` would move from this ring to ``other``.

        Counts a key as moved when its owning node differs, and tallies where
        it went. Both rings are left untouched.
        """
        if not isinstance(other, HashRing):
            raise HashRingError(f"other must be a HashRing, got {type(other).__name__}")
        total = 0
        moved = 0
        gained: dict[str, int] = {}
        lost: dict[str, int] = {}
        for key in keys:
            before = self.get_node(key)
            after = other.get_node(key)
            total += 1
            if before != after:
                moved += 1
                if after is not None:
                    gained[after] = gained.get(after, 0) + 1
                if before is not None:
                    lost[before] = lost.get(before, 0) + 1
        return Rebalance(total=total, moved=moved, gained=gained, lost=lost)

    def copy(self) -> "HashRing":
        """An independent ring with the same nodes, weights and hasher."""
        clone: HashRing = HashRing(replicas=self._replicas, hasher=self._hasher)
        clone._weights = dict(self._weights)
        clone._point_counts = dict(self._point_counts)
        clone._points = list(self._points)
        clone._reindex()
        return clone

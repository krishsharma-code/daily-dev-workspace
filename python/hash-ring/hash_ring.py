"""Consistent hashing ring: map keys to nodes while moving as little as possible.

When you add or remove a node, a plain ``hash(key) % len(nodes)`` remaps almost
every key. A consistent hash ring remaps only the keys that belonged to the
changed node — roughly ``1/n`` of them — which is what makes it usable for cache
shards, sharded stores and sticky session routing.

    from hash_ring import HashRing

    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    ring.get("user:42")                 # 'cache-b'  (stable across runs)
    ring.replicas("user:42", 2)         # two distinct nodes, for redundancy
    ring.distribution(["k%d" % i for i in range(10_000)])

Each node is placed on a 64-bit ring many times (``replicas`` virtual nodes, so
150 by default) and a key belongs to the first node at or after its own hash,
wrapping around at the top. More virtual nodes means a smoother split of the
keyspace between unequal-sized nodes.

Standard library only. Hashing is BLAKE2b, not :func:`hash`, so the mapping is
identical in every process and every Python run — unlike ``hash()``, which is
randomised per interpreter for strings.
"""

from __future__ import annotations

from bisect import bisect_left
from hashlib import blake2b
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = ["HashRing", "EmptyRingError", "moved_keys", "default_hash"]

#: Virtual nodes placed on the ring per unit of weight.
DEFAULT_REPLICAS = 150

#: Separator between node name and virtual-node index. A NUL byte cannot appear
#: in a node name, so ``"a" # 11`` and ``"a1" # 1`` can never hash the same.
_SEP = b"\x00"


class EmptyRingError(LookupError):
    """Raised when a key is looked up on a ring that has no nodes."""


def default_hash(data: bytes) -> int:
    """Deterministic 64-bit hash of ``data``.

    BLAKE2b rather than :func:`hash`: ``hash("x")`` differs between processes,
    which would scatter the same key to a different node on every restart.
    """
    return int.from_bytes(blake2b(data, digest_size=8).digest(), "big")


def _as_bytes(value: Any) -> bytes:
    """Encode a node name or key. ``str``/``bytes`` pass through unchanged."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return str(value).encode("utf-8")


class HashRing:
    """A consistent hash ring over a set of named nodes.

    Args:
        nodes: Node names, or a mapping/iterable of ``(name, weight)`` pairs.
            A weight above 1 gives a node proportionally more of the keyspace.
        replicas: Virtual nodes per unit of weight. Higher is smoother and
            costs more memory (``replicas * total_weight`` ring points).
        hash_fn: ``bytes -> int``, for a different hash. Must be deterministic
            across processes or the ring is useless after a restart.

    Nodes are added in the order given, and a lookup that hits a hash collision
    resolves to the earliest-added virtual node at that point.
    """

    def __init__(
        self,
        nodes: Optional[Iterable[Any]] = None,
        *,
        replicas: int = DEFAULT_REPLICAS,
        hash_fn: Optional[Callable[[bytes], int]] = None,
    ) -> None:
        if isinstance(replicas, bool) or not isinstance(replicas, int):
            raise TypeError("replicas must be an int")
        if replicas < 1:
            raise ValueError("replicas must be at least 1")
        self._replicas = replicas
        self._hash = hash_fn or default_hash

        # Sorted ring points, one entry per virtual node (duplicates kept when
        # two virtual nodes collide). ``_owners`` maps a point to the nodes
        # sitting on it, earliest added first.
        self._points: List[int] = []
        self._owners: Dict[int, List[str]] = {}
        # Node name -> weights and the points its virtual nodes occupy.
        self._weights: Dict[str, float] = {}
        self._node_points: Dict[str, List[int]] = {}

        if nodes is not None:
            for name, weight in self._iter_nodes(nodes):
                self.add_node(name, weight)

    # ------------------------------------------------------------ building

    @staticmethod
    def _iter_nodes(nodes: Iterable[Any]) -> Iterable[Tuple[Any, float]]:
        """Normalise an iterable, a mapping, or ``(name, weight)`` pairs."""
        if isinstance(nodes, Mapping):
            items: Iterable[Tuple[Any, float]] = nodes.items()
        else:
            items = []
            for entry in nodes:
                if isinstance(entry, (tuple, list)):
                    if len(entry) != 2:
                        raise ValueError(
                            "node tuples must be (name, weight), got %r" % (entry,)
                        )
                    items.append((entry[0], entry[1]))
                else:
                    items.append((entry, 1))
            items = list(items)
        for name, weight in items:
            yield name, weight

    def _check_name(self, name: Any) -> str:
        if not isinstance(name, str):
            raise TypeError("node names must be str, got %s" % type(name).__name__)
        if not name:
            raise ValueError("node name must not be empty")
        if "\x00" in name:
            raise ValueError("node name must not contain a NUL character")
        return name

    def _check_weight(self, weight: float) -> float:
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise TypeError("weight must be a number")
        if weight <= 0:
            raise ValueError("weight must be greater than 0")
        if weight != weight or weight in (float("inf"),):  # NaN or infinity
            raise ValueError("weight must be finite")
        return float(weight)

    def _vnode_count(self, weight: float) -> int:
        """Virtual nodes for a weight, never fewer than one."""
        return max(1, round(self._replicas * weight))

    def add_node(self, name: str, weight: float = 1) -> int:
        """Add a node and return how many ring points it now occupies.

        Adding an existing name raises ``ValueError``: silently re-weighting a
        live node would move keys with no way to notice.
        """
        name = self._check_name(name)
        weight = self._check_weight(weight)
        if name in self._weights:
            raise ValueError("node %r is already on the ring" % name)

        count = self._vnode_count(weight)
        points: List[int] = []
        for index in range(count):
            point = self._hash(_as_bytes(name) + _SEP + str(index).encode("ascii"))
            points.append(point)
            owners = self._owners.setdefault(point, [])
            owners.append(name)
            self._points.insert(bisect_left(self._points, point), point)

        self._weights[name] = weight
        self._node_points[name] = points
        return count

    def remove_node(self, name: str) -> int:
        """Remove a node, returning how many ring points it occupied.

        Raises ``KeyError`` when the node is not on the ring; use
        :meth:`discard_node` for the quiet version.
        """
        if name not in self._weights:
            raise KeyError(name)
        points = self._node_points.pop(name)
        del self._weights[name]
        for point in points:
            # One ring point per virtual node, so exactly one entry leaves
            # ``_points`` even when other nodes share the same hash.
            del self._points[bisect_left(self._points, point)]
            owners = self._owners[point]
            owners.remove(name)
            if not owners:
                del self._owners[point]
        return len(points)

    def discard_node(self, name: str) -> bool:
        """Remove a node if present. Returns whether it was there."""
        if name in self._weights:
            self.remove_node(name)
            return True
        return False

    def set_weight(self, name: str, weight: float) -> None:
        """Re-weight a node by removing and re-adding it.

        This moves keys — that is the point — so it is explicit rather than a
        side effect of :meth:`add_node`.
        """
        if name not in self._weights:
            raise KeyError(name)
        self.remove_node(name)
        self.add_node(name, weight)

    # -------------------------------------------------------------- lookup

    def _point_for(self, key: Any) -> int:
        if not self._points:
            raise EmptyRingError("cannot look up %r: the ring has no nodes" % (key,))
        hashed = self._hash(_as_bytes(key))
        index = bisect_left(self._points, hashed)
        if index == len(self._points):  # past the top: wrap to the first point
            index = 0
        return self._points[index]

    def get(self, key: Any) -> str:
        """The node owning ``key``."""
        return self._owners[self._point_for(key)][0]

    def get_many(self, keys: Iterable[Any]) -> Dict[Any, str]:
        """Map each key to its node in one pass. Keys must be hashable."""
        return {key: self.get(key) for key in keys}

    def replicas_for(self, key: Any, count: int) -> List[str]:
        """The first ``count`` distinct nodes at or after ``key``.

        Walk the ring clockwise and skip nodes already chosen — the preference
        list a replicated store uses to place copies on different machines.
        Fewer than ``count`` names come back when the ring has fewer nodes.
        """
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError("count must be an int")
        if count < 1:
            raise ValueError("count must be at least 1")
        if not self._points:
            raise EmptyRingError("cannot look up %r: the ring has no nodes" % (key,))

        hashed = self._hash(_as_bytes(key))
        start = bisect_left(self._points, hashed)
        chosen: List[str] = []
        seen = set()
        total = len(self._points)
        for step in range(total):
            point = self._points[(start + step) % total]
            for name in self._owners[point]:
                if name not in seen:
                    seen.add(name)
                    chosen.append(name)
                    if len(chosen) == count:
                        return chosen
        return chosen

    # ----------------------------------------------------------- inspection

    @property
    def replicas(self) -> int:
        """Virtual nodes configured per unit of weight."""
        return self._replicas

    @property
    def vnode_count(self) -> int:
        """Total ring points across every node."""
        return len(self._points)

    @property
    def points(self) -> Tuple[int, ...]:
        """The ring's hash points, ascending. Two nodes may share a point."""
        return tuple(self._points)

    def nodes(self) -> List[str]:
        """Node names, sorted."""
        return sorted(self._weights)

    def weights(self) -> Dict[str, float]:
        """Node name -> weight, for the nodes currently on the ring."""
        return dict(self._weights)

    def weight_of(self, name: str) -> float:
        """Weight of one node; ``KeyError`` when it is not on the ring."""
        return self._weights[name]

    def distribution(self, keys: Iterable[Any]) -> Dict[str, int]:
        """Count how many of ``keys`` land on each node.

        Every node is present in the result, including ones that got nothing,
        so a lopsided ring is visible rather than hidden by a missing key.
        """
        counts = {name: 0 for name in self._weights}
        for key in keys:
            counts[self.get(key)] += 1
        return counts

    def imbalance(self, keys: Iterable[Any]) -> float:
        """Largest share divided by the average share: ``1.0`` is perfect.

        Weighted rings are expected to sit a little above 1; a plain ring that
        scores far above it needs more virtual nodes.
        """
        counts = self.distribution(keys)
        total = sum(counts.values())
        if total == 0:
            return 1.0
        average = total / len(counts)
        return max(counts.values()) / average

    # -------------------------------------------------------------- dunder

    def __len__(self) -> int:
        return len(self._weights)

    def __contains__(self, name: object) -> bool:
        return name in self._weights

    def __iter__(self):
        return iter(self.nodes())

    def __repr__(self) -> str:
        return "HashRing(nodes=%d, points=%d, replicas=%d)" % (
            len(self._weights),
            len(self._points),
            self._replicas,
        )


def moved_keys(
    before: HashRing, after: HashRing, keys: Iterable[Any]
) -> List[Any]:
    """Keys whose owner differs between two rings.

    Use it to see the real cost of a change — adding one node to a ring of
    ``n`` should move about ``1/(n+1)`` of the keys, and nothing else.
    """
    return [key for key in keys if before.get(key) != after.get(key)]

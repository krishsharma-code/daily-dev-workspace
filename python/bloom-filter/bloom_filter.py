"""Bloom filters: set membership in a fixed number of bits.

A Bloom filter answers "have I seen this key?" with no false negatives and a
tunable number of false positives. The classic use is the check that keeps a
database lookup off the critical path: if the filter says the key is absent,
it is absent, and the expensive read is skipped.

Two filters are provided:

* :class:`BloomFilter` — sized once from an expected item count and a target
  false-positive rate. Supports union, serialisation and occupancy-based
  estimates of how many items it holds.
* :class:`ScalableBloomFilter` — grows by stacking filters of increasing
  capacity and tightening error, so it never needs a size up front.

Standard library only.

    >>> bf = BloomFilter(expected_items=1000, false_positive_rate=0.01)
    >>> bf.add("alpha")                       # True: at least one bit was new
    True
    >>> "alpha" in bf
    True
    >>> "beta" in bf
    False
    >>> bf.bits, bf.hashes
    (9586, 7)
"""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass

__all__ = [
    "BloomError",
    "BloomFilter",
    "Plan",
    "ScalableBloomFilter",
    "plan",
]

_LN2 = math.log(2.0)
_LN2_SQ = _LN2 * _LN2

_MAGIC = b"BLM1"
_HEADER = ">4sQHId"  # magic, bits, hashes, expected items, design fp rate
_CHECKSUM_BYTES = 8


class BloomError(ValueError):
    """Raised for bad parameters, bad keys and malformed serialised data."""


@dataclass(frozen=True)
class Plan:
    """The size a filter needs for a given capacity and error target."""

    expected_items: int
    false_positive_rate: float
    bits: int
    hashes: int

    @property
    def size_bytes(self) -> int:
        """Bytes the bit array occupies."""
        return (self.bits + 7) // 8

    @property
    def bits_per_item(self) -> float:
        """Bits of storage spent per expected item."""
        return self.bits / self.expected_items


def plan(expected_items: int, false_positive_rate: float) -> Plan:
    """Size a filter.

    ``m = -n ln p / (ln 2)^2`` bits and ``k = (m/n) ln 2`` hash functions is the
    optimum for ``n`` items and false-positive rate ``p``.

        >>> p = plan(10_000, 0.01)
        >>> p.bits, p.hashes
        (95851, 7)
        >>> round(p.bits_per_item, 2)
        9.59
    """
    n = _check_count(expected_items, "expected_items")
    p = _check_rate(false_positive_rate, "false_positive_rate")
    bits = max(1, math.ceil(-(n * math.log(p)) / _LN2_SQ))
    hashes = max(1, round((bits / n) * _LN2))
    return Plan(n, p, bits, hashes)


def _check_count(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BloomError(f"{name} must be an int, got {type(value).__name__}")
    if value < 1:
        raise BloomError(f"{name} must be at least 1, got {value}")
    return value


def _check_rate(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BloomError(f"{name} must be a number, got {type(value).__name__}")
    rate = float(value)
    if not 0.0 < rate < 1.0:
        raise BloomError(f"{name} must be between 0 and 1 exclusive, got {rate!r}")
    return rate


def _key_bytes(key: object) -> bytes:
    """Keys are ``str`` (UTF-8) or ``bytes``; anything else is a caller bug."""
    if isinstance(key, str):
        return key.encode("utf-8")
    if isinstance(key, (bytes, bytearray, memoryview)):
        return bytes(key)
    raise BloomError(f"key must be str or bytes, got {type(key).__name__}")


def _positions(key: bytes, bits: int, hashes: int) -> list[int]:
    """``hashes`` bit positions from one 128-bit digest (Kirsch-Mitzenmacher).

    ``blake2b`` is used rather than :func:`hash` because Python randomises
    string hashes per process: a filter serialised in one process would then
    disagree with itself in the next.
    """
    digest = hashlib.blake2b(key, digest_size=16, person=b"bloom-filter").digest()
    h1, h2 = struct.unpack(">QQ", digest)
    h2 |= 1  # odd step visits every slot when bits is a power of two
    return [(h1 + index * h2) % bits for index in range(hashes)]


class BloomFilter:
    """A fixed-size Bloom filter.

    Args:
        expected_items: how many distinct keys you plan to add. Adding many
            more is allowed, but false positives climb above the design rate.
        false_positive_rate: target error rate in ``(0, 1)``.

        >>> bf = BloomFilter(100, 0.05)
        >>> bf.bits, bf.hashes
        (624, 4)
    """

    __slots__ = ("_bits", "_hashes", "_expected", "_fp", "_data", "_set_bits")

    def __init__(self, expected_items: int, false_positive_rate: float) -> None:
        sizing = plan(expected_items, false_positive_rate)
        self._expected = sizing.expected_items
        self._fp = sizing.false_positive_rate
        self._bits = sizing.bits
        self._hashes = sizing.hashes
        self._data = bytearray(sizing.size_bytes)
        self._set_bits = 0

    # -- construction ----------------------------------------------------
    @classmethod
    def from_capacity(cls, expected_items: int, false_positive_rate: float) -> "BloomFilter":
        """Readable alias for the constructor."""
        return cls(expected_items, false_positive_rate)

    @classmethod
    def from_bytes(cls, payload: bytes) -> "BloomFilter":
        """Rebuild a filter written by :meth:`to_bytes`.

            >>> BloomFilter.from_bytes(BloomFilter(10, 0.1).to_bytes()).bits
            48
        """
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise BloomError(f"payload must be bytes, got {type(payload).__name__}")
        blob = bytes(payload)
        if len(blob) < struct.calcsize(_HEADER) + _CHECKSUM_BYTES:
            raise BloomError("payload is too short to be a Bloom filter")
        header_size = struct.calcsize(_HEADER)
        body_and_sum = blob[header_size:]
        body, checksum = body_and_sum[:-_CHECKSUM_BYTES], body_and_sum[-_CHECKSUM_BYTES:]
        magic, bits, hashes, expected, fp = struct.unpack(_HEADER, blob[:header_size])
        if magic != _MAGIC:
            raise BloomError(f"unknown format marker {magic!r}")
        if hashlib.blake2b(blob[:-_CHECKSUM_BYTES], digest_size=_CHECKSUM_BYTES).digest() != checksum:
            raise BloomError("payload failed its checksum; it is corrupt or truncated")
        if len(body) != (bits + 7) // 8:
            raise BloomError(
                f"payload holds {len(body)} bytes of bits, header declares {(bits + 7) // 8}"
            )
        if hashes < 1 or bits < 1:
            raise BloomError("header declares an empty filter")
        try:
            rate = _check_rate(fp, "false_positive_rate")
            count = _check_count(expected, "expected_items")
        except BloomError as error:
            raise BloomError(f"header is invalid: {error}") from None

        rebuilt = cls.__new__(cls)
        rebuilt._bits = bits
        rebuilt._hashes = hashes
        rebuilt._expected = count
        rebuilt._fp = rate
        rebuilt._data = bytearray(body)
        rebuilt._set_bits = sum(bin(byte).count("1") for byte in body)
        return rebuilt

    # -- shape -----------------------------------------------------------
    @property
    def bits(self) -> int:
        """Width of the bit array."""
        return self._bits

    @property
    def hashes(self) -> int:
        """Number of hash functions, i.e. bits touched per key."""
        return self._hashes

    @property
    def expected_items(self) -> int:
        """The capacity this filter was sized for."""
        return self._expected

    @property
    def false_positive_rate(self) -> float:
        """The design false-positive rate, at ``expected_items`` keys."""
        return self._fp

    def __len__(self) -> int:
        """Bit width, so ``len(bf)`` is storage not item count.

        Use :attr:`estimated_items` for the item estimate.
        """
        return self._bits

    # -- membership ------------------------------------------------------
    def add(self, key: object) -> bool:
        """Add ``key``; return ``True`` if it was definitely not present before.

        ``False`` means "probably already here", the same ambiguity as
        :meth:`__contains__`.
        """
        positions = _positions(_key_bytes(key), self._bits, self._hashes)
        data = self._data
        fresh = False
        for position in positions:
            index, mask = divmod(position, 8)
            bit = 1 << mask
            if not data[index] & bit:
                data[index] |= bit
                self._set_bits += 1
                fresh = True
        return fresh

    def add_many(self, keys: object) -> int:
        """Add every key in an iterable; return how many were new.

            >>> bf = BloomFilter(100, 0.01)
            >>> bf.add_many(["a", "b", "a"])
            2
        """
        added = 0
        for key in keys:  # type: ignore[union-attr]
            if self.add(key):
                added += 1
        return added

    def __contains__(self, key: object) -> bool:
        positions = _positions(_key_bytes(key), self._bits, self._hashes)
        data = self._data
        return all(data[position >> 3] & (1 << (position & 7)) for position in positions)

    def might_contain(self, key: object) -> bool:
        """Spelled out for readers who dislike ``in`` on a lossy container."""
        return key in self

    # -- combination -----------------------------------------------------
    def union(self, other: "BloomFilter") -> "BloomFilter":
        """A filter holding every key of both.

        Requires identical geometry: two filters built for different capacities
        map a key to different bits, so their union would lose keys.
        """
        if not isinstance(other, BloomFilter):
            raise BloomError(f"cannot union with {type(other).__name__}")
        if (self._bits, self._hashes) != (other._bits, other._hashes):
            raise BloomError(
                "filters must share a geometry to be unioned: "
                f"({self._bits} bits, {self._hashes} hashes) vs "
                f"({other._bits} bits, {other._hashes} hashes)"
            )
        merged = BloomFilter.__new__(BloomFilter)
        merged._bits = self._bits
        merged._hashes = self._hashes
        merged._expected = self._expected
        merged._fp = self._fp
        merged._data = bytearray(
            left | right for left, right in zip(self._data, other._data)
        )
        merged._set_bits = sum(bin(byte).count("1") for byte in merged._data)
        return merged

    # -- occupancy -------------------------------------------------------
    @property
    def bits_set(self) -> int:
        """How many bits are 1.

        Maintained as bits are set, so this is O(1) and :attr:`estimated_items`
        is cheap enough to call after every insert.
        """
        return self._set_bits

    @property
    def fill_ratio(self) -> float:
        """Fraction of bits set; 1.0 means saturated and useless."""
        return self.bits_set / self._bits

    @property
    def estimated_items(self) -> float:
        """Distinct keys added, from the occupancy: ``-(m/k) ln(1 - X/m)``.

        An estimate, not a count: collisions make it drift low as the filter
        fills. Returns ``inf`` once every bit is set.
        """
        set_bits = self.bits_set
        if set_bits >= self._bits:
            return math.inf
        return -((self._bits / self._hashes) * math.log(1.0 - set_bits / self._bits))

    @property
    def estimated_false_positive_rate(self) -> float:
        """Error rate implied by the current occupancy: ``(X/m)^k``."""
        return self.fill_ratio**self._hashes

    # -- serialisation ---------------------------------------------------
    def to_bytes(self) -> bytes:
        """A portable, checksummed snapshot.

        The hash function is fixed, so a filter written by one process or
        language implementation agrees with itself everywhere.
        """
        header = struct.pack(_HEADER, _MAGIC, self._bits, self._hashes,
                             self._expected, self._fp)
        body = header + bytes(self._data)
        return body + hashlib.blake2b(body, digest_size=_CHECKSUM_BYTES).digest()

    # -- niceties --------------------------------------------------------
    def copy(self) -> "BloomFilter":
        clone = BloomFilter.__new__(BloomFilter)
        clone._bits = self._bits
        clone._hashes = self._hashes
        clone._expected = self._expected
        clone._fp = self._fp
        clone._data = bytearray(self._data)
        clone._set_bits = self._set_bits
        return clone

    def clear(self) -> None:
        """Forget every key, keeping the geometry."""
        self._data = bytearray(len(self._data))
        self._set_bits = 0

    def __repr__(self) -> str:
        return (
            f"BloomFilter(bits={self._bits}, hashes={self._hashes}, "
            f"fill={self.fill_ratio:.3f}, items~{self.estimated_items:.0f})"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BloomFilter):
            return NotImplemented
        return (
            self._bits == other._bits
            and self._hashes == other._hashes
            and self._data == other._data
        )


class ScalableBloomFilter:
    """A Bloom filter that grows instead of saturating.

    Each slice is sized for ``initial_capacity * growth**i`` keys with error
    ``initial_false_positive_rate * ratio**i``. Because the slices' errors
    decay geometrically, the whole structure stays under
    ``initial_false_positive_rate / (1 - ratio)`` however many keys arrive.

        >>> sbf = ScalableBloomFilter(initial_capacity=100)
        >>> reported_new = sbf.add_many(str(i) for i in range(1_000))
        >>> 900 < reported_new <= 1_000      # a few read as "probably present"
        True
        >>> len(sbf.filters) > 1
        True
        >>> all(str(i) in sbf for i in range(1_000))
        True
        >>> "definitely-not-a-number" in sbf
        False
    """

    __slots__ = ("_capacity", "_fp", "_growth", "_ratio", "_filters")

    def __init__(
        self,
        initial_capacity: int = 1000,
        initial_false_positive_rate: float = 0.01,
        growth: float = 2.0,
        ratio: float = 0.5,
    ) -> None:
        self._capacity = _check_count(initial_capacity, "initial_capacity")
        self._fp = _check_rate(initial_false_positive_rate, "initial_false_positive_rate")
        if not isinstance(growth, (int, float)) or isinstance(growth, bool) or growth <= 1.0:
            raise BloomError(f"growth must be greater than 1, got {growth!r}")
        if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or not 0.0 < ratio < 1.0:
            raise BloomError(f"ratio must be between 0 and 1 exclusive, got {ratio!r}")
        self._growth = float(growth)
        self._ratio = float(ratio)
        self._filters: list[BloomFilter] = [self._new_slice(0)]

    def _new_slice(self, index: int) -> BloomFilter:
        capacity = max(1, math.ceil(self._capacity * (self._growth**index)))
        rate = self._fp * (self._ratio**index)
        return BloomFilter(capacity, rate)

    @property
    def filters(self) -> tuple[BloomFilter, ...]:
        """The slices, oldest first. Treat them as read-only."""
        return tuple(self._filters)

    @property
    def bound_false_positive_rate(self) -> float:
        """The worst-case error rate across all future keys."""
        return self._fp / (1.0 - self._ratio)

    def add(self, key: object) -> bool:
        """Add ``key``; ``True`` if it was definitely not present before.

        A key the filter already reports as present is not stored again. That
        report can be a false positive, so ``add_many`` on ``n`` fresh keys may
        count slightly fewer than ``n`` new — the membership answers do not
        change, and no slice fills up faster than it must.
        """
        if key in self:
            return False
        newest = self._filters[-1]
        if newest.estimated_items >= newest.expected_items:
            newest = self._new_slice(len(self._filters))
            self._filters.append(newest)
        newest.add(key)
        return True

    def add_many(self, keys: object) -> int:
        """Add every key in an iterable; return how many were new."""
        added = 0
        for key in keys:  # type: ignore[union-attr]
            if self.add(key):
                added += 1
        return added

    def __contains__(self, key: object) -> bool:
        return any(key in bloom for bloom in self._filters)

    def might_contain(self, key: object) -> bool:
        return key in self

    @property
    def estimated_items(self) -> float:
        """Sum of the slices' occupancy estimates."""
        return sum(bloom.estimated_items for bloom in self._filters)

    @property
    def bits(self) -> int:
        """Total bit width across slices."""
        return sum(bloom.bits for bloom in self._filters)

    def __repr__(self) -> str:
        return (
            f"ScalableBloomFilter(slices={len(self._filters)}, bits={self.bits}, "
            f"items~{self.estimated_items:.0f}, fp<={self.bound_false_positive_rate:.3f})"
        )

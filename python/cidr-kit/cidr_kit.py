"""IPv4 CIDR arithmetic on plain integers, with no third-party dependencies.

A :class:`Cidr` is an immutable, hashable, sortable block of IPv4 addresses.
Parsing is strict about things that are easy to get wrong (leading zeros,
out-of-range octets, host bits when you ask for them to be rejected), and the
set helpers answer the questions that allowlists, VPC plans and firewall
reviews actually ask: does this block contain that one, can these two blocks
be merged, what is left of a block once I punch holes in it.

    >>> parse("192.168.1.10/24")
    Cidr('192.168.1.0/24')
    >>> block = parse("10.0.0.0/8", strict=True)
    >>> block.num_hosts
    16777214
    >>> "10.1.2.3" in block
    True
    >>> [str(b) for b in block.split(10)][:3]
    ['10.0.0.0/10', '10.64.0.0/10', '10.128.0.0/10']
    >>> [str(b) for b in collapse(["10.0.0.0/25", "10.0.0.128/25", "10.0.0.0/24"])]
    ['10.0.0.0/24']
    >>> [str(b) for b in exclude("10.0.0.0/24", ["10.0.0.128/25"])]
    ['10.0.0.0/25']
    >>> [str(b) for b in range_to_cidrs("192.168.1.0", "192.168.1.255")]
    ['192.168.1.0/24']
"""

from __future__ import annotations

from functools import total_ordering
from typing import Iterable, Iterator, Union

__all__ = [
    "Cidr",
    "CidrError",
    "collapse",
    "exclude",
    "is_valid",
    "parse",
    "range_to_cidrs",
]

_BITS = 32
_FULL = 0xFFFFFFFF
_DIGITS = frozenset("0123456789")

#: Splitting past this many blocks is almost certainly a mistake, so refuse
#: instead of exhausting memory.
MAX_SPLIT_BLOCKS = 1 << 20

CidrLike = Union["Cidr", str]


class CidrError(ValueError):
    """Raised when text is not a valid IPv4 address or CIDR block."""


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _parse_ipv4(text: str) -> int:
    """Turn dotted-quad text into a 32-bit integer, rejecting ambiguity."""
    if not isinstance(text, str):
        raise CidrError(f"expected an IPv4 address as str, got {type(text).__name__}")
    text = text.strip()
    parts = text.split(".")
    if len(parts) != 4:
        raise CidrError(f"invalid IPv4 address: {text!r}")
    value = 0
    for part in parts:
        if not part or any(ch not in _DIGITS for ch in part):
            raise CidrError(f"invalid IPv4 address: {text!r}")
        if len(part) > 1 and part[0] == "0":
            raise CidrError(f"leading zero is ambiguous in IPv4 address: {text!r}")
        if len(part) > 3:
            raise CidrError(f"octet out of range in IPv4 address: {text!r}")
        octet = int(part)
        if octet > 255:
            raise CidrError(f"octet out of range in IPv4 address: {text!r}")
        value = (value << 8) | octet
    return value


def _format_ipv4(value: int) -> str:
    return ".".join(str((value >> shift) & 0xFF) for shift in (24, 16, 8, 0))


def _mask(prefixlen: int) -> int:
    if prefixlen == 0:
        return 0
    return (_FULL << (_BITS - prefixlen)) & _FULL


def _parse_prefix(text: str, whole: str) -> int:
    """Accept a prefix length ("24") or a dotted netmask ("255.255.255.0")."""
    if text and all(ch in _DIGITS for ch in text):
        if len(text) > 1 and text[0] == "0":
            raise CidrError(f"leading zero is ambiguous in prefix length: {whole!r}")
        prefixlen = int(text)
        if not 0 <= prefixlen <= _BITS:
            raise CidrError(f"prefix length out of range in {whole!r}")
        return prefixlen
    mask = _parse_ipv4(text)
    inverse = (~mask) & _FULL
    if inverse & (inverse + 1):
        raise CidrError(f"netmask is not contiguous in {whole!r}")
    return _BITS - inverse.bit_length()


def _as_cidr(value: CidrLike) -> "Cidr":
    if isinstance(value, Cidr):
        return value
    if isinstance(value, str):
        return Cidr.parse(value)
    raise CidrError(f"expected a Cidr or str, got {type(value).__name__}")


# ---------------------------------------------------------------------------
# The block itself
# ---------------------------------------------------------------------------


@total_ordering
class Cidr:
    """An immutable IPv4 CIDR block, stored as its network integer and prefix."""

    __slots__ = ("_network", "_prefixlen")

    def __init__(self, network: int, prefixlen: int) -> None:
        if isinstance(network, bool) or not isinstance(network, int):
            raise CidrError("network must be an int")
        if isinstance(prefixlen, bool) or not isinstance(prefixlen, int):
            raise CidrError("prefixlen must be an int")
        if not 0 <= prefixlen <= _BITS:
            raise CidrError(f"prefix length out of range: {prefixlen}")
        if not 0 <= network <= _FULL:
            raise CidrError(f"network out of range: {network}")
        object.__setattr__(self, "_prefixlen", prefixlen)
        object.__setattr__(self, "_network", network & _mask(prefixlen))

    # -- construction -------------------------------------------------------

    @classmethod
    def parse(cls, text: str, *, strict: bool = False) -> "Cidr":
        """Parse ``a.b.c.d/len`` (or a bare address, which becomes ``/32``).

        A bare address without a prefix is treated as a single host. Host bits
        are masked off by default; pass ``strict=True`` to reject them instead.
        A dotted netmask such as ``/255.255.255.0`` is also accepted.
        """
        if not isinstance(text, str):
            raise CidrError(f"expected CIDR text as str, got {type(text).__name__}")
        raw = text.strip()
        if not raw:
            raise CidrError("empty CIDR string")
        if "/" in raw:
            address_text, _, prefix_text = raw.partition("/")
            prefix_text = prefix_text.strip()
            if "/" in prefix_text or not prefix_text:
                raise CidrError(f"invalid CIDR: {text!r}")
            prefixlen = _parse_prefix(prefix_text, text)
        else:
            address_text, prefixlen = raw, _BITS
        address = _parse_ipv4(address_text)
        masked = address & _mask(prefixlen)
        if strict and masked != address:
            raise CidrError(
                f"host bits set in {text!r}; network is "
                f"{_format_ipv4(masked)}/{prefixlen}"
            )
        return cls(address, prefixlen)

    @classmethod
    def from_int(cls, value: int, prefixlen: int) -> "Cidr":
        """Build a block from its network integer (host bits are masked off)."""
        return cls(value, prefixlen)

    # -- basic properties ---------------------------------------------------

    @property
    def prefixlen(self) -> int:
        return self._prefixlen

    @property
    def network(self) -> int:
        """First address of the block, as a 32-bit integer."""
        return self._network

    @property
    def broadcast(self) -> int:
        """Last address of the block, as a 32-bit integer."""
        return self._network | (~_mask(self._prefixlen) & _FULL)

    @property
    def netmask(self) -> int:
        return _mask(self._prefixlen)

    @property
    def hostmask(self) -> int:
        return (~self.netmask) & _FULL

    @property
    def network_address(self) -> str:
        return _format_ipv4(self._network)

    @property
    def broadcast_address(self) -> str:
        return _format_ipv4(self.broadcast)

    @property
    def netmask_address(self) -> str:
        return _format_ipv4(self.netmask)

    @property
    def hostmask_address(self) -> str:
        return _format_ipv4(self.hostmask)

    @property
    def num_addresses(self) -> int:
        """Total addresses in the block, including network and broadcast."""
        return 1 << (_BITS - self._prefixlen)

    @property
    def num_hosts(self) -> int:
        """Assignable host addresses.

        A ``/31`` keeps both addresses and a ``/32`` keeps one (RFC 3021 /
        RFC 4632); every larger block loses its network and broadcast address.
        """
        if self._prefixlen >= 31:
            return self.num_addresses
        return self.num_addresses - 2

    # -- iteration ----------------------------------------------------------

    def hosts(self, limit: int | None = None) -> Iterator[str]:
        """Yield usable host addresses in order, optionally stopping early."""
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise CidrError("limit must be an int or None")
            if limit < 0:
                raise CidrError("limit must not be negative")
        if self._prefixlen >= 31:
            first, count = self._network, self.num_addresses
        else:
            first, count = self._network + 1, self.num_addresses - 2
        if limit is not None:
            count = min(count, limit)
        for offset in range(count):
            yield _format_ipv4(first + offset)

    # -- membership and relations -------------------------------------------

    def contains_ip(self, ip: str) -> bool:
        """True when the address ``ip`` falls inside this block."""
        value = _parse_ipv4(ip)
        return self._network <= value <= self.broadcast

    def contains(self, other: CidrLike) -> bool:
        """True when ``other`` (a block) is wholly inside this block."""
        block = _as_cidr(other)
        return self._network <= block._network and block.broadcast <= self.broadcast

    def overlaps(self, other: CidrLike) -> bool:
        """True when the two blocks share at least one address."""
        block = _as_cidr(other)
        return self._network <= block.broadcast and block._network <= self.broadcast

    def subnet_of(self, other: CidrLike) -> bool:
        """True when this block sits inside ``other`` (equal blocks count)."""
        block = _as_cidr(other)
        return self._prefixlen >= block._prefixlen and block.contains(self)

    def supernet_of(self, other: CidrLike) -> bool:
        """True when this block wholly covers ``other`` (equal blocks count)."""
        block = _as_cidr(other)
        return self._prefixlen <= block._prefixlen and self.contains(block)

    # -- splitting and merging ---------------------------------------------

    def split(self, new_prefix: int) -> list["Cidr"]:
        """Cut the block into equal pieces of length ``new_prefix``."""
        if isinstance(new_prefix, bool) or not isinstance(new_prefix, int):
            raise CidrError("new prefix must be an int")
        if not self._prefixlen <= new_prefix <= _BITS:
            raise CidrError(
                f"cannot split /{self._prefixlen} into /{new_prefix}"
            )
        count = 1 << (new_prefix - self._prefixlen)
        if count > MAX_SPLIT_BLOCKS:
            raise CidrError(
                f"splitting /{self._prefixlen} into /{new_prefix} would make "
                f"{count} blocks; split in smaller steps"
            )
        step = 1 << (_BITS - new_prefix)
        return [Cidr(self._network + i * step, new_prefix) for i in range(count)]

    def supernet(self, new_prefix: int) -> "Cidr":
        """The block of length ``new_prefix`` that covers this one."""
        if isinstance(new_prefix, bool) or not isinstance(new_prefix, int):
            raise CidrError("new prefix must be an int")
        if not 0 <= new_prefix <= self._prefixlen:
            raise CidrError(
                f"cannot widen /{self._prefixlen} to /{new_prefix}"
            )
        return Cidr(self._network, new_prefix)

    # -- dunder -------------------------------------------------------------

    def __str__(self) -> str:
        return f"{self.network_address}/{self._prefixlen}"

    def __repr__(self) -> str:
        return f"Cidr({str(self)!r})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Cidr):
            return NotImplemented
        return self._network == other._network and self._prefixlen == other._prefixlen

    def __hash__(self) -> int:
        return hash((self._network, self._prefixlen))

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Cidr):
            return NotImplemented
        return (self._network, self._prefixlen) < (other._network, other._prefixlen)

    def __contains__(self, value: object) -> bool:
        """``ip in block`` or ``other_block in block``; invalid text is False."""
        try:
            if isinstance(value, Cidr):
                return self.contains(value)
            if isinstance(value, str):
                if "/" in value:
                    return self.contains(Cidr.parse(value))
                return self.contains_ip(value)
        except CidrError:
            return False
        return False


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def parse(text: str, *, strict: bool = False) -> Cidr:
    """Shortcut for :meth:`Cidr.parse`."""
    return Cidr.parse(text, strict=strict)


def is_valid(text: object, *, strict: bool = False) -> bool:
    """True when ``text`` is a parseable CIDR block; never raises."""
    try:
        Cidr.parse(text, strict=strict)  # type: ignore[arg-type]
    except CidrError:
        return False
    return True


def collapse(items: Iterable[CidrLike]) -> list[Cidr]:
    """Merge blocks into the smallest sorted list covering the same addresses.

    Duplicates and contained blocks disappear; adjacent siblings become their
    parent, repeatedly, so the result never overlaps and can never be merged
    further.
    """
    parsed = sorted({_as_cidr(item) for item in items})
    result: list[Cidr] = []
    for block in parsed:
        if result and result[-1].contains(block):
            continue
        result.append(block)
        while len(result) >= 2:
            left, right = result[-2], result[-1]
            if (
                left._prefixlen == right._prefixlen
                and left._prefixlen > 0
                and left.broadcast + 1 == right._network
            ):
                result[-2:] = [left.supernet(left._prefixlen - 1)]
            else:
                break
    return result


def exclude(base: CidrLike, removals: Iterable[CidrLike]) -> list[Cidr]:
    """Return ``base`` minus every block in ``removals`` as minimal CIDRs.

    Removal blocks outside ``base`` are ignored. The result is sorted and is
    empty when the removals cover ``base`` completely.
    """
    base_block = _as_cidr(base)
    intervals = [(base_block._network, base_block.broadcast)]
    for item in removals:
        hole = _as_cidr(item)
        if hole.broadcast < base_block._network or hole._network > base_block.broadcast:
            continue
        remaining: list[tuple[int, int]] = []
        for start, end in intervals:
            if hole.broadcast < start or hole._network > end:
                remaining.append((start, end))
                continue
            if hole._network > start:
                remaining.append((start, hole._network - 1))
            if hole.broadcast < end:
                remaining.append((hole.broadcast + 1, end))
        intervals = remaining
        if not intervals:
            break
    result: list[Cidr] = []
    for start, end in intervals:
        result.extend(_range_to_cidrs(start, end))
    return result


def _range_to_cidrs(start: int, end: int) -> list[Cidr]:
    if start > end:
        raise CidrError("range start is after range end")
    blocks: list[Cidr] = []
    cursor = start
    while cursor <= end:
        # Largest power-of-two block aligned at cursor and still inside the range.
        size = (1 << _BITS) if cursor == 0 else (cursor & -cursor)
        remaining = end - cursor + 1
        while size > remaining:
            size >>= 1
        prefixlen = _BITS - (size.bit_length() - 1)
        blocks.append(Cidr(cursor, prefixlen))
        cursor += size
    return blocks


def range_to_cidrs(start_ip: str, end_ip: str) -> list[Cidr]:
    """Smallest sorted list of CIDRs covering the inclusive address range."""
    start = _parse_ipv4(start_ip)
    end = _parse_ipv4(end_ip)
    return _range_to_cidrs(start, end)

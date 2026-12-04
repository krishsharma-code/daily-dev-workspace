"""ULID: 128-bit identifiers that sort by creation time.

A ULID is a 26-character Crockford base32 string. The first 48 bits are a
millisecond timestamp and the last 80 bits are randomness, so two ULIDs
compare correctly with ``<``, sort correctly as plain strings, and still fit a
database index as text — which is exactly what a random UUIDv4 cannot do.

    >>> from ulid_kit import Ulid, new
    >>> a = Ulid.parse(new(timestamp=1469918176385, randomness=b"\\x01" * 10))
    >>> a.timestamp_ms
    1469918176385
    >>> a.datetime.isoformat()
    '2016-07-30T22:36:16.385000+00:00'
    >>> len(a.text)
    26
    >>> Ulid.parse("01arz3ndektsv4rrffq69g5fav").text   # lowercase is accepted
    '01ARZ3NDEKTSV4RRFFQ69G5FAV'

Standard library only. No dependency, no global state.

What this module adds over a one-line ``uuid4()``:

* **Monotonic generation.** Two ULIDs minted in the same millisecond normally
  sort randomly against each other. :class:`UlidFactory` increments the random
  part instead, so ids stay strictly increasing even inside one millisecond,
  and even if the wall clock steps backwards.
* **Strict, explained parsing.** Anything that is not 26 valid characters
  raises :class:`UlidError` with the reason — wrong length, an excluded letter
  (``I``, ``L``, ``O``, ``U``), or a first character that overflows 128 bits.
* **The value, not just the string.** ``.timestamp_ms``, ``.datetime``,
  ``.randomness``, ``.to_uuid()`` and ordering operators.

Known limits, stated plainly:

* Parsing is strict about the Crockford exclusions: ``I``, ``L``, ``O`` and
  ``U`` are rejected rather than folded to ``1``, ``0`` and ``V``. Folding is
  friendly to humans reading ids aloud and hostile to anyone who needs to
  notice a typo, so this module reports the typo.
* Timestamps are milliseconds, so a ULID is only as precise as your clock. The
  random part is 80 bits — 1.2e24 values per millisecond — which makes
  collisions within one process, let alone one millisecond, negligible.
* A ULID is not a secret. It leaks its creation time to anyone who decodes it,
  so do not use one where an unguessable token is required.
* The 48-bit timestamp reaches the year 10889, but :attr:`Ulid.datetime` cannot:
  Python's ``datetime`` stops at the year 9999 (253402300799999 ms). Reading
  ``.datetime`` beyond that raises :class:`UlidError`; ``.timestamp_ms`` always
  works.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Union

__all__ = [
    "Ulid",
    "UlidError",
    "UlidFactory",
    "is_valid",
    "new",
    "parse",
    "MIN_ULID",
    "MAX_ULID",
]

# Crockford base32: 0-9 then A-Z with I, L, O and U removed, so the alphabet
# survives being read aloud, handwritten, or lowercased.
ENCODING = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODING = {char: index for index, char in enumerate(ENCODING)}
_EXCLUDED = {"I": "1", "L": "1", "O": "0", "U": "V"}

TEXT_LEN = 26
TIMESTAMP_LEN = 10
RANDOM_LEN = 16
RANDOM_BYTES = 10

MAX_TIMESTAMP_MS = (1 << 48) - 1
MAX_RANDOM = (1 << 80) - 1
MAX_VALUE = (1 << 128) - 1

# The extremes of the value space, useful as range bounds in a query.
MIN_ULID = "0" * TEXT_LEN
MAX_ULID = "7" + "Z" * (TEXT_LEN - 1)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ONE_MS = timedelta(milliseconds=1)


class UlidError(ValueError):
    """Raised for anything that is not a valid ULID, or cannot be generated."""


# --------------------------------------------------------------------------
# Crockford base32
# --------------------------------------------------------------------------


def _encode(value: int) -> str:
    """Encode a 128-bit integer as 26 Crockford base32 characters."""
    chars = []
    for _ in range(TEXT_LEN):
        value, index = divmod(value, 32)
        chars.append(ENCODING[index])
    return "".join(reversed(chars))


def _decode(text: str) -> int:
    """Decode 26 characters to a 128-bit integer, explaining any refusal."""
    if not isinstance(text, str):
        raise UlidError(
            f"a ULID must be a str, got {type(text).__name__}; "
            "use Ulid.parse() on the text or keep the Ulid object"
        )

    candidate = text.strip()
    if len(candidate) != TEXT_LEN:
        raise UlidError(
            f"a ULID is exactly {TEXT_LEN} characters, got {len(candidate)}: "
            f"{text!r}"
        )

    upper = candidate.upper()
    value = 0
    for position, char in enumerate(upper):
        index = _DECODING.get(char)
        if index is None:
            hint = _EXCLUDED.get(char)
            advice = (
                f"; Crockford base32 writes that as {hint!r}"
                if hint
                else f"; allowed characters are {ENCODING}"
            )
            raise UlidError(
                f"invalid character {char!r} at position {position} in "
                f"{candidate!r}{advice}"
            )
        value = (value << 5) | index

    if value > MAX_VALUE:
        raise UlidError(
            f"{candidate!r} overflows 128 bits: the first character must be "
            f"0-7, got {upper[0]!r} (max is {MAX_ULID})"
        )
    return value


# --------------------------------------------------------------------------
# Timestamp and randomness helpers
# --------------------------------------------------------------------------


def _now_ms() -> int:
    """Current time in milliseconds, from the integer clock (no float drift)."""
    return time.time_ns() // 1_000_000


def _to_timestamp_ms(timestamp: Union[None, int, datetime]) -> int:
    """Normalise a timestamp argument to milliseconds since the Unix epoch."""
    if timestamp is None:
        return _now_ms()

    if isinstance(timestamp, bool):
        raise UlidError("timestamp must be an int (ms), a datetime, or None — not bool")

    if isinstance(timestamp, int):
        ms = timestamp
    elif isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        delta = timestamp - _EPOCH
        # Floor division on timedelta is exact; datetime.timestamp() is a float
        # and silently loses a millisecond far from the epoch.
        ms = delta // _ONE_MS
    else:
        raise UlidError(
            "timestamp must be an int (ms since epoch), a datetime, or None, "
            f"got {type(timestamp).__name__}"
        )

    if ms < 0:
        raise UlidError(
            f"timestamp {ms} ms is before the Unix epoch; a ULID cannot encode it"
        )
    if ms > MAX_TIMESTAMP_MS:
        raise UlidError(
            f"timestamp {ms} ms exceeds the 48-bit field (max {MAX_TIMESTAMP_MS} ms, "
            "about the year 10889)"
        )
    return ms


def _to_random_bytes(randomness: Union[None, bytes, bytearray]) -> bytes:
    """Validate supplied randomness, or draw 10 fresh bytes from the OS."""
    if randomness is None:
        return os.urandom(RANDOM_BYTES)
    if not isinstance(randomness, (bytes, bytearray)):
        raise UlidError(
            "randomness must be bytes of length "
            f"{RANDOM_BYTES}, got {type(randomness).__name__}"
        )
    if len(randomness) != RANDOM_BYTES:
        raise UlidError(
            f"randomness must be exactly {RANDOM_BYTES} bytes, got {len(randomness)}"
        )
    return bytes(randomness)


# --------------------------------------------------------------------------
# The value
# --------------------------------------------------------------------------


class Ulid:
    """A parsed ULID: the 128-bit value plus its text form.

    Instances are immutable, hashable, and ordered by value — which is the same
    order as the text, so sorting the strings and sorting the objects agree.
    """

    __slots__ = ("_value", "_text")

    def __init__(self, value: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool):
            raise UlidError(f"a ULID value must be an int, got {type(value).__name__}")
        if not 0 <= value <= MAX_VALUE:
            raise UlidError(f"value {value} does not fit in 128 bits")
        self._value = value
        self._text = _encode(value)

    # -- construction ------------------------------------------------------

    @classmethod
    def parse(cls, value: Union[str, "Ulid"]) -> "Ulid":
        """Parse a ULID string. Already-parsed values are returned unchanged."""
        if isinstance(value, cls):
            return value
        return cls(_decode(value))

    @classmethod
    def from_uuid(cls, value: uuid.UUID) -> "Ulid":
        """Interpret a UUID's 128 bits as a ULID."""
        if not isinstance(value, uuid.UUID):
            raise UlidError(f"expected a uuid.UUID, got {type(value).__name__}")
        return cls(value.int)

    @classmethod
    def is_valid(cls, value: object) -> bool:
        """``True`` if ``value`` parses. Never raises."""
        try:
            cls.parse(value)  # type: ignore[arg-type]
        except UlidError:
            return False
        return True

    # -- properties --------------------------------------------------------

    @property
    def text(self) -> str:
        """The canonical 26-character uppercase form."""
        return self._text

    @property
    def value(self) -> int:
        """The 128-bit integer."""
        return self._value

    @property
    def timestamp_ms(self) -> int:
        """Milliseconds since the Unix epoch, taken from the high 48 bits."""
        return self._value >> 80

    @property
    def datetime(self) -> datetime:
        """Creation time as a timezone-aware UTC datetime.

        Raises :class:`UlidError` for a timestamp past the year 9999, which
        ``datetime`` cannot represent; use ``.timestamp_ms`` there.
        """
        try:
            return _EPOCH + timedelta(milliseconds=self.timestamp_ms)
        except OverflowError:
            raise UlidError(
                f"timestamp {self.timestamp_ms} ms is past the year 9999, beyond "
                "datetime's range; use .timestamp_ms instead"
            ) from None

    @property
    def randomness(self) -> bytes:
        """The low 80 bits as 10 bytes."""
        return (self._value & MAX_RANDOM).to_bytes(RANDOM_BYTES, "big")

    # -- conversions -------------------------------------------------------

    def to_uuid(self) -> uuid.UUID:
        """The same 128 bits as a :class:`uuid.UUID`."""
        return uuid.UUID(int=self._value)

    # -- dunder ------------------------------------------------------------

    def __str__(self) -> str:
        return self._text

    def __repr__(self) -> str:
        return f"Ulid({self._text!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Ulid):
            return self._value == other._value
        return NotImplemented

    def __lt__(self, other: object) -> bool:
        if isinstance(other, Ulid):
            return self._value < other._value
        return NotImplemented

    def __le__(self, other: object) -> bool:
        if isinstance(other, Ulid):
            return self._value <= other._value
        return NotImplemented

    def __gt__(self, other: object) -> bool:
        if isinstance(other, Ulid):
            return self._value > other._value
        return NotImplemented

    def __ge__(self, other: object) -> bool:
        if isinstance(other, Ulid):
            return self._value >= other._value
        return NotImplemented

    def __hash__(self) -> int:
        return hash((Ulid, self._value))

    def __reduce__(self):
        # Pickle and copy by text, so the class keeps one obvious entry point.
        return (Ulid.parse, (self._text,))


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------


def new(
    timestamp: Union[None, int, datetime] = None,
    randomness: Union[None, bytes, bytearray] = None,
) -> str:
    """Return a new ULID as text.

    ``timestamp`` and ``randomness`` exist for tests and for reproducing an id;
    leave both out in normal use.
    """
    ms = _to_timestamp_ms(timestamp)
    return _encode((ms << 80) | int.from_bytes(_to_random_bytes(randomness), "big"))


def parse(value: Union[str, Ulid]) -> Ulid:
    """Parse a ULID string into a :class:`Ulid`."""
    return Ulid.parse(value)


def is_valid(value: object) -> bool:
    """``True`` if ``value`` is a well-formed ULID string or a :class:`Ulid`."""
    return Ulid.is_valid(value)


class UlidFactory:
    """A generator whose ULIDs never go backwards.

    Within one millisecond the random part is incremented instead of redrawn,
    so successive ids are strictly increasing. As the specification requires,
    exhausting the 80-bit random part raises :class:`UlidError` rather than
    silently reusing a timestamp — at 1.2e24 ids per millisecond you will not
    reach it. A clock that steps backwards is clamped to the last timestamp
    used, so ids never go backwards when the machine's clock does.

    ``clock`` and ``rng`` are injectable so tests can be exact:

        >>> ticks = iter([1000, 1000, 1000])
        >>> factory = UlidFactory(clock=lambda: next(ticks), rng=lambda n: b"\\x00" * n)
        >>> [factory.new() for _ in range(3)]
        ['00000000Z80000000000000000', '00000000Z80000000000000001', '00000000Z80000000000000002']
    """

    def __init__(
        self,
        clock: Optional[Callable[[], int]] = None,
        rng: Optional[Callable[[int], bytes]] = None,
    ) -> None:
        self._clock = clock if clock is not None else _now_ms
        self._rng = rng if rng is not None else os.urandom
        self._last_ms: Optional[int] = None
        self._last_random = 0

    def new(self, timestamp: Union[None, int, datetime] = None) -> str:
        """Return the next ULID as text."""
        ms = _to_timestamp_ms(timestamp) if timestamp is not None else self._clock()
        ms = self._validate_clock(ms)

        if self._last_ms is not None and ms <= self._last_ms:
            # Same millisecond (or a clock that went backwards): keep time
            # fixed and move the random part forward by one.
            ms = self._last_ms
            nxt = self._last_random + 1
            if nxt > MAX_RANDOM:
                # The specification says to fail rather than borrow a
                # millisecond: a timestamp that did not happen is a worse lie
                # than an error.
                raise UlidError(
                    f"randomness exhausted for timestamp {ms} ms: 2**80 ULIDs "
                    "were generated in one millisecond"
                )
            self._last_random = nxt
        else:
            self._last_random = int.from_bytes(_to_random_bytes(self._rng(RANDOM_BYTES)), "big")

        self._last_ms = ms
        return _encode((ms << 80) | self._last_random)

    def new_ulid(self, timestamp: Union[None, int, datetime] = None) -> Ulid:
        """Return the next ULID as a parsed :class:`Ulid`."""
        return Ulid.parse(self.new(timestamp))

    @staticmethod
    def _validate_clock(ms: int) -> int:
        if not isinstance(ms, int) or isinstance(ms, bool):
            raise UlidError(
                f"clock must return an int of milliseconds, got {type(ms).__name__}"
            )
        if ms < 0:
            raise UlidError(f"clock returned {ms} ms, before the Unix epoch")
        if ms > MAX_TIMESTAMP_MS:
            raise UlidError(f"clock returned {ms} ms, beyond the 48-bit timestamp field")
        return ms

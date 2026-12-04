# ulid-kit

ULIDs: 128-bit identifiers whose text form sorts by creation time.

A ULID is 26 characters of Crockford base32 — 48 bits of millisecond timestamp
followed by 80 bits of randomness. Because the time comes first, `sorted()`
over the strings is the same as ordering by creation, which is exactly what a
UUIDv4 cannot give you and why a primary key built from one fragments a B-tree
index. Standard library only.

```python
from ulid_kit import Ulid, UlidFactory, new

new()                                   # '01M90VFVGQHEZPAF33Y31JBCBK'
Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAV").datetime
# datetime.datetime(2016, 7, 30, 23, 54, 10, 259000, tzinfo=datetime.timezone.utc)

factory = UlidFactory()
ids = [factory.new() for _ in range(3)] # strictly increasing, even in one ms
ids == sorted(ids)                      # True
```

## Why not `uuid4()`

| | `uuid4()` | ULID |
| --- | --- | --- |
| Sortable by creation time | no | yes, as text and as value |
| Fits a text index without fragmentation | no | yes |
| Encoded length | 36 characters | 26 characters |
| Creation time recoverable | no | yes, to the millisecond |
| Monotonic inside one millisecond | no | yes, with `UlidFactory` |

## API

| Name | Purpose |
| --- | --- |
| `new(timestamp=None, randomness=None)` | A new ULID as text. Both arguments exist for tests and for reproducing an id. |
| `parse(text)` / `Ulid.parse(text)` | Parse into a `Ulid`. Lowercase and surrounding whitespace are accepted. |
| `is_valid(value)` / `Ulid.is_valid(value)` | `True`/`False`, never raises. |
| `Ulid.from_uuid(uuid)` / `ulid.to_uuid()` | The same 128 bits, either way. |
| `Ulid.text` | Canonical 26-character uppercase form. `str(ulid)` is the same. |
| `Ulid.value` | The 128-bit integer. |
| `Ulid.timestamp_ms` | Milliseconds since the Unix epoch, from the high 48 bits. |
| `Ulid.datetime` | Creation time as a timezone-aware UTC `datetime`. |
| `Ulid.randomness` | The low 80 bits as 10 bytes. |
| `UlidFactory(clock=None, rng=None)` | A generator whose ids never go backwards. `factory.new()` returns text, `factory.new_ulid()` a `Ulid`. |
| `MIN_ULID`, `MAX_ULID` | `'00000000000000000000000000'` and `'7ZZZZZZZZZZZZZZZZZZZZZZZZZ'`, for range bounds. |

`Ulid` instances are immutable, hashable, and ordered by value. Ordering by
value and ordering by text agree, so a database can sort the strings while
Python sorts the objects.

## Behaviour worth knowing

- **Monotonic generation.** Two ids minted in the same millisecond normally sort
  randomly against each other. `UlidFactory` increments the 80-bit random part
  instead, so ids stay strictly increasing. If the random part is exhausted it
  raises, as the specification requires — it never borrows a millisecond that
  did not happen.
- **Clock going backwards.** The factory clamps to the last timestamp it used,
  so an NTP correction or a manual clock change cannot produce an id that sorts
  before its predecessor. A clock is only trusted to move time forward.
- **Timestamps.** `timestamp=` takes an `int` of milliseconds or a `datetime`;
  a naive `datetime` is read as UTC. Conversion uses integer `timedelta`
  arithmetic, so no millisecond is lost to float rounding.
- **The year 10889 problem.** The 48-bit field reaches 10889, but Python's
  `datetime` stops at 9999. `Ulid.datetime` raises `UlidError` past
  253402300799999 ms; `Ulid.timestamp_ms` always works.
- **Strict parsing.** `I`, `L`, `O` and `U` are rejected rather than folded to
  `1`, `0` and `V`, and the error names the position and the substitution. A
  first character above `7` is rejected because 26 base32 characters carry 130
  bits and a ULID may only use 128.
- **Not a secret.** A ULID publishes its creation time. Do not use one where an
  unguessable token is required.

## Errors

Everything raises `UlidError`, a `ValueError` subclass, so one `except` covers
a malformed string, an out-of-range timestamp, bad randomness, and an exhausted
generator:

```python
>>> Ulid.parse("01ARZ3NDEKTSV4RRFFQ69G5FAI")
UlidError: invalid character 'I' at position 25 in '01ARZ3NDEKTSV4RRFFQ69G5FAI'; Crockford base32 writes that as '1'
```

## Run the demo

```bash
cd python/ulid-kit
python example.py
```

Every id in the demo comes from an injected clock and random source, so the
output is identical on every machine: the 10/16 character split of one id, ten
monotonic ids inside a single millisecond, insertion order versus `sorted()`,
each refusal message, and the ULID/UUID round trip.

## Run the tests

```bash
cd python/ulid-kit
python -m pytest
```

103 tests: the specification's example string and its monotonicity vector
(`...MMVRZ` + 1 = `...MMVS0`), the `7ZZ…` upper bound, encode/decode round trips
at the boundaries, case and whitespace handling, every refusal message with its
position, ordering that matches plain string sorting, hashing, pickling,
UUID interop, the `datetime` ceiling, deterministic `new()` for a given
timestamp and randomness, monotonic increments inside one millisecond, a clock
that steps backwards, random-part exhaustion, and the doctests in the module.
`pytest` is needed only to run the suite.

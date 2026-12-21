# bloom-filter

Set membership in a fixed number of bits: "have I seen this key?" answered with
no false negatives and a false-positive rate you pick in advance.

The usual reason to reach for one is to keep a database off the critical path.
If the filter says the key is absent, it is absent, and the read is skipped
entirely — that is most of the traffic for a typical cache-miss or
"unknown-user" path. Standard library only.

```python
from bloom_filter import BloomFilter

bloom = BloomFilter(expected_items=100_000, false_positive_rate=0.01)  # 120 KB
bloom.add("user:42")
"user:42" in bloom          # True
"user:99" in bloom          # False — and certainly absent
```

Ten bits per key buys a one-in-a-hundred error. A million keys at 1% costs
1.2 MB, against 10.9 MB to hold the same keys as text, and the cost does not
grow with the number of keys added.

## The trade

| | exact `set` | Bloom filter | database |
| --- | --- | --- | --- |
| Memory for 1M keys | ~60 MB | 1.2 MB | on disk |
| Says "absent" | always right | always right | always right |
| Says "present" | always right | wrong ~1% of the time | always right |
| Lookup latency | nanoseconds | nanoseconds | a network round trip |
| Can enumerate keys | yes | no | yes |
| Can delete a key | yes | no (plain Bloom) | yes |

A Bloom filter never replaces the real store. It removes the lookups that were
only ever going to come back empty.

## API

### `BloomFilter(expected_items, false_positive_rate)`

| Name | Purpose |
| --- | --- |
| `add(key)` | Add a key. `True` if it was definitely not present before. |
| `add_many(keys)` | Add an iterable; return how many were new. |
| `key in bloom` / `might_contain(key)` | `False` means certainly absent. |
| `bits`, `hashes` | Array width and bits touched per key. |
| `expected_items`, `false_positive_rate` | The capacity and error it was sized for. |
| `bits_set`, `fill_ratio` | Occupancy, as a count and as a fraction. |
| `estimated_items` | Distinct keys added, from the occupancy. |
| `estimated_false_positive_rate` | Error implied by the *current* occupancy. |
| `union(other)` | A filter holding both sides' keys. |
| `to_bytes()` / `BloomFilter.from_bytes(payload)` | Portable, checksummed snapshot. |
| `copy()`, `clear()` | Clone, or empty the bits keeping the geometry. |
| `plan(n, p)` | The `Plan` (bits, hashes, bytes) for a capacity and error target, without building a filter. |

Keys are `str` (encoded UTF-8) or `bytes`; `str` and its UTF-8 bytes are the
same key. Anything else raises.

### `ScalableBloomFilter(initial_capacity=1000, initial_false_positive_rate=0.01, growth=2.0, ratio=0.5)`

A filter that grows instead of saturating: each slice is sized for
`initial_capacity * growth**i` keys at error `initial_false_positive_rate *
ratio**i`. Because the errors decay geometrically, the whole structure stays
under `initial_false_positive_rate / (1 - ratio)` — 2% by default — however
many keys arrive.

| Name | Purpose |
| --- | --- |
| `add(key)`, `add_many(keys)`, `key in sbf` | As above, across all slices. |
| `filters` | The slices, oldest first, as a tuple. |
| `bits`, `estimated_items` | Totals across slices. |
| `bound_false_positive_rate` | The worst-case error, fixed when the filter is built. |

## Behaviour worth knowing

- **Sizing.** `m = -n ln p / (ln 2)²` bits and `k = (m/n) ln 2` hash functions
  is the optimum for `n` keys and rate `p`; `plan()` returns it without
  allocating anything, which is the cheap way to price a design.
- **Hashing is `blake2b`, not `hash()`.** Python randomises string hashes per
  process, so a filter built with `hash()` would disagree with itself after a
  restart — and a snapshot would be useless. The digest is split into two
  64-bit halves and combined as `h1 + i*h2` (Kirsch–Mitzenmacher double
  hashing), which costs one hash per key rather than `k`.
- **Union needs matching geometry.** Two filters sized for different capacities
  map the same key to different bits; merging their arrays would silently lose
  keys, so `union` refuses. Merge filters that were built the same way.
- **No deletes.** Clearing a key's bits would clear bits other keys share, so
  a key can never be removed — it can only be un-remembered entirely with
  `clear()`. Use a counting filter if deletion is a requirement.
- **`estimated_items` is an estimate.** It comes from the occupancy,
  `-(m/k) ln(1 - X/m)`, and drifts low as collisions accumulate. It returns
  `inf` once every bit is set — a saturated filter is worth throwing away.
- **Saturation is not an error.** Past `expected_items` the filter keeps
  working; the false-positive rate just climbs. Watch `fill_ratio` and rebuild
  when it passes about half.
- **`add` on the scalable filter is idempotent.** A key the filter already
  reports as present is not stored again, and that report can be a false
  positive — so `add_many` on `n` fresh keys may count slightly fewer than `n`
  new. Membership answers do not change.
- **`bits_set` is O(1).** The count is maintained as bits are set, so calling
  `estimated_items` after every insert stays cheap. A ScalableBloomFilter uses
  exactly that to decide when to add a slice.
- **Snapshots are checksummed.** `to_bytes()` writes a magic marker, the
  geometry and a `blake2b` digest over the payload; `from_bytes()` rejects a
  truncated or corrupted blob instead of answering questions wrongly. The
  format is versioned by the magic marker, `BLM1`.
- **Not thread-safe.** Adding from several threads needs a lock; reads are
  safe alongside each other.

## Errors

Everything raises `BloomError`, a `ValueError` subclass:

```python
>>> BloomFilter(100, 1.0)
BloomError: false_positive_rate must be between 0 and 1 exclusive, got 1.0
>>> BloomFilter(100, 0.01).add(42)
BloomError: key must be str or bytes, got int
```

## Run the demo

```bash
cd python/bloom-filter
python example.py
```

Every key comes from a fixed pattern, so the output is identical on every
machine: the sizing table across four error targets, the memory comparison for
a million keys, a measured 0.96% false-positive rate against a 1% target with
zero misses, the share of lookups a filter answers without touching the store,
a two-shard union, a snapshot round trip with a deliberately corrupted byte,
and the growth of a scalable filter from 200 to 20,000 keys.

## Run the tests

```bash
cd python/bloom-filter
python -m pytest
```

96 tests plus the module's doctests: the optimal-sizing formulas, every
parameter refusal, no false negatives over 5,000 keys, a measured
false-positive rate under the design target, `str`/`bytes`/`bytearray` key
equivalence, a subprocess check that the bits are identical under two
`PYTHONHASHSEED` values, union across two shards and its geometry refusal,
occupancy and saturation estimates, the cached bit count against a manual
recount, snapshot round trips, checksum, truncation and every malformed-header
refusal, copy and clear independence, and the scalable filter's slice growth
and its error bound. `pytest` is needed only to run the suite.

"""Runnable demo for bloom_filter: sizing, error rates, union, persistence.

    python example.py

Every key here is generated from a fixed pattern, so the numbers are identical
on every machine and every run.
"""

from bloom_filter import BloomError, BloomFilter, ScalableBloomFilter, plan

RULE = "=" * 72


def section(title):
    print()
    print(title)
    print("-" * len(title))


def sizing():
    section("Sizing: 10,000 keys at four error targets")
    print(f"  {'target':>8}  {'bits':>8}  {'bytes':>7}  {'hashes':>6}  {'bits/key':>8}")
    for rate in (0.10, 0.01, 0.001, 0.0001):
        sizing = plan(10_000, rate)
        print(
            f"  {rate:>8.4f}  {sizing.bits:>8}  {sizing.size_bytes:>7}  "
            f"{sizing.hashes:>6}  {sizing.bits_per_item:>8.2f}"
        )
    print("  Ten bits per key buys roughly a one-in-a-hundred error.")


def storage():
    section("Storage: one million keys at a 1% error target")
    sizing = plan(1_000_000, 0.01)
    raw = sum(len(f"user-{index}") for index in range(1_000_000))
    print(f"  keys                 {1_000_000:>10,}")
    print(f"  bits                 {sizing.bits:>10,}")
    print(f"  bytes                {sizing.size_bytes:>10,}  ({sizing.size_bytes / 1e6:.2f} MB)")
    print(f"  hash functions       {sizing.hashes:>10}")
    print(f"  keys as text         {raw:>10,}  bytes ({raw / 1e6:.2f} MB)")
    print(f"  ratio                {raw / sizing.size_bytes:>10.1f}x smaller")
    print("  The filter is a fixed cost: it never grows, however many keys arrive.")


def membership():
    section("Membership: no false negatives, ~1% false positives")
    members = [f"member-{index}" for index in range(2_000)]
    strangers = [f"stranger-{index}" for index in range(20_000)]
    bloom = BloomFilter(len(members), 0.01)
    bloom.add_many(members)
    missed = sum(1 for key in members if key not in bloom)
    false_positives = sum(1 for key in strangers if key in bloom)
    print(f"  members inserted     {len(members):>10,}")
    print(f"  members missed       {missed:>10,}   <- must be zero")
    print(f"  strangers queried    {len(strangers):>10,}")
    print(f"  false positives      {false_positives:>10,}   "
          f"({false_positives / len(strangers):.3%}, target 1.000%)")
    print(f"  bits set             {bloom.bits_set:>10,} / {bloom.bits:,}")
    print(f"  estimated items      {bloom.estimated_items:>10,.0f}")


def database_skip():
    section("The point of it: lookups you never make")
    known = [f"order-{index}" for index in range(5_000)]
    bloom = BloomFilter(len(known), 0.01)
    bloom.add_many(known)
    queries = [f"order-{index}" for index in range(0, 100_000, 10)]
    skipped = sum(1 for key in queries if key not in bloom)
    print(f"  orders in the store  {len(known):>10,}")
    print(f"  lookups arriving     {len(queries):>10,}")
    print(f"  answered 'absent'    {skipped:>10,}  "
          f"({skipped / len(queries):.1%}) with no query at all")
    print(f"  still need the store {len(queries) - skipped:>10,}")
    print("  Every 'absent' is certain. Only 'present' may be wrong.")


def union():
    section("Union: two shards, one filter")
    first = BloomFilter(1_000, 0.01)
    second = BloomFilter(1_000, 0.01)
    first.add_many(f"shard-a-{index}" for index in range(500))
    second.add_many(f"shard-b-{index}" for index in range(500))
    merged = first.union(second)
    print(f"  shard A bits set     {first.bits_set:>6}")
    print(f"  shard B bits set     {second.bits_set:>6}")
    print(f"  union bits set       {merged.bits_set:>6}")
    print(f"  A keys found         {sum(f'shard-a-{i}' in merged for i in range(500)):>6}/500")
    print(f"  B keys found         {sum(f'shard-b-{i}' in merged for i in range(500)):>6}/500")
    try:
        merged.union(BloomFilter(2_000, 0.01))
    except BloomError as error:
        print(f"  mismatched geometry  {error}")


def persistence():
    section("Persistence: a snapshot you can trust")
    bloom = BloomFilter(1_000, 0.01)
    bloom.add_many(f"key-{index}" for index in range(300))
    payload = bloom.to_bytes()
    restored = BloomFilter.from_bytes(payload)
    print(f"  payload bytes        {len(payload):>10,}")
    print(f"  round trip equal     {restored == bloom}")
    print(f"  keys still present   {sum(f'key-{i}' in restored for i in range(300)):>10}/300")
    corrupt = bytearray(payload)
    corrupt[-1] ^= 0xFF
    try:
        BloomFilter.from_bytes(bytes(corrupt))
    except BloomError as error:
        print(f"  one flipped bit      {error}")
    print("  Hashing is blake2b, not Python's randomised hash(), so a")
    print("  filter written today still answers the same tomorrow.")


def scaling():
    section("Scaling: a filter that grows instead of saturating")
    bloom = ScalableBloomFilter(initial_capacity=200, initial_false_positive_rate=0.01)
    checkpoints = (200, 1_000, 5_000, 20_000)
    keys = (f"k{index}" for index in range(max(checkpoints)))
    for count, key in enumerate(keys, start=1):
        bloom.add(key)
        if count in checkpoints:
            print(
                f"  after {count:>6,} keys  slices {len(bloom.filters):>2}  "
                f"bits {bloom.bits:>9,}  items~{bloom.estimated_items:>8,.0f}"
            )
    print(f"  worst-case error     {bloom.bound_false_positive_rate:.3f}  "
          "(0.01 / (1 - 0.5)), fixed up front")
    print(f"  last slice sized for {bloom.filters[-1].expected_items:,} keys "
          f"at {bloom.filters[-1].false_positive_rate:.5f}")


def refusals():
    section("Refusals: bad input says what is wrong")
    cases = [
        ("expected_items=0", lambda: BloomFilter(0, 0.01)),
        ("false_positive_rate=0", lambda: BloomFilter(100, 0)),
        ("false_positive_rate=1", lambda: BloomFilter(100, 1)),
        ("add(42)", lambda: BloomFilter(100, 0.01).add(42)),
        ("growth=1.0", lambda: ScalableBloomFilter(growth=1.0)),
        ("ratio=1.0", lambda: ScalableBloomFilter(ratio=1.0)),
    ]
    for label, call in cases:
        try:
            call()
        except BloomError as error:
            print(f"  {label:<24} {error}")


def main():
    print(RULE)
    print("bloom-filter: set membership in a fixed number of bits")
    print(RULE)
    sizing()
    storage()
    membership()
    database_skip()
    union()
    persistence()
    scaling()
    refusals()
    print()
    print(RULE)
    print("Trade accepted: a fixed-size, lossy set that answers 'no' with")
    print("certainty and 'yes' with a rate you chose in advance.")
    print(RULE)


if __name__ == "__main__":
    main()

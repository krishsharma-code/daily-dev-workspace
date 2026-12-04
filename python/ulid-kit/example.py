"""Runnable demo for ulid_kit: anatomy, monotonicity, sorting, and refusals.

    python example.py

Every id in this demo comes from an injected clock and an injected random
source, so the output is identical on every machine and every run.
"""

from ulid_kit import Ulid, UlidError, UlidFactory, new

RULE = "=" * 66


def section(title):
    print()
    print(title)
    print("-" * len(title))


def anatomy():
    section("Anatomy: 10 characters of time, 16 of randomness")
    payload = b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a"
    text = new(timestamp=1469918176385, randomness=payload)
    ulid = Ulid.parse(text)
    print(f"  text          {text}")
    print(f"  timestamp     {text[:10]}  -> {ulid.timestamp_ms} ms")
    print(f"  datetime      {ulid.datetime.isoformat()}")
    print(f"  randomness    {text[10:]}  -> {ulid.randomness.hex()}")
    print(f"  128-bit value 0x{ulid.value:032x}")
    print(f"  as a UUID     {ulid.to_uuid()}")


def monotonic():
    section("Monotonic: ten ids inside one millisecond")
    factory = UlidFactory(clock=lambda: 1_700_000_000_000, rng=lambda n: b"\x00" * n)
    ids = [factory.new() for _ in range(10)]
    for index, text in enumerate(ids):
        print(f"  {index}: {text}")
    print(f"  strictly increasing: {ids == sorted(ids) and len(set(ids)) == 10}")


def sortable():
    section("Sortable: creation order is string order")
    clock = iter([1_700_000_000_000, 1_700_000_000_500, 1_700_000_001_000])
    factory = UlidFactory(clock=lambda: next(clock), rng=lambda n: bytes([n]) * n)
    events = [(factory.new(), name) for name in ("signup", "checkout", "refund")]
    print("  insertion order:")
    for text, name in events:
        print(f"    {text}  {name}")
    print("  sorted() over the ids gives the same order:")
    for text in sorted(text for text, _ in events):
        print(f"    {text}")
    print("  each id's own timestamp:")
    for text, name in events:
        print(f"    {name:<9} {Ulid.parse(text).datetime.isoformat()}")


def refusals():
    section("Refusals: every bad input says why")
    cases = [
        ("01ARZ3NDEKTSV4RRFFQ69G5FA", "too short"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAI", "excluded letter I"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAL", "excluded letter L"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAO", "excluded letter O"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FAU", "excluded letter U"),
        ("81ARZ3NDEKTSV4RRFFQ69G5FAV", "first character overflows"),
        ("01ARZ3NDEKTSV4RRFFQ69G5FA-", "not in the alphabet"),
    ]
    for text, label in cases:
        try:
            Ulid.parse(text)
        except UlidError as error:
            print(f"  {label:<26} {error}")

    print()
    bad_calls = [
        ("timestamp=-1", lambda: new(timestamp=-1, randomness=b"\x00" * 10)),
        ("timestamp=2**48", lambda: new(timestamp=2 ** 48, randomness=b"\x00" * 10)),
        ("randomness=9 bytes", lambda: new(timestamp=1000, randomness=b"\x00" * 9)),
    ]
    for label, call in bad_calls:
        try:
            call()
        except UlidError as error:
            print(f"  {label:<26} {error}")


def interoperability():
    section("Interoperability: ULID and UUID are the same 128 bits")
    text = "01BX5ZZKBKACTAV9WEVGEMMVRZ"
    ulid = Ulid.parse(text)
    print(f"  ulid          {ulid}")
    print(f"  next in ms    {Ulid(ulid.value + 1)}")
    print(f"  as UUID       {ulid.to_uuid()}")
    print(f"  back again    {Ulid.from_uuid(ulid.to_uuid())}")
    print(f"  round trip ok {Ulid.from_uuid(ulid.to_uuid()) == ulid}")
    print()
    print("  timestamp fields are bounded at 2**48 - 1 ms (year 10889),")
    print("  while datetime stops at year 9999:")
    far = Ulid((2 ** 48 - 1) << 80)
    print(f"    {far}.timestamp_ms = {far.timestamp_ms}")
    try:
        far.datetime
    except UlidError as error:
        print(f"    .datetime -> UlidError: {error}")


def main():
    print(RULE)
    print("ulid-kit: sortable, timestamped 128-bit identifiers")
    print(RULE)
    anatomy()
    monotonic()
    sortable()
    refusals()
    interoperability()
    print()
    print(RULE)
    print("All output above is deterministic: the clock and RNG are injected.")
    print(f"Generated from the real clock, for contrast: {new()}")
    print(f"  which decodes to {Ulid.parse(new()).datetime.isoformat()}")
    print(RULE)


if __name__ == "__main__":
    main()

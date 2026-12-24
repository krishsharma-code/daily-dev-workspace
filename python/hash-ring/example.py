"""Runnable demo for hash_ring: layout, lookup, weights, rebalancing.

    python example.py

Every key comes from a fixed pattern and the hasher is BLAKE2b, so the numbers
are identical on every machine and every run.
"""

from hash_ring import HashRing

RULE = "=" * 72
KEYS = [f"user:{index}" for index in range(20_000)]


def section(title):
    print()
    print(title)
    print("-" * len(title))


def layout():
    section("Layout: three caches, 160 virtual points each")
    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    print(f"  nodes         {ring.node_count}")
    print(f"  virtual points {ring.point_count}")
    print(f"  points per node {ring.replicas}")
    print()
    print("  first five points clockwise from 0:")
    for position, owner in ring.points[:5]:
        print(f"    {position:>20}  {owner}")
    print("  ...")
    print("  a 64-bit ring has 18,446,744,073,709,551,616 positions.")


def lookup():
    section("Lookup: which cache owns a key")
    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    for key in ("user:1", "user:42", "session:abc", "cart:991"):
        print(f"  {key:<14} -> {ring.get_node(key):<8} position {ring.hash_key(key):>20}")
    print()
    print("  the same key maps the same way in every process: the default")
    print("  hasher is BLAKE2b, not Python's salted hash().")


def distribution():
    section("Distribution: 20,000 keys over three equal caches")
    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    counts = ring.load(KEYS)
    print(f"  {'cache':<10} {'keys':>8} {'share':>8} {'points':>8} {'ring share':>12}")
    for node in ring.nodes:
        print(
            f"  {node:<10} {counts[node]:>8,} {counts[node] / len(KEYS):>8.2%} "
            f"{ring.point_count_for(node):>8} {ring.share(node):>12.2%}"
        )
    print("  even with equal weights the split is not exact - 160 points per")
    print("  node is enough for the load to land within a few percent.")


def weights():
    section("Weights: one machine twice the size of the other")
    ring = HashRing({"big": 2.0, "small": 1.0})
    counts = ring.load(KEYS)
    print(f"  {'node':<8} {'weight':>8} {'points':>8} {'keys':>8} {'share':>8}")
    for node in ring.nodes:
        print(
            f"  {node:<8} {ring.weight(node):>8.1f} {ring.point_count_for(node):>8} "
            f"{counts[node]:>8,} {counts[node] / len(KEYS):>8.2%}"
        )
    print("  a weight of 2 gives the node twice the points, and about twice")
    print("  the keys.")


def adding_a_node():
    section("Adding a cache: only its own share of keys moves")
    before = HashRing(["n1", "n2", "n3", "n4"])
    after = before.copy()
    after.add_node("n5")
    report = before.compare(after, KEYS)
    print(f"  ring before       {before.node_count} nodes, {before.point_count} points")
    print(f"  ring after        {after.node_count} nodes, {after.point_count} points")
    print(f"  keys              {report.total:,}")
    print(f"  moved             {report.moved:,}  ({report.moved_percent:.2f}%)")
    print("  with hash(key) % N, adding a fifth cache would move about 80%.")
    print()
    print("  where the moved keys went:")
    for node in sorted(report.gained):
        print(f"    {node}: +{report.gained[node]:,}")
    print("  what the old caches gave up:")
    for node in sorted(report.lost):
        print(f"    {node}: -{report.lost[node]:,}")


def removing_a_node():
    section("Removing a cache: exactly the keys it owned move")
    before = HashRing(["n1", "n2", "n3", "n4", "n5"])
    owned = before.load(KEYS)["n3"]
    after = before.copy()
    after.remove_node("n3")
    report = before.compare(after, KEYS)
    print(f"  n3 owned          {owned:,} keys ({owned / len(KEYS):.2%})")
    print(f"  moved             {report.moved:,} keys ({report.moved_percent:.2f}%)")
    print(f"  lost by           {report.lost}")
    print(f"  moved == owned    {report.moved == owned}")
    print()
    print("  every other cache keeps its keys untouched.")


def replication():
    section("Replication: primary plus two backups for one key")
    ring = HashRing(["cache-a", "cache-b", "cache-c"])
    for key in ("user:42", "user:7", "session:abc"):
        primary, *backups = ring.get_nodes(key, n=3)
        print(f"  {key:<14} primary {primary:<8} backups {', '.join(backups)}")
    print()
    print("  get_nodes walks clockwise from the key and skips a node it has")
    print("  already returned, so the replicas are always distinct.")


def main():
    print(RULE)
    print("hash-ring: consistent hashing over a ring of virtual nodes")
    print(RULE)
    layout()
    lookup()
    distribution()
    weights()
    adding_a_node()
    removing_a_node()
    replication()


if __name__ == "__main__":
    main()

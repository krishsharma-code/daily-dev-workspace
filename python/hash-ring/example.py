"""Runnable demo: shard a cache across nodes, then grow and shrink the ring."""

from hash_ring import HashRing, moved_keys

KEYS = ["user:%d" % i for i in range(10_000)]


def show(title, ring):
    counts = ring.distribution(KEYS)
    total = sum(counts.values())
    print("\n%s" % title)
    print("  %-10s %8s %9s" % ("node", "keys", "share"))
    for name in ring.nodes():
        print(
            "  %-10s %8d %8.1f%%"
            % (name, counts[name], 100 * counts[name] / total)
        )
    print("  imbalance %.2fx the average share" % ring.imbalance(KEYS))


def main():
    ring = HashRing(["cache-a", "cache-b", "cache-c", "cache-d"])

    print("Ring: %r" % (ring,))
    print("user:42 -> %s" % ring.get("user:42"))
    print("three copies of user:42 -> %s" % ", ".join(ring.replicas_for("user:42", 3)))
    show("Four nodes, 10k keys", ring)

    grown = HashRing(ring.nodes() + ["cache-e"])
    moved = moved_keys(ring, grown, KEYS)
    print(
        "\nAdding cache-e moves %d of %d keys (%.1f%%) — all onto cache-e: %s"
        % (
            len(moved),
            len(KEYS),
            100 * len(moved) / len(KEYS),
            {grown.get(k) for k in moved} == {"cache-e"},
        )
    )
    show("Five nodes", grown)

    shrunk = HashRing([n for n in grown.nodes() if n != "cache-b"])
    stranded = [k for k in KEYS if grown.get(k) == "cache-b"]
    print(
        "\nLosing cache-b strands %d keys (%.1f%%); every other key keeps its node: %s"
        % (
            len(stranded),
            100 * len(stranded) / len(KEYS),
            len(moved_keys(grown, shrunk, KEYS)) == len(stranded),
        )
    )

    weighted = HashRing({"cache-small": 1, "cache-big": 3})
    show("\nWeighted: cache-big carries three times the keys", weighted)


if __name__ == "__main__":
    main()

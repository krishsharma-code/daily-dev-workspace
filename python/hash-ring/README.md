# hash-ring

Consistent hashing for the question every cache tier, shard map and sticky
session router has to answer: **which node owns this key — and what breaks when
a node joins or leaves?** With `hash(key) % len(nodes)` a single node change
remaps almost every key. A hash ring remaps only the keys that belonged to the
changed node, about `1/n` of them. Pure standard library.

```python
from hash_ring import HashRing, moved_keys

ring = HashRing(["cache-a", "cache-b", "cache-c", "cache-d"])

ring.get("user:42")                    # 'cache-d'
ring.replicas_for("user:42", 2)        # ['cache-d', 'cache-b'] — two machines
ring.distribution(keys)                # {'cache-a': 2753, 'cache-b': 2524, ...}
ring.imbalance(keys)                   # 1.10 — the worst node vs the average

grown = HashRing(ring.nodes() + ["cache-e"])
moved_keys(ring, grown, keys)          # ~19% of keys, all now on 'cache-e'
```

## Deterministic by design

Keys hash through BLAKE2b, not :func:`hash`. Python salts `hash()` per
interpreter, so a ring built on it would send the same key to a different node
after every restart — the exact failure a ring exists to prevent. Two rings
built from the same node names agree on every key, in any process, on any
machine, and the order nodes were added in does not matter.

```python
HashRing(["a", "b", "c"]).get("user:1") == HashRing(["c", "b", "a"]).get("user:1")
# True
```

Keys may be `str`, `bytes` or anything else — non-strings are stringified, so
`ring.get(42) == ring.get("42")`. Pass `hash_fn=` for a different hash (FNV, a
cluster-wide seeded digest), as long as it is deterministic.

## Virtual nodes, weights, replicas

Each node sits on a 64-bit ring at many points — 150 virtual nodes by default —
and a key belongs to the first point at or after its own hash, wrapping at the
top. More virtual nodes means a smoother split; with `replicas=1` and four
nodes one node can take over half the keys, and `replicas=500` pulls the split
back close to even.

Weights give a bigger machine a bigger share:

```python
ring = HashRing({"cache-small": 1, "cache-big": 3})   # 3x the keyspace
ring.set_weight("cache-small", 2)                     # rebalance later
```

`replicas_for(key, n)` walks the ring clockwise and skips nodes already chosen,
which is the preference list a replicated store uses to put copies on different
machines.

## API

| Name | Purpose |
| --- | --- |
| `HashRing(nodes=None, *, replicas=150, hash_fn=None)` | Build from names, a `{name: weight}` mapping, or `(name, weight)` pairs. |
| `ring.add_node(name, weight=1)` | Add a node; returns how many ring points it took. |
| `ring.remove_node(name)` / `ring.discard_node(name)` | Remove it; the first raises `KeyError`, the second returns a bool. |
| `ring.set_weight(name, weight)` | Re-weight by removing and re-adding — explicit, because it moves keys. |
| `ring.get(key)` / `ring.get_many(keys)` | The owning node, for one key or a batch. |
| `ring.replicas_for(key, count)` | Up to `count` distinct nodes, owner first. |
| `ring.distribution(keys)` | Key count per node, every node listed including empty ones. |
| `ring.imbalance(keys)` | Worst share ÷ average share; `1.0` is perfect. |
| `ring.nodes()` / `ring.weights()` / `ring.weight_of(name)` | Node names sorted, weights, one weight. |
| `ring.points` / `ring.vnode_count` / `ring.replicas` | The ring itself: sorted points, their count, vnodes per unit weight. |
| `len(ring)` / `name in ring` / `iter(ring)` | Node count, membership, sorted names. |
| `moved_keys(before, after, keys)` | Keys whose owner differs between two rings. |
| `default_hash(data)` | The BLAKE2b 64-bit hash, if you need to match it elsewhere. |

An empty ring raises `EmptyRingError` (a `LookupError`) rather than guessing a
node, and adding a name that is already on the ring raises instead of silently
re-weighting a live node.

## Edge cases that are handled

- **Hash collisions.** Two virtual nodes can land on the same point. The point
  is kept once per virtual node and owned by a list, so no node is lost, lookups
  stay deterministic (earliest-added wins), and removing one of them leaves the
  others intact.
- **Round the top.** A key hashing above the last point wraps to the first, so
  the keyspace is a true circle with no unowned gap.
- **Weights that round to nothing.** A weight small enough to round to zero
  virtual nodes still gets one, so the node is never silently dropped.
- **Fewer nodes than replicas.** `replicas_for` returns every node instead of
  repeating one.

## How it works

The ring is a sorted list of 64-bit points with a `dict` from point to the nodes
sitting on it. A lookup hashes the key and does one `bisect`; a virtual node
collision costs one extra list index. Adding a node inserts `replicas * weight`
points; removing one walks that node's own point list, so no scan of the ring is
needed. `distribution` and `imbalance` are one pass over the keys you pass in.

## Running

```bash
cd python/hash-ring
python example.py        # 10k keys over 4 nodes, then grow and shrink the ring
python -m pytest         # 48 tests
```

The suite covers determinism across rings and insertion orders, key type
handling, evenness of the split, weights, the remapping cost of adding and
removing a node, replica distinctness, ring structure, every validation error,
forced hash collisions, and a seeded randomised check of 20 rings against a
brute-force walk of the sorted points.

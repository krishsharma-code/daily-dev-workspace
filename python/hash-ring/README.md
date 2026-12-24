# hash-ring

Consistent hashing: a ring of virtual nodes that keeps a key on the same
server when the server list changes.

`hash(key) % len(servers)` sends a different server to almost every key the
moment a server is added or removed — a fifth cache in a four-cache pool
re-shuffles about 80% of the traffic, and every one of those keys is a cache
miss. A consistent-hash ring places each server at many points around a
circle and gives a key to the first point clockwise from it. Adding one server
then moves only the keys that land on that server's points, roughly `1/N` of
them. Standard library only.

```python
from hash_ring import HashRing

ring = HashRing(["cache-a", "cache-b", "cache-c"])
ring.get_node("user:42")              # 'cache-a'
ring.get_nodes("user:42", n=2)        # ('cache-a', 'cache-c') — primary, replica
ring.load(["user:1", "user:2"])       # {'cache-a': 1, 'cache-b': 1, 'cache-c': 0}
```

## The trade

| | `hash % N` | consistent-hash ring |
| --- | --- | --- |
| Keys moved when one server of 4 is added | ~80% | ~20% |
| Keys moved when one server of 4 is removed | ~75% | ~20% (exactly that server's keys) |
| Extra state | none | the ring, rebuilt from the node list |
| Uneven servers | no way to say | `weight` gives a node more points |

The ring does not make the load perfectly even: with 160 points per node a
three-node ring lands within a few percent of a third each, not on it exactly.
Raising `replicas` narrows the gap at the cost of more points to search.

## How it works

Each node is placed at `replicas` positions around a 64-bit circle. Position
`i` of node `name` is the hash of `b"node\0" + name + b"#" + i`, and a key's
position is the hash of `b"key\0" + key`; the prefixes keep a key from ever
colliding with a point. The positions are kept sorted, so a lookup is one
binary search: the owner is the first point at or after the key's position,
wrapping to the first point when the key falls past the last one.

The default hasher is a 64-bit BLAKE2b digest, not Python's `hash()`, which is
salted per process. The same node list and keys therefore produce the same
mapping in every process, on every machine, after every restart.

## API

### `HashRing(nodes=(), *, replicas=160, hasher=default_hasher)`

`nodes` is an iterable of names (each weight 1) or a mapping of name to weight.
`replicas` is how many virtual points a weight-1 node gets. `hasher` maps
`bytes` to an `int` and defaults to `default_hasher`.

| Name | Purpose |
| --- | --- |
| `add_node(node, weight=1.0)` | Add a node; returns the number of points it was given. |
| `remove_node(node)` | Remove a node; returns the number of points it held. |
| `get_node(key)` | The owning node, or `None` on an empty ring. |
| `get_nodes(key, n=1)` | The first `n` **distinct** nodes clockwise — primary, then replicas. |
| `partition(keys)` | Group keys by owning node, keeping input order inside each group. |
| `load(keys)` | Count keys per node; every node appears, even at zero. |
| `compare(other, keys)` | A `Rebalance` report of how many keys would move and where. |
| `hash_key(key)` | The ring position a key hashes to. |
| `nodes`, `node_count`, `point_count`, `replicas` | The ring as built. |
| `points` | Every `(position, node)` point, clockwise from 0. |
| `weight(node)`, `share(node)`, `point_count_for(node)` | One node's weight, fraction of the ring, and point count. |
| `copy()` | An independent ring with the same nodes, weights and hasher. |
| `node in ring` | Is this node in the ring? |

Keys are `str` (encoded UTF-8) or `bytes`; a `str` and its UTF-8 bytes are the
same key. Weights must be finite numbers greater than 0. `replicas` must be an
int of at least 1.

### `Rebalance`

The result of `compare`: `total`, `moved`, `gained` (node to keys it took),
`lost` (node to keys it gave up), and the properties `moved_fraction` and
`moved_percent`.

```python
before = HashRing(["n1", "n2", "n3", "n4"])
after = before.copy()
after.add_node("n5")

report = before.compare(after, keys)
report.moved_fraction   # ~0.20, not ~0.80
report.gained           # {'n5': 4201}
```

## Errors

Everything raises `HashRingError`, a `ValueError` subclass:

```python
>>> HashRing(["a"], replicas=0)
HashRingError: replicas must be at least 1, got 0
>>> HashRing(["a"]).get_node(42)
HashRingError: key must be str or bytes, got int
>>> HashRing(["a"]).remove_node("b")
HashRingError: node not in ring: 'b'
```

## Run the demo

```bash
cd python/hash-ring
python example.py
```

Every key comes from a fixed pattern, so the output is identical on every
machine: a three-node ring's 480 points, a lookup with positions, the load
split over 20,000 keys, a 2:1 weighted ring, adding a fifth node (21% of keys
moved, all of them to the new node), removing a node (exactly the keys it
owned moved), and primary-plus-backup selection.

## Run the tests

```bash
cd python/hash-ring
python -m pytest
```

70 tests plus the module's doctests: point placement and ordering, the 64-bit
range, weight scaling, ring shares, lookup against a manual scan of the points,
the wrap-around and exact-boundary cases, insertion-order independence,
`get_nodes` distinctness and ordering, distribution and weighted load over
20,000 keys, the rebalancing report for an added and a removed node,
remove-then-re-add restoring the same layout, copy independence, a subprocess
check that the mapping is identical under three `PYTHONHASHSEED` values, and
every parameter, node, weight, key and `n` refusal. `pytest` is needed only to
run the suite.

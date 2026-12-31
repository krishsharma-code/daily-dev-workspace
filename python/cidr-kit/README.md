# cidr-kit

IPv4 CIDR arithmetic on plain integers — no third-party dependencies.

A `Cidr` is an immutable, hashable, sortable block of IPv4 addresses. The module
answers the questions allowlists, VPC plans and firewall reviews actually ask:
does this block contain that one, can these blocks be merged, and what is left
of a block once you punch holes in it.

## Quick start

```python
from cidr_kit import Cidr, collapse, exclude, parse, range_to_cidrs

block = parse("192.168.1.10/24")     # host bits masked off
print(block)                         # 192.168.1.0/24
print(block.network_address)         # 192.168.1.0
print(block.broadcast_address)       # 192.168.1.255
print(block.num_hosts)               # 254

parse("10.0.0.1/24", strict=True)    # raises CidrError: host bits set

"10.1.2.3" in parse("10.0.0.0/8")    # True
parse("10.1.0.0/16") in parse("10.0.0.0/8")   # True
parse("10.0.0.0/8").overlaps(parse("10.1.0.0/16"))  # True

[str(b) for b in parse("10.0.0.0/8").split(10)]
# ['10.0.0.0/10', '10.64.0.0/10', '10.128.0.0/10', '10.192.0.0/10']

[str(b) for b in collapse(["10.0.0.0/25", "10.0.0.128/25"])]
# ['10.0.0.0/24']

[str(b) for b in exclude("10.0.0.0/24", ["10.0.0.128/25"])]
# ['10.0.0.0/25']

[str(b) for b in range_to_cidrs("192.168.1.0", "192.168.1.255")]
# ['192.168.1.0/24']
```

## What is in the box

| Name | What it does |
| --- | --- |
| `Cidr.parse(text, strict=False)` | Parse `a.b.c.d/len` (or a bare address as `/32`, or a dotted netmask). `strict=True` rejects host bits instead of masking them. |
| `Cidr.from_int(value, prefixlen)` | Build a block from its network integer. |
| `Cidr` properties | `network`, `broadcast`, `netmask`, `hostmask`, `network_address`, `broadcast_address`, `netmask_address`, `hostmask_address`, `num_addresses`, `num_hosts`. |
| `Cidr.hosts(limit=None)` | Lazily yield usable host addresses (`/31` keeps both, `/32` keeps one). |
| `contains_ip`, `contains`, `overlaps`, `subnet_of`, `supernet_of` | Block relations. `ip in block` and `block2 in block` work too; invalid text is `False` rather than an error. |
| `split(new_prefix)` / `supernet(new_prefix)` | Cut a block into equal pieces / widen it. |
| `collapse(items)` | Smallest sorted list of blocks covering the same addresses. |
| `exclude(base, removals)` | `base` minus every removal, as minimal CIDRs. |
| `range_to_cidrs(start_ip, end_ip)` | Smallest sorted list of CIDRs covering an inclusive address range. |
| `parse`, `is_valid` | Module-level shortcuts; `is_valid` never raises. |

Parsing rejects what is easy to misread: leading zeros in an octet (`010.0.0.0`),
octets above 255, prefix lengths outside 0–32, non-contiguous dotted netmasks,
and non-string input. Every failure raises `CidrError` (a `ValueError`).

`split()` refuses a request that would produce more than 2^20 blocks, so a typo
cannot exhaust memory; split in smaller steps instead.

## Run the tests and the demo

```bash
cd python/cidr-kit
python -m pytest -q      # all tests, including the module doctests
python example.py        # deterministic walkthrough of every feature
```

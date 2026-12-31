"""Runnable demo for cidr_kit: anatomy, membership, splitting, set operations.

    python example.py

The output is deterministic, so it can be diffed between runs.
"""

from cidr_kit import Cidr, CidrError, collapse, exclude, range_to_cidrs

RULE = "=" * 66


def section(title):
    print()
    print(title)
    print("-" * len(title))


def anatomy():
    section("Anatomy of 192.168.1.0/24")
    block = Cidr.parse("192.168.1.0/24")
    print(f"  block          {block}")
    print(f"  network        {block.network_address}")
    print(f"  broadcast      {block.broadcast_address}")
    print(f"  netmask        {block.netmask_address}")
    print(f"  hostmask       {block.hostmask_address}")
    print(f"  addresses      {block.num_addresses}")
    print(f"  usable hosts   {block.num_hosts}")
    print(f"  first hosts    {', '.join(block.hosts(limit=3))}")


def membership():
    section("Membership and overlap")
    office = Cidr.parse("10.20.0.0/16")
    vpn = Cidr.parse("10.20.5.0/24")
    guest = Cidr.parse("10.21.0.0/16")
    rows = [
        (f"{vpn} inside {office}", vpn in office),
        (f"10.20.5.7 inside {office}", "10.20.5.7" in office),
        (f"{guest} overlaps {office}", guest.overlaps(office)),
        (f"{vpn} subnet of {office}", vpn.subnet_of(office)),
        (f"{office} supernet of {vpn}", office.supernet_of(vpn)),
    ]
    for label, answer in rows:
        print(f"  {label:<44} {answer}")


def splitting():
    section("Splitting 10.20.0.0/16 into /18s")
    for piece in Cidr.parse("10.20.0.0/16").split(18):
        print(f"  {piece}   {piece.num_hosts} hosts")


def set_ops():
    section("Collapsing an allowlist")
    allowlist = [
        "203.0.113.0/25",
        "203.0.113.128/25",
        "203.0.113.0/24",  # duplicate of the two above
        "198.51.100.0/24",
        "198.51.101.0/24",
    ]
    for block in collapse(allowlist):
        print(f"  {block}")

    section("Carving an exception out of 203.0.113.0/24")
    for block in exclude("203.0.113.0/24", ["203.0.113.64/26", "203.0.113.200/32"]):
        print(f"  {block}")

    section("A host range as CIDRs")
    for block in range_to_cidrs("192.168.10.5", "192.168.10.20"):
        print(f"  {block}")

    section("Refusals")
    for text in ("10.0.0.0/33", "10.0.0.256/24", "010.0.0.0/8", "not-an-ip"):
        try:
            Cidr.parse(text)
        except CidrError as exc:
            print(f"  {text!r}: {exc}")
    try:
        Cidr.parse("10.0.0.1/24", strict=True)
    except CidrError as exc:
        print(f"  strict: {exc}")


if __name__ == "__main__":
    print(RULE)
    print("cidr_kit demo")
    print(RULE)
    anatomy()
    membership()
    splitting()
    set_ops()
    print()
    print(RULE)

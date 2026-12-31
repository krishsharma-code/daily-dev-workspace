"""Tests for Cidr properties, relations, splitting and ordering."""

import pytest

from cidr_kit import Cidr, CidrError


# --------------------------------------------------------------------------
# Addresses and counts
# --------------------------------------------------------------------------


def test_network_and_broadcast_of_a_slash_24():
    block = Cidr.parse("192.168.1.0/24")
    assert block.network_address == "192.168.1.0"
    assert block.broadcast_address == "192.168.1.255"
    assert block.network == 0xC0A80100
    assert block.broadcast == 0xC0A801FF


def test_netmask_and_hostmask():
    block = Cidr.parse("172.16.0.0/12")
    assert block.netmask_address == "255.240.0.0"
    assert block.hostmask_address == "0.15.255.255"
    assert block.netmask | block.hostmask == 0xFFFFFFFF


@pytest.mark.parametrize(
    "text, addresses, hosts",
    [
        ("0.0.0.0/0", 1 << 32, (1 << 32) - 2),
        ("10.0.0.0/8", 1 << 24, (1 << 24) - 2),
        ("192.168.1.0/24", 256, 254),
        ("192.168.1.0/30", 4, 2),
        ("192.168.1.0/31", 2, 2),
        ("192.168.1.7/32", 1, 1),
    ],
)
def test_address_and_host_counts(text, addresses, hosts):
    block = Cidr.parse(text)
    assert block.num_addresses == addresses
    assert block.num_hosts == hosts


def test_broadcast_of_zero_prefix_is_the_last_address():
    assert Cidr.parse("0.0.0.0/0").broadcast_address == "255.255.255.255"


# --------------------------------------------------------------------------
# hosts()
# --------------------------------------------------------------------------


def test_hosts_of_a_slash_24_skips_network_and_broadcast():
    hosts = list(Cidr.parse("192.168.1.0/24").hosts())
    assert len(hosts) == 254
    assert hosts[0] == "192.168.1.1"
    assert hosts[-1] == "192.168.1.254"


def test_hosts_of_a_slash_30():
    assert list(Cidr.parse("10.0.0.0/30").hosts()) == ["10.0.0.1", "10.0.0.2"]


def test_hosts_of_a_slash_31_keeps_both_addresses():
    assert list(Cidr.parse("10.0.0.0/31").hosts()) == ["10.0.0.0", "10.0.0.1"]


def test_hosts_of_a_slash_32_is_the_single_address():
    assert list(Cidr.parse("10.0.0.5/32").hosts()) == ["10.0.0.5"]


def test_hosts_limit_and_laziness():
    block = Cidr.parse("10.0.0.0/8")
    assert list(block.hosts(limit=3)) == ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
    assert list(block.hosts(limit=0)) == []
    # A /8 has 16M hosts; taking the first two must not build the whole list.
    assert list(block.hosts(limit=2)) == ["10.0.0.1", "10.0.0.2"]


def test_hosts_rejects_a_bad_limit():
    block = Cidr.parse("10.0.0.0/24")
    with pytest.raises(CidrError):
        list(block.hosts(limit=-1))
    with pytest.raises(CidrError):
        list(block.hosts(limit=True))


# --------------------------------------------------------------------------
# Membership and relations
# --------------------------------------------------------------------------


def test_contains_ip():
    block = Cidr.parse("10.0.0.0/8")
    assert block.contains_ip("10.0.0.0") is True
    assert block.contains_ip("10.255.255.255") is True
    assert block.contains_ip("11.0.0.0") is False
    assert block.contains_ip("9.255.255.255") is False


def test_contains_block():
    outer = Cidr.parse("10.0.0.0/8")
    inner = Cidr.parse("10.1.0.0/16")
    assert outer.contains(inner) is True
    assert inner.contains(outer) is False
    assert outer.contains(outer) is True
    assert outer.contains("10.1.0.0/16") is True


def test_in_operator_accepts_addresses_blocks_and_junk():
    block = Cidr.parse("10.0.0.0/8")
    assert "10.1.2.3" in block
    assert "11.1.2.3" not in block
    assert Cidr.parse("10.1.0.0/16") in block
    assert "10.1.0.0/16" in block
    assert "10.0.0.0/7" not in block
    assert "not-an-ip" not in block
    assert "10.0.0.0/99" not in block
    assert 42 not in block


def test_overlaps():
    a = Cidr.parse("10.0.0.0/8")
    b = Cidr.parse("10.1.0.0/16")
    c = Cidr.parse("11.0.0.0/8")
    assert a.overlaps(b) is True
    assert b.overlaps(a) is True
    assert a.overlaps(c) is False
    assert a.overlaps(a) is True


def test_subnet_and_supernet():
    outer = Cidr.parse("10.0.0.0/8")
    inner = Cidr.parse("10.1.0.0/16")
    assert inner.subnet_of(outer) is True
    assert outer.subnet_of(inner) is False
    assert outer.supernet_of(inner) is True
    assert inner.supernet_of(outer) is False
    assert outer.subnet_of(outer) is True
    assert outer.supernet_of(outer) is True


def test_relations_accept_strings():
    outer = Cidr.parse("10.0.0.0/8")
    assert outer.overlaps("10.1.0.0/16") is True
    assert outer.supernet_of("10.1.0.0/16") is True
    assert Cidr.parse("10.1.0.0/16").subnet_of("10.0.0.0/8") is True


def test_relations_reject_bad_strings():
    block = Cidr.parse("10.0.0.0/8")
    for call in (block.contains, block.overlaps, block.subnet_of, block.supernet_of):
        with pytest.raises(CidrError):
            call("not-a-block")


# --------------------------------------------------------------------------
# split / supernet
# --------------------------------------------------------------------------


def test_split_into_four():
    pieces = Cidr.parse("10.0.0.0/24").split(26)
    assert [str(p) for p in pieces] == [
        "10.0.0.0/26",
        "10.0.0.64/26",
        "10.0.0.128/26",
        "10.0.0.192/26",
    ]


def test_split_with_same_prefix_returns_one_block():
    block = Cidr.parse("10.0.0.0/24")
    assert block.split(24) == [block]


def test_split_into_hosts():
    pieces = Cidr.parse("10.0.0.0/30").split(32)
    assert [str(p) for p in pieces] == [
        "10.0.0.0/32",
        "10.0.0.1/32",
        "10.0.0.2/32",
        "10.0.0.3/32",
    ]


def test_split_pieces_tile_the_original():
    block = Cidr.parse("172.16.0.0/12")
    pieces = block.split(16)
    assert len(pieces) == 16
    assert sum(p.num_addresses for p in pieces) == block.num_addresses
    assert pieces[0].network == block.network
    assert pieces[-1].broadcast == block.broadcast


def test_split_refuses_invalid_prefixes():
    block = Cidr.parse("10.0.0.0/24")
    with pytest.raises(CidrError):
        block.split(23)
    with pytest.raises(CidrError):
        block.split(33)
    with pytest.raises(CidrError):
        block.split("26")


def test_split_refuses_a_memory_bomb():
    block = Cidr.parse("10.0.0.0/8")
    with pytest.raises(CidrError) as excinfo:
        block.split(32)
    assert "split in smaller steps" in str(excinfo.value)


def test_supernet_widens_and_masks():
    inner = Cidr.parse("10.1.2.0/24")
    assert str(inner.supernet(16)) == "10.1.0.0/16"
    assert str(inner.supernet(8)) == "10.0.0.0/8"
    assert inner.supernet(24) == inner


def test_supernet_refuses_to_narrow():
    block = Cidr.parse("10.0.0.0/24")
    with pytest.raises(CidrError):
        block.supernet(25)
    with pytest.raises(CidrError):
        block.supernet(-1)


# --------------------------------------------------------------------------
# Value semantics
# --------------------------------------------------------------------------


def test_str_and_repr_are_canonical():
    block = Cidr.parse("10.1.2.3/8")
    assert str(block) == "10.0.0.0/8"
    assert repr(block) == "Cidr('10.0.0.0/8')"


def test_equality_and_hashing():
    a = Cidr.parse("10.0.0.1/24")
    b = Cidr.parse("10.0.0.200/24")
    c = Cidr.parse("10.0.0.0/25")
    assert a == b
    assert hash(a) == hash(b)
    assert a != c
    assert len({a, b, c}) == 2
    assert a != "10.0.0.0/24"


def test_sorting_is_by_network_then_prefix():
    blocks = [
        Cidr.parse("10.0.0.0/16"),
        Cidr.parse("192.168.0.0/16"),
        Cidr.parse("10.0.0.0/8"),
        Cidr.parse("10.1.0.0/16"),
    ]
    ordered = [str(b) for b in sorted(blocks)]
    assert ordered == ["10.0.0.0/8", "10.0.0.0/16", "10.1.0.0/16", "192.168.0.0/16"]


def test_comparisons_with_other_types_are_not_implemented():
    block = Cidr.parse("10.0.0.0/8")
    with pytest.raises(TypeError):
        block < "10.0.0.0/8"

"""Tests for parsing IPv4 addresses, prefixes, netmasks and refusals."""

import pytest

from cidr_kit import Cidr, CidrError, is_valid, parse


# --------------------------------------------------------------------------
# Accepted forms
# --------------------------------------------------------------------------


def test_plain_block():
    block = Cidr.parse("192.168.1.0/24")
    assert block.network_address == "192.168.1.0"
    assert block.prefixlen == 24
    assert str(block) == "192.168.1.0/24"


def test_host_bits_are_masked_off_by_default():
    assert Cidr.parse("192.168.1.77/24") == Cidr.parse("192.168.1.0/24")
    assert Cidr.parse("10.1.2.3/8").network_address == "10.0.0.0"


def test_bare_address_is_a_single_host():
    block = Cidr.parse("10.1.2.3")
    assert block.prefixlen == 32
    assert block.network_address == block.broadcast_address == "10.1.2.3"
    assert block.num_hosts == 1


def test_whitespace_is_tolerated():
    assert Cidr.parse("  10.0.0.0/8  ") == Cidr.parse("10.0.0.0/8")


def test_zero_prefix_is_the_whole_space():
    block = Cidr.parse("0.0.0.0/0")
    assert block.network == 0
    assert block.broadcast == 0xFFFFFFFF
    assert block.num_addresses == 1 << 32


@pytest.mark.parametrize(
    "mask, prefixlen",
    [
        ("255.0.0.0", 8),
        ("255.255.0.0", 16),
        ("255.255.255.0", 24),
        ("255.255.255.252", 30),
        ("255.255.255.255", 32),
        ("0.0.0.0", 0),
        ("128.0.0.0", 1),
    ],
)
def test_dotted_netmask_is_accepted(mask, prefixlen):
    assert Cidr.parse(f"10.0.0.0/{mask}").prefixlen == prefixlen


def test_parse_shortcut_matches_classmethod():
    assert parse("172.16.0.0/12") == Cidr.parse("172.16.0.0/12")


# --------------------------------------------------------------------------
# Strict mode
# --------------------------------------------------------------------------


def test_strict_accepts_an_aligned_block():
    assert Cidr.parse("10.0.0.0/8", strict=True) == Cidr.parse("10.0.0.0/8")


def test_strict_rejects_host_bits():
    with pytest.raises(CidrError) as excinfo:
        Cidr.parse("10.0.0.1/24", strict=True)
    assert "10.0.0.0/24" in str(excinfo.value)


def test_strict_accepts_a_bare_address():
    assert Cidr.parse("10.0.0.1", strict=True).prefixlen == 32


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "not-an-ip",
        "10.0.0",
        "10.0.0.0.0",
        "10.0.0.256/24",
        "10.0.0.300",
        "10.0.0.-1/24",
        "10.0.0.a/24",
        "10.0.0.0/33",
        "10.0.0.0/-1",
        "10.0.0.0/",
        "10.0.0.0/24/24",
        "10.0.0.0/abc",
        "10.0.0.0/08",
        "010.0.0.0/8",
        "10.0.0.01/24",
        "10.0.0.0/255.0.255.0",
        "10.0.0.0/255.255.255.1",
    ],
)
def test_invalid_text_raises(text):
    with pytest.raises(CidrError):
        Cidr.parse(text)


def test_non_string_input_is_rejected():
    for value in (None, 123, b"10.0.0.0/8", ["10.0.0.0/8"]):
        with pytest.raises(CidrError):
            Cidr.parse(value)


def test_non_ascii_digits_are_rejected():
    with pytest.raises(CidrError):
        Cidr.parse("١٠.0.0.0/8")
    with pytest.raises(CidrError):
        Cidr.parse("10.0.0.0/٢٤")


# --------------------------------------------------------------------------
# Construction from integers
# --------------------------------------------------------------------------


def test_from_int_masks_host_bits():
    block = Cidr.from_int(0x0A010203, 24)
    assert str(block) == "10.1.2.0/24"


def test_constructor_validates_inputs():
    with pytest.raises(CidrError):
        Cidr(0, 33)
    with pytest.raises(CidrError):
        Cidr(0, -1)
    with pytest.raises(CidrError):
        Cidr(-1, 24)
    with pytest.raises(CidrError):
        Cidr(1 << 32, 24)
    with pytest.raises(CidrError):
        Cidr(True, 24)
    with pytest.raises(CidrError):
        Cidr(0, True)
    with pytest.raises(CidrError):
        Cidr("10.0.0.0", 24)


# --------------------------------------------------------------------------
# is_valid
# --------------------------------------------------------------------------


def test_is_valid_accepts_good_text():
    assert is_valid("10.0.0.0/8") is True
    assert is_valid("10.0.0.1/24") is True
    assert is_valid("10.0.0.1/24", strict=True) is False


def test_is_valid_rejects_bad_text_without_raising():
    assert is_valid("10.0.0.0/33") is False
    assert is_valid("nope") is False
    assert is_valid(None) is False
    assert is_valid(42) is False

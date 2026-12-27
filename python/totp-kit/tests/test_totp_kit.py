"""Tests for totp_kit, anchored on the RFC 4226 and RFC 6238 test vectors."""

from datetime import datetime, timezone

import pytest

import totp_kit
from totp_kit import (
    DEFAULT_DIGITS,
    DEFAULT_PERIOD,
    OtpauthURI,
    TotpError,
    decode_secret,
    encode_secret,
    generate_secret,
    hotp,
    normalise_secret,
    otpauth_uri,
    parse_otpauth_uri,
    remaining_seconds,
    time_step,
    totp,
    verify,
)

# ASCII "12345678901234567890" — the RFC 4226 / RFC 6238 SHA-1 seed.
SHA1_SEED = b"12345678901234567890"
SHA1_SECRET = encode_secret(SHA1_SEED)
# RFC 6238 Appendix B seeds for the larger hash functions.
SHA256_SECRET = encode_secret(b"12345678901234567890123456789012")
SHA512_SECRET = encode_secret(
    b"1234567890123456789012345678901234567890123456789012345678901234"
)


# --------------------------------------------------------------------------
# RFC 4226 HOTP vectors
# --------------------------------------------------------------------------

RFC4226_CODES = [
    "755224", "287082", "359152", "969429", "338314",
    "254676", "287922", "162583", "399871", "520489",
]


@pytest.mark.parametrize("counter,expected", list(enumerate(RFC4226_CODES)))
def test_hotp_rfc4226_vectors(counter, expected):
    assert hotp(SHA1_SECRET, counter) == expected


def test_hotp_digits_change_the_modulus():
    # The same counter read at 8 digits is the RFC 6238 SHA-1 vector for t=59.
    assert hotp(SHA1_SECRET, 1, digits=6) == "287082"
    assert hotp(SHA1_SECRET, 1, digits=8) == "94287082"


def test_hotp_accepts_raw_secret_spellings():
    # lower case, grouped and unpadded should all decode to the same key
    grouped = "gezd gnbv gy3t qojq gezd gnbv gy3t qojq"
    assert hotp(grouped, 0) == RFC4226_CODES[0]


# --------------------------------------------------------------------------
# RFC 6238 TOTP vectors
# --------------------------------------------------------------------------

RFC6238_VECTORS = [
    (59, "94287082", "46119246", "90693936"),
    (1111111109, "07081804", "68084774", "25091201"),
    (1111111111, "14050471", "67062674", "99943326"),
    (1234567890, "89005924", "91819424", "93441116"),
    (2000000000, "69279037", "90698825", "38618901"),
    (20000000000, "65353130", "77737706", "47863826"),
]


@pytest.mark.parametrize("at,sha1,sha256,sha512", RFC6238_VECTORS)
def test_totp_rfc6238_vectors(at, sha1, sha256, sha512):
    assert totp(SHA1_SECRET, at=at, digits=8, algorithm="sha1") == sha1
    assert totp(SHA256_SECRET, at=at, digits=8, algorithm="sha256") == sha256
    assert totp(SHA512_SECRET, at=at, digits=8, algorithm="sha512") == sha512


def test_totp_accepts_datetime_and_algorithm_aliases():
    moment = datetime.fromtimestamp(59, tz=timezone.utc)
    assert totp(SHA1_SECRET, at=moment, digits=8) == "94287082"
    assert totp(SHA1_SECRET, at=moment, digits=8, algorithm="SHA-1") == "94287082"
    assert totp(SHA256_SECRET, at=moment, digits=8, algorithm="SHA-256") == "46119246"


def test_naive_datetime_is_treated_as_utc():
    naive = datetime(1970, 1, 1, 0, 0, 59)
    assert totp(SHA1_SECRET, at=naive, digits=8) == "94287082"


def test_totp_changes_only_when_the_step_changes():
    base = totp(SHA1_SECRET, at=29.999)
    assert totp(SHA1_SECRET, at=0) == base
    assert totp(SHA1_SECRET, at=30) != base


# --------------------------------------------------------------------------
# Time-step helpers
# --------------------------------------------------------------------------

def test_time_step_floors():
    assert time_step(0) == 0
    assert time_step(29.99) == 0
    assert time_step(30) == 1
    assert time_step(59, period=30) == 1
    assert time_step(59, period=60) == 0


def test_time_step_negative_time_uses_floor_not_truncation():
    assert time_step(-1) == -1
    assert time_step(-30) == -1
    assert time_step(-31) == -2


def test_remaining_seconds():
    assert remaining_seconds(at=0) == 30
    assert remaining_seconds(at=29.5) == pytest.approx(0.5)
    assert remaining_seconds(at=30) == 30
    assert remaining_seconds(at=59, period=60) == 1


@pytest.mark.parametrize("period", [0, -5, 1.5, True, "30"])
def test_invalid_period_rejected(period):
    with pytest.raises(TotpError):
        time_step(0, period=period)


# --------------------------------------------------------------------------
# Base32 secrets
# --------------------------------------------------------------------------

def test_secret_round_trip():
    for secret in (SHA1_SECRET, SHA256_SECRET, SHA512_SECRET):
        assert encode_secret(decode_secret(secret)) == secret
    assert decode_secret(SHA1_SECRET) == SHA1_SEED


def test_normalise_secret_strips_and_uppercases():
    assert normalise_secret("  jbsw-y3dp ehpk3pxp== ") == "JBSWY3DPEHPK3PXP"


@pytest.mark.parametrize("bad", ["", "   ", "!!!!", "ABC1", "bad secret!"])
def test_invalid_secret_rejected(bad):
    with pytest.raises(TotpError):
        normalise_secret(bad)


def test_decode_rejects_non_base32():
    with pytest.raises(TotpError):
        decode_secret("ABC1")


def test_generate_secret_shape_and_uniqueness():
    a = generate_secret()
    b = generate_secret()
    assert a != b
    assert len(a) == 32                      # 20 bytes -> 32 base32 chars
    assert decode_secret(a) == decode_secret(a)
    assert len(decode_secret(a)) == 20
    assert encode_secret(decode_secret(a)) == a

    small = generate_secret(10)
    assert len(decode_secret(small)) == 10


@pytest.mark.parametrize("num_bytes", [0, -1, 1.5, True, "20"])
def test_generate_secret_validates_size(num_bytes):
    with pytest.raises(TotpError):
        generate_secret(num_bytes)


# --------------------------------------------------------------------------
# Parameter validation
# --------------------------------------------------------------------------

@pytest.mark.parametrize("digits", [5, 9, 0, -1, 6.0, True, "6"])
def test_invalid_digits_rejected(digits):
    with pytest.raises(TotpError):
        hotp(SHA1_SECRET, 0, digits=digits)


@pytest.mark.parametrize("counter", [-1, 1.5, True, "1"])
def test_invalid_counter_rejected(counter):
    with pytest.raises(TotpError):
        hotp(SHA1_SECRET, counter)


def test_unsupported_algorithm_rejected():
    with pytest.raises(TotpError):
        hotp(SHA1_SECRET, 0, algorithm="md5")


@pytest.mark.parametrize("at", ["now", True, object()])
def test_invalid_at_rejected(at):
    with pytest.raises(TotpError):
        totp(SHA1_SECRET, at=at)


# --------------------------------------------------------------------------
# Verification
# --------------------------------------------------------------------------

NOW = 1_111_111_111  # the RFC 6238 vector time


def test_verify_accepts_current_code():
    code = totp(SHA1_SECRET, at=NOW)
    assert verify(code, SHA1_SECRET, at=NOW) is True


def test_verify_window_covers_adjacent_steps():
    code = totp(SHA1_SECRET, at=NOW - DEFAULT_PERIOD)
    assert verify(code, SHA1_SECRET, at=NOW, window=1) is True
    assert verify(code, SHA1_SECRET, at=NOW, window=0) is False

    two_back = totp(SHA1_SECRET, at=NOW - 2 * DEFAULT_PERIOD)
    assert verify(two_back, SHA1_SECRET, at=NOW, window=1) is False
    assert verify(two_back, SHA1_SECRET, at=NOW, window=2) is True


def test_verify_accepts_surrounding_whitespace():
    code = totp(SHA1_SECRET, at=NOW)
    assert verify(f"  {code} ", SHA1_SECRET, at=NOW) is True


def test_verify_accepts_bytes_code():
    code = totp(SHA1_SECRET, at=NOW).encode("ascii")
    assert verify(code, SHA1_SECRET, at=NOW) is True


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "12345a",
                                 "12345678", None, 123456, b"\xff\xfe"])
def test_verify_rejects_malformed_codes(bad):
    assert verify(bad, SHA1_SECRET, at=NOW) is False


def test_verify_rejects_wrong_code_of_right_shape():
    wrong = f"{(int(totp(SHA1_SECRET, at=NOW)) + 1) % 1_000_000:06d}"
    assert verify(wrong, SHA1_SECRET, at=NOW) is False


def test_verify_does_not_wrap_into_negative_steps():
    # at=0 with window=1 must not compute a code for step -1
    code = totp(SHA1_SECRET, at=0)
    assert verify(code, SHA1_SECRET, at=0, window=1) is True


def test_verify_still_raises_on_bad_secret():
    with pytest.raises(TotpError):
        verify("123456", "!!!!", at=NOW)


def test_verify_uses_constant_time_comparison(monkeypatch):
    calls = []
    real = totp_kit.hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(totp_kit.hmac, "compare_digest", spy)
    assert verify(totp(SHA1_SECRET, at=NOW), SHA1_SECRET, at=NOW) is True
    assert calls, "verify must compare codes with hmac.compare_digest"


# --------------------------------------------------------------------------
# otpauth:// URIs
# --------------------------------------------------------------------------

def test_otpauth_uri_totp_shape():
    uri = otpauth_uri(SHA1_SECRET, "krish@example.com", issuer="DailyDev",
                      digits=6, period=30)
    assert uri.startswith("otpauth://totp/DailyDev:krish@example.com?")
    assert "secret=" + SHA1_SECRET in uri
    assert "issuer=DailyDev" in uri
    assert "algorithm=SHA1" in uri
    assert "digits=6" in uri
    assert "period=30" in uri


def test_otpauth_uri_round_trip_totp():
    uri = otpauth_uri(SHA1_SECRET, "krish@example.com", issuer="DailyDev",
                      algorithm="sha256", digits=8, period=60)
    parsed = parse_otpauth_uri(uri)
    assert isinstance(parsed, OtpauthURI)
    assert parsed.type == "totp"
    assert parsed.account == "krish@example.com"
    assert parsed.issuer == "DailyDev"
    assert parsed.secret == SHA1_SECRET
    assert parsed.algorithm == "sha256"
    assert parsed.digits == 8
    assert parsed.period == 60
    assert parsed.counter is None
    assert parsed.label == "DailyDev:krish@example.com"


def test_otpauth_uri_round_trip_hotp():
    uri = otpauth_uri(SHA1_SECRET, "ops@example.com", issuer="VPN",
                      type="hotp", counter=7)
    parsed = parse_otpauth_uri(uri)
    assert parsed.type == "hotp"
    assert parsed.counter == 7
    assert parsed.account == "ops@example.com"
    assert parsed.issuer == "VPN"
    assert "counter=7" in uri
    assert "period=" not in uri


def test_otpauth_uri_without_issuer_has_plain_label():
    uri = otpauth_uri(SHA1_SECRET, "krish@example.com")
    parsed = parse_otpauth_uri(uri)
    assert parsed.issuer is None
    assert parsed.label == "krish@example.com"
    assert parsed.account == "krish@example.com"


def test_parse_issuer_falls_back_to_label_prefix():
    parsed = parse_otpauth_uri(
        f"otpauth://totp/Acme:alice@example.com?secret={SHA1_SECRET}"
    )
    assert parsed.issuer == "Acme"
    assert parsed.account == "alice@example.com"
    # defaults for everything the URI left out
    assert parsed.algorithm == "sha1"
    assert parsed.digits == DEFAULT_DIGITS
    assert parsed.period == DEFAULT_PERIOD


def test_parse_ignores_unknown_parameters():
    parsed = parse_otpauth_uri(
        f"otpauth://totp/Acme:alice?secret={SHA1_SECRET}&image=https%3A%2F%2Fx"
    )
    assert parsed.account == "alice"


def test_otpauth_uri_validates_inputs():
    with pytest.raises(TotpError):
        otpauth_uri(SHA1_SECRET, "")
    with pytest.raises(TotpError):
        otpauth_uri(SHA1_SECRET, "a", type="steam")
    with pytest.raises(TotpError):
        otpauth_uri(SHA1_SECRET, "a", issuer="Bad:Issuer")
    with pytest.raises(TotpError):
        otpauth_uri(SHA1_SECRET, "a", type="hotp")           # missing counter
    with pytest.raises(TotpError):
        otpauth_uri(SHA1_SECRET, "a", counter=3)             # counter on totp
    with pytest.raises(TotpError):
        otpauth_uri("!!!!", "a")


@pytest.mark.parametrize("uri", [
    "",
    "https://example.com/totp",
    "otpauth://steam/account?secret=JBSWY3DPEHPK3PXP",
    "otpauth://totp/?secret=JBSWY3DPEHPK3PXP",
    "otpauth://totp/account",                            # no secret
    "otpauth://totp/account?secret=!!!!",
    "otpauth://totp/account?secret=JBSWY3DPEHPK3PXP&digits=5",
    "otpauth://totp/account?secret=JBSWY3DPEHPK3PXP&digits=abc",
    "otpauth://totp/account?secret=JBSWY3DPEHPK3PXP&period=0",
    "otpauth://totp/account?secret=JBSWY3DPEHPK3PXP&algorithm=md5",
    "otpauth://hotp/account?secret=JBSWY3DPEHPK3PXP&counter=-1",
])
def test_parse_rejects_malformed_uris(uri):
    with pytest.raises(TotpError):
        parse_otpauth_uri(uri)


def test_parsed_uri_can_compute_the_code():
    uri = otpauth_uri(SHA1_SECRET, "krish@example.com", issuer="DailyDev")
    parsed = parse_otpauth_uri(uri)
    assert totp(parsed.secret, at=NOW, digits=parsed.digits,
                algorithm=parsed.algorithm, period=parsed.period) == \
        totp(SHA1_SECRET, at=NOW)

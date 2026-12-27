"""HOTP (RFC 4226) and TOTP (RFC 6238) one-time passwords, standard library only.

This module implements the two algorithms behind every authenticator app:

* **HOTP** — an HMAC over a moving counter, truncated to a short decimal code.
* **TOTP** — the same HOTP, but the counter is ``floor(time / period)``.

It also speaks the ``otpauth://`` URI format that QR codes carry, so a secret
can be turned into a URI and parsed back without losing any parameter.

    from totp_kit import totp, verify, otpauth_uri

    secret = "JBSWY3DPEHPK3PXP"
    code = totp(secret)                 # six digits for the current 30 s step
    verify(code, secret)                # True (accepts one step of drift)

    otpauth_uri(secret, "krish@example.com", issuer="Example")
    # 'otpauth://totp/Example:krish%40example.com?secret=...&issuer=Example&...'

Design notes
------------
* Verification is constant-time (``hmac.compare_digest``) and never leaks
  which step matched beyond the boolean answer.
* Secrets are base32 per RFC 4648. ``normalise_secret`` tolerates the things
  humans paste: lower case, spaces, hyphens and missing ``=`` padding.
* Nothing here stores secrets, enforces rate limits or replays protection;
  those belong to the caller. This is the maths, the parsing and the checks.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets as _secrets
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

__all__ = [
    "DEFAULT_ALGORITHM",
    "DEFAULT_DIGITS",
    "DEFAULT_PERIOD",
    "SUPPORTED_ALGORITHMS",
    "OtpauthURI",
    "TotpError",
    "decode_secret",
    "encode_secret",
    "generate_secret",
    "hotp",
    "normalise_secret",
    "otpauth_uri",
    "parse_otpauth_uri",
    "remaining_seconds",
    "time_step",
    "totp",
    "verify",
]

DEFAULT_DIGITS = 6
DEFAULT_PERIOD = 30
DEFAULT_ALGORITHM = "sha1"
SUPPORTED_ALGORITHMS = ("sha1", "sha256", "sha512")

_ALGORITHM_ALIASES = {
    "sha1": "sha1",
    "sha-1": "sha1",
    "sha256": "sha256",
    "sha-256": "sha256",
    "sha512": "sha512",
    "sha-512": "sha512",
}


class TotpError(ValueError):
    """Raised for an invalid secret, parameter, code or ``otpauth`` URI."""


# --------------------------------------------------------------------------
# Small validation helpers
# --------------------------------------------------------------------------

def _check_int(value, name, *, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TotpError(f"{name} must be an int, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise TotpError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise TotpError(f"{name} must be <= {maximum}, got {value}")
    return value


def _normalise_algorithm(algorithm):
    if not isinstance(algorithm, str):
        raise TotpError("algorithm must be a string such as 'sha1'")
    key = algorithm.strip().lower()
    try:
        return _ALGORITHM_ALIASES[key]
    except KeyError:
        raise TotpError(
            f"unsupported algorithm {algorithm!r}; "
            f"expected one of {', '.join(SUPPORTED_ALGORITHMS)}"
        ) from None


def _to_timestamp(at):
    """Accept ``None``, seconds, or a ``datetime`` and return epoch seconds."""
    if at is None:
        return time.time()
    if isinstance(at, datetime):
        if at.tzinfo is None:  # naive datetimes are treated as UTC
            at = at.replace(tzinfo=timezone.utc)
        return at.timestamp()
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        raise TotpError(f"at must be a number or datetime, got {type(at).__name__}")
    return float(at)


# --------------------------------------------------------------------------
# Base32 secrets
# --------------------------------------------------------------------------

def normalise_secret(secret):
    """Return the canonical upper-case, unpadded base32 form of *secret*.

    Whitespace and hyphens are removed (people paste secrets grouped in
    blocks), the text is upper-cased and ``=`` padding is dropped. Invalid
    characters or an empty result raise :class:`TotpError`.
    """
    if isinstance(secret, (bytes, bytearray)):
        try:
            secret = secret.decode("ascii")
        except UnicodeDecodeError:
            raise TotpError("secret bytes must be ASCII") from None
    if not isinstance(secret, str):
        raise TotpError(f"secret must be a string, got {type(secret).__name__}")

    cleaned = "".join(ch for ch in secret if not ch.isspace() and ch != "-").upper()
    cleaned = cleaned.rstrip("=")
    if not cleaned:
        raise TotpError("secret is empty")
    if any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for ch in cleaned):
        raise TotpError("secret contains characters outside the base32 alphabet")
    return cleaned


def decode_secret(secret):
    """Decode a base32 secret into raw key bytes."""
    normalised = normalise_secret(secret)
    padding = "=" * ((8 - len(normalised) % 8) % 8)
    try:
        return base64.b32decode(normalised + padding)
    except (binascii.Error, ValueError) as exc:
        raise TotpError(f"secret is not valid base32: {exc}") from None


def encode_secret(data):
    """Encode raw key *data* (bytes) as unpadded upper-case base32."""
    if not isinstance(data, (bytes, bytearray)):
        raise TotpError("data must be bytes")
    if not data:
        raise TotpError("data is empty")
    return base64.b32encode(bytes(data)).decode("ascii").rstrip("=")


def generate_secret(num_bytes=20):
    """Generate a fresh random base32 secret.

    The default is 20 bytes (160 bits), the size RFC 4226 recommends for
    HMAC-SHA1 and what most authenticator apps expect.
    """
    _check_int(num_bytes, "num_bytes", minimum=1, maximum=1024)
    return encode_secret(_secrets.token_bytes(num_bytes))


# --------------------------------------------------------------------------
# Time steps
# --------------------------------------------------------------------------

def time_step(at=None, period=DEFAULT_PERIOD):
    """Return the integer counter for *at*: ``floor(timestamp / period)``."""
    _check_int(period, "period", minimum=1)
    return int(_to_timestamp(at) // period)


def remaining_seconds(at=None, period=DEFAULT_PERIOD):
    """Seconds until the current code rolls over (0 < value <= period)."""
    _check_int(period, "period", minimum=1)
    timestamp = _to_timestamp(at)
    step = int(timestamp // period)
    return (step + 1) * period - timestamp


# --------------------------------------------------------------------------
# HOTP / TOTP
# --------------------------------------------------------------------------

def hotp(secret, counter, digits=DEFAULT_DIGITS, algorithm=DEFAULT_ALGORITHM):
    """Compute the HOTP value for *counter* as a zero-padded decimal string.

    Implements the dynamic truncation of RFC 4226 section 5.3: take the low
    nibble of the last HMAC byte as an offset, read four bytes from there,
    mask the sign bit and take the value modulo ``10 ** digits``.
    """
    _check_int(counter, "counter", minimum=0)
    _check_int(digits, "digits", minimum=6, maximum=8)
    algorithm = _normalise_algorithm(algorithm)
    key = decode_secret(secret)

    mac = hmac.new(key, struct.pack(">Q", counter), digestmod=algorithm).digest()
    offset = mac[-1] & 0x0F
    truncated = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(truncated % (10 ** digits)).zfill(digits)


def totp(secret, at=None, period=DEFAULT_PERIOD, digits=DEFAULT_DIGITS,
         algorithm=DEFAULT_ALGORITHM):
    """Compute the TOTP value for the time step containing *at*."""
    counter = time_step(at, period)
    return hotp(secret, counter, digits=digits, algorithm=algorithm)


def verify(code, secret, at=None, period=DEFAULT_PERIOD, digits=DEFAULT_DIGITS,
           algorithm=DEFAULT_ALGORITHM, window=1):
    """Check *code* against the steps within ``±window`` of the current time.

    The comparison is constant-time. A malformed code (wrong length, not
    digits, not a string) is simply ``False`` rather than an error, so callers
    can feed it straight from a form field. An invalid *secret* or *window*
    still raises :class:`TotpError` — that is a configuration bug.
    """
    _check_int(window, "window", minimum=0, maximum=10)
    _check_int(period, "period", minimum=1)
    _check_int(digits, "digits", minimum=6, maximum=8)

    if isinstance(code, (bytes, bytearray)):
        try:
            code = code.decode("ascii")
        except UnicodeDecodeError:
            return False
    if not isinstance(code, str):
        return False
    candidate = code.strip()
    if len(candidate) != digits or not candidate.isdigit():
        return False

    now_step = time_step(at, period)
    for step in range(now_step - window, now_step + window + 1):
        if step < 0:
            continue
        expected = hotp(secret, step, digits=digits, algorithm=algorithm)
        if hmac.compare_digest(candidate, expected):
            return True
    return False


# --------------------------------------------------------------------------
# otpauth:// URIs
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class OtpauthURI:
    """The parameters of a parsed ``otpauth://`` URI."""

    type: str
    account: str
    issuer: str | None
    secret: str
    algorithm: str
    digits: int
    period: int
    counter: int | None = None
    label: str = ""


def otpauth_uri(secret, account, issuer=None, *, type="totp",
                algorithm=DEFAULT_ALGORITHM, digits=DEFAULT_DIGITS,
                period=DEFAULT_PERIOD, counter=None):
    """Build an ``otpauth://`` URI for *account*.

    For ``type="hotp"`` pass *counter*; for ``type="totp"`` pass *period*.
    The label is ``issuer:account`` when an issuer is given, which is what
    authenticator apps show in their list.
    """
    if type not in ("totp", "hotp"):
        raise TotpError(f"type must be 'totp' or 'hotp', got {type!r}")
    if not isinstance(account, str) or not account.strip():
        raise TotpError("account must be a non-empty string")
    account = account.strip()
    if issuer is not None:
        if not isinstance(issuer, str) or not issuer.strip():
            raise TotpError("issuer must be a non-empty string when given")
        issuer = issuer.strip()
        if ":" in issuer:
            raise TotpError("issuer must not contain ':'")

    algorithm = _normalise_algorithm(algorithm)
    _check_int(digits, "digits", minimum=6, maximum=8)
    _check_int(period, "period", minimum=1)

    secret = normalise_secret(secret)
    label = f"{issuer}:{account}" if issuer else account

    params = [
        ("secret", secret),
        ("issuer", issuer) if issuer else None,
        ("algorithm", algorithm.upper()),
        ("digits", str(digits)),
    ]
    if type == "totp":
        params.append(("period", str(period)))
        if counter is not None:
            raise TotpError("counter is only valid for type='hotp'")
    else:
        if counter is None:
            raise TotpError("type='hotp' requires a counter")
        _check_int(counter, "counter", minimum=0)
        params.append(("counter", str(counter)))

    query = urlencode([pair for pair in params if pair is not None])
    return f"otpauth://{type}/{quote(label, safe=':@')}?{query}"


def parse_otpauth_uri(uri):
    """Parse an ``otpauth://`` URI into an :class:`OtpauthURI`.

    Unknown query parameters are ignored, as apps are expected to do; a
    missing or invalid secret, algorithm, digits, period or counter raises
    :class:`TotpError`.
    """
    if not isinstance(uri, str) or not uri.strip():
        raise TotpError("uri must be a non-empty string")
    parts = urlsplit(uri.strip())
    if parts.scheme.lower() != "otpauth":
        raise TotpError(f"expected an otpauth:// URI, got scheme {parts.scheme!r}")
    kind = parts.netloc.lower()
    if kind not in ("totp", "hotp"):
        raise TotpError(f"unsupported otpauth type {kind!r}")

    label = unquote(parts.path.lstrip("/"))
    if not label:
        raise TotpError("URI has no account label")

    query = parse_qs(parts.query, keep_blank_values=True)
    if "secret" not in query or not query["secret"][0]:
        raise TotpError("URI has no secret parameter")
    secret = normalise_secret(query["secret"][0])

    def first(name, default=None):
        values = query.get(name)
        if not values or values[0] == "":
            return default
        return values[0]

    def as_int(name, default):
        raw = first(name)
        if raw is None:
            return default
        try:
            return int(raw)
        except ValueError:
            raise TotpError(f"{name} must be an integer, got {raw!r}") from None

    algorithm = _normalise_algorithm(first("algorithm", DEFAULT_ALGORITHM))
    digits = as_int("digits", DEFAULT_DIGITS)
    period = as_int("period", DEFAULT_PERIOD)
    _check_int(digits, "digits", minimum=6, maximum=8)
    _check_int(period, "period", minimum=1)

    counter = None
    if kind == "hotp":
        counter = as_int("counter", 0)
        _check_int(counter, "counter", minimum=0)

    issuer = first("issuer")
    if ":" in label:
        label_issuer, account = label.split(":", 1)
        if not issuer:
            issuer = label_issuer or None
    else:
        account = label
    if not account:
        raise TotpError("URI has no account label")

    return OtpauthURI(
        type=kind,
        account=account,
        issuer=issuer,
        secret=secret,
        algorithm=algorithm,
        digits=digits,
        period=period,
        counter=counter,
        label=label,
    )

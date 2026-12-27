"""Runnable demo for totp_kit: codes, verification and otpauth URIs.

    python example.py
"""

from datetime import datetime, timezone

from totp_kit import (
    TotpError,
    generate_secret,
    hotp,
    otpauth_uri,
    parse_otpauth_uri,
    remaining_seconds,
    totp,
    verify,
)

# The RFC 4226 / RFC 6238 reference secret: ASCII "12345678901234567890".
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

FIXED_TIME = datetime(2026, 12, 27, 15, 30, 0, tzinfo=timezone.utc)


def show(title):
    print(f"\n{title}\n{'-' * len(title)}")


show("RFC 4226 HOTP test vectors (6 digits, SHA-1)")
for counter in range(5):
    print(f"  counter={counter}  ->  {hotp(RFC_SECRET, counter)}")

show("TOTP at a fixed instant (RFC 6238, 8 digits, SHA-1)")
print(f"  time     {FIXED_TIME.isoformat()}")
print(f"  step     {int(FIXED_TIME.timestamp()) // 30}")
print(f"  code     {totp(RFC_SECRET, at=FIXED_TIME, digits=8)}")
print(f"  rolls in {remaining_seconds(at=FIXED_TIME):.0f}s")

show("Verify with one step of clock drift (window=1)")
for offset in (-60, -30, 0, 30, 60):
    issued_at = FIXED_TIME.timestamp() + offset
    code = totp(RFC_SECRET, at=issued_at)
    accepted = verify(code, RFC_SECRET, at=FIXED_TIME, window=1)
    print(f"  code issued {offset:+3d}s from now  ->  accepted={accepted}")

show("A freshly generated secret")
secret = generate_secret()
print(f"  secret   {secret}")
print(f"  current  {totp(secret)}")
print(f"  verify   {verify(totp(secret), secret)}")

show("otpauth:// URI round trip")
uri = otpauth_uri(secret, "krish@example.com", issuer="DailyDev", digits=6, period=30)
print(f"  uri      {uri}")
parsed = parse_otpauth_uri(uri)
print(f"  parsed   type={parsed.type} account={parsed.account} "
      f"issuer={parsed.issuer} digits={parsed.digits} period={parsed.period}")

show("Rejecting bad input")
for bad in ("not-base32!!", ""):
    try:
        totp(bad)
    except TotpError as exc:
        print(f"  secret {bad!r}: {exc}")

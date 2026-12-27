# totp-kit

HOTP (RFC 4226) and TOTP (RFC 6238) one-time passwords, plus the
`otpauth://` URI format that QR codes carry. Standard library only — no
dependencies, no storage.

```python
from totp_kit import totp, verify, otpauth_uri, parse_otpauth_uri

secret = "JBSWY3DPEHPK3PXP"

code = totp(secret)                    # six digits for the current 30 s step
verify(code, secret)                   # True — accepts ±1 step of drift

uri = otpauth_uri(secret, "krish@example.com", issuer="DailyDev")
parsed = parse_otpauth_uri(uri)
parsed.secret, parsed.digits, parsed.period   # 'JBSWY3DPEHPK3PXP', 6, 30
```

## Why use this

Authenticator apps all agree on the same two algorithms, and the RFCs ship
test vectors for them. This module implements both exactly, exposes the small
pieces (`time_step`, `hotp`, `decode_secret`) so you can build your own
enrolment flow, and handles the `otpauth://` URI that a QR code encodes.

## API

| Name | Purpose |
| --- | --- |
| `hotp(secret, counter, digits=6, algorithm="sha1")` | RFC 4226 HOTP for an explicit counter. |
| `totp(secret, at=None, period=30, digits=6, algorithm="sha1")` | RFC 6238 TOTP for the step containing `at` (epoch seconds or `datetime`; `None` means now). |
| `verify(code, secret, at=None, period=30, digits=6, algorithm="sha1", window=1)` | Constant-time check over steps `now ± window`. |
| `time_step(at=None, period=30)` | The integer counter `floor(timestamp / period)`. |
| `remaining_seconds(at=None, period=30)` | Seconds until the current code rolls over. |
| `normalise_secret(secret)` | Canonical upper-case, unpadded base32 (tolerates spaces, hyphens, padding). |
| `decode_secret(secret)` / `encode_secret(data)` | Base32 secret ↔ raw key bytes. |
| `generate_secret(num_bytes=20)` | A fresh random secret (160 bits by default). |
| `otpauth_uri(secret, account, issuer=None, *, type="totp", algorithm="sha1", digits=6, period=30, counter=None)` | Build an `otpauth://` URI. |
| `parse_otpauth_uri(uri)` | Parse one back into an `OtpauthURI`. |
| `OtpauthURI` | Frozen record: `type`, `account`, `issuer`, `secret`, `algorithm`, `digits`, `period`, `counter`, `label`. |
| `TotpError` | `ValueError` subclass for any invalid secret, parameter, code shape or URI. |

`algorithm` accepts `sha1`, `sha256` or `sha512` (case-insensitive, and
`sha-1`-style spellings). `digits` must be 6, 7 or 8. Booleans and floats are
rejected wherever an integer is expected.

## What it verifies against

The tests pin the implementation to the published vectors:

- RFC 4226 Appendix D — HOTP, counters 0–9, 6 digits, SHA-1.
- RFC 6238 Appendix B — TOTP, 8 digits, SHA-1 / SHA-256 / SHA-512, times from
  `t=59` to `t=20000000000`.

## Security notes

- `verify` compares codes with `hmac.compare_digest`, so a wrong guess does not
  leak how many leading digits matched. A malformed code (wrong length, not
  digits, wrong type) is simply `False`, so it is safe to pass a raw form field.
- A `window` of 1 accepts the previous, current and next step; that is the
  usual allowance for small clock skew. Widen it only if you understand the
  cost: each extra step is another valid code.
- This module does **not** store secrets, rate-limit attempts, or block replay
  of a code that was already used within its step. Those are the caller's job
  (for example: remember the last accepted step per user and reject anything
  less than or equal to it).
- Secrets are treated as opaque base32; nothing here logs them. Keep them out
  of source control and prefer `generate_secret()` over hand-picked values.
- For real 2FA, prefer a longer period-based secret (20 bytes / 160 bits) and
  compare the code inside a transaction that records the consumed step.

## Run it

```bash
cd python/totp-kit
python example.py        # prints RFC vectors, a live code and a URI round trip
python -m pytest         # 94 tests
```

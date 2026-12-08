# log-redactor

Find secrets and personal data in free text and replace them before the line
reaches a log file, an error tracker or a third-party API.

Logs are where a system leaks quietly: a bearer token copied out of a failing
request, a password sitting in a connection URL, a card number in a payment
error, a customer e-mail in a 404. This module matches those values with plain
regular expressions and replaces them with a placeholder, a mask or a stable
pseudonym — no service, no dependencies, standard library only.

```python
from log_redactor import redact

redact("GET /v1/orders?api_key=abc123 401 for user@example.com")
# 'GET /v1/orders?api_key=[redacted:url-secret] 401 for [redacted:email]'

redact("connect postgres://app:s3cretpw@db.internal:5432/orders failed")
# 'connect postgres://app:[redacted:url-credentials]@db.internal:5432/orders failed'

redact("card 4111 1111 1111 1111 declined")
# 'card ***************1111 declined'
```

## Use

```bash
cd python/log-redactor
python example.py        # a log excerpt, cleaned line by line
python -m pytest         # 291 tests
```

Drop the folder next to your code, or copy `log_redactor.py` into it. There is
nothing to install and nothing to configure.

## What the default rules catch

| Rule | Example it fires on | Output |
| --- | --- | --- |
| `private-key` | `-----BEGIN RSA PRIVATE KEY----- …` | the whole block |
| `bearer-token` | `Authorization: Bearer abc…` | scheme kept, token replaced |
| `basic-auth-header` | `Authorization: Basic YWxh…` | scheme kept, value replaced |
| `jwt` | `eyJhbGci….eyJzdWIi….dozjgNry…` | whole token |
| `aws-access-key` | `AKIAIOSFODNN7EXAMPLE` | whole key id |
| `github-token` | `ghp_…`, `github_pat_…` | whole token |
| `slack-token` | `xoxb-…` | whole token |
| `google-api-key` | `AIza…` | whole key |
| `stripe-key` | `sk_live_…`, `pk_test_…` | whole key |
| `url-credentials` | `postgres://user:pw@host` | the password only |
| `url-secret` | `?api_key=…`, `&token=…`, `?sig=…` | the value only |
| `password-assignment` | `password=hunter2`, `{"password": "…"}` | the value only |
| `credit-card` | `4111 1111 1111 1111` | all but the last four |
| `email` | `priya.nair@example.com` | whole address |
| `ipv4` | `203.0.113.7` | whole address |
| `ipv6` | `2001:db8::1` | whole address |
| `phone` | `+91 98765 43210` | whole number |

A rule that keeps a key name — `api_key=`, `Bearer `, `password:` — replaces
only the value, so the line stays readable and still shows which field was
involved.

## Strategies

A `Rule` says what to look for and a `Strategy` says what to put back.

| Strategy | Replacement for `4111 1111 1111 1111` | Use when |
| --- | --- | --- |
| `TOKEN` (default) | `[redacted:credit-card]` | you want to see that something was there |
| `MASK` | `*******************` | column offsets in the log must not move |
| `PARTIAL` | `***************1111` | a support agent needs to recognise the value |
| `HASH` | `sha256:6a7e0e79b018` | you must still follow one value across lines |
| `DROP` | *(nothing)* | the value has no place in the line at all |

`MASK` keeps newlines, so a masked multi-line block stays multi-line.

## Adding your own rules

```python
from log_redactor import Redactor, Rule, Strategy

redactor = Redactor().with_rules(
    Rule("order-id", r"\bORD-\d{6}\b", Strategy.HASH),
    Rule("aadhaar-like", r"\b\d{4} \d{4} \d{4}\b", Strategy.PARTIAL, keep=0),
)

redactor.redact("ORD-882731 raised for 1234 5678 9012")
# 'sha256:b1e1f7b24233 raised for ************'
```

A rule can also select one capture group, so the surrounding text survives:

```python
Rule("session", r"session=(?P<value>[A-Za-z0-9]+)", group="value")
Rule("session", r"session=([A-Za-z0-9]+)", group=1)     # same thing
```

and can reject a match that only looks like one:

```python
Rule("card", r"\d(?:[ -]?\d){12,18}", Strategy.PARTIAL, validate=lambda v: luhn_valid(v))
```

`validate` runs on the matched text and drops the match when it returns false.
The built-in `credit-card` rule uses it to reject a sixteen-digit order number
that fails the Luhn checksum, and to reject padding such as `0000 0000 0000 0000`.

## API

| Name | Purpose |
| --- | --- |
| `redact(text, *, rules=None, salt="", token_format=...)` | redact with the default rules, or with `rules` |
| `scan(text, *, ...)` | the `Finding`s for a text, without changing it |
| `Redactor(rules=None, *, salt="", token_format="[redacted:{name}]")` | a reusable rule set |
| `Redactor.redact(text)` | `text` with every match replaced |
| `Redactor.scan(text)` | where each rule fires, and nothing else |
| `Redactor.redact_with_findings(text)` | both, in one pass |
| `Redactor.with_rules(*rules)` | a new redactor with rules added or replaced by name |
| `Redactor.without(*names)` | a new redactor with rules removed |
| `Rule(name, pattern, strategy=TOKEN, group=0, keep=4, validate=None, token=None)` | one rule |
| `default_rules()` | the rule set above, in order |
| `luhn_valid(value)` | the card checksum on its own |
| `Finding` | `name`, `start`, `end`, `strategy`, `length` |
| `RedactionError` | a rule or redactor that cannot work |

`Finding` carries the rule name and the offsets in the original text — never
the value it found — so an audit trail can record that a line was redacted
without recording what was in it.

## Guarantees

- **Idempotent.** Every strategy's replacement is text no rule matches again,
  so redacting an already redacted line changes nothing. A line that passes two
  handlers, or a handler that runs twice, is still safe.
- **One match, one replacement.** All rules are matched across the whole text
  and then resolved together, so two overlapping rules cannot leave half a
  secret behind. The match that starts earliest wins; at the same offset the
  rule listed first wins, which is how `Bearer ` and `api_key=` keep their
  prefix instead of being swallowed by a broader rule.
- **Deterministic.** Same input, same rules, same salt, same output.
- **Nothing else changes.** Untouched characters — spacing, tabs, newlines,
  Devanagari, emoji, control characters — come back byte for byte.
- **A bad rule fails loudly, a bad line never does.** A pattern that does not
  compile, matches the empty string, or names a group that does not exist
  raises `RedactionError`; a line with no secrets comes back unchanged.
- **No dependencies.** `hashlib`, `hmac` and `re`, nothing else.

## Limits worth knowing

- This is pattern matching, not a guarantee. A secret in a shape the default
  rules do not know — a bespoke API key, a token with no recognisable prefix —
  passes through. Add a rule for your own formats; `Redactor().with_rules(...)`
  keeps the defaults.
- `HASH` without a `salt` is an unkeyed digest. For a short value such as a
  phone number that can be reversed by hashing every candidate, so pass a
  secret salt wherever the pseudonym has to stay pseudonymous. The digest is
  cut to 12 hex characters, which is enough to correlate lines and short enough
  that a collision inside one log file is unlikely but not impossible.
- The rules favour catching a secret over sparing a false positive. A prose line
  like `password: required` loses `required`, and any dotted quad in the valid
  range is treated as an address. Exclude a rule with `without("ipv4")` if that
  does not suit your logs.
- Numbers are not searched for by length alone, so a bare card number with no
  spaces still needs the Luhn checksum to pass; a made-up sixteen-digit id is
  left alone.
- Redacting a line does not make the surrounding system safe. Values still sit
  in memory, in the request that produced them, and in whatever the log
  handler had already buffered.

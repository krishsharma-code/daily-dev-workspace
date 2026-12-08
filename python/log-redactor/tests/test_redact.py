"""The default rule set: what it catches, and what it must leave alone."""

from __future__ import annotations

import pytest

from log_redactor import Redactor, Rule, Strategy, luhn_valid, redact, scan

REDACTOR = Redactor()

# One input per default rule. If a rule is added without a sample, or a sample
# stops firing, the matching tests below fail.
SAMPLES = {
    "private-key": (
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----"
    ),
    "jwt": (
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"
        ".dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    ),
    "bearer-token": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
    "basic-auth-header": "Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l",
    "aws-access-key": "AKIAIOSFODNN7EXAMPLE",
    "github-token": "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
    "slack-token": "xoxb-123456789012-abcdefghij",
    "google-api-key": "AIzaSyD-1234567890abcdefghijklmnopqrstu",
    "stripe-key": "sk_live_51H8xabcdefghijklmnop",
    "url-credentials": "postgres://admin:s3cretpw@db.internal:5432/app",
    "url-secret": "GET /v1/orders?api_key=abc123def456",
    "password-assignment": '{"password": "hunter2"}',
    "credit-card": "card 4111 1111 1111 1111 declined",
    "email": "login for user@example.com failed",
    "ipv4": "client 203.0.113.7 timed out",
    "ipv6": "client 2001:db8::1 timed out",
    "phone": "call +91 98765 43210 now",
}


def test_every_default_rule_has_a_sample():
    assert set(SAMPLES) == set(REDACTOR.rule_names)


@pytest.mark.parametrize("name, sample", sorted(SAMPLES.items()))
def test_sample_is_redacted(name, sample):
    assert REDACTOR.redact(sample) != sample, f"{name} did not fire"


@pytest.mark.parametrize("name, sample", sorted(SAMPLES.items()))
def test_sample_reports_the_expected_rule(name, sample):
    findings = REDACTOR.scan(sample)
    assert findings, f"{name} did not fire"
    assert name in [finding.name for finding in findings]


@pytest.mark.parametrize("name, sample", sorted(SAMPLES.items()))
def test_sample_placeholder_names_the_rule(name, sample):
    output = REDACTOR.redact(sample)
    if name == "credit-card":
        assert "*" in output
    else:
        assert f"[redacted:{name}]" in output


# --------------------------------------------------------------------------
# Secrets, rule by rule
# --------------------------------------------------------------------------


def test_private_key_block_is_replaced_whole():
    sample = SAMPLES["private-key"]
    assert REDACTOR.redact(sample) == "[redacted:private-key]"


def test_private_key_inside_a_log_line_keeps_the_context():
    line = f"config dump: {SAMPLES['private-key']} (end)"
    assert REDACTOR.redact(line) == "config dump: [redacted:private-key] (end)"


def test_jwt_is_redacted():
    assert REDACTOR.redact("token " + SAMPLES["jwt"]) == "token [redacted:jwt]"


def test_bearer_token_keeps_the_scheme():
    assert (
        REDACTOR.redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456")
        == "Authorization: Bearer [redacted:bearer-token]"
    )


def test_basic_header_keeps_the_scheme():
    assert (
        REDACTOR.redact("Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l")
        == "Authorization: Basic [redacted:basic-auth-header]"
    )


def test_a_bearer_holding_a_jwt_is_one_redaction():
    line = f"Authorization: Bearer {SAMPLES['jwt']}"
    assert REDACTOR.redact(line) == "Authorization: Bearer [redacted:bearer-token]"
    assert len(REDACTOR.scan(line)) == 1


@pytest.mark.parametrize(
    "sample, name",
    [
        ("AKIAIOSFODNN7EXAMPLE", "aws-access-key"),
        ("ASIAIOSFODNN7EXAMPLE", "aws-access-key"),
        ("ghp_1234567890abcdefghijklmnopqrstuvwxyz", "github-token"),
        ("gho_1234567890abcdefghijklmnopqrstuvwxyz", "github-token"),
        ("xoxp-123456789012-abcdefghij", "slack-token"),
        ("AIzaSyD-1234567890abcdefghijklmnopqrstu", "google-api-key"),
        ("sk_live_51H8xabcdefghijklmnop", "stripe-key"),
        ("pk_test_51H8xabcdefghijklmnop", "stripe-key"),
    ],
)
def test_known_key_shapes_are_redacted(sample, name):
    assert REDACTOR.redact(f"key {sample} used") == f"key [redacted:{name}] used"


def test_url_password_is_redacted_and_the_user_is_kept():
    line = "connect failed: postgres://admin:s3cretpw@db.internal:5432/app"
    assert (
        REDACTOR.redact(line)
        == "connect failed: postgres://admin:[redacted:url-credentials]@db.internal:5432/app"
    )


def test_url_password_does_not_become_an_email_redaction():
    # The password and the e-mail rule both start at the same offset; rule order
    # decides, and the URL rule is listed first.
    findings = REDACTOR.scan("postgres://admin:s3cretpw@db.internal/app")
    assert [finding.name for finding in findings] == ["url-credentials"]


@pytest.mark.parametrize(
    "query",
    [
        "?token=abc123def456",
        "?api_key=abc123def456",
        "?apikey=abc123def456",
        "?password=hunter2",
        "?access_token=abc123",
        "?client_secret=abc123",
        "?signature=deadbeef",
        "?sig=deadbeef",
        "?session_id=abc123",
        "&token=abc123def456",
        "&api-key=abc123def456",
    ],
)
def test_url_secret_parameters_keep_their_name(query):
    assert REDACTOR.redact(f"/cb{query}") == f"/cb{query.split('=')[0]}=[redacted:url-secret]"


def test_a_query_string_keeps_the_other_parameters():
    line = "GET /v1/orders?page=2&api_key=abc123&sort=asc"
    assert REDACTOR.redact(line) == "GET /v1/orders?page=2&api_key=[redacted:url-secret]&sort=asc"


@pytest.mark.parametrize(
    "line",
    [
        'password="hunter2"',
        "password=hunter2",
        "password: hunter2",
        "pwd=hunter2",
        "secret=hunter2",
        "api_key=hunter2",
        "api-key=hunter2",
        "access_token=hunter2",
        "auth_token=hunter2",
        '{"password": "hunter2", "user": "bob"}',
    ],
)
def test_password_assignments_lose_the_value_and_keep_the_key(line):
    output = REDACTOR.redact(line)
    assert "hunter2" not in output
    assert "[redacted:password-assignment]" in output


def test_card_number_keeps_the_last_four_digits():
    assert (
        REDACTOR.redact("card 4111 1111 1111 1111 declined")
        == "card ***************1111 declined"
    )


@pytest.mark.parametrize(
    "card",
    [
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "4111111111111111",
        "5500005555555559",
        "378282246310005",
        "6011111111111117",
    ],
)
def test_real_card_shapes_are_redacted(card):
    assert REDACTOR.redact(f"card {card} declined") == "card " + "*" * (len(card) - 4) + card[-4:] + " declined"


@pytest.mark.parametrize(
    "number",
    [
        "1234567890123456",  # sixteen digits, wrong checksum
        "1234567890123",
        "9999999999999999999",
        "0000000000000000",
        "12345678901234567890",  # twenty digits: longer than any card
    ],
)
def test_numbers_that_are_not_cards_are_left_alone(number):
    line = f"order {number} shipped"
    assert REDACTOR.redact(line) == line


def test_email_is_redacted():
    assert REDACTOR.redact("mail bob.smith+tag@mail.example.co.in") == "mail [redacted:email]"


def test_several_emails_in_one_line_are_all_redacted():
    assert (
        REDACTOR.redact("cc a@b.co, c@d.co")
        == "cc [redacted:email], [redacted:email]"
    )


@pytest.mark.parametrize("address", ["203.0.113.7", "10.0.0.1", "127.0.0.1", "8.8.8.8"])
def test_ipv4_is_redacted(address):
    assert REDACTOR.redact(f"from {address}") == "from [redacted:ipv4]"


@pytest.mark.parametrize(
    "address",
    ["2001:db8::1", "::1", "fe80::1", "2001:0db8:0000:0000:0000:ff00:0042:8329"],
)
def test_ipv6_is_redacted(address):
    assert REDACTOR.redact(f"from {address}") == "from [redacted:ipv6]"


@pytest.mark.parametrize("number", ["+14155552671", "+919876543210", "+91 98765 43210"])
def test_phone_numbers_are_redacted(number):
    assert REDACTOR.redact(f"call {number}") == "call [redacted:phone]"


# --------------------------------------------------------------------------
# What must survive
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "nothing sensitive here",
        "processed 42 records in 12ms",
        "release 1.2.3 shipped",
        "timestamp 12:30:45",
        "mac 00:1A:2B:3C:4D:5E",
        "uuid 2f1c9b1e-1111-4a2b-9c3d-4e5f6a7b8c9d",
        "date 2026-12-08T15:39:49Z",
        "build 1.2.3.4.5",
        "port 8080 and pid 12345",
        "user@localhost is not an address",
        "cost Rs 1,25,000.50",
        "the word Bearer on its own",
        "token= is empty",
    ],
)
def test_ordinary_log_text_is_untouched(line):
    assert REDACTOR.redact(line) == line
    assert REDACTOR.scan(line) == ()


def test_an_already_masked_value_is_not_matched_again():
    line = "card **** **** **** 1111"
    assert REDACTOR.redact(line) == line


# --------------------------------------------------------------------------
# luhn_valid
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "number",
    ["4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111", "378282246310005"],
)
def test_luhn_accepts_valid_numbers(number):
    assert luhn_valid(number) is True


@pytest.mark.parametrize(
    "number",
    ["4111111111111112", "0000000000000000", "1111111111111111", "", "12345", "abc"],
)
def test_luhn_rejects_invalid_numbers(number):
    assert luhn_valid(number) is False


def test_luhn_rejects_a_non_string():
    with pytest.raises(TypeError, match="expected str"):
        luhn_valid(4111111111111111)


def test_luhn_ignores_non_digits():
    assert luhn_valid("4111 abc 1111 xyz 1111 1111") is True


# --------------------------------------------------------------------------
# Strategies
# --------------------------------------------------------------------------


def test_mask_preserves_length_and_keeps_newlines():
    rule = Rule("k", r"x+\n?y+", Strategy.MASK)
    assert Redactor([rule]).redact("a xxx\nyyy b") == "a ***\n*** b"


def test_partial_keeps_the_tail():
    rule = Rule("k", r"\d+", Strategy.PARTIAL, keep=2)
    assert Redactor([rule]).redact("pin 123456") == "pin ****56"


def test_partial_with_keep_zero_masks_everything():
    rule = Rule("k", r"\d+", Strategy.PARTIAL, keep=0)
    assert Redactor([rule]).redact("pin 123456") == "pin ******"


def test_partial_on_a_value_shorter_than_keep_masks_everything():
    rule = Rule("k", r"\d+", Strategy.PARTIAL, keep=8)
    assert Redactor([rule]).redact("pin 123") == "pin ***"


def test_drop_removes_the_value():
    rule = Rule("k", r" secret", Strategy.DROP)
    assert Redactor([rule]).redact("a secret b") == "a b"


def test_hash_is_stable_within_a_redactor():
    redactor = Redactor([Rule("k", r"ORD-\d+", Strategy.HASH)])
    output = redactor.redact("ORD-1 and ORD-1 and ORD-2")
    assert output.split()[0] == output.split()[2]
    assert output.split()[0] != output.split()[4]


def test_hash_is_stable_across_redactors():
    rule = Rule("k", r"ORD-\d+", Strategy.HASH)
    assert Redactor([rule]).redact("ORD-1") == Redactor([rule]).redact("ORD-1")


def test_hash_has_the_documented_shape():
    output = Redactor([Rule("k", r"ORD-\d+", Strategy.HASH)]).redact("ORD-1")
    prefix, _, digest = output.partition(":")
    assert prefix == "sha256"
    assert len(digest) == 12
    assert all(character in "0123456789abcdef" for character in digest)


def test_hash_hides_the_value():
    assert "hunter2" not in Redactor([Rule("k", r"\w+", Strategy.HASH)]).redact("hunter2")


def test_a_custom_token_replaces_the_template():
    rule = Rule("k", r"x+", token="***")
    assert Redactor([rule]).redact("a xxx b") == "a *** b"


def test_a_custom_token_format_names_every_rule():
    redactor = Redactor([Rule("k", r"x+")], token_format="<{name}>")
    assert redactor.redact("a xxx b") == "a <k> b"


def test_scan_does_not_change_the_text():
    line = "mail user@example.com from 203.0.113.7"
    assert REDACTOR.redact(line) == "mail [redacted:email] from [redacted:ipv4]"

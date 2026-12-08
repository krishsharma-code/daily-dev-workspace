"""Behaviour that must not drift: ordering, idempotency, offsets, hygiene."""

from __future__ import annotations

import ast
import dataclasses
import doctest
import pathlib

import pytest

import log_redactor
from log_redactor import (
    Finding,
    RedactionError,
    Redactor,
    Rule,
    Strategy,
    redact,
    scan,
)

MODULE_PATH = pathlib.Path(log_redactor.__file__)

REDACTOR = Redactor()


# --------------------------------------------------------------------------
# Idempotency
# --------------------------------------------------------------------------

MIXED_LINE = (
    "user@example.com from 203.0.113.7 called +91 98765 43210 with "
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456 and "
    "GET /v1?api_key=abc123 card 4111 1111 1111 1111"
)


@pytest.mark.parametrize("name, sample", sorted(
    {
        "private-key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
        "bearer-token": "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "url-secret": "GET /v1?api_key=abc123",
        "credit-card": "card 4111 1111 1111 1111",
        "email": "user@example.com",
        "ipv4": "203.0.113.7",
        "ipv6": "2001:db8::1",
        "phone": "+91 98765 43210",
        "password-assignment": '{"password": "hunter2"}',
    }.items()
))
def test_redacting_twice_changes_nothing(name, sample):
    once = REDACTOR.redact(sample)
    assert REDACTOR.redact(once) == once, name


def test_a_mixed_line_is_stable_after_one_pass():
    once = REDACTOR.redact(MIXED_LINE)
    assert REDACTOR.redact(once) == once
    assert "user@example.com" not in once
    assert "hunter2" not in once
    assert "4111" not in once.split("card")[1]


@pytest.mark.parametrize("strategy", list(Strategy))
def test_every_strategy_is_idempotent(strategy):
    rule = Rule("k", r"se+\w+", strategy, keep=2)
    text = "a secretvalue b"
    once = Redactor([rule]).redact(text)
    assert Redactor([rule]).redact(once) == once, strategy


# --------------------------------------------------------------------------
# Overlap resolution
# --------------------------------------------------------------------------


def test_the_earliest_match_wins():
    redactor = Redactor([Rule("bcd", r"bcd"), Rule("abc", r"abc")])
    assert redactor.redact("abcd") == "[redacted:abc]d"


def test_the_earlier_rule_wins_at_the_same_offset():
    redactor = Redactor([Rule("short", r"abc"), Rule("long", r"abcdef")])
    assert redactor.redact("abcdef") == "[redacted:short]def"


def test_rule_order_is_what_keeps_the_scheme_in_front_of_a_token():
    redactor = Redactor([Rule("token", r"abc123"), Rule("scheme", r"key=abc123", group=0)])
    assert redactor.redact("key=abc123") == "[redacted:scheme]"


def test_adjacent_secrets_are_both_redacted():
    assert REDACTOR.redact("a@b.co;203.0.113.7") == "[redacted:email];[redacted:ipv4]"


def test_secrets_touching_the_ends_of_the_text_are_redacted():
    assert REDACTOR.redact("user@example.com") == "[redacted:email]"
    assert REDACTOR.redact("203.0.113.7") == "[redacted:ipv4]"


def test_untouched_text_is_returned_character_for_character():
    text = "  leading and trailing  \n\ttabs\t \n"
    assert REDACTOR.redact(text) == text


# --------------------------------------------------------------------------
# Groups and predicates
# --------------------------------------------------------------------------


def test_a_group_that_does_not_exist_is_reported_when_redacting():
    redactor = Redactor([Rule("k", r"(x)", group=2)])
    with pytest.raises(RedactionError, match="no group"):
        redactor.redact("x")


def test_an_optional_group_that_does_not_take_part_is_skipped():
    redactor = Redactor([Rule("k", r"z(?:x(y))?", group=1)])
    assert redactor.redact("z") == "z"
    assert redactor.redact("zxy") == "zx[redacted:k]"


def test_a_named_group_is_redacted_in_place():
    redactor = Redactor([Rule("k", r"token=(?P<value>\w+)", group="value")])
    assert redactor.redact("token=abc def") == "token=[redacted:k] def"


def test_a_validator_that_says_no_leaves_the_text_alone():
    rule = Rule("k", r"\d{4}", validate=lambda value: value == "1234")
    redactor = Redactor([rule])
    assert redactor.redact("1234 5678") == "[redacted:k] 5678"


def test_a_validator_sees_the_matched_group_not_the_whole_match():
    seen: list[str] = []

    def record(value: str) -> bool:
        seen.append(value)
        return True

    redactor = Redactor([Rule("k", r"key=(\w+)", group=1, validate=record)])
    redactor.redact("key=abc")
    assert seen == ["abc"]


def test_a_custom_rule_can_be_added_without_losing_the_defaults():
    redactor = Redactor().with_rules(Rule("order-id", r"\bORD-\d{6}\b", Strategy.HASH))
    output = redactor.redact("ORD-123456 for user@example.com")
    assert output.startswith("sha256:")
    assert output.endswith("for [redacted:email]")


def test_explicit_rules_replace_the_defaults():
    assert redact("user@example.com", rules=[Rule("k", r"zzz")]) == "user@example.com"


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------


def test_finding_offsets_point_at_the_secret_in_the_original_text():
    line = "mail user@example.com now"
    (finding,) = REDACTOR.scan(line)
    assert line[finding.start:finding.end] == "user@example.com"
    assert finding.length == len("user@example.com")
    assert finding.strategy is Strategy.TOKEN


def test_findings_carry_no_value():
    names = {field.name for field in dataclasses.fields(Finding)}
    assert names == {"name", "start", "end", "strategy"}
    line = "card 4111 1111 1111 1111"
    (finding,) = REDACTOR.scan(line)
    assert "4111" not in str(finding)
    assert "4111" not in repr(finding)


def test_findings_are_ordered_left_to_right():
    line = "203.0.113.7 then a@b.co"
    starts = [finding.start for finding in REDACTOR.scan(line)]
    assert starts == sorted(starts)


def test_findings_never_overlap():
    line = MIXED_LINE
    spans = [(finding.start, finding.end) for finding in REDACTOR.scan(line)]
    for (_, first_end), (second_start, _) in zip(spans, spans[1:]):
        assert first_end <= second_start


def test_redact_with_findings_matches_redact_and_scan():
    text = MIXED_LINE
    output, findings = REDACTOR.redact_with_findings(text)
    assert output == REDACTOR.redact(text)
    assert findings == REDACTOR.scan(text)


def test_redact_with_findings_on_empty_text():
    assert REDACTOR.redact_with_findings("") == ("", ())


# --------------------------------------------------------------------------
# Text that must survive intact
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "héllo wörld",
        "日本語のログ行です",
        "emoji 🎉 in a log line",
        "devanagari नमस्ते दुनिया",
        "combining é vs é",
        "tab\tseparated\tvalues",
        "null-ish \x00 control",
    ],
)
def test_unicode_and_control_characters_survive(text):
    assert REDACTOR.redact(text) == text


def test_unicode_around_a_secret_survives():
    assert REDACTOR.redact("उपयोगकर्ता user@example.com को") == "उपयोगकर्ता [redacted:email] को"


def test_a_lone_surrogate_does_not_break_hashing():
    redactor = Redactor([Rule("k", r".", Strategy.HASH)])
    assert redactor.redact("\ud800").startswith("sha256:")


def test_redacting_an_empty_string_is_a_no_op():
    assert redact("") == ""
    assert scan("") == ()


@pytest.mark.parametrize("value", [None, 7, 3.5, b"bytes", ["list"], {"d": 1}])
def test_a_non_string_is_a_type_error(value):
    with pytest.raises(TypeError, match="expected str"):
        REDACTOR.redact(value)
    with pytest.raises(TypeError, match="expected str"):
        REDACTOR.scan(value)
    with pytest.raises(TypeError, match="expected str"):
        REDACTOR.redact_with_findings(value)


def test_a_long_line_without_secrets_is_returned_unchanged():
    text = "log line " * 20000
    assert REDACTOR.redact(text) == text


def test_a_long_line_with_one_secret_is_redacted_once():
    text = ("log line " * 20000) + " user@example.com"
    output = REDACTOR.redact(text)
    assert output.endswith(" [redacted:email]")
    assert len(output) == len(text) - len("user@example.com") + len("[redacted:email]")


# --------------------------------------------------------------------------
# Salting
# --------------------------------------------------------------------------


def test_a_salt_changes_the_digest():
    rule = Rule("k", r"ORD-\d+", Strategy.HASH)
    plain = Redactor([rule]).redact("ORD-1")
    salted = Redactor([rule], salt="pepper").redact("ORD-1")
    assert plain != salted
    assert salted.startswith("sha256:")


def test_the_same_salt_gives_the_same_digest_across_redactors():
    rule = Rule("k", r"ORD-\d+", Strategy.HASH)
    first = Redactor([rule], salt="pepper").redact("ORD-1")
    second = Redactor([rule], salt="pepper").redact("ORD-1")
    assert first == second


def test_the_salt_never_appears_in_the_output():
    rule = Rule("k", r"ORD-\d+", Strategy.HASH)
    assert "pepper" not in Redactor([rule], salt="pepper").redact("ORD-1")


def test_the_module_level_helper_accepts_a_salt():
    output = redact("user@example.com", salt="pepper")
    assert output == "[redacted:email]"


# --------------------------------------------------------------------------
# Hygiene
# --------------------------------------------------------------------------

ALLOWED_IMPORTS = {"hashlib", "hmac", "re", "dataclasses", "enum", "typing", "__future__"}


def test_the_module_imports_only_the_standard_library():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= ALLOWED_IMPORTS, imported - ALLOWED_IMPORTS


def test_the_module_never_prints():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "print"


def test_every_exported_name_exists():
    for name in log_redactor.__all__:
        assert hasattr(log_redactor, name), name


def test_the_docstring_examples_still_hold():
    result = doctest.testmod(log_redactor, verbose=False)
    assert result.failed == 0
    assert result.attempted >= 5

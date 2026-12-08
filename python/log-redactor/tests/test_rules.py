"""Rule and Redactor construction: every mistake is caught where it is made."""

from __future__ import annotations

import re

import pytest

from log_redactor import (
    DEFAULT_TOKEN_FORMAT,
    RedactionError,
    Redactor,
    Rule,
    Strategy,
    default_rules,
)


# --------------------------------------------------------------------------
# Rule: name
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["email", "url-secret", "a", "a1", "x" * 32])
def test_rule_accepts_valid_names(name):
    assert Rule(name, "x+").name == name


@pytest.mark.parametrize(
    "name",
    ["", "Email", "URL-SECRET", "a_b", "a b", "-email", "x" * 33, "email!"],
)
def test_rule_rejects_invalid_names(name):
    with pytest.raises(RedactionError, match="rule name"):
        Rule(name, "x+")


def test_rule_rejects_non_string_name():
    with pytest.raises(RedactionError, match="rule name"):
        Rule(7, "x+")


# --------------------------------------------------------------------------
# Rule: pattern
# --------------------------------------------------------------------------


def test_rule_compiles_a_text_pattern():
    rule = Rule("k", r"\d+")
    assert isinstance(rule.pattern, re.Pattern)
    assert rule.pattern.search("a12").group() == "12"


def test_rule_keeps_an_already_compiled_pattern():
    compiled = re.compile(r"\d+", re.IGNORECASE)
    assert Rule("k", compiled).pattern is compiled


def test_rule_rejects_a_pattern_that_does_not_compile():
    with pytest.raises(RedactionError, match="invalid pattern"):
        Rule("k", "(unclosed")


@pytest.mark.parametrize("pattern", [None, 7, b"x+", ["x"]])
def test_rule_rejects_a_pattern_of_the_wrong_type(pattern):
    with pytest.raises(RedactionError, match="pattern must be"):
        Rule("k", pattern)


@pytest.mark.parametrize("pattern", ["x*", "x?", "a|", "(?:)", r"\d*"])
def test_rule_rejects_a_pattern_that_matches_the_empty_string(pattern):
    with pytest.raises(RedactionError, match="empty string"):
        Rule("k", pattern)


# --------------------------------------------------------------------------
# Rule: strategy
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mask", Strategy.MASK),
        ("MASK", Strategy.MASK),
        ("  Partial ", Strategy.PARTIAL),
        (Strategy.HASH, Strategy.HASH),
    ],
)
def test_rule_coerces_a_strategy_name(text, expected):
    assert Rule("k", "x+", text).strategy is expected


@pytest.mark.parametrize("strategy", ["nope", "", 7, None, True])
def test_rule_rejects_an_unknown_strategy(strategy):
    with pytest.raises(RedactionError, match="strategy must be one of"):
        Rule("k", "x+", strategy)


def test_rule_defaults_to_token():
    assert Rule("k", "x+").strategy is Strategy.TOKEN


# --------------------------------------------------------------------------
# Rule: group
# --------------------------------------------------------------------------


def test_rule_accepts_a_named_group():
    rule = Rule("k", r"key=(?P<secret>\w+)", group="secret")
    assert rule.pattern.match("key=abc").span(rule.group) == (4, 7)


@pytest.mark.parametrize("group", [-1, "", True, 1.5, None])
def test_rule_rejects_an_invalid_group(group):
    with pytest.raises(RedactionError, match="group"):
        Rule("k", "x+", group=group)


# --------------------------------------------------------------------------
# Rule: keep
# --------------------------------------------------------------------------


@pytest.mark.parametrize("keep", [-1, 65, 1.5, "4", True])
def test_rule_rejects_an_invalid_keep(keep):
    with pytest.raises(RedactionError, match="keep"):
        Rule("k", "x+", keep=keep)


@pytest.mark.parametrize("keep", [0, 4, 64])
def test_rule_accepts_a_keep_in_range(keep):
    assert Rule("k", "x+", keep=keep).keep == keep


# --------------------------------------------------------------------------
# Rule: validate and token
# --------------------------------------------------------------------------


def test_rule_rejects_a_non_callable_validate():
    with pytest.raises(RedactionError, match="validate"):
        Rule("k", "x+", validate="yes")


def test_rule_rejects_a_blank_token():
    with pytest.raises(RedactionError, match="token"):
        Rule("k", "x+", token="")


def test_rule_rejects_a_multiline_token():
    with pytest.raises(RedactionError, match="newline"):
        Rule("k", "x+", token="a\nb")


def test_rule_is_hashable_and_frozen():
    rule = Rule("k", "x+")
    assert {rule: 1}[rule] == 1
    with pytest.raises(Exception):
        rule.name = "other"


# --------------------------------------------------------------------------
# Redactor construction
# --------------------------------------------------------------------------


def test_redactor_defaults_to_the_default_rules():
    assert Redactor().rule_names == tuple(rule.name for rule in default_rules())


def test_redactor_rejects_an_empty_rule_set():
    with pytest.raises(RedactionError, match="at least one rule"):
        Redactor([])


def test_redactor_rejects_a_non_rule():
    with pytest.raises(RedactionError, match="expected a Rule"):
        Redactor([Rule("k", "x+"), "nope"])


def test_redactor_rejects_duplicate_rule_names():
    with pytest.raises(RedactionError, match="duplicate rule name"):
        Redactor([Rule("k", "x+"), Rule("k", "y+")])


def test_redactor_rejects_a_non_string_salt():
    with pytest.raises(RedactionError, match="salt"):
        Redactor([Rule("k", "x+")], salt=b"pepper")


@pytest.mark.parametrize("token_format", ["", "[redacted]", 7, None])
def test_redactor_rejects_a_token_format_without_the_name_slot(token_format):
    with pytest.raises(RedactionError, match="token_format"):
        Redactor([Rule("k", "x+")], token_format=token_format)


def test_redactor_exposes_its_configuration():
    redactor = Redactor([Rule("k", "x+")], salt="pepper", token_format="<{name}>")
    assert redactor.rule_names == ("k",)
    assert redactor.token_format == "<{name}>"
    assert redactor.is_salted is True
    assert Redactor([Rule("k", "x+")]).is_salted is False


def test_default_token_format_names_the_rule():
    assert DEFAULT_TOKEN_FORMAT.format(name="email") == "[redacted:email]"


# --------------------------------------------------------------------------
# Deriving redactors
# --------------------------------------------------------------------------


def test_with_rules_appends_a_new_rule():
    redactor = Redactor([Rule("k", "x+")]).with_rules(Rule("j", "y+"))
    assert redactor.rule_names == ("k", "j")


def test_with_rules_replaces_a_rule_of_the_same_name_in_place():
    redactor = Redactor([Rule("k", "x+"), Rule("j", "y+")]).with_rules(
        Rule("k", "z+", Strategy.MASK)
    )
    assert redactor.rule_names == ("k", "j")
    assert redactor.rules[0].pattern.pattern == "z+"
    assert redactor.rules[0].strategy is Strategy.MASK


def test_with_rules_keeps_the_salt():
    redactor = Redactor([Rule("k", "x+")], salt="pepper").with_rules(Rule("j", "y+"))
    assert redactor.is_salted is True


def test_with_rules_needs_a_rule():
    with pytest.raises(RedactionError, match="at least one rule"):
        Redactor([Rule("k", "x+")]).with_rules()


def test_without_removes_named_rules():
    redactor = Redactor([Rule("k", "x+"), Rule("j", "y+")]).without("k")
    assert redactor.rule_names == ("j",)


def test_without_rejects_an_unknown_name():
    with pytest.raises(RedactionError, match="none of"):
        Redactor([Rule("k", "x+")]).without("nope")


def test_without_refuses_to_remove_every_rule():
    with pytest.raises(RedactionError, match="every rule"):
        Redactor([Rule("k", "x+")]).without("k")


def test_derived_redactors_do_not_mutate_the_original():
    original = Redactor([Rule("k", "x+"), Rule("j", "y+")])
    original.with_rules(Rule("m", "z+"))
    original.without("k")
    assert original.rule_names == ("k", "j")


# --------------------------------------------------------------------------
# The default rule set
# --------------------------------------------------------------------------


def test_default_rule_names_are_unique():
    names = [rule.name for rule in default_rules()]
    assert len(names) == len(set(names))


def test_default_rules_are_all_token_rules_except_the_card_rule():
    for rule in default_rules():
        if rule.name == "credit-card":
            assert rule.strategy is Strategy.PARTIAL
        else:
            assert rule.strategy is Strategy.TOKEN, rule.name


def test_default_rules_never_match_the_empty_string():
    for rule in default_rules():
        assert rule.pattern.match("") is None, rule.name


def test_default_rules_do_not_match_their_own_placeholder():
    redactor = Redactor()
    for rule in redactor.rules:
        placeholder = redactor.token_format.replace("{name}", rule.name)
        assert redactor.redact(placeholder) == placeholder, rule.name

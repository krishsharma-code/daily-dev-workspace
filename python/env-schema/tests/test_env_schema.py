"""Tests for env_schema: typed loading, error aggregation, masking and .env parsing."""

import pytest

from env_schema import (
    EnvConfig,
    EnvError,
    EnvSchema,
    EnvValidationError,
    Field,
    load_dotenv_text,
    read_dotenv,
)


def schema(**kw):
    return EnvSchema(
        Field.int("PORT", default=8000, minimum=1, maximum=65535),
        Field.str("DATABASE_URL", required=True),
        Field.bool("DEBUG", default=False),
        Field.enum("LOG_LEVEL", ("debug", "info", "warning", "error"), default="info"),
        Field.secret("API_KEY", required=True),
        **kw,
    )


BASE = {"DATABASE_URL": "postgres://db/app", "API_KEY": "s3cr3t"}


# --------------------------------------------------------------------------
# Happy path
# --------------------------------------------------------------------------


def test_defaults_and_types():
    env = schema().load(BASE)
    assert env["PORT"] == 8000
    assert env["DEBUG"] is False
    assert env["LOG_LEVEL"] == "info"
    assert env["DATABASE_URL"] == "postgres://db/app"


def test_explicit_values_are_coerced():
    env = schema().load(
        {**BASE, "PORT": "9000", "DEBUG": "yes", "LOG_LEVEL": "WARNING"}
    )
    assert env["PORT"] == 9000
    assert env["DEBUG"] is True
    assert env["LOG_LEVEL"] == "warning"  # canonical casing restored


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " t ", "yes", "y", "on"])
def test_bool_true_forms(raw):
    assert Field.bool("X").coerce(raw) is True


@pytest.mark.parametrize("raw", ["0", "false", "No", "off", "n"])
def test_bool_false_forms(raw):
    assert Field.bool("X").coerce(raw) is False


def test_int_accepts_signs_and_underscores():
    field = Field.int("X")
    assert field.coerce("-42") == -42
    assert field.coerce("+7") == 7
    assert field.coerce("1_000_000") == 1000000


@pytest.mark.parametrize("raw", ["12.5", "eighty", "1e3", ""])
def test_int_rejects_non_integers(raw):
    with pytest.raises(EnvError):
        Field.int("X").coerce(raw)


def test_float_range_checks():
    field = Field.float("X", minimum=0.0, maximum=1.0)
    assert field.coerce("0.25") == 0.25
    with pytest.raises(EnvError, match=">="):
        field.coerce("-0.1")
    with pytest.raises(EnvError, match="<="):
        field.coerce("1.5")
    with pytest.raises(EnvError, match="finite"):
        field.coerce("inf")


def test_list_parsing_drops_blanks_and_converts_items():
    env = EnvSchema(Field.list("HOSTS", default=[])).load({"HOSTS": "a, b ,,c"})
    assert env["HOSTS"] == ["a", "b", "c"]

    env = EnvSchema(Field.list("PORTS", item="int", separator=";", default=[])).load(
        {"PORTS": "80; 443"}
    )
    assert env["PORTS"] == [80, 443]


def test_list_reports_the_bad_item():
    with pytest.raises(EnvValidationError) as info:
        EnvSchema(Field.list("PORTS", item="int", separator=";")).load(
            {"PORTS": "80;http"}
        )
    assert "item 1" in str(info.value)


def test_json_field():
    env = EnvSchema(Field.json("FLAGS", default={})).load({"FLAGS": '{"beta": true}'})
    assert env["FLAGS"] == {"beta": True}

    with pytest.raises(EnvValidationError) as info:
        EnvSchema(Field.json("FLAGS")).load({"FLAGS": "{nope}"})
    assert "valid JSON" in str(info.value)


def test_url_field():
    assert Field.url("U").coerce("https://example.com/x?y=1") == "https://example.com/x?y=1"
    with pytest.raises(EnvError):
        Field.url("U").coerce("example.com")


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


def test_all_problems_are_reported_at_once():
    with pytest.raises(EnvValidationError) as info:
        schema().load({"PORT": "eighty", "LOG_LEVEL": "verbose"})
    err = info.value
    assert err.keys() == ["PORT", "DATABASE_URL", "LOG_LEVEL", "API_KEY"]
    text = str(err)
    assert "4 problems" in text
    assert "PORT: expected an integer" in text
    assert "DATABASE_URL: is required" in text


def test_single_problem_message_is_singular():
    with pytest.raises(EnvValidationError) as info:
        EnvSchema(Field.str("A", required=True)).load({})
    assert "1 problem)" in str(info.value)


def test_empty_string_is_missing_by_default():
    env = schema().load({**BASE, "PORT": ""})
    assert env["PORT"] == 8000  # falls back to the default


def test_empty_string_can_be_a_real_value():
    s = EnvSchema(Field.str("A", default="dflt"), empty_is_missing=False)
    assert s.load({"A": ""})["A"] == ""
    assert s.load({})["A"] == "dflt"


def test_optional_absent_field_is_none():
    env = EnvSchema(Field.str("OPT")).load({})
    assert env["OPT"] is None
    assert "OPT" in env


def test_non_string_value_is_a_field_error():
    with pytest.raises(EnvValidationError) as info:
        EnvSchema(Field.str("A")).load({"A": 5})
    assert "expected a string" in str(info.value)


# --------------------------------------------------------------------------
# Prefixes, extras, mapping behaviour
# --------------------------------------------------------------------------


def test_prefix_and_unknown_keys():
    s = EnvSchema(Field.int("PORT", default=80), prefix="APP_")
    env = s.load({"APP_PORT": "8080", "OTHER": "x"}, include_unknown=True)
    assert env["PORT"] == 8080
    assert env.extra == {}
    assert "PORT" in env and "MISSING" not in env
    assert env.get("MISSING", "fallback") == "fallback"


def test_extra_prefixed_keys_are_collected():
    s = EnvSchema(Field.int("PORT", default=80), prefix="APP_")
    env = s.load({"APP_PORT": "8080", "APP_HOST": "h"}, include_unknown=True)
    assert env.extra == {"APP_HOST": "h"}


def test_unknown_keys_are_ignored_by_default():
    env = EnvSchema(Field.str("A", default="x")).load({"B": "y"})
    assert env.as_dict() == {"A": "x"}
    assert env.extra == {}


def test_as_dict_is_a_copy():
    env = schema().load(BASE)
    snapshot = env.as_dict()
    snapshot["PORT"] = 1
    assert env["PORT"] == 8000


# --------------------------------------------------------------------------
# Secrets
# --------------------------------------------------------------------------


def test_masked_hides_secrets():
    env = schema().load(BASE)
    assert env.masked()["API_KEY"] == "***"
    assert env.masked()["PORT"] == 8000


def test_repr_does_not_leak_secrets():
    env = schema().load(BASE)
    text = repr(env)
    assert "s3cr3t" not in text
    assert "API_KEY='***'" in text


def test_masked_dict_is_independent():
    env = schema().load(BASE)
    masked = env.masked()
    masked["PORT"] = 0
    assert env["PORT"] == 8000


# --------------------------------------------------------------------------
# Schema definition guards
# --------------------------------------------------------------------------


def test_schema_rejects_duplicates():
    with pytest.raises(EnvError, match="duplicate"):
        EnvSchema(Field.str("A"), Field.str("A"))


def test_schema_rejects_empty():
    with pytest.raises(EnvError, match="at least one field"):
        EnvSchema()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "wat"},
        {"kind": "enum"},
        {"kind": "int", "required": True, "default": 1},
        {"kind": "str", "minimum": 1},
        {"kind": "list", "item_kind": "json"},
        {"kind": "int", "minimum": 5, "maximum": 1},
        {"name": ""},
    ],
)
def test_field_definition_guards(kwargs):
    args = {"name": "X", **kwargs}
    with pytest.raises(EnvError):
        Field(**args)


# --------------------------------------------------------------------------
# .env parsing
# --------------------------------------------------------------------------


def test_dotenv_basics():
    text = """
    # a comment
    APP_PORT=8080
    export APP_HOST=localhost

    QUOTED="hello world"
    SINGLE='keep $as-is'
    EMPTY=
    WITH_COMMENT=value  # trailing note
    HASH_INSIDE=a#b
    """
    parsed = load_dotenv_text(text)
    assert parsed == {
        "APP_PORT": "8080",
        "APP_HOST": "localhost",
        "QUOTED": "hello world",
        "SINGLE": "keep $as-is",
        "EMPTY": "",
        "WITH_COMMENT": "value",
        "HASH_INSIDE": "a#b",
    }


def test_dotenv_escapes_in_double_quotes():
    assert load_dotenv_text(r'A="line1\nline2"')["A"] == "line1\nline2"
    assert load_dotenv_text(r'B="a \"quoted\" word"')["B"] == 'a "quoted" word'


def test_dotenv_comment_after_quoted_value_is_allowed():
    assert load_dotenv_text('A="x" # note')["A"] == "x"


@pytest.mark.parametrize(
    "text",
    ["NOEQUALS", 'A="unterminated', 'A="x" trailing', "BAD KEY=1"],
)
def test_dotenv_rejects_malformed_lines(text):
    with pytest.raises(EnvError):
        load_dotenv_text(text)


def test_dotenv_feeds_a_schema(tmp_path):
    path = tmp_path / ".env"
    path.write_text("PORT=3000\nDATABASE_URL=sqlite://local\nAPI_KEY=k\n", encoding="utf-8")
    env = schema().load(read_dotenv(path))
    assert env["PORT"] == 3000
    assert env["LOG_LEVEL"] == "info"


def test_dotenv_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_dotenv(tmp_path / "nope.env")


def test_dotenv_text_type_guard():
    with pytest.raises(EnvError):
        load_dotenv_text(None)  # type: ignore[arg-type]

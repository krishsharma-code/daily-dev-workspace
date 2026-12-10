"""Broken scripts and bad arguments."""

import pytest

from sql_splitter import SqlError, split


# --------------------------------------------------------------------------
# Unterminated constructs
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source, dialect, message, column",
    [
        ("SELECT 'abc;", "generic", "unterminated string literal", 8),
        ('SELECT "abc;', "generic", "unterminated quoted identifier", 8),
        ("SELECT `abc;", "generic", "unterminated quoted identifier", 8),
        ("SELECT [abc;", "tsql", "unterminated bracketed identifier", 8),
        ("SELECT /* abc;", "generic", "unterminated block comment", 8),
        ("SELECT $$ abc;", "postgres", "unterminated dollar-quoted string", 8),
        ("SELECT $tag$ abc;", "postgres", "unterminated dollar-quoted string", 8),
        ("SELECT 'a\\';", "mysql", "unterminated string literal", 8),
    ],
)
def test_unterminated_constructs_are_reported(source, dialect, message, column):
    with pytest.raises(SqlError) as caught:
        split(source, dialect=dialect)
    error = caught.value
    assert error.message == message
    assert error.position == 7
    assert error.line == 1
    assert error.column == column
    assert str(error) == f"{message} at line 1, column {column}"


def test_error_points_at_the_line_that_holds_the_problem():
    with pytest.raises(SqlError) as caught:
        split("SELECT 1;\nSELECT 2;\nSELECT 'oops;", dialect="generic")
    error = caught.value
    assert error.line == 3
    assert error.column == 8


def test_sql_error_is_a_value_error():
    with pytest.raises(ValueError):
        split("SELECT 'abc;")


def test_backslash_is_only_an_escape_in_mysql():
    # ``'a\'`` is a complete literal in generic (the backslash is just a
    # character) and an unterminated one in mysql (it escapes the quote).
    assert split(r"SELECT 'a\';")[0].sql == r"SELECT 'a\'"
    with pytest.raises(SqlError, match="unterminated string literal"):
        split(r"SELECT 'a\';", dialect="mysql")


# --------------------------------------------------------------------------
# Bad arguments
# --------------------------------------------------------------------------


@pytest.mark.parametrize("source", [None, b"SELECT 1;", 42, ["SELECT 1;"]])
def test_source_must_be_a_string(source):
    with pytest.raises(TypeError, match="source must be a str"):
        split(source)


@pytest.mark.parametrize("dialect", ["", "sqlite", "Postgres", "oracle", None])
def test_unknown_dialect_is_rejected(dialect):
    with pytest.raises(ValueError, match="unknown dialect"):
        split("SELECT 1;", dialect=dialect)


def test_strip_comments_must_be_a_bool():
    with pytest.raises(TypeError, match="strip_comments must be a bool"):
        split("SELECT 1;", strip_comments="yes")


def test_bad_arguments_are_rejected_before_scanning():
    # A script that would otherwise raise SqlError reports the argument
    # problem instead: arguments are checked first.
    with pytest.raises(ValueError, match="unknown dialect"):
        split("SELECT 'unterminated;", dialect="sqlite")

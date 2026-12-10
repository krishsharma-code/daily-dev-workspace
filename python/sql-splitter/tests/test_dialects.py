"""Dialect-specific quoting, comments and batch separators."""

import pytest

from sql_splitter import SqlError, split, statements


# --------------------------------------------------------------------------
# generic
# --------------------------------------------------------------------------


def test_generic_does_not_treat_dollar_as_quoting():
    # ``$$`` is only a delimiter in PostgreSQL; elsewhere it is ordinary code.
    [statement] = split("SELECT $$x$$;")
    assert statement.sql == "SELECT $$x$$"


def test_generic_does_not_treat_hash_as_a_comment():
    [statement] = split("SELECT #x#;")
    assert statement.sql == "SELECT #x#"


def test_generic_block_comments_do_not_nest():
    # SQL-92 block comments end at the first ``*/``; the rest is code.
    [statement] = split("SELECT /* a /* b */ 1;")
    assert statement.sql == "SELECT   1"


# --------------------------------------------------------------------------
# mysql
# --------------------------------------------------------------------------


def test_mysql_hash_comment():
    assert statements("SELECT 1 # not a; separator\n;", dialect="mysql") == [
        "SELECT 1"
    ]


def test_mysql_backslash_escape_in_string():
    [statement] = split(r"SELECT 'it\'s; fine';", dialect="mysql")
    assert statement.sql == r"SELECT 'it\'s; fine'"


def test_mysql_backslash_escape_in_double_quotes():
    [statement] = split(r'SELECT "a\"b;c";', dialect="mysql")
    assert statement.sql == r'SELECT "a\"b;c"'


def test_mysql_block_comments_do_not_nest():
    # MySQL ends the comment at the first ``*/``, so ``SELECT 2`` is code.
    assert statements("/* a /* b */ SELECT 2;", dialect="mysql") == ["SELECT 2"]


def test_mysql_backtick_identifier():
    assert statements("SELECT `a;b` FROM t;", dialect="mysql") == [
        "SELECT `a;b` FROM t"
    ]


# --------------------------------------------------------------------------
# postgres
# --------------------------------------------------------------------------


def test_postgres_dollar_quoted_function_body():
    source = (
        "CREATE FUNCTION one() RETURNS int AS $$\n"
        "  SELECT 1; -- inside the body\n"
        "$$ LANGUAGE sql;\n"
        "SELECT one();\n"
    )
    result = statements(source, dialect="postgres")
    assert len(result) == 2
    assert result[0].startswith("CREATE FUNCTION one()")
    assert "SELECT 1; -- inside the body" in result[0]
    assert result[1] == "SELECT one()"


def test_postgres_tagged_dollar_quote():
    source = "CREATE FUNCTION f() RETURNS void AS $body$ SELECT ';'; $body$ LANGUAGE sql;"
    [statement] = split(source, dialect="postgres")
    assert statement.sql.endswith("$body$ LANGUAGE sql")


def test_postgres_dollar_quote_body_may_hold_other_tags():
    assert statements("SELECT $a$ text $b$ $a$;", dialect="postgres") == [
        "SELECT $a$ text $b$ $a$"
    ]


def test_postgres_dollar_quote_tags_must_match():
    with pytest.raises(SqlError, match="unterminated dollar-quoted string"):
        split("SELECT $a$ text $b$;", dialect="postgres")


def test_postgres_positional_parameter_is_not_a_dollar_quote():
    [statement] = split("SELECT $1, $2;", dialect="postgres")
    assert statement.sql == "SELECT $1, $2"


def test_postgres_lone_dollar_is_code():
    [statement] = split("SELECT a $ b;", dialect="postgres")
    assert statement.sql == "SELECT a $ b"


def test_postgres_nested_block_comment():
    [statement] = split("SELECT /* a /* b; */ c */ 1;", dialect="postgres")
    assert statement.sql == "SELECT   1"


def test_postgres_unterminated_nested_comment_is_an_error():
    with pytest.raises(SqlError, match="unterminated block comment"):
        split("SELECT /* a /* b */ 1;", dialect="postgres")


# --------------------------------------------------------------------------
# tsql
# --------------------------------------------------------------------------


def test_tsql_bracketed_identifier():
    assert statements("SELECT [a;b] FROM t;", dialect="tsql") == [
        "SELECT [a;b] FROM t"
    ]


def test_tsql_bracketed_identifier_with_escaped_bracket():
    assert statements("SELECT [a]];b];", dialect="tsql") == ["SELECT [a]];b]"]


def test_tsql_go_separator_ends_a_batch():
    result = split("SELECT 1\nGO\nSELECT 2\nGO\n", dialect="tsql")
    assert [s.sql for s in result] == ["SELECT 1", "SELECT 2"]
    assert [s.terminated for s in result] == [True, True]


def test_tsql_go_is_case_insensitive_and_may_be_indented():
    result = split("SELECT 1\n  go  \nSELECT 2\ngo", dialect="tsql")
    assert [s.sql for s in result] == ["SELECT 1", "SELECT 2"]
    assert [s.terminated for s in result] == [True, True]


def test_tsql_go_may_carry_a_trailing_comment():
    result = statements("SELECT 1\nGO -- batch 1\nSELECT 2;", dialect="tsql")
    assert result == ["SELECT 1", "SELECT 2"]


def test_tsql_go_inside_a_string_is_not_a_separator():
    [statement] = split("SELECT '\nGO\n' AS x;", dialect="tsql")
    assert statement.sql == "SELECT '\nGO\n' AS x"


def test_tsql_go_must_be_alone_on_its_line():
    [statement] = split("SELECT GO FROM t;", dialect="tsql")
    assert statement.sql == "SELECT GO FROM t"


def test_tsql_go_after_code_on_the_same_line_is_not_a_separator():
    [statement] = split("SELECT 1 GO\n", dialect="tsql")
    assert statement.sql == "SELECT 1 GO"


def test_tsql_go_is_ordinary_code_in_other_dialects():
    [statement] = split("SELECT 1\nGO\nSELECT 2", dialect="postgres")
    assert "GO" in statement.sql


def test_tsql_trailing_go_leaves_no_empty_statement():
    assert statements("SELECT 1\nGO\n", dialect="tsql") == ["SELECT 1"]


# --------------------------------------------------------------------------
# Realistic migration script
# --------------------------------------------------------------------------

MIGRATION = """\
-- 0007_add_orders.sql
BEGIN;

CREATE TABLE orders (
    id        bigserial PRIMARY KEY,
    note      text NOT NULL DEFAULT 'n/a; pending',
    created_at timestamptz NOT NULL DEFAULT now()
);

/* Backfill, then index.
   Semicolons in comments; are harmless. */
INSERT INTO orders (note) VALUES ('first; order');

COMMIT;
"""


def test_realistic_migration_script():
    result = statements(MIGRATION)
    assert result == [
        "BEGIN",
        "CREATE TABLE orders (\n    id        bigserial PRIMARY KEY,\n"
        "    note      text NOT NULL DEFAULT 'n/a; pending',\n"
        "    created_at timestamptz NOT NULL DEFAULT now()\n)",
        "INSERT INTO orders (note) VALUES ('first; order')",
        "COMMIT",
    ]


def test_realistic_migration_script_lines_point_at_the_right_statements():
    lines = [s.line for s in split(MIGRATION)]
    assert lines == [2, 4, 12, 14]

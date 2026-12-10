"""Splitting plain scripts: separators, quotes, comments and positions."""

import pytest

from sql_splitter import split, statements


# --------------------------------------------------------------------------
# Nothing to split
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        "",
        "   \n\t\r\n ",
        ";",
        ";;;",
        "  ;  ;  ",
        "-- just a comment",
        "-- one\n/* two */\n-- three\n",
        "-- trailing note\n;",
    ],
)
def test_scripts_without_statements_yield_nothing(source):
    assert split(source) == []


# --------------------------------------------------------------------------
# Simple statements
# --------------------------------------------------------------------------


def test_single_statement_without_terminator():
    [statement] = split("SELECT 1")
    assert statement.sql == "SELECT 1"
    assert statement.terminated is False


def test_single_statement_with_terminator():
    [statement] = split("SELECT 1;")
    assert statement.sql == "SELECT 1"
    assert statement.terminated is True
    assert statement.start == 0
    assert statement.end == 8


def test_surrounding_whitespace_is_not_part_of_the_statement():
    [statement] = split("\n\n   SELECT 1  ;\n\n")
    assert statement.sql == "SELECT 1"
    assert statement.start == 5
    assert statement.end == 13


def test_several_statements_in_order():
    assert statements("SELECT 1; SELECT 2; SELECT 3;") == [
        "SELECT 1",
        "SELECT 2",
        "SELECT 3",
    ]


def test_last_statement_may_be_unterminated():
    result = split("SELECT 1; SELECT 2")
    assert [s.sql for s in result] == ["SELECT 1", "SELECT 2"]
    assert [s.terminated for s in result] == [True, False]


def test_empty_statements_between_separators_are_dropped():
    assert statements("SELECT 1;;\n;\nSELECT 2;") == ["SELECT 1", "SELECT 2"]


def test_multiline_statement_keeps_its_newlines():
    [statement] = split("SELECT a,\n       b\n  FROM t;")
    assert statement.sql == "SELECT a,\n       b\n  FROM t"


# --------------------------------------------------------------------------
# Semicolons that are not separators
# --------------------------------------------------------------------------


def test_semicolon_inside_single_quoted_string():
    [statement] = split("INSERT INTO t VALUES ('a;b');")
    assert statement.sql == "INSERT INTO t VALUES ('a;b')"


def test_semicolon_inside_an_escaped_quote():
    [statement] = split("SELECT 'It''s; fine';")
    assert statement.sql == "SELECT 'It''s; fine'"


def test_semicolon_inside_double_quoted_identifier():
    [statement] = split('SELECT "weird;name" FROM t;')
    assert statement.sql == 'SELECT "weird;name" FROM t'


def test_semicolon_inside_backtick_identifier():
    [statement] = split("SELECT `a;b` FROM t;")
    assert statement.sql == "SELECT `a;b` FROM t"


def test_semicolon_inside_a_line_comment():
    [statement] = split("SELECT 1 -- not a; separator\n;")
    assert statement.sql == "SELECT 1"


def test_semicolon_inside_a_block_comment():
    [statement] = split("SELECT /* a; b */ 1;")
    assert statement.sql == "SELECT   1"


def test_unterminated_quote_at_end_of_script_is_still_one_statement():
    [statement] = split("SELECT 'a;b'")
    assert statement.sql == "SELECT 'a;b'"
    assert statement.terminated is False


# --------------------------------------------------------------------------
# Comments
# --------------------------------------------------------------------------


def test_comments_are_stripped_and_replaced_by_a_space():
    [statement] = split("SELECT 1/*x*/+2;")
    assert statement.sql == "SELECT 1 +2"


def test_keeping_comments():
    [statement] = split("SELECT 1 -- note\nFROM t;", strip_comments=False)
    assert statement.sql == "SELECT 1 -- note\nFROM t"


def test_a_comment_only_chunk_is_never_a_statement():
    assert statements("SELECT 1;\n-- done\n") == ["SELECT 1"]


def test_comment_between_two_statements_belongs_to_neither():
    result = split("SELECT 1; /* middle */ SELECT 2;")
    assert [s.sql for s in result] == ["SELECT 1", "SELECT 2"]


def test_leading_comment_does_not_shift_the_statement_start():
    source = "-- header\nSELECT 1;"
    [statement] = split(source)
    assert statement.start == source.index("SELECT")
    assert statement.line == 2


# --------------------------------------------------------------------------
# Positions
# --------------------------------------------------------------------------


def test_offsets_and_lines_of_a_multi_line_script():
    source = "SELECT 1;\n\n  SELECT 2;\n"
    first, second = split(source)
    assert (first.start, first.end, first.line) == (0, 8, 1)
    assert (second.start, second.end, second.line) == (13, 21, 3)


def test_offsets_point_at_significant_characters_only():
    source = "  \n\t SELECT 1  ;  "
    [statement] = split(source)
    assert source[statement.start] == "S"
    assert source[statement.end - 1] == "1"
    assert source[statement.start : statement.end] == "SELECT 1"


def test_offsets_survive_comments_inside_the_statement():
    source = "SELECT 1 /* mid */ + 2;"
    [statement] = split(source)
    assert statement.sql == "SELECT 1   + 2"
    assert statement.start == 0
    assert statement.end == len(source) - 1


@pytest.mark.parametrize(
    "source, expected",
    [
        ("SELECT 1;\nSELECT 2;", [1, 2]),
        ("\n\nSELECT 1;", [3]),
        ("SELECT 1;\n\n\n\n  SELECT 2;", [1, 5]),
        ("SELECT 1\nFROM t;", [1]),
    ],
)
def test_line_numbers(source, expected):
    assert [s.line for s in split(source)] == expected


# --------------------------------------------------------------------------
# Contract details
# --------------------------------------------------------------------------


def test_split_does_not_mutate_its_argument():
    source = "SELECT 'a;b';\nSELECT 2;"
    original = source
    split(source)
    assert source == original


def test_statement_is_hashable_and_frozen():
    [statement] = split("SELECT 1;")
    assert statement in {statement}
    with pytest.raises(Exception):
        statement.sql = "other"


def test_reassembling_offsets_covers_every_statement_text():
    source = "SELECT 1;\nSELECT 2;\nSELECT 3"
    for statement in split(source):
        assert source[statement.start : statement.end] == statement.sql


def test_crlf_line_endings():
    result = split("SELECT 1;\r\nSELECT 2;\r\n")
    assert [s.sql for s in result] == ["SELECT 1", "SELECT 2"]
    assert [s.line for s in result] == [1, 2]


def test_statements_helper_matches_split():
    source = "SELECT 1; -- note\nSELECT 2;"
    assert statements(source) == [s.sql for s in split(source)]
    # Keeping comments, a trailing comment lands on the next statement.
    assert statements(source, strip_comments=False) == [
        "SELECT 1",
        "-- note\nSELECT 2",
    ]


def test_offsets_span_comments_when_they_are_kept():
    source = "-- lead\nSELECT 1 /* mid */;"
    [statement] = split(source, strip_comments=False)
    assert statement.start == 0
    assert source[statement.start : statement.end] == statement.sql

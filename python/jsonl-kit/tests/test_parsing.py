"""One JSON value <-> one line: dumps, loads, parse_line."""

import json

import pytest

from jsonl_kit import JsonlError, JsonlParseError, dumps, loads, parse_line


class TestDumps:
    def test_compact_no_spaces(self):
        assert dumps({"id": 1, "name": "Asha"}) == '{"id":1,"name":"Asha"}'

    def test_keeps_unicode_readable(self):
        assert dumps({"city": "पुणे"}) == '{"city":"पुणे"}'

    def test_sort_keys(self):
        assert dumps({"b": 1, "a": 2}, sort_keys=True) == '{"a":2,"b":1}'
        assert dumps({"b": 1, "a": 2}) == '{"b":1,"a":2}'

    def test_no_trailing_newline(self):
        assert "\n" not in dumps({"a": 1})

    def test_newlines_inside_strings_are_escaped(self):
        text = dumps({"note": "one\ntwo"})
        assert "\n" not in text
        assert json.loads(text) == {"note": "one\ntwo"}

    def test_scalars(self):
        assert dumps(1) == "1"
        assert dumps("hi") == '"hi"'
        assert dumps(None) == "null"
        assert dumps(True) == "true"

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_non_finite_float_is_refused(self, value):
        with pytest.raises(ValueError):
            dumps({"x": value})

    def test_unserialisable_raises_type_error(self):
        with pytest.raises(TypeError):
            dumps({"x": object()})

    def test_round_trip(self):
        record = {"id": 7, "tags": ["a", "b"], "meta": {"ok": True}, "score": 1.5}
        assert loads(dumps(record)) == record


class TestLoads:
    def test_object(self):
        assert loads('{"a": [1, 2]}') == {"a": [1, 2]}

    def test_whitespace_is_allowed(self):
        assert loads('  {"a": 1}  \n') == {"a": 1}

    @pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
    def test_non_finite_literals_are_refused(self, literal):
        with pytest.raises(ValueError, match="not valid JSON"):
            loads(literal)

    def test_nested_non_finite_is_refused(self):
        with pytest.raises(ValueError):
            loads('{"a": [1, NaN]}')


class TestParseLine:
    def test_strips_line_ending(self):
        assert parse_line('{"id": 1}\n') == {"id": 1}

    def test_strips_crlf(self):
        assert parse_line('{"id": 1}\r\n') == {"id": 1}

    def test_accepts_any_json_value(self):
        assert parse_line("1") == 1
        assert parse_line('"x"') == "x"
        assert parse_line("null") is None
        assert parse_line("[1, 2]") == [1, 2]

    def test_trailing_whitespace_is_fine(self):
        assert parse_line("  1  ") == 1

    @pytest.mark.parametrize("line", ["", "   ", "\n", "\r\n", " \t "])
    def test_blank_line_is_an_error(self, line):
        with pytest.raises(JsonlParseError, match="blank line"):
            parse_line(line)

    def test_two_values_on_one_line_is_an_error(self):
        with pytest.raises(JsonlParseError) as info:
            parse_line("1 2")
        assert "Extra data" in info.value.message
        assert "column 3" in info.value.message

    def test_error_carries_line_number_and_text(self):
        with pytest.raises(JsonlParseError) as info:
            parse_line("oops\n", line_no=4)
        error = info.value
        assert error.line_no == 4
        assert error.text == "oops"
        assert error.message == "Expecting value at column 1"
        assert str(error) == "line 4: Expecting value at column 1"

    def test_error_without_line_number_has_no_prefix(self):
        with pytest.raises(JsonlParseError) as info:
            parse_line("oops")
        assert info.value.line_no is None
        assert str(info.value) == info.value.message

    def test_error_is_a_value_error(self):
        assert issubclass(JsonlParseError, JsonlError)
        assert issubclass(JsonlError, ValueError)

    def test_non_string_raises_type_error(self):
        with pytest.raises(TypeError):
            parse_line(b'{"a": 1}')

    def test_truncated_json_is_reported(self):
        with pytest.raises(JsonlParseError) as info:
            parse_line('{"a": 1')
        assert info.value.message.startswith("Expecting")

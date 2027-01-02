"""Streaming reads: iter_jsonl, read_jsonl, scan_jsonl."""

import gzip

import pytest

from jsonl_kit import (
    JsonlParseError,
    MalformedLine,
    ScanResult,
    iter_jsonl,
    read_jsonl,
    scan_jsonl,
    write_jsonl,
)


class TestIterJsonl:
    def test_reads_every_record(self):
        lines = ['{"id": 1}\n', '{"id": 2}\n', '{"id": 3}\n']
        assert list(iter_jsonl(lines)) == [{"id": 1}, {"id": 2}, {"id": 3}]

    def test_accepts_any_iterable(self):
        assert list(iter_jsonl(iter(['{"a": 1}\n']))) == [{"a": 1}]

    def test_accepts_splitlines_output(self):
        text = '{"a": 1}\n{"a": 2}\n'
        assert list(iter_jsonl(text.splitlines())) == [{"a": 1}, {"a": 2}]

    def test_blank_lines_are_skipped_by_default(self):
        lines = ['{"a": 1}\n', "\n", "   \n", '{"a": 2}\n']
        assert list(iter_jsonl(lines)) == [{"a": 1}, {"a": 2}]

    def test_crlf_line_endings(self):
        assert list(iter_jsonl(['{"a": 1}\r\n'])) == [{"a": 1}]

    def test_last_line_without_newline(self):
        assert list(iter_jsonl(['{"a": 1}\n', '{"a": 2}'])) == [{"a": 1}, {"a": 2}]

    def test_strict_raises_with_line_number(self):
        lines = ['{"a": 1}\n', "not json\n", '{"a": 3}\n']
        with pytest.raises(JsonlParseError) as info:
            list(iter_jsonl(lines))
        assert info.value.line_no == 2
        assert info.value.text == "not json"
        assert str(info.value).startswith("line 2: ")

    def test_line_numbers_count_blank_lines(self):
        lines = ['{"a": 1}\n', "\n", "bad\n"]
        with pytest.raises(JsonlParseError) as info:
            list(iter_jsonl(lines))
        assert info.value.line_no == 3

    def test_lenient_skips_and_reports(self):
        lines = ['{"a": 1}\n', "bad\n", "also bad\n", '{"a": 4}\n']
        seen = []
        records = list(iter_jsonl(lines, strict=False, on_error=seen.append))
        assert records == [{"a": 1}, {"a": 4}]
        assert [item.line_no for item in seen] == [2, 3]
        assert all(isinstance(item, MalformedLine) for item in seen)
        assert seen[0].text == "bad"
        assert seen[0].message == "Expecting value at column 1"

    def test_lenient_without_callback_just_skips(self):
        lines = ["bad\n", '{"a": 2}\n']
        assert list(iter_jsonl(lines, strict=False)) == [{"a": 2}]

    def test_blank_line_is_an_error_when_not_skipped(self):
        seen = []
        records = list(
            iter_jsonl(
                ['{"a": 1}\n', "\n"],
                strict=False,
                skip_blank=False,
                on_error=seen.append,
            )
        )
        assert records == [{"a": 1}]
        assert seen[0].line_no == 2
        assert "blank line" in seen[0].message

    def test_blank_line_raises_in_strict_mode_when_not_skipped(self):
        with pytest.raises(JsonlParseError, match="blank line"):
            list(iter_jsonl(["\n"], skip_blank=False))

    def test_a_bare_string_is_refused(self):
        with pytest.raises(TypeError, match="iterable of lines"):
            iter_jsonl('{"a": 1}')

    def test_bytes_line_is_refused(self):
        with pytest.raises(TypeError, match="expected str"):
            list(iter_jsonl([b'{"a": 1}\n']))

    def test_nan_literal_is_a_parse_error(self):
        with pytest.raises(JsonlParseError, match="not valid JSON"):
            list(iter_jsonl(["[NaN]\n"]))

    def test_is_lazy(self):
        pulled = []

        def source():
            for n in range(5):
                pulled.append(n)
                yield '{"n": %d}\n' % n

        stream = iter_jsonl(source())
        assert pulled == []
        first = next(stream)
        assert first == {"n": 0}
        assert pulled == [0]


class TestReadJsonl:
    def test_reads_a_file(self, tmp_path):
        path = tmp_path / "people.jsonl"
        path.write_text('{"id": 1}\n{"id": 2}\n', encoding="utf-8")
        assert list(read_jsonl(path)) == [{"id": 1}, {"id": 2}]

    def test_accepts_a_string_path(self, tmp_path):
        path = tmp_path / "people.jsonl"
        path.write_text('{"id": 1}\n', encoding="utf-8")
        assert list(read_jsonl(str(path))) == [{"id": 1}]

    def test_reads_unicode(self, tmp_path):
        path = tmp_path / "cities.jsonl"
        path.write_text('{"city":"पुणे"}\n', encoding="utf-8")
        assert list(read_jsonl(path)) == [{"city": "पुणे"}]

    def test_reads_utf8_bom_free_content(self, tmp_path):
        path = tmp_path / "x.jsonl"
        path.write_bytes('{"a": 1}\n'.encode("utf-8"))
        assert list(read_jsonl(path)) == [{"a": 1}]

    def test_gzip_is_detected_from_suffix(self, tmp_path):
        path = tmp_path / "events.jsonl.gz"
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write('{"id": 1}\n{"id": 2}\n')
        assert list(read_jsonl(path)) == [{"id": 1}, {"id": 2}]

    def test_compressed_override_turns_gzip_off(self, tmp_path):
        path = tmp_path / "events.jsonl.gz"
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write('{"id": 1}\n')
        with pytest.raises(UnicodeDecodeError):
            list(read_jsonl(path, compressed=False))

    def test_compressed_override_turns_gzip_on(self, tmp_path):
        path = tmp_path / "events.jsonl"
        path.write_text('{"id": 1}\n', encoding="utf-8")
        with pytest.raises(gzip.BadGzipFile):
            list(read_jsonl(path, compressed=True))

    def test_strict_false_skips_bad_lines(self, tmp_path):
        path = tmp_path / "mixed.jsonl"
        path.write_text('{"id": 1}\nnot json\n{"id": 3}\n', encoding="utf-8")
        assert list(read_jsonl(path, strict=False)) == [{"id": 1}, {"id": 3}]

    def test_strict_raises(self, tmp_path):
        path = tmp_path / "mixed.jsonl"
        path.write_text('{"id": 1}\nnot json\n', encoding="utf-8")
        with pytest.raises(JsonlParseError) as info:
            list(read_jsonl(path))
        assert info.value.line_no == 2

    def test_empty_file_yields_nothing(self, tmp_path):
        path = tmp_path / "empty.jsonl"
        path.write_text("", encoding="utf-8")
        assert list(read_jsonl(path)) == []

    def test_round_trip_through_write_jsonl(self, tmp_path):
        path = tmp_path / "round.jsonl"
        records = [{"id": 1, "name": "Asha"}, {"id": 2, "name": "Ravi"}]
        write_jsonl(path, records)
        assert list(read_jsonl(path)) == records

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            list(read_jsonl(tmp_path / "nope.jsonl"))


class TestScanJsonl:
    def test_counts(self):
        result = scan_jsonl(['{"a": 1}\n', "\n", "nope\n", '{"a": 2}\n'])
        assert isinstance(result, ScanResult)
        assert result.total_lines == 4
        assert result.blank_lines == 1
        assert result.valid_lines == 2
        assert result.invalid_lines == 1
        assert result.ok is False

    def test_ok_when_everything_parses(self):
        result = scan_jsonl(['{"a": 1}\n', "\n", '{"a": 2}\n'])
        assert result.ok is True
        assert result.malformed == ()

    def test_malformed_entries(self):
        result = scan_jsonl(["oops\n", '{"a": 1}\n', "1 2\n"])
        assert [item.line_no for item in result.malformed] == [1, 3]
        assert result.malformed[1].message == "Extra data at column 3"

    def test_blank_lines_are_errors_when_not_skipped(self):
        result = scan_jsonl(["\n", '{"a": 1}\n'], skip_blank=False)
        assert result.blank_lines == 0
        assert result.invalid_lines == 1
        assert result.valid_lines == 1

    def test_empty_input(self):
        result = scan_jsonl([])
        assert result == ScanResult(0, 0, 0, 0, ())

    def test_bare_string_is_refused(self):
        with pytest.raises(TypeError):
            scan_jsonl('{"a": 1}')

    def test_bytes_line_is_refused(self):
        with pytest.raises(TypeError):
            scan_jsonl([b'{"a": 1}\n'])

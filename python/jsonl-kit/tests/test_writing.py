"""Writing: write_jsonl, atomic replacement and gzip output."""

import gzip

import pytest

from jsonl_kit import read_jsonl, write_jsonl


class TestWriteJsonl:
    def test_returns_the_record_count(self, tmp_path):
        path = tmp_path / "out.jsonl"
        assert write_jsonl(path, [{"id": 1}, {"id": 2}, {"id": 3}]) == 3

    def test_one_line_per_record(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 2}, {"id": 1}], sort_keys=True)
        assert path.read_text(encoding="utf-8") == '{"id":2}\n{"id":1}\n'

    def test_file_ends_with_a_newline(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"a": 1}])
        assert path.read_bytes().endswith(b"\n")

    def test_empty_input_creates_an_empty_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        assert write_jsonl(path, []) == 0
        assert path.read_text(encoding="utf-8") == ""

    def test_writes_unicode_without_escaping(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"city": "पुणे"}])
        assert "पुणे" in path.read_text(encoding="utf-8")

    def test_accepts_a_generator(self, tmp_path):
        path = tmp_path / "out.jsonl"
        count = write_jsonl(path, ({"n": n} for n in range(3)))
        assert count == 3
        assert list(read_jsonl(path)) == [{"n": 0}, {"n": 1}, {"n": 2}]

    def test_accepts_a_string_path(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(str(path), [{"a": 1}])
        assert path.exists()

    def test_creates_nested_directories_if_needed(self, tmp_path):
        path = tmp_path / "nested" / "deep" / "out.jsonl"
        with pytest.raises(FileNotFoundError):
            write_jsonl(path, [{"a": 1}])
        path.parent.mkdir(parents=True)
        assert write_jsonl(path, [{"a": 1}]) == 1

    def test_sort_keys_is_byte_stable(self, tmp_path):
        one = tmp_path / "one.jsonl"
        two = tmp_path / "two.jsonl"
        write_jsonl(one, [{"b": 1, "a": 2}], sort_keys=True)
        write_jsonl(two, [{"a": 2, "b": 1}], sort_keys=True)
        assert one.read_bytes() == two.read_bytes()

    def test_non_atomic_writes_in_place(self, tmp_path):
        path = tmp_path / "out.jsonl"
        assert write_jsonl(path, [{"a": 1}], atomic=False) == 1
        assert path.read_text(encoding="utf-8") == '{"a":1}\n'


class TestAtomicWrite:
    def test_failed_serialisation_keeps_the_old_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 1}])
        with pytest.raises(TypeError):
            write_jsonl(path, [{"id": 2}, {"bad": object()}])
        assert path.read_text(encoding="utf-8") == '{"id":1}\n'

    def test_failed_serialisation_leaves_no_temp_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        with pytest.raises(TypeError):
            write_jsonl(path, [{"bad": object()}])
        assert [item.name for item in tmp_path.iterdir()] == []

    def test_non_finite_float_keeps_the_old_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 1}])
        with pytest.raises(ValueError):
            write_jsonl(path, [{"id": 2}, {"x": float("nan")}])
        assert path.read_text(encoding="utf-8") == '{"id":1}\n'

    def test_failure_from_the_source_iterable_keeps_the_old_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 1}])

        def broken():
            yield {"id": 2}
            raise RuntimeError("source died")

        with pytest.raises(RuntimeError, match="source died"):
            write_jsonl(path, broken())
        assert path.read_text(encoding="utf-8") == '{"id":1}\n'
        assert [item.name for item in tmp_path.iterdir()] == ["out.jsonl"]

    def test_replaces_an_existing_file(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 1}])
        write_jsonl(path, [{"id": 2}])
        assert list(read_jsonl(path)) == [{"id": 2}]


class TestGzipOutput:
    def test_gz_suffix_compresses(self, tmp_path):
        path = tmp_path / "out.jsonl.gz"
        assert write_jsonl(path, [{"id": 1}, {"id": 2}]) == 2
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            assert handle.read() == '{"id":1}\n{"id":2}\n'
        assert list(read_jsonl(path)) == [{"id": 1}, {"id": 2}]

    def test_compressed_override_turns_gzip_on(self, tmp_path):
        path = tmp_path / "out.jsonl"
        write_jsonl(path, [{"id": 1}], compressed=True)
        assert path.read_bytes()[:2] == b"\x1f\x8b"
        assert list(read_jsonl(path, compressed=True)) == [{"id": 1}]

    def test_compressed_override_turns_gzip_off(self, tmp_path):
        path = tmp_path / "out.jsonl.gz"
        write_jsonl(path, [{"id": 1}], compressed=False)
        assert path.read_text(encoding="utf-8") == '{"id":1}\n'


class TestRoundTrip:
    def test_stream_through(self, tmp_path):
        source = tmp_path / "source.jsonl"
        target = tmp_path / "target.jsonl"
        write_jsonl(source, [{"id": n} for n in range(100)])
        count = write_jsonl(target, read_jsonl(source))
        assert count == 100
        assert source.read_bytes() == target.read_bytes()

    def test_pretty_json_types_survive(self, tmp_path):
        path = tmp_path / "types.jsonl"
        records = [
            {"i": 1, "f": 1.5, "s": "x", "b": True, "n": None},
            {"list": [1, 2, 3], "nested": {"a": [{"b": 2}]}},
        ]
        write_jsonl(path, records)
        assert list(read_jsonl(path)) == records

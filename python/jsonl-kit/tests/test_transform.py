"""Stream transforms: filter_jsonl, dedupe_jsonl, select_fields."""

import pytest

from jsonl_kit import JsonlError, dedupe_jsonl, filter_jsonl, select_fields


class TestFilterJsonl:
    def test_keeps_matching_records(self):
        records = [{"n": 1}, {"n": 2}, {"n": 3}, {"n": 4}]
        assert list(filter_jsonl(records, lambda r: r["n"] % 2 == 0)) == [
            {"n": 2},
            {"n": 4},
        ]

    def test_truthiness_not_just_bool(self):
        records = [{"tags": []}, {"tags": ["a"]}]
        assert list(filter_jsonl(records, lambda r: r["tags"])) == [{"tags": ["a"]}]

    def test_limit(self):
        records = [{"n": 1}, {"n": 2}, {"n": 3}]
        assert list(filter_jsonl(records, lambda r: r["n"] > 1, limit=1)) == [{"n": 2}]

    def test_limit_zero_yields_nothing(self):
        assert list(filter_jsonl([{"n": 1}], lambda r: True, limit=0)) == []

    def test_limit_larger_than_the_stream(self):
        records = [{"n": 1}]
        assert list(filter_jsonl(records, lambda r: True, limit=10)) == records

    def test_negative_limit_is_refused(self):
        with pytest.raises(ValueError):
            list(filter_jsonl([], lambda r: True, limit=-1))

    def test_stops_reading_after_the_limit(self):
        pulled = []

        def source():
            for n in range(10):
                pulled.append(n)
                yield {"n": n}

        assert list(filter_jsonl(source(), lambda r: r["n"] >= 2, limit=1)) == [{"n": 2}]
        assert pulled == [0, 1, 2]

    def test_empty_stream(self):
        assert list(filter_jsonl([], lambda r: True)) == []


class TestDedupeJsonl:
    RECORDS = [
        {"id": 1, "v": "a"},
        {"id": 2, "v": "b"},
        {"id": 1, "v": "c"},
        {"id": 3, "v": "d"},
        {"id": 2, "v": "e"},
    ]

    def test_keep_first_by_field(self):
        assert list(dedupe_jsonl(self.RECORDS, "id")) == [
            {"id": 1, "v": "a"},
            {"id": 2, "v": "b"},
            {"id": 3, "v": "d"},
        ]

    def test_keep_last_by_field(self):
        # the survivor of each id, in the order of its last occurrence
        assert list(dedupe_jsonl(self.RECORDS, "id", keep="last")) == [
            {"id": 1, "v": "c"},
            {"id": 3, "v": "d"},
            {"id": 2, "v": "e"},
        ]

    def test_whole_record_when_key_is_none(self):
        records = [{"a": 1}, {"a": 1}, {"a": 2}]
        assert list(dedupe_jsonl(records)) == [{"a": 1}, {"a": 2}]

    def test_whole_record_handles_unhashable_values(self):
        records = [{"a": [1, 2]}, {"a": [1, 2]}, {"a": [3]}]
        assert list(dedupe_jsonl(records)) == [{"a": [1, 2]}, {"a": [3]}]

    def test_key_order_inside_nested_values_does_not_matter(self):
        records = [{"a": {"x": 1, "y": 2}}, {"a": {"y": 2, "x": 1}}]
        assert len(list(dedupe_jsonl(records))) == 1

    def test_composite_key(self):
        records = [
            {"day": "mon", "who": "asha"},
            {"day": "mon", "who": "ravi"},
            {"day": "mon", "who": "asha"},
        ]
        assert list(dedupe_jsonl(records, ("day", "who"))) == records[:2]

    def test_callable_key(self):
        records = [{"email": "A@x.com"}, {"email": "a@x.com"}]
        assert list(dedupe_jsonl(records, lambda r: r["email"].lower())) == [
            {"email": "A@x.com"}
        ]

    def test_unhashable_field_value_is_supported(self):
        records = [{"tags": ["a"]}, {"tags": ["a"]}, {"tags": ["b"]}]
        assert list(dedupe_jsonl(records, "tags")) == [{"tags": ["a"]}, {"tags": ["b"]}]

    def test_missing_field_is_a_clear_error(self):
        with pytest.raises(JsonlError, match="no field 'id'"):
            list(dedupe_jsonl([{"id": 1}, {"name": "x"}], "id"))

    def test_missing_field_in_composite_key(self):
        with pytest.raises(JsonlError, match="no field 'who'"):
            list(dedupe_jsonl([{"day": "mon"}], ("day", "who")))

    def test_bad_keep_value(self):
        with pytest.raises(ValueError):
            list(dedupe_jsonl([], "id", keep="middle"))

    def test_bad_key_type(self):
        with pytest.raises(TypeError):
            list(dedupe_jsonl([], 42))

    def test_empty_stream(self):
        assert list(dedupe_jsonl([], "id")) == []
        assert list(dedupe_jsonl([], "id", keep="last")) == []

    def test_keep_first_is_lazy(self):
        pulled = []

        def source():
            for n in range(5):
                pulled.append(n)
                yield {"id": n % 2}

        stream = dedupe_jsonl(source(), "id")
        assert next(stream) == {"id": 0}
        assert pulled == [0]

    def test_no_duplicates_is_identity(self):
        records = [{"id": 1}, {"id": 2}]
        assert list(dedupe_jsonl(records, "id", keep="last")) == records


class TestSelectFields:
    def test_keeps_requested_fields_in_order(self):
        record = {"id": 1, "name": "Asha", "age": 30}
        assert list(select_fields(record, ["name", "id"]).items()) == [
            ("name", "Asha"),
            ("id", 1),
        ]

    def test_does_not_mutate_the_record(self):
        record = {"id": 1, "name": "Asha"}
        select_fields(record, ["id"])
        assert record == {"id": 1, "name": "Asha"}

    def test_missing_skips_by_default(self):
        assert select_fields({"id": 1}, ["id", "email"]) == {"id": 1}

    def test_missing_null(self):
        assert select_fields({"id": 1}, ["id", "email"], missing="null") == {
            "id": 1,
            "email": None,
        }

    def test_missing_raise(self):
        with pytest.raises(KeyError):
            select_fields({"id": 1}, ["id", "email"], missing="raise")

    def test_missing_mode_is_validated(self):
        with pytest.raises(ValueError):
            select_fields({"id": 1}, ["id"], missing="drop")

    def test_non_mapping_is_refused(self):
        with pytest.raises(TypeError):
            select_fields([1, 2], ["id"])

    def test_empty_field_list(self):
        assert select_fields({"id": 1}, []) == {}

    def test_present_field_with_none_value_is_kept(self):
        assert select_fields({"id": None}, ["id"]) == {"id": None}

    def test_works_in_a_pipeline(self):
        records = [{"id": 1, "email": "a@x.com"}, {"id": 2}]
        projected = [select_fields(r, ["id", "email"], missing="null") for r in records]
        assert projected == [
            {"id": 1, "email": "a@x.com"},
            {"id": 2, "email": None},
        ]

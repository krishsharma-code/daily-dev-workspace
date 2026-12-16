"""Tests for csv_schema."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from csv_schema import (
    Column,
    CoerceError,
    Error,
    Report,
    RowResult,
    Schema,
    Validator,
    validate_file,
    validate_rows,
)

# --------------------------------------------------------------------------
# Type coercion
# --------------------------------------------------------------------------


def test_int_type_accepts_plain_and_signed_values():
    column = Column("n", type="int")
    assert column.coerce("42") == 42
    assert column.coerce("  -7  ") == -7
    assert column.coerce("+8") == 8
    assert column.coerce("0") == 0


@pytest.mark.parametrize("text", ["4.0", "1,234", "1_0", "", "abc", "12abc", "1e3"])
def test_int_type_rejects_everything_else(text):
    column = Column("n", type="int")
    with pytest.raises(CoerceError):
        column.coerce(text)


def test_float_type_returns_float_and_rejects_non_finite():
    column = Column("n", type="float")
    assert column.coerce("2.5") == 2.5
    assert column.coerce("1e3") == 1000.0
    for bad in ("inf", "-Infinity", "nan", "2,5", "x"):
        with pytest.raises(CoerceError):
            column.coerce(bad)


def test_decimal_type_keeps_precision_and_rejects_non_finite():
    column = Column("n", type="decimal")
    assert column.coerce("0.1") + column.coerce("0.2") == Decimal("0.3")
    assert isinstance(column.coerce("89.999"), Decimal)
    for bad in ("NaN", "Infinity", "1/2", "ten"):
        with pytest.raises(CoerceError):
            column.coerce(bad)


@pytest.mark.parametrize("text", ["true", "TRUE", "yes", "y", "1", " t "])
def test_bool_type_truthy_words(text):
    assert Column("b", type="bool").coerce(text) is True


@pytest.mark.parametrize("text", ["false", "No", "n", "0", "f"])
def test_bool_type_falsy_words(text):
    assert Column("b", type="bool").coerce(text) is False


def test_bool_type_rejects_anything_else():
    with pytest.raises(CoerceError):
        Column("b", type="bool").coerce("maybe")


def test_date_type_uses_iso_by_default():
    column = Column("d", type="date")
    assert column.coerce("2026-04-02") == date(2026, 4, 2)
    with pytest.raises(CoerceError):
        column.coerce("02/04/2026")


def test_date_type_honours_extra_formats():
    column = Column("d", type="date", formats=("%Y-%m-%d", "%d/%m/%Y"))
    assert column.coerce("02/04/2026") == date(2026, 4, 2)
    assert column.coerce("2026-04-02") == date(2026, 4, 2)


def test_date_type_error_message_names_the_expected_format():
    with pytest.raises(CoerceError) as excinfo:
        Column("d", type="date", formats=("%d-%m-%Y",)).coerce("2026-04-02")
    assert "%d-%m-%Y" in str(excinfo.value)


def test_datetime_type_parses_space_and_t_separators():
    column = Column("t", type="datetime")
    assert column.coerce("2026-04-02T09:30:00") == datetime(2026, 4, 2, 9, 30)
    assert column.coerce("2026-04-02 09:30:00") == datetime(2026, 4, 2, 9, 30)
    assert column.coerce("2026-04-02T09:30:00.500000") == datetime(
        2026, 4, 2, 9, 30, 0, 500000
    )


def test_str_type_keeps_the_text():
    assert Column("s").coerce("  hi  ") == "hi"


def test_strip_false_keeps_surrounding_space():
    assert Column("s", strip=False).coerce("  hi  ") == "  hi  "


def test_callable_type_is_used_and_value_errors_become_coerce_errors():
    column = Column("n", type=lambda text: int(text.replace(",", "")) * 100)
    assert column.coerce("1,200") == 120000
    with pytest.raises(CoerceError) as excinfo:
        column.coerce("nope")
    assert str(excinfo.value) == "invalid literal for int() with base 10: 'nope'"


def test_callable_type_may_raise_coerce_error_directly():
    def even(text: str) -> int:
        number = int(text)
        if number % 2:
            raise CoerceError("expected an even number")
        return number

    column = Column("n", type=even)
    assert column.coerce("4") == 4
    with pytest.raises(CoerceError, match="even"):
        column.coerce("5")


# --------------------------------------------------------------------------
# Column configuration
# --------------------------------------------------------------------------


def test_unknown_type_name_is_rejected_at_construction():
    with pytest.raises(ValueError, match="unknown type"):
        Column("n", type="integer")


def test_blank_name_is_rejected():
    with pytest.raises(ValueError):
        Column("   ")


def test_formats_only_apply_to_date_columns():
    with pytest.raises(ValueError, match="date/datetime"):
        Column("n", type="int", formats=("%Y",))


def test_inverted_bounds_are_rejected():
    with pytest.raises(ValueError, match="above"):
        Column("n", type="int", minimum=10, maximum=5)


def test_a_default_makes_a_column_optional():
    column = Column("paid", type="bool", default=False)
    assert column.required is False


def test_choices_pattern_and_bounds_are_checked_after_coercion():
    column = Column("n", type="int", choices=(1, 2, 3))
    assert column.check(2) is None
    assert column.check(9)[0] == "not_in_choices"

    pattern = Column("code", pattern=r"^INV-\d{4}$")
    assert pattern.check("INV-1001") is None
    assert pattern.check("INV-10011")[0] == "pattern"
    assert pattern.check("xINV-1001")[0] == "pattern"

    bounded = Column("n", type="int", minimum=0, maximum=10)
    assert bounded.check(0) is None
    assert bounded.check(10) is None
    assert bounded.check(-1)[0] == "too_small"
    assert bounded.check(11)[0] == "too_large"


def test_long_choice_lists_are_truncated_in_the_message():
    column = Column("n", type="int", choices=tuple(range(20)))
    _, message = column.check(99)
    assert message.endswith("...")


# --------------------------------------------------------------------------
# Row validation
# --------------------------------------------------------------------------


def build_schema(**kwargs):
    return Schema(
        Column("invoice_no", pattern=r"^INV-\d{4}$", unique=True),
        Column("issued_on", type="date"),
        Column("amount", type="decimal", minimum=Decimal("0")),
        Column("currency", choices=("INR", "USD"), default="INR"),
        Column("paid", type="bool"),
        Column("notes", required=False),
        **kwargs,
    )


def test_valid_row_returns_coerced_values():
    result = build_schema().validate_rows(
        [
            {
                "invoice_no": "INV-1001",
                "issued_on": "2026-04-02",
                "amount": "1250.50",
                "paid": "true",
                "notes": "",
            }
        ]
    )[0]
    assert result.ok
    assert result.values == {
        "invoice_no": "INV-1001",
        "issued_on": date(2026, 4, 2),
        "amount": Decimal("1250.50"),
        "currency": "INR",
        "paid": True,
        "notes": None,
    }
    assert str(result) == "row 1: ok"


def test_every_bad_cell_is_reported_in_one_pass():
    report = build_schema().validate_rows(
        [
            {
                "invoice_no": "1001",
                "issued_on": "02/04/2026",
                "amount": "-20",
                "currency": "GBP",
                "paid": "maybe",
            }
        ]
    )
    codes = [(error.column, error.code) for error in report[0].errors]
    assert codes == [
        ("invoice_no", "pattern"),
        ("issued_on", "invalid_type"),
        ("amount", "too_small"),
        ("currency", "not_in_choices"),
        ("paid", "invalid_type"),
    ]
    assert report.ok is False
    assert report.error_count == 5


def test_missing_required_cell_is_reported_as_missing():
    report = build_schema().validate_rows([{"invoice_no": "INV-1001"}])
    codes = {error.code for error in report[0].errors}
    assert "missing" in codes
    assert all(error.row == 1 for error in report[0].errors)


def test_blank_required_cell_is_reported_as_blank():
    report = build_schema().validate_rows(
        [
            {
                "invoice_no": "   ",
                "issued_on": "2026-04-02",
                "amount": "1",
                "paid": "true",
            }
        ]
    )
    assert [(e.column, e.code) for e in report[0].errors] == [("invoice_no", "blank")]


def test_optional_cell_absent_or_blank_becomes_none():
    report = build_schema().validate_rows(
        [
            {"invoice_no": "INV-1001", "issued_on": "2026-04-02", "amount": "1", "paid": "true"},
            {
                "invoice_no": "INV-1002",
                "issued_on": "2026-04-02",
                "amount": "1",
                "paid": "true",
                "notes": "  ",
            },
        ]
    )
    assert report.ok
    assert [row["notes"] for row in report.values] == [None, None]


def test_default_fills_a_blank_or_absent_cell():
    report = build_schema().validate_rows(
        [
            {
                "invoice_no": "INV-1001",
                "issued_on": "2026-04-02",
                "amount": "1",
                "paid": "true",
                "currency": "",
            }
        ]
    )
    assert report.ok
    assert report[0].values["currency"] == "INR"


def test_non_string_cells_are_stringified_before_coercion():
    report = build_schema().validate_rows(
        [
            {
                "invoice_no": "INV-1001",
                "issued_on": "2026-04-02",
                "amount": 42,
                "paid": True,
            }
        ]
    )
    assert report.ok
    assert report[0].values["amount"] == Decimal("42")
    assert report[0].values["paid"] is True


def test_unique_columns_report_the_row_that_came_first():
    rows = [
        {"invoice_no": "INV-1001", "issued_on": "2026-04-02", "amount": "1", "paid": "true"},
        {"invoice_no": "INV-1002", "issued_on": "2026-04-02", "amount": "1", "paid": "true"},
        {"invoice_no": "INV-1001", "issued_on": "2026-04-03", "amount": "1", "paid": "true"},
    ]
    report = build_schema().validate_rows(rows)
    assert report.error_count == 1
    duplicate = report.errors[0]
    assert (duplicate.row, duplicate.code) == (3, "duplicate")
    assert "row 1" in duplicate.message
    assert [result.row for result in report.invalid_rows] == [3]


def test_unique_comparison_uses_the_coerced_value():
    schema = Schema(Column("qty", type="int", unique=True))
    report = schema.validate_rows([{"qty": "7"}, {"qty": "007"}])
    assert report.error_count == 1
    assert report.errors[0].code == "duplicate"


def test_validator_reset_clears_seen_values():
    validator = Validator(build_schema())
    row = {"invoice_no": "INV-1001", "issued_on": "2026-04-02", "amount": "1", "paid": "true"}
    assert validator.validate_row(row, row=2).ok
    assert not validator.validate_row(row, row=3).ok
    validator.reset()
    assert validator.validate_row(row, row=4).ok


def test_start_row_offsets_row_numbers():
    report = validate_rows(
        [{"qty": "x"}], Schema(Column("qty", type="int")), start_row=11
    )
    assert report[0].row == 11
    assert report.errors[0].row == 11


# --------------------------------------------------------------------------
# Unknown columns
# --------------------------------------------------------------------------


def test_extra_error_reports_undeclared_columns():
    schema = Schema(Column("a"))
    report = schema.validate_rows([{"a": "1", "b": "2"}])
    assert [(e.column, e.code) for e in report.errors] == [("b", "unexpected_column")]
    assert "b" not in report[0].values


def test_extra_ignore_drops_undeclared_columns():
    schema = Schema(Column("a"), extra="ignore")
    report = schema.validate_rows([{"a": "1", "b": "2"}])
    assert report.ok
    assert report[0].values == {"a": "1"}


def test_extra_keep_copies_raw_text_through():
    schema = Schema(Column("a"), extra="keep")
    report = schema.validate_rows([{"a": "1", "b": " 2 "}])
    assert report.ok
    assert report[0].values == {"a": "1", "b": " 2 "}


def test_extra_policy_must_be_known():
    with pytest.raises(ValueError, match="extra"):
        Schema(Column("a"), extra="warn")


# --------------------------------------------------------------------------
# Schema construction and header checks
# --------------------------------------------------------------------------


def test_schema_rejects_duplicate_names_and_non_columns():
    with pytest.raises(ValueError, match="duplicate"):
        Schema(Column("a"), Column("a"))
    with pytest.raises(TypeError):
        Schema("a")


def test_schema_reports_missing_and_unexpected_header_columns():
    schema = Schema(Column("a"), Column("b"))
    errors = schema.check_header(["a", "c"], row=1)
    assert [(e.column, e.code) for e in errors] == [
        ("b", "missing_column"),
        ("c", "unexpected_column"),
    ]
    assert schema.missing_columns(["a", "c"]) == ["b"]
    assert schema.unexpected_columns(["a", "c"]) == ["c"]


def test_lenient_extra_policy_ignores_unexpected_header_columns():
    schema = Schema(Column("a"), extra="ignore")
    assert schema.check_header(["a", "z"]) == []


def test_schema_is_iterable_and_reports_its_names():
    schema = Schema(Column("a"), Column("b"))
    assert schema.names == ("a", "b")
    assert [column.name for column in schema] == ["a", "b"]
    assert len(schema) == 2
    assert schema.column("b").name == "b"
    assert "a" in repr(schema)


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------


def test_report_values_skips_invalid_rows_and_keeps_order():
    schema = Schema(Column("qty", type="int"))
    report = schema.validate_rows([{"qty": "1"}, {"qty": "x"}, {"qty": "3"}])
    assert report.values == [{"qty": 1}, {"qty": 3}]
    assert len(report) == 3
    assert [result.row for result in report] == [1, 2, 3]


def test_report_summary_lists_errors_and_truncates():
    schema = Schema(Column("qty", type="int"))
    report = schema.validate_rows([{"qty": "x"}] * 5)
    summary = report.summary(limit=2)
    assert summary.splitlines()[0] == "0 of 5 rows valid, 5 error(s)"
    assert len(summary.splitlines()) == 4  # header, 2 errors, "... 3 more"


def test_report_summary_for_a_clean_table():
    report = Schema(Column("qty", type="int")).validate_rows([{"qty": "1"}])
    assert report.summary() == "1 of 1 rows valid, no errors"


def test_report_to_dict_is_serialisable():
    report = Schema(Column("qty", type="int")).validate_rows([{"qty": "1"}, {"qty": "x"}])
    payload = report.to_dict()
    assert payload["ok"] is False
    assert payload["rows"] == 2
    assert payload["valid_rows"] == 1
    assert payload["error_count"] == 1
    assert payload["errors"][0]["column"] == "qty"
    assert payload["errors"][0]["code"] == "invalid_type"


def test_report_by_column_counts_errors_per_column():
    schema = Schema(Column("qty", type="int"), Column("name"))
    report = schema.validate_rows([{"qty": "x", "name": ""}, {"qty": "y", "name": "ok"}])
    assert report.by_column() == {"name": 1, "qty": 2}


def test_report_includes_header_errors_in_its_verdict():
    report = Report((), (Error(1, "b", "missing_column", "header has no column 'b'"),))
    assert report.ok is False
    assert report.error_count == 1
    assert str(report.errors[0]) == "row 1, column 'b': header has no column 'b'"


def test_row_result_str_names_the_error_count():
    result = RowResult(4, {}, (Error(4, "a", "blank", "required value is empty"),))
    assert str(result) == "row 4: 1 error(s)"


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


def test_validate_file_streams_rows_and_numbers_them_from_the_file(tmp_path):
    path = tmp_path / "expenses.csv"
    path.write_text(
        "invoice_no,issued_on,amount,currency,paid,notes\n"
        'INV-1001,2026-04-02,10,INR,true,"two\nlines"\n'
        "INV-1002,2026-04-03,20,INR,false,\n"
        "INV-1003,bad,30,INR,true,\n",
        encoding="utf-8",
    )
    report = build_schema().validate_file(str(path))
    assert report.ok is False
    assert report.error_count == 1
    error = report.errors[0]
    # The record starts on line 5 because the quoted field spans two lines.
    assert (error.row, error.column, error.code) == (5, "issued_on", "invalid_type")
    assert report[0].values["notes"] == "two\nlines"


def test_validate_file_reports_a_missing_header_column(tmp_path):
    path = tmp_path / "short.csv"
    path.write_text("invoice_no,issued_on,amount,paid\n", encoding="utf-8")
    report = validate_file(str(path), Schema(Column("invoice_no"), Column("currency")))
    assert report.header_errors[0].column == "currency"
    assert report.ok is False
    assert report.values == []


def test_validate_file_strips_a_utf8_bom(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text("\ufeffinvoice_no\nINV-1001\n", encoding="utf-8")
    report = validate_file(str(path), Schema(Column("invoice_no")))
    assert report.ok
    assert report.values == [{"invoice_no": "INV-1001"}]


def test_validate_file_honours_a_different_delimiter(tmp_path):
    path = tmp_path / "semi.csv"
    path.write_text("invoice_no;amount\nINV-1001;5\n", encoding="utf-8")
    report = validate_file(
        str(path), Schema(Column("invoice_no"), Column("amount", type="int")), delimiter=";"
    )
    assert report.values == [{"invoice_no": "INV-1001", "amount": 5}]


def test_validate_file_starts_from_a_clean_slate(tmp_path):
    path = tmp_path / "one.csv"
    path.write_text("invoice_no\nINV-1001\n", encoding="utf-8")
    validator = Validator(Schema(Column("invoice_no", unique=True)))
    assert validator.validate_file(str(path)).ok
    assert validator.validate_file(str(path)).ok


def test_validate_file_raises_for_a_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        Schema(Column("a")).validate_file(str(tmp_path / "nope.csv"))


# --------------------------------------------------------------------------
# Misc
# --------------------------------------------------------------------------


def test_validator_requires_a_schema():
    with pytest.raises(TypeError):
        Validator(object())


def test_validate_rows_accepts_any_mapping_iterable():
    schema = Schema(Column("qty", type="int"))
    report = validate_rows(({"qty": str(number)} for number in range(3)), schema)
    assert report.ok
    assert [row["qty"] for row in report.values] == [0, 1, 2]

"""Validate tabular records against a declarative column schema.

Every CSV import, spreadsheet upload and third-party export ends up needing the
same check: does this row match the contract we agreed on, and if not, exactly
which cell is wrong? This module answers that with a small, typed schema, one
error object per bad cell, and a coerced ``dict`` you can hand straight to your
own code. Standard library only.

    from csv_schema import Column, Schema

    schema = Schema(
        Column("invoice_no", pattern=r"^INV-\\d{4}$", unique=True),
        Column("issued_on", type="date"),
        Column("amount", type="decimal", minimum=0),
        Column("paid", type="bool", default=False),
    )

    report = schema.validate_file("expenses.csv")
    report.ok                  # False
    report.summary()           # '1 of 3 rows valid, 3 errors'
    report.values              # coerced rows, valid ones only

Errors never raise: a report carries every problem found, tagged with the row
number the reader reported and the column name, so a caller can print a fix
list instead of a stack trace.
"""

from __future__ import annotations

import csv
import math
import re
from collections.abc import Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

__all__ = [
    "Column",
    "Schema",
    "Validator",
    "Error",
    "RowResult",
    "Report",
    "CoerceError",
    "TYPES",
    "validate_rows",
    "validate_file",
]


class CoerceError(ValueError):
    """Raised by a type coercer when a value cannot be converted."""


_UNSET = object()
_MISSING = object()

_INT_RE = re.compile(r"[+-]?\d+\Z")
_TRUE_WORDS = frozenset({"true", "t", "yes", "y", "1"})
_FALSE_WORDS = frozenset({"false", "f", "no", "n", "0"})


# --------------------------------------------------------------------------
# Type coercers: text in, Python value out, CoerceError when the text is wrong
# --------------------------------------------------------------------------


def _to_str(text: str, column: "Column") -> str:
    return text


def _to_int(text: str, column: "Column") -> int:
    if not _INT_RE.match(text):
        raise CoerceError("expected a whole number")
    return int(text, 10)


def _to_float(text: str, column: "Column") -> float:
    try:
        number = float(text)
    except ValueError:
        raise CoerceError("expected a number") from None
    if not math.isfinite(number):
        raise CoerceError("expected a finite number")
    return number


def _to_decimal(text: str, column: "Column") -> Decimal:
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise CoerceError("expected a decimal number") from None
    if not number.is_finite():
        raise CoerceError("expected a finite decimal")
    return number


def _to_bool(text: str, column: "Column") -> bool:
    lowered = text.lower()
    if lowered in _TRUE_WORDS:
        return True
    if lowered in _FALSE_WORDS:
        return False
    raise CoerceError("expected true/false, yes/no or 1/0")


def _to_date(text: str, column: "Column") -> date:
    for fmt in column.formats or ("%Y-%m-%d",):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    expected = " or ".join(repr(fmt) for fmt in column.formats or ("%Y-%m-%d",))
    raise CoerceError(f"expected a date as {expected}")


def _to_datetime(text: str, column: "Column") -> datetime:
    for fmt in column.formats or ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    expected = " or ".join(repr(fmt) for fmt in column.formats or ("%Y-%m-%dT%H:%M:%S",))
    raise CoerceError(f"expected a timestamp as {expected}")


def _wrap_callable(func: Callable[[str], Any]) -> Callable[[str, "Column"], Any]:
    """Adapt a one-argument coercer into the internal ``(text, column)`` shape."""

    def coercer(text: str, column: "Column") -> Any:
        try:
            return func(text)
        except CoerceError:
            raise
        except (ValueError, TypeError) as exc:
            raise CoerceError(str(exc) or "value is not valid") from None

    return coercer


TYPES: dict[str, Callable[[str, "Column"], Any]] = {
    "str": _to_str,
    "int": _to_int,
    "float": _to_float,
    "decimal": _to_decimal,
    "bool": _to_bool,
    "date": _to_date,
    "datetime": _to_datetime,
}


# --------------------------------------------------------------------------
# Errors and results
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Error:
    """One problem, in one cell of one row.

    ``code`` is a short machine-readable tag: ``missing``, ``blank``,
    ``invalid_type``, ``not_in_choices``, ``pattern``, ``too_small``,
    ``too_large``, ``duplicate``, ``unexpected_column``, ``missing_column``.
    """

    row: int
    column: str | None
    code: str
    message: str
    value: Any = None

    def __str__(self) -> str:
        where = f"row {self.row}"
        if self.column:
            where += f", column {self.column!r}"
        return f"{where}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "column": self.column,
            "code": self.code,
            "message": self.message,
            "value": self.value,
        }


@dataclass(frozen=True)
class RowResult:
    """One validated row: the coerced values and every error it produced."""

    row: int
    values: dict[str, Any]
    errors: tuple[Error, ...]

    @property
    def ok(self) -> bool:
        return not self.errors

    def __str__(self) -> str:
        if self.ok:
            return f"row {self.row}: ok"
        return f"row {self.row}: {len(self.errors)} error(s)"


@dataclass(frozen=True)
class Report:
    """The outcome of validating a whole table."""

    results: tuple[RowResult, ...] = ()
    header_errors: tuple[Error, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.header_errors and all(result.ok for result in self.results)

    @property
    def errors(self) -> tuple[Error, ...]:
        collected = list(self.header_errors)
        for result in self.results:
            collected.extend(result.errors)
        return tuple(collected)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    @property
    def values(self) -> list[dict[str, Any]]:
        """Coerced rows that passed, in file order — the usable output."""
        return [result.values for result in self.results if result.ok]

    @property
    def invalid_rows(self) -> tuple[RowResult, ...]:
        return tuple(result for result in self.results if not result.ok)

    def by_column(self) -> dict[str, int]:
        """Error counts keyed by column name; header problems use ``""``."""
        counts: dict[str, int] = {}
        for error in self.errors:
            key = error.column or ""
            counts[key] = counts.get(key, 0) + 1
        return dict(sorted(counts.items()))

    def summary(self, limit: int = 10) -> str:
        """A short human-readable digest, first ``limit`` errors listed."""
        total = len(self.results)
        good = total - len(self.invalid_rows)
        if self.ok:
            return f"{good} of {total} rows valid, no errors"
        lines = [f"{good} of {total} rows valid, {self.error_count} error(s)"]
        for error in self.errors[:limit]:
            lines.append(f"  {error}")
        if self.error_count > limit:
            lines.append(f"  ... {self.error_count - limit} more")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rows": len(self.results),
            "valid_rows": len(self.results) - len(self.invalid_rows),
            "error_count": self.error_count,
            "errors": [error.as_dict() for error in self.errors],
        }

    def __len__(self) -> int:
        return len(self.results)

    def __iter__(self) -> Iterator[RowResult]:
        return iter(self.results)

    def __getitem__(self, index: int) -> RowResult:
        return self.results[index]


# --------------------------------------------------------------------------
# Columns
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    """One column contract.

    ``type`` is a name from :data:`TYPES` or any callable taking the cell text
    and returning a value (raise ``ValueError`` to reject). ``pattern`` is a
    regex *searched* against the coerced value, so anchor it with ``^...$`` when
    the whole value must match. ``default`` is used as-is — already coerced —
    when the cell is absent or empty, and it makes the column effectively
    optional.
    """

    name: str
    type: Any = "str"
    required: bool = True
    default: Any = _UNSET
    choices: Sequence[Any] | None = None
    pattern: str | re.Pattern[str] | None = None
    minimum: Any = None
    maximum: Any = None
    unique: bool = False
    strip: bool = True
    formats: Sequence[str] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("column name must be a non-empty string")

        if callable(self.type):
            coercer = _wrap_callable(self.type)
        elif isinstance(self.type, str) and self.type in TYPES:
            coercer = TYPES[self.type]
        else:
            raise ValueError(
                f"column {self.name!r}: unknown type {self.type!r}; "
                f"use one of {sorted(TYPES)} or a callable"
            )
        object.__setattr__(self, "_coercer", coercer)

        if self.pattern is None:
            compiled = None
        elif isinstance(self.pattern, str):
            compiled = re.compile(self.pattern)
        else:
            compiled = self.pattern
        object.__setattr__(self, "_pattern", compiled)
        object.__setattr__(
            self, "_choices", None if self.choices is None else tuple(self.choices)
        )

        if self.minimum is not None and self.maximum is not None:
            try:
                inverted = self.minimum > self.maximum
            except TypeError:
                inverted = False
            if inverted:
                raise ValueError(
                    f"column {self.name!r}: minimum {self.minimum!r} is above "
                    f"maximum {self.maximum!r}"
                )
        if self.formats and self.type not in ("date", "datetime"):
            raise ValueError(
                f"column {self.name!r}: formats only applies to date/datetime columns"
            )
        if self.required and self.default is not _UNSET:
            object.__setattr__(self, "required", False)

    # -- behaviour ---------------------------------------------------------

    def coerce(self, value: Any) -> Any:
        """Convert one cell to its Python value; raises :class:`CoerceError`."""
        text = "" if value is None else (value if isinstance(value, str) else str(value))
        if self.strip:
            text = text.strip()
        return self._coercer(text, self)

    def check(self, value: Any) -> tuple[str, str] | None:
        """Apply ``choices``, ``pattern``, ``minimum`` and ``maximum``."""
        choices = self._choices
        if choices is not None and value not in choices:
            shown = ", ".join(repr(choice) for choice in choices[:6])
            if len(choices) > 6:
                shown += ", ..."
            return "not_in_choices", f"{value!r} is not one of {shown}"
        if self._pattern is not None and not self._pattern.search(str(value)):
            return "pattern", f"{value!r} does not match {self._pattern.pattern!r}"
        if self.minimum is not None and value < self.minimum:
            return "too_small", f"{value!r} is below the minimum {self.minimum!r}"
        if self.maximum is not None and value > self.maximum:
            return "too_large", f"{value!r} is above the maximum {self.maximum!r}"
        return None


# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------


class Schema:
    """An ordered set of column contracts plus the rules for unknown columns.

    ``extra`` decides what happens to a cell whose column is not in the schema:
    ``"error"`` (default) reports it, ``"ignore"`` drops it, ``"keep"`` copies
    the raw text into the coerced row.
    """

    def __init__(self, *columns: Column, extra: str = "error") -> None:
        if extra not in ("error", "ignore", "keep"):
            raise ValueError("extra must be 'error', 'ignore' or 'keep'")
        for column in columns:
            if not isinstance(column, Column):
                raise TypeError(f"expected Column, got {type(column).__name__}")
        names = [column.name for column in columns]
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise ValueError(f"duplicate column name(s): {sorted(duplicates)}")
        self.columns = tuple(columns)
        self.extra = extra
        self._by_name = {column.name: column for column in self.columns}

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)

    def column(self, name: str) -> Column:
        return self._by_name[name]

    def missing_columns(self, header: Sequence[str]) -> list[str]:
        present = set(header)
        return [column.name for column in self.columns if column.name not in present]

    def unexpected_columns(self, header: Sequence[str]) -> list[str]:
        return [name for name in header if name not in self._by_name]

    def check_header(self, header: Sequence[str], row: int = 1) -> list[Error]:
        """Report columns the header lacks, and ones the schema never declared."""
        errors: list[Error] = []
        present = set(header)
        for column in self.columns:
            if column.name not in present:
                errors.append(
                    Error(
                        row,
                        column.name,
                        "missing_column",
                        f"header has no column {column.name!r}",
                    )
                )
        if self.extra == "error":
            for name in self.unexpected_columns(header):
                errors.append(
                    Error(
                        row,
                        name,
                        "unexpected_column",
                        f"column {name!r} is not in the schema",
                    )
                )
        return errors

    # -- shortcuts that build a throwaway Validator ------------------------

    def validate_rows(
        self, records: Iterable[Mapping[str, Any]], start_row: int = 1
    ) -> Report:
        return Validator(self).validate_rows(records, start_row)

    def validate_file(
        self, path: str, encoding: str = "utf-8-sig", delimiter: str = ","
    ) -> Report:
        return Validator(self).validate_file(path, encoding, delimiter)

    def __len__(self) -> int:
        return len(self.columns)

    def __iter__(self) -> Iterator[Column]:
        return iter(self.columns)

    def __repr__(self) -> str:
        return f"Schema({', '.join(column.name for column in self.columns)}, extra={self.extra!r})"


# --------------------------------------------------------------------------
# Validator
# --------------------------------------------------------------------------


class Validator:
    """Validates rows one at a time, remembering values for ``unique`` columns.

    Reuse one validator for a whole table so uniqueness spans rows; call
    :meth:`reset` to start a fresh table.
    """

    def __init__(self, schema: Schema) -> None:
        if not isinstance(schema, Schema):
            raise TypeError(f"expected Schema, got {type(schema).__name__}")
        self.schema = schema
        self._seen: dict[str, dict[Any, int]] = {}

    def reset(self) -> None:
        self._seen.clear()

    def validate_row(self, record: Mapping[str, Any], row: int = 1) -> RowResult:
        schema = self.schema
        values: dict[str, Any] = {}
        errors: list[Error] = []

        for column in schema.columns:
            raw = record.get(column.name, _MISSING)
            if raw is _MISSING:
                if column.default is not _UNSET:
                    values[column.name] = column.default
                elif column.required:
                    errors.append(
                        Error(
                            row,
                            column.name,
                            "missing",
                            f"required column {column.name!r} is absent from the row",
                        )
                    )
                else:
                    values[column.name] = None
                continue

            text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
            if column.strip:
                text = text.strip()

            if not text:
                if column.default is not _UNSET:
                    values[column.name] = column.default
                elif column.required:
                    errors.append(
                        Error(row, column.name, "blank", "required value is empty", raw)
                    )
                else:
                    values[column.name] = None
                continue

            try:
                value = column.coerce(text)
            except CoerceError as exc:
                errors.append(
                    Error(row, column.name, "invalid_type", str(exc), raw)
                )
                continue

            problem = column.check(value)
            if problem is not None:
                code, message = problem
                errors.append(Error(row, column.name, code, message, raw))
                continue

            values[column.name] = value

        for column in schema.columns:
            if not column.unique or column.name not in values:
                continue
            value = values[column.name]
            if value is None:
                continue
            if not isinstance(value, Hashable):
                raise ValueError(
                    f"column {column.name!r} is unique but produced an unhashable "
                    f"{type(value).__name__}"
                )
            seen = self._seen.setdefault(column.name, {})
            if value in seen:
                errors.append(
                    Error(
                        row,
                        column.name,
                        "duplicate",
                        f"{value!r} already appeared on row {seen[value]}",
                        value,
                    )
                )
            else:
                seen[value] = row

        if schema.extra != "ignore":
            for key, raw in record.items():
                if key in schema._by_name:
                    continue
                if schema.extra == "error":
                    errors.append(
                        Error(
                            row,
                            key,
                            "unexpected_column",
                            f"column {key!r} is not in the schema",
                            raw,
                        )
                    )
                else:
                    values[key] = raw

        return RowResult(row, values, tuple(errors))

    def validate_rows(
        self, records: Iterable[Mapping[str, Any]], start_row: int = 1
    ) -> Report:
        self.reset()
        results = tuple(
            self.validate_row(record, start_row + index)
            for index, record in enumerate(records)
        )
        return Report(results)

    def validate_file(
        self, path: str, encoding: str = "utf-8-sig", delimiter: str = ","
    ) -> Report:
        """Stream a delimited file; row numbers come from the file itself."""
        self.reset()
        with open(path, newline="", encoding=encoding) as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            header_errors = tuple(
                self.schema.check_header(reader.fieldnames or [], row=reader.line_num or 1)
            )
            results = tuple(
                self.validate_row(record, reader.line_num) for record in reader
            )
        return Report(results, header_errors)


# --------------------------------------------------------------------------
# Module-level conveniences
# --------------------------------------------------------------------------


def validate_rows(
    records: Iterable[Mapping[str, Any]], schema: Schema, start_row: int = 1
) -> Report:
    """Validate an iterable of mapping rows against ``schema``."""
    return Validator(schema).validate_rows(records, start_row)


def validate_file(
    path: str, schema: Schema, encoding: str = "utf-8-sig", delimiter: str = ","
) -> Report:
    """Validate a delimited file against ``schema``."""
    return Validator(schema).validate_file(path, encoding, delimiter)

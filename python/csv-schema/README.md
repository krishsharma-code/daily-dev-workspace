# csv-schema

A declarative contract for tabular data: name your columns once, then check a
CSV file, a spreadsheet export or a list of dicts against it and get **one error
per bad cell** — with the row number the reader reported and the column name.
Values come back already coerced, so the next line of your code can use them.

```python
from decimal import Decimal
from csv_schema import Column, Schema

schema = Schema(
    Column("invoice_no", pattern=r"^INV-\d{4}$", unique=True),
    Column("issued_on", type="date"),
    Column("amount", type="decimal", minimum=Decimal("0")),
    Column("currency", choices=("INR", "USD"), default="INR"),
    Column("paid", type="bool"),
    Column("notes", required=False),
)

report = schema.validate_file("sample-expenses.csv")

report.ok            # False
report.summary()
# '4 of 6 rows valid, 3 error(s)
#   row 5, column 'invoice_no': 'INV-1001' already appeared on row 2
#   row 6, column 'amount': Decimal('-20') is below the minimum Decimal('0')
#   row 6, column 'paid': expected true/false, yes/no or 1/0'

report.values        # coerced dicts, valid rows only, file order
report.by_column()   # {'amount': 1, 'invoice_no': 1, 'paid': 1}
report.to_dict()     # {'ok': False, 'rows': 6, 'valid_rows': 4, 'errors': [...]}
```

Validation never raises for bad data. Every problem is collected into the
report, so an upload endpoint can return a complete fix list in one response
instead of failing on the first wrong cell.

## Columns

`Column(name, ...)` takes the column's name and its rules:

| Argument | Meaning |
| --- | --- |
| `type` | One of `str`, `int`, `float`, `decimal`, `bool`, `date`, `datetime` — or any callable taking the cell text. |
| `required` | Default `True`: an absent or empty cell is an error. Set `False` to allow `None`. |
| `default` | Value used, **already coerced**, when the cell is absent or empty. Supplying one makes the column optional. |
| `choices` | Allowed values, compared after coercion (`choices=(1, 2, 3)` with `type="int"`). |
| `pattern` | Regex **searched** against the coerced value; anchor with `^...$` to match the whole cell. |
| `minimum` / `maximum` | Inclusive bounds for numbers, dates or strings. |
| `unique` | Reject a value that already appeared earlier in the same run; the message names the first row. |
| `strip` | Trim surrounding whitespace before coercion. Default `True`. |
| `formats` | `strptime` formats for `date`/`datetime`, tried in order. Default `%Y-%m-%d`, so a `dd/mm/yyyy` column is one argument away: `formats=("%Y-%m-%d", "%d/%m/%Y")`. |

`Schema(*columns, extra="error")` decides what to do with a column nobody
declared: `"error"` reports it per row, `"ignore"` drops it, `"keep"` copies the
raw text into the coerced row. Duplicate column names, unknown type names,
`formats` on a non-date column and an inverted `minimum`/`maximum` all raise
`ValueError` at construction — a broken schema should fail at import, not on
row 900.

## Types and what they accept

| Type | Accepts | Returns |
| --- | --- | --- |
| `str` | anything | `str` |
| `int` | `42`, `+7`, `-3` — not `4.0`, `1,234` or `1e3` | `int` |
| `float` | anything `float()` takes except `inf`/`nan` | `float` |
| `decimal` | anything `Decimal()` takes except `NaN`/`Infinity` | `Decimal` |
| `bool` | `true/false`, `yes/no`, `y/n`, `t/f`, `1/0` (any case) | `bool` |
| `date` | the configured formats, ISO by default | `datetime.date` |
| `datetime` | the configured formats, then `datetime.fromisoformat` | `datetime.datetime` |

Money and measurement columns should use `decimal`: `0.1 + 0.2` is `0.3`, not
`0.30000000000000004`.

A callable type is the escape hatch for anything the built-ins don't cover. It
receives the stripped cell text and returns the value; raise `ValueError` to
reject the cell and its message becomes the error text:

```python
def to_paise(text):
    try:
        return int(Decimal(text.replace(",", "")) * 100)
    except InvalidOperation:
        raise ValueError("expected an amount like 1200 or 1,200") from None

Column("amount", type=to_paise, minimum=1)
```

## API

| Name | Purpose |
| --- | --- |
| `Schema(*columns, extra=...)` | The contract. `schema.validate_file(path)` / `schema.validate_rows(records)` are one-shot shortcuts. |
| `Validator(schema)` | Reusable validator; keeps the `unique` ledger across rows. `reset()` starts a fresh table. |
| `validator.validate_row(record, row=1)` | One row → `RowResult`. |
| `validator.validate_rows(records, start_row=1)` | Many rows → `Report`; row numbers count up from `start_row`. |
| `validator.validate_file(path, encoding="utf-8-sig", delimiter=",")` | Stream a delimited file → `Report`. |
| `schema.check_header(header)` | The header errors on their own: missing columns, and unexpected ones under `extra="error"`. |
| `schema.missing_columns(header)` / `unexpected_columns(header)` | The same checks as plain lists. |
| `validate_rows(records, schema)` / `validate_file(path, schema)` | Module-level forms of the shortcuts. |
| `Report` | `.ok`, `.errors`, `.error_count`, `.values`, `.invalid_rows`, `.by_column()`, `.summary()`, `.to_dict()`, `len()`, iteration, indexing. |
| `RowResult` | `.row`, `.values`, `.errors`, `.ok`. |
| `Error` | `.row`, `.column`, `.code`, `.message`, `.value`, `.as_dict()`. |
| `TYPES` | The type-name → coercer mapping, if you want to extend it. |

Error codes: `missing`, `blank`, `invalid_type`, `not_in_choices`, `pattern`,
`too_small`, `too_large`, `duplicate`, `unexpected_column`, `missing_column`.
The last two can also arrive as *header* errors, which are reported on their own
line rather than once per row — a missing column is one problem, not 900.

## Row numbers come from the file

`validate_file` numbers rows by the physical line the record **starts** on, so a
quoted field containing a newline doesn't shift every number below it:

```csv
invoice_no,issued_on,amount,paid,notes
INV-1001,2026-04-02,10,true,"two
lines"
INV-1002,2026-04-03,20,false,
INV-1003,bad,30,true,
```

The bad date is reported on `row 5`, which is what an editor's gutter shows.
Files are read with `utf-8-sig` by default, so a spreadsheet's byte-order mark
never becomes part of the first column's name.

## How it works

Rows are validated in a single pass, column by column, in schema order, so
errors come out in the order a person reads a row. Each cell goes through
coercion first and constraints second — `minimum` on an `int` column compares
numbers, not strings. A failed coercion skips that cell's constraints, so one
cell produces at most one error.

Uniqueness is the only stateful check: the validator keeps a `{value: row}`
dict per unique column, which is why a `Validator` is reusable and a `Schema`
shortcut is not. Only successfully coerced, non-`None` values are recorded, so
`7` and `007` collide on an `int` column while a blank optional cell never does.

Everything is standard library: `csv`, `re`, `decimal`, `datetime`.

## Layout

```
python/csv-schema/
├── README.md
├── csv_schema.py             # implementation
├── example.py                # runnable demo
├── sample-expenses.csv       # deliberately messy input for the demo
├── conftest.py               # makes the module importable in tests
└── tests/
    └── test_csv_schema.py
```

## Running

```bash
cd python/csv-schema
python example.py        # strict pass, lenient pass, coerced rows, JSON errors
python -m pytest         # 71 tests
```

The suite covers every type and its rejections, blank vs absent cells, defaults,
choices, patterns and bounds, uniqueness across rows and after `reset`, the
three `extra` policies, header errors, BOM and delimiter handling, row numbers
across a multi-line quoted field, and the report's `summary`/`to_dict` shapes.

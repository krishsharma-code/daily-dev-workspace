"""Runnable demo for csv_schema: a messy expense export, checked twice.

    python example.py
"""

from decimal import Decimal, InvalidOperation

from csv_schema import Column, Report, Schema, Validator

STRICT = Schema(
    Column("invoice_no", pattern=r"^INV-\d{4}$", unique=True),
    Column("issued_on", type="date"),
    Column("amount", type="decimal", minimum=Decimal("0")),
    Column("currency", choices=("INR",)),
    Column("paid", type="bool"),
    Column("vendor", pattern=r"^\S.*$"),
    Column("notes", required=False),
)

# The same file, once we accept USD and the dd/mm/yyyy dates the vendor tool
# actually writes, and let the currency default when the cell is empty.
LENIENT = Schema(
    Column("invoice_no", pattern=r"^INV-\d{4}$", unique=True),
    Column("issued_on", type="date", formats=("%Y-%m-%d", "%d/%m/%Y")),
    Column("amount", type="decimal", minimum=Decimal("0")),
    Column("currency", choices=("INR", "USD"), default="INR"),
    Column("paid", type="bool"),
    Column("vendor"),
    Column("notes", required=False),
)


def show(title: str, report: Report) -> None:
    print(title)
    print("-" * len(title))
    print(report.summary())
    if not report.ok:
        print(f"  by column: {report.by_column()}")
    print()


show("1. Strict schema, straight off the vendor's export", STRICT.validate_file("sample-expenses.csv"))

report = LENIENT.validate_file("sample-expenses.csv")
show("2. Lenient schema: USD allowed, dd/mm/yyyy accepted, currency defaults", report)

print("3. The rows that now pass, already coerced to Python values")
for row in report.values:
    print(
        f"   {row['invoice_no']}  {row['issued_on']}  "
        f"{row['currency']} {row['amount']:>8}  paid={row['paid']}  {row['vendor']}"
    )
print()

print("4. Rows built in memory, validated one at a time")
expenses = [
    {"invoice_no": "INV-2001", "issued_on": "2026-05-01", "amount": "750", "paid": "yes"},
    {"invoice_no": "INV-2002", "issued_on": "2026-05-02", "amount": "1,200", "paid": "no"},
    {"invoice_no": "INV-2003", "issued_on": "2026-05-03", "amount": "90", "paid": "yes"},
]

# A callable type: amounts arrive as "1,200" in one feed, so strip the separator
# and hand back paise as an integer. Raise ValueError to reject a cell; the
# validator turns it into an ``invalid_type`` error like any built-in type.
def to_paise(text: str) -> int:
    try:
        return int(Decimal(text.replace(",", "")) * 100)
    except InvalidOperation:
        raise ValueError("expected an amount like 1200 or 1,200") from None


amount_in_paise = Column("amount", type=to_paise, minimum=1)

tally = Validator(
    Schema(
        Column("invoice_no", pattern=r"^INV-\d{4}$", unique=True),
        Column("issued_on", type="date"),
        amount_in_paise,
        Column("paid", type="bool"),
    )
)
for index, record in enumerate(expenses, start=2):
    result = tally.validate_row(record, row=index)
    if result.ok:
        print(f"   ok   row {index}  {record['invoice_no']}  amount={result.values['amount']} paise")
    else:
        print(f"   FAIL row {index}  {record['invoice_no']}  {result.errors[0].message}")
print()

print("5. Machine-readable errors, ready for a JSON response")
first = STRICT.validate_file("sample-expenses.csv")
for entry in first.to_dict()["errors"][:4]:
    print(f"   {entry['row']:>2}  {entry['column']:<11} {entry['code']:<13} {entry['message']}")

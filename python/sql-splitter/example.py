"""Runnable demo for sql_splitter: split a migration script, then trip over one.

    python example.py

Everything printed here is fixed, so the output reads the same on every run.
"""

from sql_splitter import SqlError, split

MIGRATION = """\
-- 0007_orders.sql
BEGIN;

CREATE TABLE orders (
    id    bigserial PRIMARY KEY,
    note  text NOT NULL DEFAULT 'n/a; pending'
);

/* The body of this function contains semicolons;
   they belong to the function, not to the script. */
CREATE FUNCTION order_count() RETURNS bigint AS $$
    SELECT count(*) FROM orders;
$$ LANGUAGE sql;

INSERT INTO orders (note) VALUES ('first; order'), ('it''s fine');
COMMIT;
"""

BROKEN = """\
SELECT 1;
SELECT 'unterminated;
"""

RULE = "=" * 72


def section(title):
    print(title)
    print("-" * len(title))


def preview(sql, width=46):
    """One-line view of a statement: newlines collapsed, long text elided."""
    flat = " ".join(sql.split())
    if len(flat) <= width:
        return flat
    return flat[: width - 1] + "\u2026"


def main():
    print(RULE)
    print("sql-splitter: one statement at a time, quotes and comments respected")
    print(RULE)
    print()

    section("Statements of a PostgreSQL migration")
    rows = split(MIGRATION, dialect="postgres")
    print(f"{'#':>2}  {'line':>4}  {'chars':>5}  {'ends':>5}  statement")
    for number, statement in enumerate(rows, start=1):
        ends = ";" if statement.terminated else "EOF"
        print(
            f"{number:>2}  {statement.line:>4}  {len(statement.sql):>5}"
            f"  {ends:>5}  {preview(statement.sql)}"
        )
    print()
    print(f"{len(rows)} statements; the function body kept its own semicolons,")
    print("and the ';' inside a string literal did not split anything.")
    print()

    section("The same script, split on ';' with str.split")
    naive = [part.strip() for part in MIGRATION.split(";") if part.strip()]
    print(f"{len(naive)} pieces instead of {len(rows)} \u2014 the function body was")
    print("cut in two, and a comment was left dangling as a 'statement':")
    for number, part in enumerate(naive, start=1):
        print(f"  {number:>2}. {preview(part, 50)}")
    print()

    section("Positions point back into the original file")
    for statement in rows[:3]:
        line_text = MIGRATION[statement.start : statement.end].splitlines()[0]
        print(f"  line {statement.line:>2}, offsets {statement.start:>3}"
              f"-{statement.end:<3}  {preview(line_text, 40)}")
    print()

    section("A broken script is reported, not guessed at")
    try:
        split(BROKEN)
    except SqlError as error:
        print(f"  {error}")
        print(f"  position={error.position} line={error.line}"
              f" column={error.column} message={error.message!r}")
    print()
    print(RULE)


if __name__ == "__main__":
    main()

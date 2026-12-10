# sql-splitter

Split a SQL script into individual statements, without breaking on a semicolon
that belongs to a string literal, a comment, or a PostgreSQL function body.
Standard library only.

`script.split(";")` is the usual first attempt at a migration runner, and it is
wrong in a way that only shows up in production: a `';'` inside a `DEFAULT`
value splits a `CREATE TABLE` in half, and a plpgsql body becomes a dozen
fragments that each fail on their own. This module scans the script once,
tracking quoting and comments per dialect, and returns each statement with its
position in the source so a failure can be reported against the right line.

```python
from sql_splitter import split, statements

statements("SELECT 1; SELECT 2;")                 # ['SELECT 1', 'SELECT 2']
statements("INSERT INTO t VALUES ('a;b');")       # ["INSERT INTO t VALUES ('a;b')"]
statements("SELECT 1 -- a; comment\n;")           # ['SELECT 1']

for s in split("SELECT 1;\nSELECT 2"):
    print(s.line, s.start, s.end, s.terminated, s.sql)
# 1 0 8 True SELECT 1
# 2 10 18 False SELECT 2
```

## API

| Name | Purpose |
| --- | --- |
| `split(source, *, dialect="generic", strip_comments=True)` | List of `Statement`, in script order. |
| `statements(source, **kwargs)` | The statement texts only — `[s.sql for s in split(...)]`. |
| `Statement` | Frozen dataclass: `sql`, `start`, `end`, `line`, `terminated`. |
| `SqlError` | `ValueError` for an unterminated quote, comment or dollar-quoted body, with `position`, `line`, `column` and `message`. |

### Dialects

| Dialect | Quoting, comments, separators |
| --- | --- |
| `generic` (default) | `'…'`, `"…"`, `` `…` ``, `--` and `/* … */` |
| `mysql` | the above, plus `#` comments, backslash escapes, flat `/* */` |
| `postgres` | the above, plus `$tag$ … $tag$` bodies, nested `/* */` |
| `tsql` | the above, plus `[…]` identifiers, `GO` batches, nested `/* */` |

Every dialect accepts a doubled delimiter as an escape: `'It''s'`,
`"a""b"`, `` `a``b` ``, `[a]]b]`.

### `split`

- A statement is the text from its first significant character to its last, so
  `Statement.sql` is stripped and `source[start:end]` covers exactly that span
  (`source[start]` and `source[end - 1]` are never whitespace).
- `line` is the 1-based line of `start`, counted on `\n`, so CRLF files are
  fine.
- `terminated` says whether a `;` (or a T-SQL `GO`) closed the statement. The
  last statement of a script usually is not terminated.
- A chunk holding only whitespace and comments is not a statement: `";;;"`,
  `"  -- todo\n"` and a trailing `;` all yield nothing, never an empty entry.
- With `strip_comments=True` a comment is replaced by a **single space**, so
  `1/*x*/+2` becomes `1 +2` and two tokens are never glued into one. Set
  `strip_comments=False` to keep comments verbatim in `sql` — useful when a
  migration runner must preserve `-- +migrate Up` style directives.
- The source string is never mutated; every call is pure.

### T-SQL `GO`

`GO` ends a batch only when it is the first thing on its line, optionally
indented and optionally followed by a `--` comment — matching sqlcmd. `GO`
inside a string, or after code on the same line, is ordinary text. `GO 5`
(sqlcmd's repeat count) is **not** treated as a separator, because the repeat
count is a client instruction rather than part of the script.

## Errors

| Case | Raised |
| --- | --- |
| Unterminated `'`, `"`, `` ` ``, `[…]`, `/* */` or `$tag$` | `SqlError` |
| `source` not a `str` | `TypeError` |
| `dialect` not one of the four names | `ValueError` |
| `strip_comments` not a `bool` | `TypeError` |

Arguments are validated before the scan, so a bad dialect is reported even for
a script that would otherwise fail to parse.

## Known limits

Stated rather than hidden:

- PostgreSQL `E'…'` escape strings are not given backslash semantics: the
  module follows `standard_conforming_strings = on`, where a backslash in
  `'…'` is an ordinary character. Only `mysql` enables backslash escapes.
- MySQL's rule that `--` must be followed by whitespace is not enforced; a
  bare `--` always starts a comment here. A MySQL expression such as
  `a--b` (meaning `a - -b`) would therefore be read as a comment — write
  `a - -b`.
- `DELIMITER` (the mysql client's own directive) is not handled: stored
  procedures written for that client must be split with `dialect="mysql"` and
  a delimiter already normalised, or with the client itself.
- Oracle-style `/` on a line of its own and SQL Server's `:r` includes are not
  separators. Splitting is lexical only: it does not validate syntax, resolve
  names, or understand `BEGIN … END` blocks without a quoted body.
- Offsets are character offsets into the Python `str`, not byte offsets.

## Layout

```
python/sql-splitter/
├── README.md
├── sql_splitter.py           # implementation
├── example.py                # runnable demo
├── conftest.py               # makes the module importable in tests
└── tests/
    ├── test_split.py         # separators, quotes, comments, offsets, lines
    ├── test_dialects.py      # mysql, postgres and tsql specifics
    ├── test_errors.py        # unterminated constructs and bad arguments
    └── test_docstrings.py    # the docstring examples, run as tests
```

## Run the demo

```bash
cd python/sql-splitter
python example.py
```

It prints the statements of a PostgreSQL migration as a table of line numbers
and sizes; the same script split naively on `;` (nine pieces, including a
dangling comment and half a function body) for comparison; the offsets of the
first three statements read back out of the source; and the error message and
position for a script with an unterminated string.

## Run the tests

```bash
cd python/sql-splitter
python -m pytest
```

91 tests, `pytest` needed only to run them. They cover semicolons inside
single-quoted strings, doubled quotes, double-quoted and backtick identifiers,
line and block comments; empty and comment-only chunks; statement offsets and
line numbers across multi-line and CRLF scripts; comments stripped versus kept;
MySQL `#` comments, backslash escapes and flat block comments; PostgreSQL
dollar quoting with and without tags, `$1` parameters and nested comments;
T-SQL bracketed identifiers, escaped brackets and `GO` in every position it may
or may not appear; every unterminated-construct error with its exact position;
and every documented argument error.

# env-schema

Typed, validated environment configuration for Python services — standard
library only. Declare what your process needs once, then read it back as real
`int`, `bool`, `list` and `dict` values instead of strings you have to re-parse
at every call site.

It solves the three things that actually bite at startup: *which variables are
missing?*, *which ones are malformed?*, and *how do I fail with one clear
message instead of a traceback from three files deep?*

```python
from env_schema import EnvSchema, Field, EnvValidationError

schema = EnvSchema(
    Field.int("PORT", default=8000, minimum=1, maximum=65535),
    Field.str("DATABASE_URL", required=True),
    Field.bool("DEBUG", default=False),
    Field.enum("LOG_LEVEL", ("debug", "info", "warning", "error"), default="info"),
    Field.list("ALLOWED_HOSTS", default=["localhost"]),
    Field.secret("API_KEY", required=True),
    prefix="APP_",
)

env = schema.load()          # reads os.environ; or schema.load({"APP_PORT": "9000"})

env["PORT"]                  # 9000, an int
env["ALLOWED_HOSTS"]         # ['localhost', '127.0.0.1']
env.masked()                 # every secret replaced with "***"
```

If anything is wrong you get every problem at once:

```
EnvValidationError: Invalid environment configuration (3 problems):
  - APP_PORT: expected an integer, got 'eighty'
  - APP_DATABASE_URL: is required but not set
  - APP_LOG_LEVEL: expected one of 'debug', 'info', 'warning', 'error', got 'verbose'
```

## Run it

```bash
cd python/env-schema
python example.py       # runnable demo, no configuration needed
python -m pytest        # 56 tests
```

## API

| Name | Purpose |
| --- | --- |
| `EnvSchema(*fields, prefix="", empty_is_missing=True)` | A declared set of variables. `prefix` is prepended to every name (`APP_PORT`). |
| `schema.load(environ=None, *, include_unknown=False)` | Validate a mapping (default `os.environ`) and return an `EnvConfig`. Raises `EnvValidationError` with **all** failures. |
| `schema.key("PORT")` | The variable name actually read, e.g. `APP_PORT`. |
| `Field.str / int / float / bool / url / json / enum / list / secret` | Typed field factories. |
| `Field.int(name, minimum=, maximum=)` | Range-checked integers. |
| `Field.enum(name, choices)` | Case-insensitive match that returns the **canonical** choice. |
| `Field.list(name, item="str", separator=",")` | Split, trim, drop empty items, convert each item (`str`, `int`, `float`, `bool`). |
| `Field.secret(name)` | A `str` hidden from `masked()` and `repr()`. |
| `load_dotenv_text(text)` | Parse `.env` contents: comments, `export `, quoted values, escapes, trailing comments. |
| `read_dotenv(path)` | Same, from a file. |
| `EnvConfig` | `env["NAME"]`, `in`, `len`, `iter`, `get(name, default)`, `as_dict()` (deep copy), `masked()`, `extra`. |
| `EnvError` | Base class — a `ValueError`, raised for schema definition mistakes too. |
| `EnvValidationError` | `.errors` (list of `FieldError`), `.keys()`. |

## Behaviour worth knowing

- **Empty is missing.** `APP_PORT=` counts as unset by default, so the default
  applies rather than an int parse error. Set `empty_is_missing=False` when the
  empty string is a legitimate value.
- **Defaults are copied.** `load()` deep-copies every default, so a mutable
  `Field.list(..., default=[])` or `Field.json(..., default={})` never leaks
  state between calls or between callers.
- **Absent optional fields are present and `None`.** Every declared name appears
  in `as_dict()`, so downstream code never has to guess whether a key exists.
- **Secrets stay secret.** `masked()` and `repr()` are safe to log;
  `env["API_KEY"]` still returns the real value.
- **Definition mistakes fail at import time, not at 3 a.m.** An unknown kind, a
  field that is both `required` and has a `default`, `min > max`, or a duplicate
  name raises `EnvError` when the schema is built.
- **`include_unknown=True`** collects other variables sharing the prefix into
  `env.extra`, for diagnostics.
- **No `os.environ` mutation.** `load()` only reads; nothing is exported.

## Layout

```
python/env-schema/
├── README.md
├── env_schema.py
├── example.py
├── conftest.py
└── tests/
    └── test_env_schema.py
```

"""Typed, validated environment configuration — standard library only.

Declare the environment your program needs once, then read it back as real
Python values with every problem reported in a single pass.

    from env_schema import EnvSchema, Field

    schema = EnvSchema(
        Field.int("PORT", default=8000, min=1, max=65535),
        Field.str("DATABASE_URL", required=True),
        Field.bool("DEBUG", default=False),
        Field.enum("LOG_LEVEL", ("debug", "info", "warning", "error"), default="info"),
        Field.secret("API_KEY", required=True),
    )
    env = schema.load()          # or schema.load({"APP_PORT": "9000"})

    env["PORT"]                  # 9000 (an int)
    env.get("MISSING", "fallback")
    env.masked()                 # secrets replaced with "***"

Everything invalid raises ``EnvValidationError`` listing *all* bad fields, not
just the first one.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field as dc_field
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

__all__ = [
    "EnvSchema",
    "Field",
    "EnvConfig",
    "EnvError",
    "EnvValidationError",
    "FieldError",
    "load_dotenv_text",
    "read_dotenv",
]

_UNSET = object()

_INT_RE = re.compile(r"^[+-]?\d+$")
_TRUE = frozenset({"1", "true", "t", "yes", "y", "on"})
_FALSE = frozenset({"0", "false", "f", "no", "n", "off", ""})

KINDS = frozenset({"str", "int", "float", "bool", "enum", "json", "list", "url"})


class EnvError(ValueError):
    """Base class for every error raised by this module."""


@dataclass(frozen=True)
class FieldError:
    """One field that failed validation."""

    key: str          # the environment variable actually read, e.g. APP_PORT
    name: str         # the declared name, e.g. PORT
    message: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.key}: {self.message}"


class EnvValidationError(EnvError):
    """Raised when one or more fields are missing or malformed."""

    def __init__(self, errors: Sequence[FieldError]):
        self.errors = list(errors)
        super().__init__(self._render())

    def _render(self) -> str:
        count = len(self.errors)
        head = f"Invalid environment configuration ({count} problem"
        head += "s):" if count != 1 else "):"
        return "\n".join([head, *[f"  - {err}" for err in self.errors]])

    def keys(self) -> list[str]:
        """Environment variable names that failed, in declaration order."""
        return [err.key for err in self.errors]


def _parse_bool(raw: str) -> bool:
    text = raw.strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise EnvError("expected a boolean (true/false, yes/no, on/off, 1/0)")


def _parse_int(raw: str) -> int:
    text = raw.strip().replace("_", "")
    if not _INT_RE.match(text):
        raise EnvError(f"expected an integer, got {raw!r}")
    return int(text)


def _parse_float(raw: str) -> float:
    try:
        value = float(raw.strip().replace("_", ""))
    except ValueError:
        raise EnvError(f"expected a number, got {raw!r}") from None
    if not math.isfinite(value):
        raise EnvError(f"expected a finite number, got {raw!r}")
    return value


def _parse_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EnvError(f"expected valid JSON ({exc.msg} at char {exc.pos})") from None


def _parse_url(raw: str) -> str:
    text = raw.strip()
    parts = urlsplit(text)
    if not parts.scheme or not parts.netloc:
        raise EnvError(f"expected an absolute URL with a scheme and host, got {raw!r}")
    return text


_ITEM_PARSERS: dict[str, Callable[[str], Any]] = {
    "str": lambda item: item,
    "int": _parse_int,
    "float": _parse_float,
    "bool": _parse_bool,
}


@dataclass(frozen=True)
class Field:
    """A single declared environment variable."""

    name: str
    kind: str = "str"
    required: bool = False
    default: Any = _UNSET
    is_secret: bool = False
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    separator: str = ","
    item_kind: str = "str"
    doc: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise EnvError("field name must be a non-empty string")
        if self.name != self.name.strip() or "=" in self.name:
            raise EnvError(f"invalid field name {self.name!r}")
        if self.kind not in KINDS:
            raise EnvError(
                f"{self.name}: unknown kind {self.kind!r}; expected one of "
                f"{', '.join(sorted(KINDS))}"
            )
        if self.required and self.default is not _UNSET:
            raise EnvError(f"{self.name}: a field cannot be both required and have a default")
        if self.kind == "enum" and not self.choices:
            raise EnvError(f"{self.name}: enum fields need at least one choice")
        if self.kind == "list" and self.item_kind not in _ITEM_PARSERS:
            raise EnvError(
                f"{self.name}: list items must be one of "
                f"{', '.join(sorted(_ITEM_PARSERS))}, got {self.item_kind!r}"
            )
        if (self.minimum is not None or self.maximum is not None) and self.kind not in {
            "int",
            "float",
        }:
            raise EnvError(f"{self.name}: min/max only apply to int and float fields")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise EnvError(f"{self.name}: minimum is greater than maximum")

    # -- factories ---------------------------------------------------------
    @classmethod
    def str(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "str", **kw)

    @classmethod
    def int(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "int", **kw)

    @classmethod
    def float(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "float", **kw)

    @classmethod
    def bool(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "bool", **kw)

    @classmethod
    def enum(cls, name: str, choices: Iterable[str], **kw: Any) -> "Field":
        choices = tuple(choices)
        if not choices:
            raise EnvError(f"{name}: enum fields need at least one choice")
        return cls(name, "enum", choices=choices, **kw)

    @classmethod
    def json(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "json", **kw)

    @classmethod
    def url(cls, name: str, **kw: Any) -> "Field":
        return cls(name, "url", **kw)

    @classmethod
    def list(
        cls, name: str, item: str = "str", separator: str = ",", **kw: Any
    ) -> "Field":
        return cls(name, "list", item_kind=item, separator=separator, **kw)

    @classmethod
    def secret(cls, name: str, **kw: Any) -> "Field":
        kw["is_secret"] = True
        return cls(name, "str", **kw)

    # -- conversion --------------------------------------------------------
    def coerce(self, raw: str) -> Any:
        """Turn the raw string into the declared type, or raise ``EnvError``."""
        if self.kind == "str":
            return raw.strip()
        if self.kind == "int":
            value = _parse_int(raw)
            self._check_range(value)
            return value
        if self.kind == "float":
            value = _parse_float(raw)
            self._check_range(value)
            return value
        if self.kind == "bool":
            return _parse_bool(raw)
        if self.kind == "enum":
            return self._match_choice(raw)
        if self.kind == "json":
            return _parse_json(raw)
        if self.kind == "url":
            return _parse_url(raw)
        if self.kind == "list":
            return self._parse_list(raw)
        raise EnvError(f"{self.name}: unknown kind {self.kind!r}")  # pragma: no cover

    def _check_range(self, value: float) -> None:
        if self.minimum is not None and value < self.minimum:
            raise EnvError(f"must be >= {self.minimum}, got {value}")
        if self.maximum is not None and value > self.maximum:
            raise EnvError(f"must be <= {self.maximum}, got {value}")

    def _match_choice(self, raw: str) -> str:
        text = raw.strip()
        for choice in self.choices:
            if choice.lower() == text.lower():
                return choice
        listed = ", ".join(repr(c) for c in self.choices)
        raise EnvError(f"expected one of {listed}, got {text!r}")

    def _parse_list(self, raw: str) -> list[Any]:
        if not self.separator:
            raise EnvError("list fields need a non-empty separator")
        items = [part.strip() for part in raw.split(self.separator)]
        parser = _ITEM_PARSERS[self.item_kind]
        values: list[Any] = []
        for index, item in enumerate(items):
            if item == "":
                continue
            try:
                values.append(parser(item))
            except EnvError as exc:
                raise EnvError(f"item {index} ({item!r}): {exc}") from None
        return values


@dataclass(frozen=True)
class EnvConfig:
    """The result of a successful load: typed values keyed by declared name."""

    values: Mapping[str, Any]
    fields: Mapping[str, Field]
    extra: Mapping[str, Any] = dc_field(default_factory=dict)

    def __getitem__(self, name: str) -> Any:
        return self.values[name]

    def __contains__(self, name: object) -> bool:
        return name in self.values

    def __iter__(self):
        return iter(self.values)

    def __len__(self) -> int:
        return len(self.values)

    def get(self, name: str, default: Any = None) -> Any:
        return self.values.get(name, default)

    def as_dict(self) -> dict[str, Any]:
        """A plain, mutable copy of the typed values."""
        return copy.deepcopy(dict(self.values))

    def masked(self) -> dict[str, Any]:
        """Typed values with every secret replaced by ``"***"``."""
        return {
            name: ("***" if self.fields[name].is_secret else copy.deepcopy(value))
            for name, value in self.values.items()
        }

    def __repr__(self) -> str:
        shown = ", ".join(
            f"{name}={value!r}" for name, value in self.masked().items()
        )
        return f"EnvConfig({shown})"


class EnvSchema:
    """A declared set of environment fields."""

    def __init__(
        self,
        *fields: Field,
        prefix: str = "",
        empty_is_missing: bool = True,
    ):
        if not fields:
            raise EnvError("a schema needs at least one field")
        self.prefix = prefix
        self.empty_is_missing = empty_is_missing
        self.fields: tuple[Field, ...] = tuple(fields)

        seen: set[str] = set()
        for item in self.fields:
            if item.name in seen:
                raise EnvError(f"duplicate field {item.name!r}")
            seen.add(item.name)

    # -- public API --------------------------------------------------------
    def key(self, name: str) -> str:
        """The environment variable name for a declared field."""
        return f"{self.prefix}{name}"

    def load(
        self,
        environ: Mapping[str, str] | None = None,
        *,
        include_unknown: bool = False,
    ) -> EnvConfig:
        """Validate ``environ`` (default: ``os.environ``) against the schema."""
        source: Mapping[str, str] = os.environ if environ is None else environ
        if not isinstance(source, Mapping):
            raise EnvError("environ must be a mapping of strings to strings")

        values: dict[str, Any] = {}
        errors: list[FieldError] = []

        for item in self.fields:
            key = self.key(item.name)
            raw = source.get(key)

            if raw is not None and not isinstance(raw, str):
                errors.append(
                    FieldError(key, item.name, f"expected a string value, got {type(raw).__name__}")
                )
                continue

            if raw is None or (self.empty_is_missing and raw.strip() == ""):
                if item.default is not _UNSET:
                    values[item.name] = copy.deepcopy(item.default)
                elif item.required:
                    errors.append(FieldError(key, item.name, "is required but not set"))
                else:
                    values[item.name] = None
                continue

            try:
                values[item.name] = item.coerce(raw)
            except EnvError as exc:
                errors.append(FieldError(key, item.name, str(exc)))

        if errors:
            raise EnvValidationError(errors)

        extra: dict[str, Any] = {}
        if include_unknown:
            known = {self.key(item.name) for item in self.fields}
            extra = {
                key: value
                for key, value in source.items()
                if key.startswith(self.prefix) and key not in known
            }

        return EnvConfig(values=values, fields={f.name: f for f in self.fields}, extra=extra)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        names = ", ".join(f.name for f in self.fields)
        return f"EnvSchema(prefix={self.prefix!r}, fields=[{names}])"


# --------------------------------------------------------------------------
# .env files
# --------------------------------------------------------------------------


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        body = value[1:-1]
        if value[0] == "'":
            return body
        out: list[str] = []
        escaped = False
        for char in body:
            if escaped:
                out.append({"n": "\n", "t": "\t", "r": "\r"}.get(char, char))
                escaped = False
            elif char == "\\":
                escaped = True
            else:
                out.append(char)
        if escaped:
            out.append("\\")
        return "".join(out)
    return value


def _strip_inline_comment(value: str) -> str:
    """Drop a trailing `` # comment`` from an unquoted value."""
    for index, char in enumerate(value):
        if char == "#" and (index == 0 or value[index - 1].isspace()):
            return value[:index]
    return value


def load_dotenv_text(text: str) -> dict[str, str]:
    """Parse ``.env`` file contents into a plain dict.

    Supports comments, blank lines, an optional ``export`` prefix, single and
    double quoted values (double quotes honour ``\\n``, ``\\t``, ``\\r``) and
    trailing ``# comments`` on unquoted values.
    """
    if not isinstance(text, str):
        raise EnvError("dotenv text must be a string")

    result: dict[str, str] = {}
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[len("export ") :].lstrip()
        if "=" not in stripped:
            raise EnvError(f"line {lineno}: expected KEY=VALUE, got {line.strip()!r}")
        key, _, value = stripped.partition("=")
        key = key.strip()
        if not key or key.startswith("#"):
            raise EnvError(f"line {lineno}: missing variable name")
        if any(char.isspace() for char in key):
            raise EnvError(f"line {lineno}: invalid variable name {key!r}")

        value = value.strip()
        if value[:1] in {"'", '"'}:
            quote = value[0]
            end = value.find(quote, 1)
            while end != -1 and value[end - 1] == "\\" and quote == '"':
                end = value.find(quote, end + 1)
            if end == -1:
                raise EnvError(f"line {lineno}: unterminated quoted value")
            tail = value[end + 1 :].strip()
            if tail and not tail.startswith("#"):
                raise EnvError(f"line {lineno}: unexpected text after quoted value")
            value = _unquote(value[: end + 1])
        else:
            value = _strip_inline_comment(value).strip()

        result[key] = value
    return result


def read_dotenv(path: str | os.PathLike[str]) -> dict[str, str]:
    """Read and parse a ``.env`` file from disk."""
    with open(path, "r", encoding="utf-8") as handle:
        return load_dotenv_text(handle.read())

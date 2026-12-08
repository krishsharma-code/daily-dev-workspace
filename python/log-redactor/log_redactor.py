"""Redact secrets and personal data from log lines before they are written.

A log line is the easiest place in a system to leak something that must never
leave it: a bearer token copied out of a failing request, a password sitting in
a connection URL, a card number in a payment error. This module finds those
values in free text and replaces them with a placeholder, a mask or a stable
pseudonym, without needing to know anything about the format of the line.

    from log_redactor import redact

    redact('GET /v1/orders?api_key=sk_live_51H8x 401 for user@example.com')
    # 'GET /v1/orders?api_key=[redacted:url-secret] 401 for [redacted:email]'

Design notes
------------
* Rules are matched across the whole text and then resolved together, so two
  rules that overlap cannot produce half a secret. The winner is the match that
  starts earliest; at the same offset the rule listed first wins, and only then
  the longer match. Ordering by rule rather than by length is what lets the
  URL-credentials rule beat the email rule on ``admin:pw@host``, where both
  start at the password.
* Every default strategy is idempotent: redacting an already redacted line
  changes nothing, so a log line that passes through two handlers is still
  safe.
* A redaction never raises on the text it is given. Malformed rules raise
  ``RedactionError`` when the ``Rule`` or ``Redactor`` is built, which is the
  only moment a mistake is cheap to fix.
* ``Finding`` records where something was found but never what it was, so the
  audit trail is safe to log.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable, Pattern, Union

__all__ = [
    "DEFAULT_TOKEN_FORMAT",
    "HASH_PREFIX_LENGTH",
    "Finding",
    "RedactionError",
    "Redactor",
    "Rule",
    "Strategy",
    "default_rules",
    "luhn_valid",
    "redact",
    "scan",
]

DEFAULT_TOKEN_FORMAT = "[redacted:{name}]"
"""What a redacted value becomes when the strategy is ``Strategy.TOKEN``."""

HASH_PREFIX_LENGTH = 12
"""How many hex characters of the digest a ``Strategy.HASH`` replacement keeps."""

_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
"""Rule names are lower-case, dash-separated and short, because they end up
inside the placeholder that a human reads in the log."""


class RedactionError(ValueError):
    """A rule or a redactor was built with something that cannot work."""


class Strategy(str, Enum):
    """How a matched value is replaced.

    ``TOKEN``   -> ``[redacted:email]`` (the default; names the rule, not the value)
    ``MASK``    -> one ``*`` per character, so column offsets in the log hold
    ``PARTIAL`` -> ``*`` for all but the last ``keep`` characters
    ``HASH``    -> ``sha256:<12 hex>``, stable across lines and processes
    ``DROP``    -> the empty string
    """

    TOKEN = "token"
    MASK = "mask"
    PARTIAL = "partial"
    HASH = "hash"
    DROP = "drop"


def _coerce_strategy(value: object) -> Strategy:
    if isinstance(value, Strategy):
        return value
    if isinstance(value, str):
        try:
            return Strategy(value.strip().lower())
        except ValueError:
            pass
    allowed = ", ".join(repr(strategy.value) for strategy in Strategy)
    raise RedactionError(f"strategy must be one of {allowed}; got {value!r}")


@dataclass(frozen=True)
class Rule:
    """One thing to look for and one way to replace it.

    ``pattern`` is a regular expression as text or already compiled.
    ``group`` selects the part of the match to replace: ``0`` for the whole
    match, a number or a name for a capture group. Selecting a group is how a
    rule keeps the surrounding context — the ``api_key=`` in a query string or
    the ``Bearer`` in an authorization header — while replacing only the value.
    ``validate`` runs on the matched text and drops the match when it returns
    false, which is how the card rule rejects a sixteen-digit order number.
    """

    name: str
    pattern: Union[str, Pattern[str]]
    strategy: Strategy = Strategy.TOKEN
    group: Union[int, str] = 0
    keep: int = 4
    validate: Union[Callable[[str], bool], None] = None
    token: Union[str, None] = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _NAME_PATTERN.match(self.name):
            raise RedactionError(
                f"rule name must be 1-32 lower-case letters, digits or dashes; got {self.name!r}"
            )

        pattern = self.pattern
        if isinstance(pattern, str):
            try:
                pattern = re.compile(pattern)
            except re.error as exc:
                raise RedactionError(f"rule {self.name!r}: invalid pattern: {exc}") from None
        elif not isinstance(pattern, re.Pattern):
            raise RedactionError(
                f"rule {self.name!r}: pattern must be a string or a compiled pattern, "
                f"got {type(self.pattern).__name__}"
            )
        if pattern.match("") is not None:
            raise RedactionError(
                f"rule {self.name!r}: pattern must not match the empty string"
            )
        object.__setattr__(self, "pattern", pattern)

        object.__setattr__(self, "strategy", _coerce_strategy(self.strategy))

        group = self.group
        if isinstance(group, bool) or not isinstance(group, (int, str)):
            raise RedactionError(
                f"rule {self.name!r}: group must be an int or a group name, got {group!r}"
            )
        if isinstance(group, int) and group < 0:
            raise RedactionError(f"rule {self.name!r}: group must be 0 or greater, got {group}")
        if isinstance(group, str) and not group:
            raise RedactionError(f"rule {self.name!r}: group name must not be blank")

        keep = self.keep
        if isinstance(keep, bool) or not isinstance(keep, int):
            raise RedactionError(f"rule {self.name!r}: keep must be an int, got {keep!r}")
        if not 0 <= keep <= 64:
            raise RedactionError(f"rule {self.name!r}: keep must be between 0 and 64, got {keep}")

        validate = self.validate
        if validate is not None and not callable(validate):
            raise RedactionError(f"rule {self.name!r}: validate must be callable")

        token = self.token
        if token is not None:
            if not isinstance(token, str) or not token:
                raise RedactionError(f"rule {self.name!r}: token must be a non-empty string")
            if "\n" in token:
                raise RedactionError(f"rule {self.name!r}: token must not contain a newline")


@dataclass(frozen=True)
class Finding:
    """Where a rule fired, and nothing about what it found.

    ``start`` and ``end`` are offsets into the text that was passed in, so a
    caller can map a finding back to a position without the value ever being
    part of the audit trail.
    """

    name: str
    start: int
    end: int
    strategy: Strategy

    @property
    def length(self) -> int:
        """How many characters the replacement covers in the original text."""
        return self.end - self.start

    def __str__(self) -> str:
        return f"{self.name}@{self.start}-{self.end}({self.strategy.value})"


def luhn_valid(value: str) -> bool:
    """True when ``value`` is a plausible card number by the Luhn checksum.

    Digits are read from the string and everything else is ignored, so
    ``4111 1111 1111 1111`` and ``4111-1111-1111-1111`` are both accepted. A
    number whose digits are all the same is rejected even when it happens to
    pass the checksum, because ``0000 0000 0000 0000`` is padding, not a card.

    >>> luhn_valid("4111 1111 1111 1111")
    True
    >>> luhn_valid("4111 1111 1111 1112")
    False
    >>> luhn_valid("0000 0000 0000 0000")
    False
    """
    if not isinstance(value, str):
        raise TypeError(f"expected str, got {type(value).__name__}")
    digits = [int(character) for character in value if character.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _credit_card(value: str) -> bool:
    return luhn_valid(value)


_IPV6 = (
    r"(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,7}:"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,6}:[0-9A-Fa-f]{1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,5}(?::[0-9A-Fa-f]{1,4}){1,2}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,4}(?::[0-9A-Fa-f]{1,4}){1,3}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,3}(?::[0-9A-Fa-f]{1,4}){1,4}"
    r"|(?:[0-9A-Fa-f]{1,4}:){1,2}(?::[0-9A-Fa-f]{1,4}){1,5}"
    r"|[0-9A-Fa-f]{1,4}:(?::[0-9A-Fa-f]{1,4}){1,6}"
    r"|:(?::[0-9A-Fa-f]{1,4}){1,7}"
)

_PHONE = r"\+[1-9]\d{1,3}[ -]\d{2,5}[ -]\d{3,6}|\+[1-9]\d{7,14}"


def default_rules() -> tuple[Rule, ...]:
    """The rule set used when none is given.

    Ordered roughly by how damaging a leak would be, which is also the order
    that decides a tie between two matches at the same position.
    """
    return (
        Rule(
            "private-key",
            re.compile(
                r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
                re.DOTALL,
            ),
        ),
        Rule("bearer-token", r"(?i)\bBearer\s+([A-Za-z0-9\-._~+/]{16,}=*)", group=1),
        Rule("basic-auth-header", r"(?i)\bBasic\s+([A-Za-z0-9+/]{8,}={0,2})", group=1),
        Rule("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
        Rule("aws-access-key", r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA)[0-9A-Z]{16}\b"),
        Rule("github-token", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"),
        Rule("slack-token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"),
        Rule("google-api-key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
        Rule("stripe-key", r"\b(?:sk|rk|pk)_(?:live|test)_[0-9A-Za-z]{16,}\b"),
        Rule("url-credentials", r"(?i)\b[a-z][a-z0-9+.-]*://[^\s:/@]*:([^\s/@]+)@", group=1),
        Rule(
            "url-secret",
            r"(?i)[?&;](?:password|passwd|pwd|secret|token|api[_-]?key|access_?token|"
            r"auth|sig|signature|session_?id|client_secret)=([^&\s#\"']+)",
            group=1,
        ),
        Rule(
            "password-assignment",
            r"""(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)"""
            r"""\b["']?\s*[:=]\s*["']?([^\s"',;}{]+)""",
            group=1,
        ),
        Rule("credit-card", r"\b\d(?:[ -]?\d){12,18}\b", strategy=Strategy.PARTIAL, validate=_credit_card),
        Rule("email", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
        Rule(
            "ipv4",
            r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b(?!\.\d)",
        ),
        Rule("ipv6", rf"(?<![0-9A-Fa-f:])(?:{_IPV6})(?![0-9A-Fa-f:])"),
        Rule("phone", rf"(?<![\w+])(?:{_PHONE})(?![\w])"),
    )


class Redactor:
    """An ordered rule set plus the salt and placeholder used to render matches.

    ``salt`` keys the ``HASH`` strategy. Without one the digest of a short
    value such as a phone number can be reversed by hashing every candidate, so
    supply a secret salt anywhere the pseudonym must stay pseudonymous.
    """

    def __init__(
        self,
        rules: Union[Iterable[Rule], None] = None,
        *,
        salt: str = "",
        token_format: str = DEFAULT_TOKEN_FORMAT,
    ) -> None:
        rules = default_rules() if rules is None else tuple(rules)
        if not rules:
            raise RedactionError("a redactor needs at least one rule")
        seen: set[str] = set()
        for rule in rules:
            if not isinstance(rule, Rule):
                raise RedactionError(f"expected a Rule, got {type(rule).__name__}")
            if rule.name in seen:
                raise RedactionError(f"duplicate rule name {rule.name!r}")
            seen.add(rule.name)
        if not isinstance(salt, str):
            raise RedactionError(f"salt must be a string, got {type(salt).__name__}")
        if not isinstance(token_format, str) or "{name}" not in token_format:
            raise RedactionError(
                f"token_format must be a string containing '{{name}}', got {token_format!r}"
            )
        self._rules: tuple[Rule, ...] = rules
        self._salt = salt
        self._token_format = token_format

    # -- inspection ------------------------------------------------------

    @property
    def rules(self) -> tuple[Rule, ...]:
        """The rules, in the order they are tried."""
        return self._rules

    @property
    def rule_names(self) -> tuple[str, ...]:
        """The rule names, in the order they are tried."""
        return tuple(rule.name for rule in self._rules)

    @property
    def token_format(self) -> str:
        """The placeholder template, with its ``{name}`` slot intact."""
        return self._token_format

    @property
    def is_salted(self) -> bool:
        """Whether ``HASH`` replacements are keyed."""
        return bool(self._salt)

    def with_rules(self, *rules: Rule) -> "Redactor":
        """A new redactor with ``rules`` added, replacing any of the same name."""
        if not rules:
            raise RedactionError("with_rules() needs at least one rule")
        merged = list(self._rules)
        for rule in rules:
            if not isinstance(rule, Rule):
                raise RedactionError(f"expected a Rule, got {type(rule).__name__}")
            for index, existing in enumerate(merged):
                if existing.name == rule.name:
                    merged[index] = rule
                    break
            else:
                merged.append(rule)
        return Redactor(merged, salt=self._salt, token_format=self._token_format)

    def without(self, *names: str) -> "Redactor":
        """A new redactor with the named rules removed."""
        dropped = set(names)
        remaining = [rule for rule in self._rules if rule.name not in dropped]
        if len(remaining) == len(self._rules):
            raise RedactionError(f"none of {sorted(dropped)} is a rule in this redactor")
        if not remaining:
            raise RedactionError("refusing to remove every rule")
        return Redactor(remaining, salt=self._salt, token_format=self._token_format)

    # -- matching --------------------------------------------------------

    def _resolve(self, text: str) -> list[tuple[Rule, int, int, str]]:
        """Every accepted match, left to right and non-overlapping."""
        candidates: list[tuple[int, int, int, int, str, Rule]] = []
        for order, rule in enumerate(self._rules):
            for match in rule.pattern.finditer(text):
                try:
                    start, end = match.span(rule.group)
                except IndexError as exc:
                    raise RedactionError(
                        f"rule {rule.name!r}: pattern has no group {rule.group!r}"
                    ) from exc
                if start < 0 or end <= start:
                    continue
                value = match.group(rule.group)
                if rule.validate is not None and not rule.validate(value):
                    continue
                candidates.append((start, -end, order, end, value, rule))
        candidates.sort(key=lambda candidate: (candidate[0], candidate[2], candidate[1]))
        accepted: list[tuple[Rule, int, int, str]] = []
        cursor = 0
        for start, _neg_end, _order, end, value, rule in candidates:
            if start < cursor:
                continue
            accepted.append((rule, start, end, value))
            cursor = end
        return accepted

    def _replacement(self, rule: Rule, value: str) -> str:
        strategy = rule.strategy
        if strategy is Strategy.TOKEN:
            if rule.token is not None:
                return rule.token
            return self._token_format.replace("{name}", rule.name)
        if strategy is Strategy.MASK:
            return "".join("\n" if character == "\n" else "*" for character in value)
        if strategy is Strategy.PARTIAL:
            keep = rule.keep
            if keep <= 0 or len(value) <= keep:
                return "".join("\n" if character == "\n" else "*" for character in value)
            return "*" * (len(value) - keep) + value[len(value) - keep:]
        if strategy is Strategy.HASH:
            return self._digest(value)
        if strategy is Strategy.DROP:
            return ""
        raise RedactionError(f"rule {rule.name!r}: unknown strategy {strategy!r}")  # pragma: no cover

    def _digest(self, value: str) -> str:
        data = value.encode("utf-8", "surrogatepass")
        if self._salt:
            digest = hmac.new(self._salt.encode("utf-8"), data, hashlib.sha256).hexdigest()
        else:
            digest = hashlib.sha256(data).hexdigest()
        return f"sha256:{digest[:HASH_PREFIX_LENGTH]}"

    # -- public API ------------------------------------------------------

    def redact(self, text: str) -> str:
        """``text`` with every match replaced."""
        if not isinstance(text, str):
            raise TypeError(f"expected str, got {type(text).__name__}")
        if not text:
            return text
        parts: list[str] = []
        cursor = 0
        for rule, start, end, value in self._resolve(text):
            parts.append(text[cursor:start])
            parts.append(self._replacement(rule, value))
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def scan(self, text: str) -> tuple[Finding, ...]:
        """Where each rule fires, without the values it found."""
        if not isinstance(text, str):
            raise TypeError(f"expected str, got {type(text).__name__}")
        return tuple(
            Finding(name=rule.name, start=start, end=end, strategy=rule.strategy)
            for rule, start, end, _value in self._resolve(text)
        )

    def redact_with_findings(self, text: str) -> tuple[str, tuple[Finding, ...]]:
        """``redact`` and ``scan`` in one pass over the text."""
        if not isinstance(text, str):
            raise TypeError(f"expected str, got {type(text).__name__}")
        resolved = self._resolve(text) if text else []
        parts: list[str] = []
        cursor = 0
        for rule, start, end, value in resolved:
            parts.append(text[cursor:start])
            parts.append(self._replacement(rule, value))
            cursor = end
        parts.append(text[cursor:])
        findings = tuple(
            Finding(name=rule.name, start=start, end=end, strategy=rule.strategy)
            for rule, start, end, _value in resolved
        )
        return "".join(parts), findings

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Redactor(rules={self.rule_names!r}, "
            f"salted={self.is_salted}, token_format={self._token_format!r})"
        )


_DEFAULT: Redactor | None = None


def _default_redactor() -> Redactor:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Redactor()
    return _DEFAULT


def redact(
    text: str,
    *,
    rules: Union[Iterable[Rule], None] = None,
    salt: str = "",
    token_format: str = DEFAULT_TOKEN_FORMAT,
) -> str:
    """Redact ``text`` with the default rules, or with ``rules`` when given.

    >>> redact("login for user@example.com failed")
    'login for [redacted:email] failed'
    >>> redact("GET /v1/orders?api_key=abc123 401")
    'GET /v1/orders?api_key=[redacted:url-secret] 401'
    >>> redact("nothing sensitive here")
    'nothing sensitive here'
    """
    if rules is None and not salt and token_format == DEFAULT_TOKEN_FORMAT:
        return _default_redactor().redact(text)
    return Redactor(rules, salt=salt, token_format=token_format).redact(text)


def scan(
    text: str,
    *,
    rules: Union[Iterable[Rule], None] = None,
    salt: str = "",
    token_format: str = DEFAULT_TOKEN_FORMAT,
) -> tuple[Finding, ...]:
    """Report what ``redact`` would change in ``text``, without changing it."""
    if rules is None and not salt and token_format == DEFAULT_TOKEN_FORMAT:
        return _default_redactor().scan(text)
    return Redactor(rules, salt=salt, token_format=token_format).scan(text)

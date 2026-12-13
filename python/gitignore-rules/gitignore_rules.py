"""Gitignore pattern matching: decide whether a path is ignored, and why.

Standard library only.

    >>> rules = IgnoreRules("*.log\\n!keep.log\\nbuild/")
    >>> rules.is_ignored("app.log")
    True
    >>> rules.is_ignored("keep.log")
    False
    >>> rules.is_ignored("build/output/app.js")
    True

Git's pattern language is small but full of corners, and most reimplementations
get the same handful wrong:

* a pattern **without** a slash matches at any depth, a pattern **with** one is
  anchored to the directory holding the ignore file;
* a trailing slash restricts the pattern to directories;
* ``**`` is only a wildcard when it is a whole path segment, and it means
  *zero* or more segments (``a/**/b`` matches ``a/b``);
* the **last** matching pattern wins, so ``!`` re-inclusion only works after
  the exclusion it undoes;
* a file cannot be re-included while a parent directory is still excluded.

This module implements all of those, and reports the deciding rule so a build
tool can explain itself. It never touches the filesystem unless you ask it to
read an ignore file, so it is safe to unit test and to run over a list of
paths from any source.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Iterable, Iterator, List, Optional, Sequence, Union

__all__ = [
    "IgnoreRules",
    "Rule",
    "parse_pattern",
    "is_ignored",
    "filter_paths",
]

def _escape_char(ch: str) -> str:
    """Escape one literal character for use outside a character class."""

    return re.escape(ch)


def _translate_class(body: str) -> str:
    """Translate the inside of a ``[...]`` glob class into a regex class.

    ``/`` is never allowed to match inside a class (a glob never crosses a
    directory boundary), and a leading ``!`` or ``^`` negates the class.
    """

    negated = body[:1] in ("!", "^")
    if negated:
        body = body[1:]

    out: List[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            out.append(re.escape(body[i + 1]))
            i += 2
            continue
        if ch == "-":
            out.append("-")
        elif ch in "[]^&~|":
            out.append("\\" + ch)
        else:
            out.append(ch)
        i += 1

    inner = "".join(out)
    if not negated:
        # a separator can never be matched by a glob class
        inner = inner.replace("/", "")
        if not inner:
            return "[^/]"
    if inner.startswith("-"):
        inner = "\\" + inner
    if negated:
        return "[^/" + inner + "]"
    return "[" + inner + "]"


def _translate(glob: str) -> str:
    """Translate a gitignore glob (no leading slash, no trailing slash) to regex."""

    out: List[str] = []
    i, n = 0, len(glob)

    while i < n:
        ch = glob[i]

        if ch == "\\":
            if i + 1 < n:
                out.append(_escape_char(glob[i + 1]))
                i += 2
            else:
                out.append(re.escape("\\"))
                i += 1
            continue

        if ch == "*":
            j = i
            while j < n and glob[j] == "*":
                j += 1
            run = j - i
            whole_segment = (i == 0 or glob[i - 1] == "/") and (j == n or glob[j] == "/")

            if run >= 2 and whole_segment:
                if j == n:
                    # trailing "**" swallows everything below this point
                    out.append(".*")
                    i = j
                else:
                    # "**/" matches zero or more complete segments
                    out.append("(?:[^/]+/)*")
                    i = j + 1  # consume the slash as well
            else:
                # "**" outside a segment boundary degrades to a plain "*"
                out.append("[^/]*")
                i = j
            continue

        if ch == "?":
            out.append("[^/]")
            i += 1
            continue

        if ch == "[":
            k = i + 1
            if k < n and glob[k] in "!^":
                k += 1
            if k < n and glob[k] == "]":
                k += 1
            while k < n and glob[k] != "]":
                k += 1
            if k >= n:
                out.append(re.escape("["))  # unterminated class is a literal
                i += 1
            else:
                out.append(_translate_class(glob[i + 1 : k]))
                i = k + 1
            continue

        out.append(_escape_char(ch))
        i += 1

    return "".join(out)


@dataclass(frozen=True)
class Rule:
    """One parsed line of an ignore file."""

    pattern: str
    regex: "re.Pattern[str]" = field(compare=False, repr=False)
    negated: bool = False
    dir_only: bool = False
    anchored: bool = False
    line: int = 0

    def matches(self, path: str, *, is_dir: bool = False, dir_slash: bool = True) -> bool:
        """True when this rule's glob matches ``path`` (a normalised path).

        Directories are also tried with a trailing slash, because that is the
        form git hands to its matcher — it is why ``abc/**`` covers the
        directory ``abc`` itself, not only what sits inside it. Set
        ``dir_slash=False`` to check a path exactly as written.
        """

        if self.dir_only and not is_dir:
            return False
        if self.regex.match(path) is not None:
            return True
        return is_dir and dir_slash and self.regex.match(path + "/") is not None

    def __str__(self) -> str:
        return self.pattern


def parse_pattern(text: str, *, line: int = 0) -> Optional[Rule]:
    """Parse one ignore-file line.

    Returns ``None`` for blank lines, comments and other no-op lines.
    """

    if not isinstance(text, str):
        raise TypeError(f"pattern must be str, not {type(text).__name__}")

    raw = text.rstrip("\r\n")

    # Trailing spaces are dropped unless escaped with a backslash.
    while raw.endswith(" ") and not raw.endswith("\\ "):
        raw = raw[:-1]

    if not raw:
        return None

    if raw.startswith("#"):
        return None

    negated = False
    if raw.startswith("!"):
        negated = True
        raw = raw[1:]
    elif raw.startswith("\\!") or raw.startswith("\\#"):
        raw = raw[1:]  # an escaped marker is a literal character

    if not raw:
        return None

    dir_only = raw.endswith("/")
    if dir_only:
        raw = raw.rstrip("/")
    if not raw:
        return None

    anchored = raw.startswith("/") or "/" in raw
    if raw.startswith("/"):
        raw = raw[1:]
    if not raw:
        return None

    body = _translate(raw)
    prefix = "" if anchored else "(?:.*/)?"
    regex = re.compile("^" + prefix + body + r"\Z", re.DOTALL)

    return Rule(
        pattern=text.rstrip("\r\n"),
        regex=regex,
        negated=negated,
        dir_only=dir_only,
        anchored=anchored,
        line=line,
    )


def normalize(path: str) -> str:
    """Normalise a path to forward slashes, relative to the ignore root."""

    if not isinstance(path, str):
        raise TypeError(f"path must be str, not {type(path).__name__}")
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    p = re.sub(r"/{2,}", "/", p)
    return p.rstrip("/")


class IgnoreRules:
    """An ordered set of gitignore patterns, evaluated last-match-wins."""

    def __init__(self, patterns: Union[str, Iterable[str], None] = None) -> None:
        self._rules: List[Rule] = []
        if patterns is not None:
            self.add(patterns)

    # -- building ---------------------------------------------------------

    def add(self, patterns: Union[str, Iterable[str]]) -> "IgnoreRules":
        """Append patterns from a string (one per line) or an iterable of lines."""

        if isinstance(patterns, str):
            lines: Sequence[str] = patterns.splitlines()
        else:
            lines = list(patterns)
        for offset, line in enumerate(lines, start=1):
            rule = parse_pattern(line, line=offset)
            if rule is not None:
                self._rules.append(rule)
        return self

    def extend(self, other: "IgnoreRules") -> "IgnoreRules":
        """Append another matcher's rules, keeping its precedence order."""

        self._rules.extend(other._rules)
        return self

    @classmethod
    def from_file(cls, path: Union[str, "os.PathLike[str]"]) -> "IgnoreRules":
        """Load patterns from a file such as ``.gitignore`` (UTF-8)."""

        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        rules = cls()
        lines = text.splitlines()
        for offset, line in enumerate(lines, start=1):
            rule = parse_pattern(line, line=offset)
            if rule is not None:
                rules._rules.append(rule)
        return rules

    # -- querying ---------------------------------------------------------

    def decision(
        self,
        path: str,
        *,
        is_dir: bool = False,
        dir_slash: bool = True,
    ) -> Optional[Rule]:
        """The last rule that matches ``path``, or ``None`` when nothing matches."""

        target = normalize(path)
        if not target:
            return None
        found: Optional[Rule] = None
        for rule in self._rules:
            if rule.matches(target, is_dir=is_dir, dir_slash=dir_slash):
                found = rule
        return found

    def is_ignored(
        self,
        path: str,
        *,
        is_dir: bool = False,
        check_parents: bool = True,
    ) -> bool:
        """Whether ``path`` is ignored.

        With ``check_parents`` (the default) an ignored ancestor directory
        ignores everything below it, which is what git does — and why a file
        inside an excluded directory cannot be re-included on its own.
        """

        target = normalize(path)
        if not target:
            return False

        if check_parents:
            parts = target.split("/")
            for depth in range(1, len(parts)):
                ancestor = "/".join(parts[:depth])
                # An ancestor is judged by its own name, without the trailing
                # slash git appends only to the path being queried.
                rule = self.decision(ancestor, is_dir=True, dir_slash=False)
                if rule is not None and not rule.negated:
                    return True

        rule = self.decision(target, is_dir=is_dir)
        return rule is not None and not rule.negated

    def filter(self, paths: Iterable[str]) -> List[str]:
        """Keep only the paths that are not ignored."""

        return [p for p in paths if not self.is_ignored(p)]

    def ignored(self, paths: Iterable[str]) -> List[str]:
        """Keep only the paths that are ignored."""

        return [p for p in paths if self.is_ignored(p)]

    # -- dunder -----------------------------------------------------------

    def __len__(self) -> int:
        return len(self._rules)

    def __iter__(self) -> Iterator[Rule]:
        return iter(self._rules)

    def __repr__(self) -> str:
        return f"IgnoreRules({len(self._rules)} patterns)"


def is_ignored(path: str, patterns: Union[str, Iterable[str]], *, is_dir: bool = False) -> bool:
    """One-shot helper: match a single path against a set of patterns."""

    return IgnoreRules(patterns).is_ignored(path, is_dir=is_dir)


def filter_paths(paths: Iterable[str], patterns: Union[str, Iterable[str]]) -> List[str]:
    """One-shot helper: drop ignored paths from a list."""

    return IgnoreRules(patterns).filter(paths)

# gitignore-rules

Decide whether a path is ignored by a `.gitignore`-style pattern file — and say
which line decided it. Standard library only, no filesystem access unless you
ask it to read an ignore file.

```python
from gitignore_rules import IgnoreRules

rules = IgnoreRules.from_file(".gitignore")
rules.is_ignored("build/app.js")            # True
rules.is_ignored("build", is_dir=True)      # True
rules.decision("keep.log").pattern          # '!keep.log'  (the deciding line)
rules.filter(["src/app.py", "app.log"])     # ['src/app.py']
```

It exists for the moment a build tool, a file watcher or a CLI has to answer
"should this path be touched?" and a hand-rolled `fnmatch` gets it wrong — most
often by ignoring a nested file that a root-anchored pattern should not touch,
or by letting `!` re-include something git would still exclude.

## Semantics

The rules git actually applies, all implemented and tested:

| Pattern | Meaning |
| --- | --- |
| `*.log` | no slash → matches the **basename at any depth** (`a.log`, `deep/a.log`) |
| `doc/frotz` | contains a slash → **anchored** to the ignore root, so `a/doc/frotz` is not matched |
| `/build` | leading slash → anchored to the root |
| `build/` | trailing slash → **directories only**; a *file* named `build` survives |
| `?` | exactly one character, never `/` |
| `[abc]`, `[0-9]`, `[!abc]` | character class / range / negated class; never matches `/` |
| `**/foo` | zero or more leading directories: `foo`, `a/foo`, `a/b/foo` |
| `abc/**` | everything inside `abc` (and the directory `abc` itself) |
| `a/**/b` | zero or more directories in between: `a/b`, `a/x/b`, `a/x/y/b` |
| `a**b` | `**` inside a segment degrades to `*` — matches `axb`, not `ax/b` |
| `\#foo`, `\!foo`, `\*` | escaped markers and wildcards are literal characters |
| `foo   ` | trailing spaces are stripped; `foo\ ` keeps the space |
| `# comment`, blank line | ignored |

Two rules decide everything else:

- **Last match wins.** `*.log` then `!keep.log` keeps `keep.log`; reverse the
  order and it is ignored again.
- **An excluded directory wins over its contents.** If a parent directory is
  ignored, nothing inside it can be re-included — the documented git gotcha.
  That is why `logs/` + `!logs/sample/` does not work, while `logs/*` +
  `!logs/sample/` does.

`is_ignored(..., check_parents=False)` turns the second rule off when you want
the plain last-match answer for a single path.

## API

| Name | Purpose |
| --- | --- |
| `IgnoreRules(patterns=None)` | Build from a string (one pattern per line) or an iterable of lines. |
| `rules.add(patterns)` | Append patterns; keeps precedence order. |
| `rules.extend(other)` | Append another matcher's rules. |
| `IgnoreRules.from_file(path)` | Read an ignore file (UTF-8). |
| `rules.is_ignored(path, *, is_dir=False, check_parents=True)` | The main question. |
| `rules.decision(path, *, is_dir=False)` | The last matching `Rule`, or `None` — for explaining a verdict. |
| `rules.filter(paths)` / `rules.ignored(paths)` | Split a list of paths. |
| `parse_pattern(line)` | Parse one line into a `Rule`, or `None` for comments/blanks. |
| `Rule.matches(path, *, is_dir=False)` | Test one rule directly. |
| `normalize(path)` | Forward slashes, no `./`, no duplicate or trailing slash. |
| `is_ignored(path, patterns)` / `filter_paths(paths, patterns)` | One-shot helpers. |

`Rule` is a frozen dataclass carrying `pattern`, `negated`, `dir_only`,
`anchored` and `line`, so a caller can print "ignored by line 17: `logs/*`".

Paths are matched as given — nothing is stat'ed. Pass `is_dir=True` for
directories, because directory-only patterns and a couple of git's matching
details depend on it. Windows-style separators are normalised, so
`os.path.join` output works as-is.

## Running

```bash
cd python/gitignore-rules
python example.py        # prints parsed rules, decisions and their reasons
python -m pytest         # 48 tests
```

## Testing notes

The test suite covers each row of the table above, the precedence and
parent-directory rules, escapes, Unicode filenames and a realistic Python
project ignore file. The matcher was additionally cross-checked against
`git check-ignore` on ~100 pattern/path pairs and agrees with it, including the
cases where a naive implementation disagrees (`**` at a segment boundary,
directory-only patterns, and re-inclusion under an excluded parent).

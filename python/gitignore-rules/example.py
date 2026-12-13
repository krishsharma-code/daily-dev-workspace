"""Runnable demo for gitignore_rules: decide and explain ignore decisions.

    python example.py
"""

from gitignore_rules import IgnoreRules

IGNORE_FILE = """
# Build output
build/
dist/
*.egg-info/

# Dependencies and caches
node_modules/
__pycache__/
*.py[cod]

# Local secrets, but keep the committed template
.env
!.env.example

# Logs, except the one we ship as a sample
logs/*
!logs/sample/

# Anything named like a backup
**/*.bak
"""

# (path, is_directory)
PATHS = [
    ("README.md", False),
    ("build/bundle.js", False),
    ("dist/pkg-1.0.tar.gz", False),
    ("mypkg.egg-info/PKG-INFO", False),
    ("node_modules/react/index.js", False),
    ("app/__pycache__/mod.cpython-312.pyc", False),
    (".env", False),
    (".env.example", False),
    ("logs/debug.log", False),
    ("logs/sample/reference.log", False),
    ("src/legacy/config.bak", False),
    ("src/app/main.py", False),
    ("build", True),
    ("src/build", True),
]


def section(title):
    print(title)
    print("-" * len(title))


def main():
    rules = IgnoreRules(IGNORE_FILE)

    section(f"Parsed {len(rules)} patterns")
    for rule in rules:
        kind = "re-include" if rule.negated else "ignore"
        scope = "anchored" if rule.anchored else "any depth"
        if rule.dir_only:
            scope += ", directories only"
        print(f"  line {rule.line:>2}  {rule.pattern:<18} {kind:<10} {scope}")

    section("Decisions")
    print(f"  {'path':<36} {'dir':<5} {'ignored':<8} decided by")
    for path, is_dir in PATHS:
        rule = rules.decision(path, is_dir=is_dir)
        verdict = rules.is_ignored(path, is_dir=is_dir)
        if rule is None:
            reason = "an ignored parent directory" if verdict else "—"
        else:
            reason = f"line {rule.line}: {rule.pattern.strip()}"
        print(f"  {path:<36} {str(is_dir):<5} {str(verdict):<8} {reason}")

    section("Filtering a list of paths")
    paths = ["src/app/main.py", "app/__pycache__/x.pyc", "dist/app.js", "docs/guide.md"]
    kept = rules.filter(paths)
    dropped = rules.ignored(paths)
    print(f"  kept    {kept}")
    print(f"  dropped {dropped}")

    section("Why the negation on logs/* works, and why it sometimes does not")
    working = IgnoreRules("logs/*\n!logs/sample/")
    broken = IgnoreRules("logs/\n!logs/sample/")
    print("  logs/* + !logs/sample/  ->", working.is_ignored("logs/sample/reference.log"))
    print("  logs/  + !logs/sample/  ->", broken.is_ignored("logs/sample/reference.log"))
    print("  (the second fails on purpose: git cannot re-include a file")
    print("   while the directory that holds it is still excluded)")


if __name__ == "__main__":
    main()

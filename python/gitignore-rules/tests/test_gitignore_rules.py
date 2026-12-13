"""Tests for gitignore_rules: pattern parsing, precedence and git semantics."""

import os
import textwrap

import pytest

from gitignore_rules import (
    IgnoreRules,
    Rule,
    filter_paths,
    is_ignored,
    normalize,
    parse_pattern,
)


def rules(*patterns):
    return IgnoreRules(list(patterns))


def ignored(r, path, is_dir=False):
    return r.is_ignored(path, is_dir=is_dir)


# --------------------------------------------------------------------------
# Basename patterns (no slash) match at any depth
# --------------------------------------------------------------------------


def test_basename_pattern_matches_at_any_depth():
    r = rules("*.log")
    assert ignored(r, "app.log")
    assert ignored(r, "var/log/app.log")
    assert ignored(r, "a/b/c/d/app.log")
    assert not ignored(r, "app.log.txt")
    assert not ignored(r, "applog")


def test_question_mark_is_exactly_one_character():
    r = rules("?.txt")
    assert ignored(r, "a.txt")
    assert not ignored(r, "ab.txt")
    assert not ignored(r, "a/bc.txt")
    assert ignored(r, "deep/a.txt")
    assert ignored(r, "a/b.txt")  # basename match: "b.txt" is one char + .txt


def test_star_does_not_cross_directory_boundaries():
    r = rules("a*b")
    assert ignored(r, "axxb")
    assert not ignored(r, "ax/xb")


def test_character_class_and_range():
    r = rules("[abc].txt")
    assert ignored(r, "a.txt")
    assert ignored(r, "c.txt")
    assert not ignored(r, "d.txt")

    r = rules("[0-9].md")
    assert ignored(r, "7.md")
    assert not ignored(r, "x.md")


def test_negated_character_class():
    r = rules("[!abc].txt")
    assert ignored(r, "z.txt")
    assert not ignored(r, "a.txt")


def test_character_class_does_not_match_separator():
    r = rules("a[/]b")
    assert not ignored(r, "a/b")


def test_unterminated_class_is_a_literal_bracket():
    r = rules("file[.txt")
    assert ignored(r, "file[.txt")


def test_regex_metacharacters_are_literal():
    r = rules("a+b(c).log")
    assert ignored(r, "a+b(c).log")
    assert not ignored(r, "aab(c).log")
    assert not ignored(r, "a+bc.log")


def test_unicode_filenames():
    r = rules("*.कविता")
    assert ignored(r, "सुबह.कविता")
    assert not ignored(r, "सुबह.txt")


# --------------------------------------------------------------------------
# Anchoring
# --------------------------------------------------------------------------


def test_leading_slash_anchors_to_root():
    r = rules("/build")
    assert ignored(r, "build", is_dir=True)
    assert not ignored(r, "src/build", is_dir=True)


def test_middle_slash_anchors_to_root():
    r = rules("doc/frotz")
    assert ignored(r, "doc/frotz")
    assert not ignored(r, "a/doc/frotz")


def test_unanchored_trailing_slash_matches_directories_at_any_depth():
    r = rules("frotz/")
    assert ignored(r, "frotz", is_dir=True)
    assert ignored(r, "a/b/frotz", is_dir=True)
    assert not ignored(r, "frotz", is_dir=False)  # a *file* named frotz survives


def test_directory_pattern_ignores_contents_via_parents():
    r = rules("build/")
    assert ignored(r, "build/app.js")
    assert ignored(r, "build/deep/app.js")
    assert not ignored(r, "rebuild/app.js")


# --------------------------------------------------------------------------
# Double-star
# --------------------------------------------------------------------------


def test_leading_double_star_matches_zero_or_more_segments():
    r = rules("**/foo")
    assert ignored(r, "foo")
    assert ignored(r, "a/foo")
    assert ignored(r, "a/b/foo")


def test_trailing_double_star_matches_everything_inside():
    r = rules("abc/**")
    assert ignored(r, "abc/x")
    assert ignored(r, "abc/x/y/z")
    # git hands directories to its matcher with a trailing slash, so "abc/**"
    # also covers the directory "abc" itself — but nothing beside it
    assert ignored(r, "abc", is_dir=True)
    assert not ignored(r, "abc", is_dir=False)
    assert not ignored(r, "xabc/y")


def test_middle_double_star_matches_zero_or_more_directories():
    r = rules("a/**/b")
    assert ignored(r, "a/b")
    assert ignored(r, "a/x/b")
    assert ignored(r, "a/x/y/b")
    assert not ignored(r, "a/x/y/c")


def test_double_star_inside_a_segment_behaves_like_a_single_star():
    r = rules("a**b")
    assert ignored(r, "axb")
    assert ignored(r, "aXXXb")
    assert not ignored(r, "ax/b")


def test_double_star_only_pattern_matches_everything():
    r = rules("**")
    assert ignored(r, "x")
    assert ignored(r, "x/y/z.txt")


# --------------------------------------------------------------------------
# Comments, escapes, whitespace
# --------------------------------------------------------------------------


def test_comment_and_blank_lines_are_skipped():
    r = IgnoreRules("# a comment\n\n   \n*.tmp")
    assert len(r) == 1
    assert ignored(r, "a.tmp")


def test_escaped_hash_is_a_literal():
    r = rules("\\#notes.txt")
    assert len(r) == 1
    assert ignored(r, "#notes.txt")
    assert not ignored(r, "notes.txt")


def test_escaped_bang_is_a_literal_not_a_negation():
    r = rules("\\!important.txt")
    assert ignored(r, "!important.txt")
    assert not ignored(r, "important.txt")


def test_trailing_spaces_are_stripped():
    r = rules("foo   ")
    assert ignored(r, "foo")
    assert not ignored(r, "foo   ")


def test_escaped_trailing_space_is_kept():
    r = rules("foo\\ ")
    assert ignored(r, "foo ")
    assert not ignored(r, "foo")


def test_leading_space_is_significant():
    r = rules(" foo")
    assert ignored(r, " foo")
    assert not ignored(r, "foo")


def test_escaped_star_is_a_literal():
    r = rules("a\\*b")
    assert ignored(r, "a*b")
    assert not ignored(r, "axb")


def test_bare_bang_is_ignored_as_a_no_op():
    assert parse_pattern("!") is None
    assert parse_pattern("") is None
    assert parse_pattern("#x") is None


# --------------------------------------------------------------------------
# Precedence and re-inclusion
# --------------------------------------------------------------------------


def test_last_matching_rule_wins():
    r = rules("*.log", "!keep.log")
    assert ignored(r, "app.log")
    assert not ignored(r, "keep.log")


def test_re_exclusion_after_re_inclusion():
    r = rules("*.log", "!keep.log", "keep.log")
    assert ignored(r, "keep.log")


def test_negation_only_applies_after_its_exclusion():
    r = rules("!keep.log", "*.log")
    assert ignored(r, "keep.log")


def test_decision_reports_the_deciding_rule():
    r = rules("*.log", "!keep.log")
    rule = r.decision("keep.log")
    assert isinstance(rule, Rule)
    assert rule.negated is True
    assert rule.pattern == "!keep.log"
    assert r.decision("other.txt") is None


def test_cannot_re_include_a_file_inside_an_ignored_directory():
    r = rules("build/", "!build/keep.txt")
    # git's documented behaviour: the parent directory exclusion wins
    assert ignored(r, "build/keep.txt")
    # ...and the last-match answer alone would have said otherwise
    assert r.decision("build/keep.txt").negated is True
    assert not r.is_ignored("build/keep.txt", check_parents=False)


def test_re_included_directory_keeps_its_children_visible():
    r = rules("build/", "!build/", "build/*.tmp")
    assert not ignored(r, "build/keep.txt")
    assert ignored(r, "build/junk.tmp")


def test_anchored_negation_does_not_leak_to_other_depths():
    r = rules("*.log", "!/keep.log")
    assert not ignored(r, "keep.log")
    assert ignored(r, "a/keep.log")


# --------------------------------------------------------------------------
# Path normalisation and helpers
# --------------------------------------------------------------------------


def test_normalize_handles_dot_slashes_and_backslashes():
    assert normalize("./a/b") == "a/b"
    assert normalize("a\\b\\c.txt") == "a/b/c.txt"
    assert normalize("/a//b/") == "a/b"
    assert normalize("") == ""


def test_windows_style_paths_match():
    r = rules("build/")
    assert r.is_ignored(os.path.join("build", "out", "app.js"))


def test_empty_path_is_never_ignored():
    r = rules("**")
    assert not ignored(r, "")


def test_filter_and_ignored_split_a_list():
    r = rules("*.log", "build/")
    paths = ["a.py", "b.log", "build/x.js", "c.py"]
    assert r.filter(paths) == ["a.py", "c.py"]
    assert r.ignored(paths) == ["b.log", "build/x.js"]


def test_one_shot_helpers():
    assert is_ignored("a.log", "*.log") is True
    assert is_ignored("a.py", "*.log") is False
    assert filter_paths(["a.log", "a.py"], "*.log") == ["a.py"]


def test_add_and_extend_preserve_order():
    r = rules("*.log")
    r.add("!keep.log")
    r2 = rules("keep.log")
    r.extend(r2)
    assert len(r) == 3
    assert ignored(r, "keep.log")


def test_iteration_exposes_rules_in_order():
    r = rules("# c", "*.log", "!keep.log")
    assert [rule.pattern for rule in r] == ["*.log", "!keep.log"]
    assert [rule.line for rule in r] == [2, 3]


def test_repr_is_readable():
    assert repr(rules("a", "b")) == "IgnoreRules(2 patterns)"


# --------------------------------------------------------------------------
# Files, input validation, and a realistic ignore file
# --------------------------------------------------------------------------


def test_from_file_reads_patterns(tmp_path):
    ignore_file = tmp_path / ".gitignore"
    ignore_file.write_text("# build\nbuild/\n*.pyc\n!keep.pyc\n", encoding="utf-8")
    r = IgnoreRules.from_file(ignore_file)
    assert len(r) == 3
    assert ignored(r, "src/app.pyc")
    assert not ignored(r, "keep.pyc")
    assert ignored(r, "build/index.html")


def test_from_file_reports_line_numbers(tmp_path):
    ignore_file = tmp_path / ".gitignore"
    ignore_file.write_text("# c\n\n*.tmp\n", encoding="utf-8")
    r = IgnoreRules.from_file(ignore_file)
    assert r.decision("x.tmp").line == 3


def test_non_string_pattern_rejected():
    with pytest.raises(TypeError):
        parse_pattern(b"*.log")
    with pytest.raises(TypeError):
        IgnoreRules([1, 2])


def test_non_string_path_rejected():
    with pytest.raises(TypeError):
        rules("*.log").is_ignored(None)


def test_realistic_python_project_ignore_file():
    r = IgnoreRules(
        textwrap.dedent(
            """
            # Byte-compiled
            __pycache__/
            *.py[cod]

            # Virtualenvs
            .venv/
            venv/

            # Test and build output
            .pytest_cache/
            dist/
            build/
            *.egg-info/

            # Local secrets, but keep the example
            .env
            !.env.example

            # Editors
            .DS_Store
            .idea/
            """
        )
    )
    assert ignored(r, "app/__pycache__/mod.cpython-312.pyc")
    assert ignored(r, ".venv/bin/python")
    assert ignored(r, "dist/pkg-1.0.tar.gz")
    assert ignored(r, "mypkg.egg-info/PKG-INFO")
    assert ignored(r, ".env")
    assert not ignored(r, ".env.example")
    assert ignored(r, ".DS_Store")
    assert ignored(r, ".idea/workspace.xml")
    assert not ignored(r, "src/app/main.py")
    assert not ignored(r, "README.md")


def test_nested_re_inclusion_works_when_only_the_contents_are_excluded():
    # The documented git idiom: ignore the contents, not the directory itself,
    # then re-include the one subdirectory that matters.
    r = rules("logs/*", "!logs/important/")
    assert not ignored(r, "logs/important/today.txt")
    assert ignored(r, "logs/debug.txt")


def test_nested_re_inclusion_fails_when_the_directory_itself_is_excluded():
    r = rules("logs/", "!logs/important/", "!logs/important/today.txt")
    assert ignored(r, "logs/important/today.txt")

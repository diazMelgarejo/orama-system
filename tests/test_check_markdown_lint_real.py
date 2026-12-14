"""check_markdown_lint.sh against the real, pinned markdownlint-cli2: staged path edge cases.

Fixtures and helpers live in ``markdown_lint_testlib``. These tests cover what a stub linter cannot
judge: a root-level file, a nested directory that starts with a dash, a parent directory name that ends
in a newline, glob metacharacters, line separators and a path the glob engine cannot express (which
must fail closed, never lint zero files and pass).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from markdown_lint_testlib import BAD, IGNORE_SKILL, build, gate, linted_count, linter, stage

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter


def test_root_dash_and_newline_parent_paths_are_linted(tmp_path: Path, linter: Path) -> None:
    """A root file, a leading-dash directory and a parent ending in a newline are all linted."""
    repo = stage(tmp_path, {"root.md": "# Root\n", "-drafts/note.md": "# Dash\n", "nl\n/x.md": "# Newline\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 3, result.stderr  # a zero-file pass must not count


def test_glob_metacharacters_are_matched_literally(tmp_path: Path, linter: Path) -> None:
    """Brackets, spaces and a leading ! or # in a staged path still reach the linter."""
    names = ["a[1].md", "s p.md", "!bang.md", "#hash.md", "st*r.md", "q?.md", "p(a).md", "@at.md", "+plus.md"]
    repo = stage(tmp_path, {name: "# Title\n" for name in names})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == len(names), result.stderr


def test_brace_path_is_enumerated_by_the_linter_not_globbed(tmp_path: Path, linter: Path) -> None:
    """``{a,b}.md`` cannot be written as a glob, so the gate never hands the linter a glob for it."""
    repo = stage(tmp_path, {"{a,b}.md": "# Title\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_brace_path_violation_is_refused(tmp_path: Path, linter: Path) -> None:
    """The odd name is really linted: a violation inside it is reported, not skipped."""
    repo = stage(tmp_path, {"{a,b}.md": "#NoSpace\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


def test_real_violation_is_still_refused(tmp_path: Path, linter: Path) -> None:
    """Positive control: a real rule violation in a nested path fails the gate."""
    repo = stage(tmp_path, {"-drafts/bad.md": "#NoSpace\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


def test_odd_names_in_ignored_and_eligible_dirs(tmp_path: Path, linter: Path) -> None:
    """Brackets, braces, spaces and a trailing-newline directory are enumerated by the linter itself."""
    names = {"[x]/a.md": "# A\n", "{a,b}/SKILL.md": BAD, "sp ace/b.md": "# B\n", "nl\n/c.md": "# C\n"}
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, names)
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 3, result.stderr


def test_line_separator_names_are_really_linted(tmp_path: Path, linter: Path) -> None:
    """The linter's walker cannot see \\n, \\r, U+2028/9 in a path; the gate must still lint them."""
    names = ["cr\r/a.md", "ls /b.md", "ps c.md", "new\nline.md", "nl\n/d.md"]
    repo = build(tmp_path, None, {name: "# T\n" for name in names})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == len(names), result.stderr


@pytest.mark.parametrize("name", ["bad\n.md", "d\r/bad.md", "[x] /bad.md", "-dash\n/bad.md"])
def test_line_separator_violation_is_refused_not_skipped(tmp_path: Path, linter: Path, name: str) -> None:
    """A violation inside a walker-blind name is reported, so the file was not silently skipped."""
    repo = build(tmp_path, None, {name: BAD})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


@pytest.mark.parametrize("name", ['q"uote.md', "pi|pe.md", "br{ace}.md", "{a,b}/x.md"])
def test_glob_hostile_names_are_enumerated(tmp_path: Path, linter: Path, name: str) -> None:
    """Names a glob cannot express are found by the linter's own enumeration and really linted."""
    ok = build(tmp_path / "ok", None, {name: "# T\n"})
    result = gate(ok, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr
    bad = build(tmp_path / "bad", None, {name: BAD})
    assert "MD018" in gate(bad, linter).stderr


def test_backslash_name_is_refused_with_a_clear_message(tmp_path: Path, linter: Path) -> None:
    """The linter rewrites a backslash to '/'; a path containing one is refused up front."""
    repo = build(tmp_path, None, {"back\\slash.md": "# T\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "cannot be handed to the linter" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr


@pytest.mark.parametrize("name", ["a{b}\n.md", 'q"\r/x.md', "p| .md", "s\\\n.md"])
def test_name_needing_both_routes_is_refused(tmp_path: Path, linter: Path, name: str) -> None:
    """A path neither the enumeration nor a static glob can reach is refused, never skipped."""
    repo = build(tmp_path, None, {name: "# T\n", "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "cannot be handed to the linter" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, "the linter must not run with a path it cannot account for"

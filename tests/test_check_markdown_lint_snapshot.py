"""check_markdown_lint.sh against the real linter: one staged Markdown universe.

The linter's own enumeration, ignores and count line decide which staged files are linted; the index,
never the worktree, supplies content and configuration; and a linter whose count line is absent,
garbled, impossible or repeated is never trusted. Fixtures live in ``markdown_lint_testlib``.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from markdown_lint_testlib import (
    BAD,
    IGNORE_SKILL,
    build,
    gate,
    git,
    linted_count,
    linter,
    lying,
    stage,
)

# The real-linter fixtures are imported so pytest finds them here; referencing them keeps them "used".
REAL_LINTER_FIXTURES = (linter, lying)


def test_configured_ignores_are_excluded_from_expected_lint_count(tmp_path: Path, linter: Path) -> None:
    """A successful lint that skips ignored paths (e.g. SKILL.md) must not fail the count check."""
    repo = stage(tmp_path, {"root.md": "# Root\n", "nested/SKILL.md": "# Skill\n\n" + ("word " * 40) + "\n"})
    (repo / ".markdownlint-cli2.jsonc").write_text(
        '{"config":{"default":true},"ignores":["**/SKILL.md"]}\n', encoding="utf-8"
    )
    git(repo, "add", ".markdownlint-cli2.jsonc")
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_all_ignored_staged_files_pass_and_say_nothing_was_linted(tmp_path: Path, linter: Path) -> None:
    """Only ignored files are staged: the commit passes, and the gate reports they were not linted."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, {"a/SKILL.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 0, result.stderr
    assert "not linted" in result.stderr, result.stderr


def test_mixed_ignored_and_eligible_lints_only_the_eligible(tmp_path: Path, linter: Path) -> None:
    """The ignored file is left alone, the eligible one is linted, and the gate names the skipped one."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, {"ok.md": "# Ok\n", "a/SKILL.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr
    assert "a/SKILL.md" in result.stderr, result.stderr


def test_eligible_violation_is_refused_next_to_an_ignored_file(tmp_path: Path, linter: Path) -> None:
    """Ignoring one file never excuses another."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, {"bad.md": BAD, "a/SKILL.md": BAD})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "bad.md" in result.stderr and "MD018" in result.stderr, result.stderr


def test_dot_directory_ignore_is_the_linters_own_semantics(tmp_path: Path, linter: Path) -> None:
    """``**/SKILL.md`` ignores a SKILL.md under a dot directory, exactly as the linter's enumeration does."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL},
                 {".claude/skills/x/SKILL.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_glob_boundary_ignore_that_fnmatch_cannot_express(tmp_path: Path, linter: Path) -> None:
    """``docs/**/*.md`` also ignores docs/a.md (zero directories); a second glob engine got this wrong."""
    cfg = '{"config":{"default":true},"ignores":["docs/**/*.md"]}\n'
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": cfg}, {"docs/a.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_nested_config_ignores_apply(tmp_path: Path, linter: Path) -> None:
    """A nested .markdownlint-cli2.jsonc with its own ignores is honoured and does not trip a count."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint-cli2.jsonc": '{"ignores":["skip.md"]}\n'}
    repo = build(tmp_path, base, {"sub/skip.md": BAD, "sub/keep.md": "# Keep\n", "root.md": "# Root\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "sub/skip.md" in result.stderr, result.stderr  # reported as not linted


def test_changelog_is_not_special_cased(tmp_path: Path, linter: Path) -> None:
    """CHANGELOG.md is linted unless the config ignores it, so its violation is refused."""
    repo = build(tmp_path, None, {"CHANGELOG.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "CHANGELOG.md" in result.stderr and "MD018" in result.stderr, result.stderr


def test_clean_changelog_next_to_other_files_passes(tmp_path: Path, linter: Path) -> None:
    """A clean CHANGELOG.md is linted like any file; no hand-written exception skews the count."""
    repo = build(tmp_path, None, {"CHANGELOG.md": "# Changes\n", "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 2, result.stderr


def test_jsonc_comments_and_trailing_commas_are_the_linters_to_parse(tmp_path: Path, linter: Path) -> None:
    """A JSONC config with comments, a '//' inside a string and trailing commas works unchanged."""
    cfg = ('// leading comment\n{\n  "config": {"default": true,}, /* block */\n'
           '  "ignores": ["**/SKILL.md", "http://not-a-comment/**",],\n}\n')
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": cfg}, {"x/SKILL.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_untracked_worktree_config_is_not_consulted(tmp_path: Path, linter: Path) -> None:
    """With no staged/committed config, a worktree-only config must not shape the expectation."""
    repo = build(tmp_path, {"README.txt": "x\n"}, {"x.md": "# X\n", "y.md": "# Y\n"},
                 worktree={".markdownlint-cli2.jsonc": '{"ignores":["x.md"]}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 2, result.stderr  # the unstaged ignore did not apply


def test_staged_config_beats_the_worktree_config(tmp_path: Path, linter: Path) -> None:
    """Staged config says 'ignore bad.md'; the worktree copy says otherwise. The index wins."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n'}, {
        ".markdownlint-cli2.jsonc": '{"config":{"default":true},"ignores":["bad.md"]}\n',
        "bad.md": BAD, "ok.md": "# Ok\n"},
        worktree={".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_staged_content_beats_worktree_content(tmp_path: Path, linter: Path) -> None:
    """A bad staged blob is refused even if the worktree file was fixed afterwards, and vice versa."""
    bad_staged = build(tmp_path / "one", None, {"a.md": BAD}, worktree={"a.md": "# Fixed\n"})
    assert gate(bad_staged, linter).returncode != 0
    good_staged = build(tmp_path / "two", None, {"a.md": "# Fine\n"}, worktree={"a.md": BAD})
    result = gate(good_staged, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_config_globs_property_cannot_add_files(tmp_path: Path, linter: Path) -> None:
    """A 'globs' entry in the config is not allowed to widen or duplicate the staged selection."""
    cfg = '{"config":{"default":true},"globs":["**/*.md","*.md"]}\n'
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": cfg}, {"a.md": "# A\n", "b/c.md": "# C\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 2, result.stderr



@pytest.mark.parametrize(
    ("filter_command", "needle"),
    [
        ("sed -e '/^Linting:/d'", "count line is missing"),
        ("sed -e 's/^Linting: .*/Linting: many file(s)/'", "count line is malformed"),
        ("sed -e 's/^Linting: .*/Linting: 99 file(s)/'", "is inconsistent with"),
        # A line-based duplicate (awk, not a sed '\\n' escape that BSD sed would not expand).
        ("awk '{ print } /^Linting:/ { print }'", "count line is repeated"),
    ],
)
def test_missing_or_malformed_count_fails_closed(
    tmp_path: Path, linter: Path, lying: object, filter_command: str, needle: str
) -> None:
    """A linter whose count line is absent, garbled, impossible or repeated is never trusted."""
    repo = build(tmp_path, None, {"a.md": "# A\n"})
    result = gate(repo, lying(filter_command))  # type: ignore[operator]
    assert result.returncode != 0, result.stderr
    assert needle in result.stderr, result.stderr


def test_real_linter_zero_count_is_acceptable_only_when_nothing_is_eligible(tmp_path: Path, linter: Path) -> None:
    """Control for the previous test: the real 'Linting: 0' is fine when every file is ignored."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, {"SKILL.md": BAD})
    assert gate(repo, linter).returncode == 0


def test_inherited_git_environment_does_not_split_fixture_setup_from_the_gate(
    tmp_path: Path, linter: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller's GIT_INDEX_FILE must neither receive the fixture's ``git add`` nor hide it from the gate."""
    foreign = tmp_path / "caller-index"
    monkeypatch.setenv("GIT_INDEX_FILE", str(foreign))
    repo = build(tmp_path / "fixture", None, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert not foreign.exists(), "fixture setup wrote the caller's index"
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr  # the gate saw the fixture's own index

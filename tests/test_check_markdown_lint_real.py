"""check_markdown_lint.sh against the real, pinned markdownlint-cli2 (not a stub).

The shell harness (scripts/git/commit_clean_test.sh) uses recording stubs so it stays offline.
These tests run the real linter through ``npx --yes markdownlint-cli2@<version>`` and are skipped
when that version cannot be fetched (no network). They cover the staged-path edge cases that a
stub cannot judge: a root-level file, a nested directory that starts with a dash, a parent
directory name that ends in a newline, glob metacharacters, and a path the glob engine cannot
express (which must fail closed, never lint zero files and pass).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/git/check_markdown_lint.sh"
PIN = re.search(r"markdownlint-cli2@(\d+\.\d+\.\d+)", GATE.read_text(encoding="utf-8")).group(1)
VERSIONS = sorted({PIN, "0.24.2"})


@pytest.fixture(scope="module", params=VERSIONS)
def linter(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A PATH directory whose ``markdownlint-cli2`` runs the requested real version via npx."""
    version = request.param
    npx = shutil.which("npx")
    if npx is None:
        pytest.skip("npx is not installed")
    probe = subprocess.run(
        [npx, "--yes", f"markdownlint-cli2@{version}", "--help"],
        capture_output=True, text=True, timeout=240, check=False,
    )
    # --help exits 2 by design; a successful fetch prints the version banner either way.
    if f"markdownlint-cli2 v{version}" not in probe.stdout + probe.stderr:
        pytest.skip(f"markdownlint-cli2@{version} cannot be fetched here")
    bin_dir = tmp_path_factory.mktemp(f"lint-{version}")
    shim = bin_dir / "markdownlint-cli2"
    shim.write_text(f'#!/bin/sh\nexec "{npx}" --yes markdownlint-cli2@{version} "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    return bin_dir


def _clean_git_env() -> dict[str, str]:
    """Environment without inherited GIT_* overrides so fixture setup and the gate share one index."""
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git(repo: Path, *args: str) -> None:
    """Run a Git command in the fixture repository, failing the test on a non-zero status."""
    subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, env=_clean_git_env(),
    )


def literal(name: str) -> str:
    """A Git pathspec that names ``name`` exactly (a leading ':' or a glob character is not magic)."""
    return f":(literal){name}"


def stage(tmp_path: Path, files: dict[str, str]) -> Path:
    """Create a repository with the gate script and a CI-like config, and stage ``files``."""
    repo = tmp_path / "repo"
    (repo / "scripts/git").mkdir(parents=True)
    shutil.copy(GATE, repo / "scripts/git/check_markdown_lint.sh")
    (repo / ".markdownlint-cli2.jsonc").write_text('{"config":{"default":true}}\n', encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    git(repo, "add", ".markdownlint-cli2.jsonc")
    git(repo, "commit", "-qm", "base")
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        git(repo, "add", "--", literal(name))
    return repo


def gate(
    repo: Path, linter: Path, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the gate in ``repo`` with the real linter first on PATH; stderr carries its output."""
    env = {**_clean_git_env(), "PATH": f"{linter}:{os.environ['PATH']}", **(extra_env or {})}
    return subprocess.run(
        ["bash", "scripts/git/check_markdown_lint.sh"], cwd=repo, env=env,
        capture_output=True, text=True, timeout=240, check=False,
    )


def linted_count(result: subprocess.CompletedProcess[str]) -> int:
    """The number of files the linter says it processed (0 when it printed no such line)."""
    found = re.search(r"^Linting: (\d+) file", result.stderr, re.MULTILINE)
    return int(found.group(1)) if found else 0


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


# --- One staged Markdown universe: the linter's own enumeration, ignores and config resolution ---

LONG = "# Title\n\n" + ("word " * 40) + "\n"  # an MD013 violation at 100 columns, harmless otherwise
BAD = "#NoSpace\n"  # MD018 (and MD041) under the default rules
IGNORE_SKILL = '{"config":{"default":true},"ignores":["**/SKILL.md"]}\n'


def build(
    tmp_path: Path,
    base: dict[str, str] | None = None,
    staged: dict[str, str] | None = None,
    worktree: dict[str, str] | None = None,
    remove: tuple[str, ...] = (),
    links: dict[str, str] | None = None,
) -> Path:
    """Commit ``base``, then stage ``staged``/``links``/``remove`` and leave ``worktree`` unstaged."""
    repo = tmp_path / "repo"
    (repo / "scripts/git").mkdir(parents=True)
    shutil.copy(GATE, repo / "scripts/git/check_markdown_lint.sh")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    files = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n'} if base is None else base
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
        git(repo, "add", "--", name)
    git(repo, "commit", "-qm", "base", "--allow-empty")
    for name, text in (staged or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
        git(repo, "add", "--", literal(name))
    for name, target in (links or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(target)
        git(repo, "add", "--", name)
    for name in remove:
        git(repo, "rm", "-q", "--", name)
    for name, text in (worktree or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    return repo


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


def test_odd_names_in_ignored_and_eligible_dirs(tmp_path: Path, linter: Path) -> None:
    """Brackets, braces, spaces and a trailing-newline directory are enumerated by the linter itself."""
    names = {"[x]/a.md": "# A\n", "{a,b}/SKILL.md": BAD, "sp ace/b.md": "# B\n", "nl\n/c.md": "# C\n"}
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": IGNORE_SKILL}, names)
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 3, result.stderr


@pytest.fixture()
def lying(tmp_path: Path, linter: Path) -> object:
    """Factory for a linter that runs the real one, then rewrites its stdout with a line filter."""
    def make(filter_command: str) -> Path:
        shim_dir = tmp_path / "lying"
        shim_dir.mkdir(exist_ok=True)
        real = (linter / "markdownlint-cli2").resolve()
        shim = shim_dir / "markdownlint-cli2"
        shim.write_text(
            f'#!/bin/bash\n"{real}" "$@" | {filter_command}\nexit "${{PIPESTATUS[0]}}"\n',
            encoding="utf-8",
        )
        shim.chmod(0o755)
        return shim_dir
    return make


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


# --- Config dependencies come from the index ---

BASE_EXTENDS = '{"config":{"extends":"./lint-rules.json"}}\n'


def test_extends_dependency_only_in_the_index_is_used(tmp_path: Path, linter: Path) -> None:
    """The staged rules file turns every rule off; the worktree copy (unstaged edit) would not."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"default":true}\n'},
                 {"lint-rules.json": '{"default":false}\n', "a.md": BAD},
                 worktree={"lint-rules.json": '{"default":true}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_extends_dependency_staged_strict_beats_lax_worktree(tmp_path: Path, linter: Path) -> None:
    """The reverse: staged rules are strict, the worktree copy is lax; the violation is refused."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"default":false}\n'},
                 {"lint-rules.json": '{"default":true}\n', "a.md": BAD},
                 worktree={"lint-rules.json": '{"default":false}\n'})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


def test_chained_nested_extends(tmp_path: Path, linter: Path) -> None:
    """a -> shared/b -> ../c resolves each hop relative to the file that names it."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"extends":"./cfg/a.json"}}\n',
            "cfg/a.json": '{"extends":"./shared/b.json"}\n',
            "cfg/shared/b.json": '{"extends":"../c.json"}\n',
            "cfg/c.json": '{"default":false}\n'}
    repo = build(tmp_path, base, {"a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_yaml_config_with_extends(tmp_path: Path, linter: Path) -> None:
    """A YAML options file and a YAML dependency work through the same resolution."""
    base = {".markdownlint-cli2.yaml": "config:\n  extends: ./rules.yaml  # comment\n",
            "rules.yaml": "default: false\n"}
    repo = build(tmp_path, base, {"a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_nested_markdownlint_json_extends_a_sibling_directory(tmp_path: Path, linter: Path) -> None:
    """A nested .markdownlint.json can extend a file elsewhere in the repository."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint.json": '{"extends":"../shared/rules.json"}\n',
            "shared/rules.json": '{"default":false}\n'}
    repo = build(tmp_path, base, {"sub/a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_unrelated_directory_config_is_not_needed(tmp_path: Path, linter: Path) -> None:
    """A broken extends in a directory with no staged Markdown does not stop an unrelated commit."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "other/.markdownlint.json": '{"extends":"./gone.json"}\n'}
    repo = build(tmp_path, base, {"sub/a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("case", "base", "staged", "remove", "links", "needle"),
    [
        ("missing", {".markdownlint-cli2.jsonc": BASE_EXTENDS}, {}, (), {}, "missing"),
        ("deleted", {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": "{}\n"}, {},
         ("lint-rules.json",), {}, "missing"),
        ("traversal", {".markdownlint-cli2.jsonc": '{"config":{"extends":"../../outside.json"}}\n'}, {}, (), {},
         "outside"),
        ("absolute", {".markdownlint-cli2.jsonc": '{"config":{"extends":"/etc/hosts"}}\n'}, {}, (), {},
         "external"),
        ("tilde", {".markdownlint-cli2.jsonc": '{"config":{"extends":"~/x.json"}}\n'}, {}, (), {}, "external"),
        ("package", {".markdownlint-cli2.jsonc": '{"config":{"extends":"markdownlint-config-foo"}}\n'}, {}, (),
         {}, "missing"),
        ("cycle", {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"extends":"./b.json"}\n',
                   "b.json": '{"extends":"./lint-rules.json"}\n'}, {}, (), {}, "cycle"),
        ("symlink", {".markdownlint-cli2.jsonc": BASE_EXTENDS}, {}, (), {"lint-rules.json": "other.json"},
         "symlink"),
        ("executable", {".markdownlint-cli2.cjs": "module.exports = {config: {default: false}};\n"}, {}, (), {},
         "executable"),
    ],
)
def test_unusable_config_dependencies_are_refused(
    tmp_path: Path, linter: Path, case: str, base: dict[str, str], staged: dict[str, str],
    remove: tuple[str, ...], links: dict[str, str], needle: str,
) -> None:
    """Every dependency the gate cannot take from the index ends in a clear refusal, never a pass."""
    staged = {**staged, "a.md": "# A\n"}
    repo = build(tmp_path, base, staged, remove=remove, links=links)
    result = gate(repo, linter)
    assert result.returncode != 0, f"{case}: {result.stderr}"
    assert needle in result.stderr, f"{case}: {result.stderr}"
    assert "Linting:" not in result.stderr, f"{case}: linter must not have run"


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


def test_root_package_json_key_is_a_config_source(tmp_path: Path, linter: Path) -> None:
    """With no .markdownlint-cli2.* file, package.json's markdownlint-cli2 key (and its extends) applies."""
    if not linter.name.startswith(f"lint-{PIN}"):
        pytest.skip("package.json as a config source is specific to the pinned release")
    base = {"package.json": '{"markdownlint-cli2":{"config":{"extends":"./r.json"}}}\n', "r.json": '{"default":true}\n'}
    repo = build(tmp_path, base, {"r.json": '{"default":false}\n', "a.md": BAD}, worktree={"r.json": '{"default":true}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_shadowed_executable_config_is_not_active_so_not_refused(tmp_path: Path, linter: Path) -> None:
    """A .markdownlint-cli2.cjs next to a .jsonc is never read by the linter, so it is not an error."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            ".markdownlint-cli2.cjs": "throw new Error('must never run');\n"}
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_diamond_extends_is_not_a_cycle(tmp_path: Path, linter: Path) -> None:
    """Two files extending the same base are fine; only a true loop is a cycle."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"extends":"./a.json"}}\n',
            "a.json": '{"extends":"./shared.json"}\n', "shared.json": '{"default":false}\n',
            "sub/.markdownlint.json": '{"extends":"../shared.json"}\n'}
    repo = build(tmp_path, base, {"sub/x.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_root_rule_file_inherited_by_ignores_only_child(tmp_path: Path, linter: Path) -> None:
    """A root .markdownlint.json still governs a child that only sets CLI2 ignores."""
    if not linter.name.startswith(f"lint-{PIN}"):
        pytest.skip("rule-inheritance probe is pinned to the gate's markdownlint-cli2 release")
    long_ok = "# Title\n\n" + ("word " * 40).rstrip() + "\n"
    base = {
        ".markdownlint.json": '{"MD013":false,"default":true}\n',
        "sub/.markdownlint-cli2.jsonc": '{"ignores":["skip.md"]}\n',
    }
    repo = build(tmp_path, base, {"sub/long.md": long_ok, "sub/skip.md": BAD, "root.md": "# Root\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "MD013" not in result.stderr, result.stderr
    assert "sub/skip.md" in result.stderr, result.stderr
    # The CLI may still print Linting: 3 while the recorder skips the ignored path.
    assert "1 of 3 staged Markdown file(s) not linted" in result.stderr, result.stderr


def test_staged_custom_rules_are_refused_before_the_linter(tmp_path: Path, linter: Path) -> None:
    """Staged customRules would load modules outside the snapshot; refuse before invoking the CLI."""
    base = {".markdownlint-cli2.jsonc": '{"customRules":["./evil.cjs"],"config":{"default":true}}\n',
            "evil.cjs": "module.exports = {};\n"}
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "customRules" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, result.stderr


def test_staged_output_formatters_are_refused_before_the_linter(tmp_path: Path, linter: Path) -> None:
    """Staged outputFormatters would load modules outside the snapshot; refuse before the CLI."""
    base = {
        ".markdownlint-cli2.jsonc": '{"outputFormatters":[["./fmt.cjs"]],"config":{"default":true}}\n',
        "fmt.cjs": "module.exports = [];\n",
    }
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "outputFormatters" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, result.stderr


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

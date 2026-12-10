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


def git(repo: Path, *args: str) -> None:
    """Run a Git command in the fixture repository, failing the test on a non-zero status."""
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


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
        git(repo, "add", "--", name)
    return repo


def gate(repo: Path, linter: Path) -> subprocess.CompletedProcess[str]:
    """Run the gate in ``repo`` with the real linter first on PATH; stderr carries its output."""
    env = {**os.environ, "PATH": f"{linter}:{os.environ['PATH']}"}
    for var in [v for v in env if v.startswith("GIT_")]:
        del env[var]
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


def test_unmatchable_path_fails_closed(tmp_path: Path, linter: Path) -> None:
    """A path the glob engine cannot express is refused, not silently skipped as a pass."""
    repo = stage(tmp_path, {"{a,b}.md": "# Title\n"})
    result = gate(repo, linter)
    assert result.returncode != 0, result.stderr
    assert "linted 0 of 1" in result.stderr, result.stderr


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

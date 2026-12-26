"""Regression coverage for the counted Markdown lint gate."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


PINNED_LINTER = "0.17.2"  # the version CI installs (.github/workflows/ci.yml, markdown-lint.yml)
INSTALL_HINT = (f"npm install --prefix {ROOT} --no-save --no-package-lock --ignore-scripts "
                f"markdownlint-cli2@{PINNED_LINTER}")


def require_pinned_linter() -> None:
    """Fail in CI, skip locally with the install command, unless the pinned linter is installed.

    These tests run the real markdownlint-cli2 from the repository's node_modules. CI installs it
    before pytest, so a missing or different linter there is a broken pipeline and must fail; a
    developer checkout may simply not have run that install yet.
    """
    package = ROOT / "node_modules/markdownlint-cli2/package.json"
    try:
        version = json.loads(package.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        version = None
    if version == PINNED_LINTER and (ROOT / "node_modules/.bin/markdownlint-cli2").exists():
        return
    found = f"found {version}" if version else "not installed"
    message = f"markdownlint-cli2 {PINNED_LINTER} is required ({found}); install it with: {INSTALL_HINT}"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


def git(repo: Path, *args: str) -> str:
    """Run a Git command in the fixture repository."""
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def link_directory(target: Path, link: Path) -> None:
    """Symlink a directory, or junction it where Windows withholds the symlink privilege."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Create an isolated repository with the real local linter available."""
    (tmp_path / "scripts/git").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/git/markdown_lint.py", tmp_path / "scripts/git")
    shutil.copy(ROOT / ".markdownlint-cli2.jsonc", tmp_path)
    if (ROOT / "node_modules").is_dir():  # absent until installed; a junction needs a target
        link_directory(ROOT / "node_modules", tmp_path / "node_modules")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "Test")
    return tmp_path


def commit(repo: Path) -> str:
    """Commit fixture files and return the resulting revision."""
    git(repo, "add", "-f", ".")
    git(repo, "commit", "-qm", "fixture")
    return git(repo, "rev-parse", "HEAD")


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the Markdown gate and capture its output."""
    return subprocess.run([sys.executable, "scripts/git/markdown_lint.py", *args], cwd=repo,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def test_debt_scan_rejects_zero_files(repo: Path) -> None:
    """A full scan with no eligible files fails closed."""
    result = run(repo, "debt")
    assert result.returncode != 0
    assert "selected zero" in result.stdout


def test_real_scan_counts_first_party_and_excludes_vendor_and_environments(repo: Path) -> None:
    """The real linter scans first-party files but skips excluded trees."""
    require_pinned_linter()
    for name in ("good.md", "vendor/bad.md", ".venv/bad.md", "venv/bad.md",
                 ".tox/bad.md", ".nox/bad.md", "nested/vendor/bad.md"):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Good\n" if name == "good.md" else "# Bad\n\n" + "word " * 30 + "\n")
    commit(repo)
    result = run(repo, "debt")
    assert result.returncode == 0, result.stdout
    assert "Linting: 1 file(s)" in result.stdout


def test_changed_scan_fails_on_new_violation_and_skips_no_changes(repo: Path) -> None:
    """Changed files must pass lint; an empty change is explicitly skipped."""
    require_pinned_linter()
    (repo / "good.md").write_text("# Good\n")
    base = commit(repo)
    assert "lint skipped" in run(repo, "changed", "--base", base).stdout
    (repo / "good.md").write_text("# Good\n\n" + "word " * 30 + "\n")
    commit(repo)
    result = run(repo, "changed", "--base", base)
    assert result.returncode != 0
    assert "Linting: 1 file(s)" in result.stdout
    assert "MD013" in result.stdout


def test_zero_linter_count_fails_closed(repo: Path) -> None:
    """A linter reporting zero checked files cannot pass the gate."""
    (repo / "good.md").write_text("# Good\n")
    commit(repo)
    (repo / "node_modules").unlink(missing_ok=True)
    binary = repo / "node_modules/.bin/markdownlint-cli2"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\necho 'Linting: 0 file(s)'\n")
    os.chmod(binary, 0o755)
    package = repo / "node_modules/markdownlint-cli2/package.json"
    package.parent.mkdir()
    package.write_text('{"version": "0.17.2", "bin": {"markdownlint-cli2": "entry.mjs"}}')
    (package.parent / "entry.mjs").write_text("console.log('Linting: 0 file(s)');\n")  # Windows runs this
    result = run(repo, "debt")
    assert result.returncode != 0
    assert "Linting: 0 file(s)" in result.stdout  # the fake ran, so the count was judged
    assert "expected 1 files" in result.stdout

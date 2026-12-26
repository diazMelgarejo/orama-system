"""Shared fixtures and helpers for the ``test_check_markdown_lint_*`` suites.

Runs ``scripts/git/check_markdown_lint.sh`` against the real, pinned markdownlint-cli2 (not a stub)
inside throwaway Git repositories. The shell harness (scripts/git/commit_clean_test.sh) uses recording
stubs so it stays offline; the suites that import this module run the real linter through
``npx --yes markdownlint-cli2@<version>`` and skip when that version cannot be fetched (no network).

This module collects no tests and defines no autouse fixtures. The ``linter`` and ``lying`` fixtures
are imported by name into each suite that uses them, as pytest discovers fixtures per test module.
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
SNAPSHOT = ROOT / "scripts/git/markdown_lint_snapshot.py"
# The gate and the Python modules it runs from next to itself; a fixture repository needs all of them.
GATE_FILES = ("check_markdown_lint.sh", "markdown_lint_snapshot.py", "markdown_lint_config.py")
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


def clean_git_env() -> dict[str, str]:
    """Environment without inherited GIT_* overrides so fixture setup and the gate share one index."""
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}



def git(repo: Path, *args: str) -> None:
    """Run a Git command in the fixture repository, failing the test on a non-zero status."""
    subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, env=clean_git_env(),
    )



def literal(name: str) -> str:
    """A Git pathspec that names ``name`` exactly (a leading ':' or a glob character is not magic)."""
    return f":(literal){name}"



def install_gate(repo: Path) -> None:
    """Copy the gate script and the Python modules it runs next to it into ``repo/scripts/git``."""
    for name in GATE_FILES:
        shutil.copy(ROOT / "scripts/git" / name, repo / "scripts/git" / name)


def put(repo: Path, name: str, text: str) -> None:
    """Write one fixture file; skip the test if Windows cannot hold a file with that name."""
    if os.name == "nt" and re.search(r'[<>:"|?*\\\x00-\x1f]', name):
        pytest.skip(f"Windows cannot create a file named {name!a}")
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def link(path: Path, target: str) -> None:
    """Create a symlink; skip the test if this Windows account may not create one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.symlink_to(target)
    except OSError as error:
        if getattr(error, "winerror", None) == 1314:  # ERROR_PRIVILEGE_NOT_HELD
            pytest.skip("this Windows account may not create symlinks")
        raise


def stage(tmp_path: Path, files: dict[str, str]) -> Path:
    """Create a repository with the gate script and a CI-like config, and stage ``files``."""
    repo = tmp_path / "repo"
    (repo / "scripts/git").mkdir(parents=True)
    install_gate(repo)
    (repo / ".markdownlint-cli2.jsonc").write_text('{"config":{"default":true}}\n', encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    git(repo, "add", ".markdownlint-cli2.jsonc")
    git(repo, "commit", "-qm", "base")
    for name, text in files.items():
        put(repo, name, text)
        git(repo, "add", "--", literal(name))
    return repo


def gate(
    repo: Path, linter: Path, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the gate in ``repo`` with the real linter first on PATH; stderr carries its output."""
    env = {**clean_git_env(), "PATH": f"{linter}:{os.environ['PATH']}", **(extra_env or {})}
    return subprocess.run(
        ["bash", "scripts/git/check_markdown_lint.sh"], cwd=repo, env=env,
        capture_output=True, text=True, timeout=240, check=False,
    )


def linted_count(result: subprocess.CompletedProcess[str]) -> int:
    """The number of files the linter says it processed (0 when it printed no such line)."""
    found = re.search(r"^Linting: (\d+) file", result.stderr, re.MULTILINE)
    return int(found.group(1)) if found else 0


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
    install_gate(repo)
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    files = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n'} if base is None else base
    for name, text in files.items():
        put(repo, name, text)
        git(repo, "add", "--", name)
    git(repo, "commit", "-qm", "base", "--allow-empty")
    for name, text in (staged or {}).items():
        put(repo, name, text)
        git(repo, "add", "--", literal(name))
    for name, target in (links or {}).items():
        link(repo / name, target)
        git(repo, "add", "--", name)
    for name in remove:
        git(repo, "rm", "-q", "--", name)
    for name, text in (worktree or {}).items():
        put(repo, name, text)
    return repo


@pytest.fixture()
def lying(tmp_path: Path, linter: Path) -> object:
    """Factory for a linter that runs the real one, then rewrites its stdout with a line filter."""
    def make(filter_command: str) -> Path:
        """Write a lying linter shim that pipes the real linter through FILTER_COMMAND; return its directory."""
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

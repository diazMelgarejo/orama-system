"""Hygiene script CLI run on this repo, identity-check script/enforcement and the
``find_bash`` test helper."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from repo_hygiene_testlib import ROOT, find_bash, load_repo_hygiene


def test_repo_hygiene_script_runs_clean() -> None:
    """Running the hygiene script on this repository exits 0."""
    result = subprocess.run(
        [sys.executable, "scripts/review/repo_hygiene.py", "."],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_identity_check_script_is_shell_valid() -> None:
    """scripts/git/check_identity.sh passes ``bash -n`` syntax checking."""
    subprocess.check_call([find_bash(), "-n", "scripts/git/check_identity.sh"], cwd=ROOT)


def test_identity_enforcement_is_scoped_to_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Identity enforcement applies only to Cursor agents; humans/Codex/Claude
    pass through. Mirrors is_cursor_agent() in scripts/git/check_identity.sh."""
    repo_hygiene = load_repo_hygiene()
    for var in ("CURSOR_AGENT", "CURSOR_TRACE_ID", "CURSOR_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)

    bad = ("Random Person", "random@gmail.com")
    # Non-Cursor environment: not detected as Cursor -> identity not enforced.
    assert repo_hygiene.is_cursor_environment(*bad) is False
    # Any Cursor env var present -> detected -> identity enforced.
    monkeypatch.setenv("CURSOR_AGENT", "1")
    assert repo_hygiene.is_cursor_environment(*bad) is True
    monkeypatch.delenv("CURSOR_AGENT", raising=False)
    # Cursor-flavored identity is a positive signal even without env vars.
    assert repo_hygiene.is_cursor_environment("Cursor Agent", "cursoragent@cursor.com") is True


# ── find_bash (new helper in test_repo_hygiene.py) ───────────────────────────

def test_find_bash_returns_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """find_bash() must return a path to an existing file.

    Uses monkeypatching so the outcome is deterministic regardless of what
    binaries happen to be installed on the executing machine -- avoiding
    cross-runner flakiness (e.g. Windows runners without Git Bash on PATH).
    """
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", str(fake_bash))
    bash = find_bash()
    assert Path(bash).is_file(), f"find_bash() returned non-existent path: {bash}"


def test_find_bash_prefers_hermes_git_bash_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When HERMES_GIT_BASH_PATH points at a real file, find_bash() returns it."""
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", str(fake_bash))
    assert find_bash() == str(fake_bash)


def test_find_bash_ignores_nonexistent_hermes_git_bash_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """HERMES_GIT_BASH_PATH pointing at a missing file must be skipped.

    Monkeypatches shutil.which so the fallback returns a deterministic
    result instead of depending on machine-installed binaries.
    """
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", "/no/such/bash.exe")
    # Inject a fake which()-found bash so the result is machine-independent.
    fake_bash = tmp_path / "bash_from_which"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake_bash) if name == "bash" else None)
    result = find_bash()
    assert result == str(fake_bash)


def test_find_bash_falls_back_without_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without HERMES_GIT_BASH_PATH, find_bash() falls back to shutil.which.

    Monkeypatches shutil.which to a deterministic fake so the test passes
    on any runner (including Windows without Git Bash installed).
    """
    monkeypatch.delenv("HERMES_GIT_BASH_PATH", raising=False)
    fake_bash = tmp_path / "bash_fallback"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake_bash) if name == "bash" else None)
    result = find_bash()
    assert result == str(fake_bash)

"""Tests for scripts/git/scan-tracked-banned-tokens.sh."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/git/scan-tracked-banned-tokens.sh"
LIB = ROOT / "scripts/git/banned_attribution_lib.sh"

pytestmark = pytest.mark.unit


def _symlink_or_skip(link: Path, target: Path) -> None:
    """Create ``link`` -> ``target`` or skip when symlinks are not permitted."""
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not permitted on this platform: {exc}")


def _init_fixture_repo(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Helper for init fixture repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    scripts_git = repo / "scripts/git"
    scripts_git.mkdir(parents=True)
    shutil.copy2(SCRIPT, scripts_git / SCRIPT.name)
    shutil.copy2(LIB, scripts_git / LIB.name)
    patterns = tmp_path / "patterns"
    isolated_home = tmp_path / "home"
    isolated_home.mkdir()
    return repo, patterns, isolated_home


def _run_scan(
    repo: Path, patterns: Path, isolated_home: Path, path_dirs: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    # Build a minimal, explicit environment rather than os.environ.copy() +
    # one override. banned_patterns_file() falls back through
    # $OPENCLAW_ATTRIBUTION_PATTERNS to $HOME/.cursor/openclaw/... to
    # $REPO_ROOT/.cursor/private/... -- inheriting the real ambient
    # environment (a developer's or CI runner's actual $HOME, PATH additions
    # from other tools, etc.) means this test's result can depend on
    # whatever happens to exist on the machine running it, not just on the
    # fixture it explicitly sets up. Pin PATH and HOME to known values and
    # set only the one variable the test cares about.
    """Helper for run scan."""
    path = os.pathsep.join(path_dirs) if path_dirs is not None else os.environ.get("PATH", "/usr/bin:/bin")
    env = {
        "PATH": path,
        "HOME": str(isolated_home),
        "OPENCLAW_ATTRIBUTION_PATTERNS": str(patterns),
    }
    return subprocess.run(
        ["bash", "scripts/git/scan-tracked-banned-tokens.sh"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def test_key_name_collision_is_line_scoped_for_internal_bootstrap_files(tmp_path: Path) -> None:
    """Verify key name collision is line scoped for internal bootstrap files."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("forbidden_attribution\n", encoding="utf-8")
    target = repo / "scripts/cursor/seed-banned-attribution-patterns.sh"
    target.parent.mkdir(parents=True)
    target.write_text(
        'list_private_literal_values "$ORAMA_ROOT" forbidden_attribution\n',
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "add", "scripts/cursor/seed-banned-attribution-patterns.sh"],
        cwd=repo,
        check=True,
    )

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 0, result.stderr


def test_key_name_collision_rejects_non_key_name_occurrence(tmp_path: Path) -> None:
    """Verify key name collision rejects non key name occurrence."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("forbidden_attribution\n", encoding="utf-8")
    target = repo / "scripts/cursor/seed-banned-attribution-patterns.sh"
    target.parent.mkdir(parents=True)
    target.write_text("echo forbidden_attribution\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "scripts/cursor/seed-banned-attribution-patterns.sh"],
        cwd=repo,
        check=True,
    )

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1, (
        f"rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "scripts/cursor/seed-banned-attribution-patterns.sh" in result.stderr


def test_internal_bootstrap_files_still_fail_on_other_banned_values(tmp_path: Path) -> None:
    """Verify internal bootstrap files still fail on other banned values."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("real-banned-value\n", encoding="utf-8")
    target = repo / "scripts/cursor/seed-banned-attribution-patterns.sh"
    target.parent.mkdir(parents=True)
    target.write_text("echo real-banned-value\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "scripts/cursor/seed-banned-attribution-patterns.sh"],
        cwd=repo,
        check=True,
    )

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1, (
        f"rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "scripts/cursor/seed-banned-attribution-patterns.sh" in result.stderr


def test_scans_names_git_quotes_and_names_no_clean_file(tmp_path: Path) -> None:
    """A non-ASCII or dash-led name is scanned; only files holding the token are reported."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("real-banned-value\n", encoding="utf-8")
    hits = ["café notes.md", "-dash.md", "binary.bin"]
    for name in hits:
        (repo / name).write_bytes(b"\0real-banned-value\n" if name.endswith(".bin") else b"real-banned-value\n")
    for number in range(40):
        (repo / f"clean-{number}.md").write_text("nothing here\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A", "--", *hits, "clean-*.md"], cwd=repo, check=True)

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1, result.stderr
    reported = [line.rsplit(": ", 1)[1] for line in result.stderr.splitlines() if "banned token" in line]
    assert sorted(reported) == sorted(hits)


@pytest.mark.parametrize("tool,status", [("xargs", 127), ("xargs", 1), ("rg", 2)])
def test_an_unfinished_search_is_never_reported_as_clean(tmp_path: Path, tool: str, status: int) -> None:
    """A batch runner or a search that fails leaves files unchecked, so the scan must fail too."""
    if shutil.which("rg") is None:
        pytest.skip("ripgrep is not installed on this machine")
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("real-banned-value\n", encoding="utf-8")
    (repo / "notes.md").write_text("real-banned-value\n", encoding="utf-8")
    subprocess.run(["git", "add", "notes.md"], cwd=repo, check=True)
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / tool).write_text(f"#!/bin/sh\nexit {status}\n", encoding="utf-8", newline="\n")
    (broken / tool).chmod(0o755)

    result = _run_scan(repo, patterns, home, path_dirs=[str(broken), os.environ["PATH"]])

    assert result.returncode == 1, result.stdout
    assert "did not finish" in result.stderr and "OK:" not in result.stdout


@pytest.mark.parametrize("missing", ["rg", "xargs"])
def test_fails_loudly_when_a_search_tool_is_missing(tmp_path: Path, missing: str) -> None:
    # Regression test for the actual bug this file's diagnostic instrumentation
    # uncovered: `rg ... 2>/dev/null || true` inside the scan loop means a
    # missing `rg` binary produces zero hits, not an error -- the scanner then
    # reports "OK: no banned tokens" even though it never actually scanned
    # anything. This silently passed on GitHub Actions runners lacking
    # ripgrep, on both this test suite and the production git-hygiene CI gate.
    # A missing dependency must fail loudly, never masquerade as "clean".
    """Verify fails loudly when ripgrep, or the xargs that runs it, is missing."""
    git_bin = shutil.which("git")
    bash_bin = shutil.which("bash")
    tr_bin = shutil.which("tr")
    if git_bin is None or bash_bin is None or tr_bin is None:
        pytest.skip("git, bash, or tr is not installed on this machine")
    present = {"rg": "xargs", "xargs": "rg"}[missing]
    present_bin = shutil.which(present)
    if present_bin is None or shutil.which(missing) is None:
        pytest.skip("ripgrep or xargs is not installed on this machine; nothing to omit from PATH")

    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("real-banned-value\n", encoding="utf-8")
    target = repo / "scripts/cursor/seed-banned-attribution-patterns.sh"
    target.parent.mkdir(parents=True)
    target.write_text("echo real-banned-value\n", encoding="utf-8")
    subprocess.run(
        [git_bin, "add", "scripts/cursor/seed-banned-attribution-patterns.sh"],
        cwd=repo,
        check=True,
    )

    # An isolated tool directory containing symlinks to only the resolved
    # executables the scanner genuinely needs, with the *missing* one
    # deliberately absent -- rather than removing rg's PATH directory
    # wholesale, which could also remove bash/git/tr if they happen to share
    # it and make the scan fail to even start, never reaching the
    # missing-rg diagnostic this test exists to check for.
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    for name, resolved in (("bash", bash_bin), ("git", git_bin), ("tr", tr_bin), (present, present_bin)):
        _symlink_or_skip(tool_dir / name, Path(resolved))

    result = _run_scan(repo, patterns, home, path_dirs=[str(tool_dir)])

    assert result.returncode != 0, (
        f"rc={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert f"'{missing}'" in result.stderr
    assert "OK: no banned tokens" not in result.stdout


def _index_link(repo: Path, name: str, target: str) -> None:
    """Track ``name`` as a symbolic link in the index; this needs no right to create one."""
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"], cwd=repo, input=target.encode(), capture_output=True, check=True
    ).stdout.decode().strip()
    subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"120000,{blob},{name}"], cwd=repo, check=True)


def test_scans_the_target_text_of_a_symbolic_link(tmp_path: Path) -> None:
    """The text is tracked content, also where the link points at a folder or at nothing."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("other-value\nreal-banned-value\n", encoding="utf-8")
    _index_link(repo, "a clean.md", "elsewhere/x.md")
    _index_link(repo, "sub/bad link.md", "../first\nREAL-banned-value/x.md")
    _index_link(repo, "z-clean.md", "elsewhere/y.md")

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1, result.stdout
    assert result.stderr.splitlines() == ["ERROR: banned token in tracked link: sub/bad link.md"]


def test_a_link_that_cannot_be_read_is_never_reported_as_clean(tmp_path: Path) -> None:
    """A missing object leaves the text unchecked, so the scan must fail."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("real-banned-value\n", encoding="utf-8")
    entry = f"120000,{'1' * 40},gone.md"
    subprocess.run(["git", "update-index", "--add", "--cacheinfo", entry], cwd=repo, check=True)

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1 and "OK:" not in result.stdout
    assert "cannot read tracked link: gone.md" in result.stderr


@pytest.mark.parametrize("kind", ["file", "link", "unreadable link"])
def test_a_name_that_holds_a_token_is_not_printed(tmp_path: Path, kind: str) -> None:
    """The output reaches public CI logs, so a finding must not repeat the token."""
    repo, patterns, home = _init_fixture_repo(tmp_path)
    patterns.write_text("other-value\nreal-banned-value\n", encoding="utf-8")
    name = "about-Real-Banned-Value.md"
    if kind == "file":
        (repo / name).write_text("real-banned-value\n", encoding="utf-8")
        subprocess.run(["git", "add", name], cwd=repo, check=True)
    elif kind == "link":
        _index_link(repo, name, "real-banned-value/x.md")
    else:
        entry = f"120000,{'1' * 40},{name}"
        subprocess.run(["git", "update-index", "--add", "--cacheinfo", entry], cwd=repo, check=True)

    result = _run_scan(repo, patterns, home)

    assert result.returncode == 1 and "name withheld" in result.stderr
    assert "real-banned-value" not in (result.stdout + result.stderr).lower()

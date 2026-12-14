"""Tracked-file and git-internal checks: private config not tracked, generated artifacts,
git junk, stale git locks and POSIX-separator reporting of paths."""
from __future__ import annotations

import subprocess
from pathlib import Path

from repo_hygiene_testlib import ROOT, load_repo_hygiene


def test_private_generated_config_is_not_tracked() -> None:
    """Keeps the env and paths config files out of the git index."""
    tracked = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files"],
        text=True,
    ).splitlines()

    assert ".env" not in tracked
    assert ".env.local" not in tracked
    assert ".paths" not in tracked


def test_generated_artifact_patterns_are_blocked() -> None:
    """Reports tracked generated artifacts (caches, wheels, build output) but not source files."""
    repo_hygiene = load_repo_hygiene()
    errors = repo_hygiene.check_generated_artifact_tracking(
        [
            ".DS_Store",
            "bin/shared/__pycache__/state_manager.cpython-312.pyc",
            "dist/orama_system-1.1.0.0.whl",
            "DerivedData/Build/Intermediates.noindex/file",
            "Project.xcodeproj/xcuserdata/user.xcuserdatad/UserInterfaceState.xcuserstate",
            "README.md",
        ]
    )

    assert errors == [
        "generated artifact is tracked: .DS_Store",
        "generated artifact is tracked: bin/shared/__pycache__/state_manager.cpython-312.pyc",
        "generated artifact is tracked: dist/orama_system-1.1.0.0.whl",
        "generated artifact is tracked: DerivedData/Build/Intermediates.noindex/file",
        "generated artifact is tracked: Project.xcodeproj/xcuserdata/user.xcuserdatad/UserInterfaceState.xcuserstate",
    ]


def test_git_internal_junk_is_blocked(tmp_path: Path) -> None:
    """Reports a macOS metadata file inside the git refs directory."""
    repo_hygiene = load_repo_hygiene()
    refs_dir = tmp_path / ".git" / "refs" / "heads"
    refs_dir.mkdir(parents=True)
    (refs_dir / ".DS_Store").write_text("", encoding="utf-8")

    assert repo_hygiene.check_git_internal_junk(tmp_path) == [
        "macOS metadata file inside git refs: .git/refs/heads/.DS_Store"
    ]


def _age_lock_file(path: Path, seconds_old: float) -> None:
    """Set the modification time of ``path`` to ``seconds_old`` seconds in the past."""
    import os
    import time

    old = time.time() - seconds_old
    os.utime(path, (old, old))


def test_scan_stale_git_locks_detects_lock_files(tmp_path: Path) -> None:
    """Reports abandoned lock files older than the stale-age threshold."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "index.lock").write_text("", encoding="utf-8")
    (git_dir / "refs" / "heads" / "main.lock").write_text("", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    # Genuinely abandoned: older than the age threshold, not an in-flight op.
    _age_lock_file(git_dir / "index.lock", repo_hygiene.STALE_LOCK_AGE_SECONDS + 60)
    _age_lock_file(
        git_dir / "refs" / "heads" / "main.lock",
        repo_hygiene.STALE_LOCK_AGE_SECONDS + 60,
    )

    errors = repo_hygiene.scan_stale_git_locks(tmp_path)

    assert len(errors) == 2
    joined = "\n".join(errors)
    assert ".git/index.lock" in joined
    assert ".git/refs/heads/main.lock" in joined
    for err in errors:
        assert "stale lock file" in err
        assert "find .git -name '*.lock' -delete" in err


def test_scan_stale_git_locks_clean_repo_returns_empty(tmp_path: Path) -> None:
    """Reports nothing for a repo without lock files."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git" / "refs" / "heads"
    git_dir.mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    assert repo_hygiene.scan_stale_git_locks(tmp_path) == []


def test_scan_stale_git_locks_ignores_fresh_in_flight_lock(tmp_path: Path) -> None:
    """Regression (2026-10-18): a lock from the CURRENT git operation (e.g. the
    index.lock held during this very pre-commit hook run) must not be flagged.
    Reproduced identically across three separate real commit attempts, each
    with a fresh PID in the lock's own filename, before this fix."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "index.lock").write_text("", encoding="utf-8")
    (git_dir / "next-index-12345.lock").write_text("", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    assert repo_hygiene.scan_stale_git_locks(tmp_path) == []


# ── repo_relative (new helper in repo_hygiene.py) ────────────────────────────

def test_repo_relative_returns_posix_string(tmp_path: Path) -> None:
    """repo_relative returns a forward-slash path for a nested file."""
    repo_hygiene = load_repo_hygiene()
    nested = tmp_path / "some" / "nested" / "file.txt"
    result = repo_hygiene.repo_relative(nested, tmp_path)
    assert result == "some/nested/file.txt"
    assert "\\" not in result


def test_repo_relative_direct_child(tmp_path: Path) -> None:
    """repo_relative returns just the file name for a direct child."""
    repo_hygiene = load_repo_hygiene()
    child = tmp_path / "file.txt"
    assert repo_hygiene.repo_relative(child, tmp_path) == "file.txt"


def test_repo_relative_deep_git_path(tmp_path: Path) -> None:
    """repo_relative keeps a space-numbered ref path inside the git directory, forward slashes."""
    repo_hygiene = load_repo_hygiene()
    ref = tmp_path / ".git" / "refs" / "heads" / "main 2"
    result = repo_hygiene.repo_relative(ref, tmp_path)
    assert result == ".git/refs/heads/main 2"
    assert "\\" not in result


def test_scan_stale_git_locks_paths_use_posix_separators(tmp_path: Path) -> None:
    """Regression: scan_stale_git_locks must emit forward-slash paths on all platforms."""
    repo_hygiene = load_repo_hygiene()
    lock_dir = tmp_path / ".git" / "refs" / "heads"
    lock_dir.mkdir(parents=True)
    (lock_dir / "feature.lock").write_text("", encoding="utf-8")
    _age_lock_file(lock_dir / "feature.lock", repo_hygiene.STALE_LOCK_AGE_SECONDS + 60)

    errors = repo_hygiene.scan_stale_git_locks(tmp_path)

    assert len(errors) == 1
    # Path component separator must be forward slash.
    assert ".git/refs/heads/feature.lock" in errors[0]
    assert "\\" not in errors[0]


def test_scan_macos_dedup_dirs_paths_use_posix_separators(tmp_path: Path) -> None:
    """Regression: scan_macos_dedup_dirs must emit forward-slash paths for the rel path."""
    repo_hygiene = load_repo_hygiene()
    sub = tmp_path / "src"
    sub.mkdir()
    (sub / "lib 2").mkdir()

    errors = repo_hygiene.scan_macos_dedup_dirs(tmp_path)

    assert len(errors) == 1
    # The rel path portion uses forward slashes (the message also contains a
    # literal '\' in the gitignore pattern hint, which is expected and acceptable).
    assert "src/lib 2" in errors[0]


def test_scan_macos_ghost_git_refs_paths_use_posix_separators(tmp_path: Path) -> None:
    """Regression: scan_macos_ghost_git_refs must emit forward-slash paths."""
    repo_hygiene = load_repo_hygiene()
    refs = tmp_path / ".git" / "refs" / "heads"
    refs.mkdir(parents=True)
    (refs / "main 2").write_text("abc123\n", encoding="utf-8")

    errors = repo_hygiene.scan_macos_ghost_git_refs(tmp_path)

    assert len(errors) == 1
    assert ".git/refs/heads/main 2" in errors[0]
    assert "\\" not in errors[0]


def test_check_git_internal_junk_paths_use_posix_separators(tmp_path: Path) -> None:
    """Regression: check_git_internal_junk must emit forward-slash paths."""
    repo_hygiene = load_repo_hygiene()
    refs_dir = tmp_path / ".git" / "refs" / "heads"
    refs_dir.mkdir(parents=True)
    (refs_dir / ".DS_Store").write_text("", encoding="utf-8")

    errors = repo_hygiene.check_git_internal_junk(tmp_path)

    assert len(errors) == 1
    assert ".git/refs/heads/.DS_Store" in errors[0]
    assert "\\" not in errors[0]

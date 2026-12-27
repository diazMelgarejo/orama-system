"""Regression tests for scripts/git/sync-attribution-guard-scripts.sh's
atomic_append_snippet() -- specifically the fix for a brace group whose
exit status only reflected the LAST command, silently missing a failed
`cat "$dest"` as long as the snippet read still succeeded afterward.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/git/sync-attribution-guard-scripts.sh"

pytestmark = pytest.mark.unit


def _symlink_or_skip(link: Path, target: Path) -> None:
    """Create ``link`` -> ``target`` or skip when symlinks are not permitted."""
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not permitted on this platform: {exc}")


def _extract_function(name: str) -> str:
    """Pull just one function's definition out of the script by brace
    matching, rather than sourcing the whole file -- the script does
    real argument validation and work at its top level (not guarded
    behind a `if [[ "$0" == "${BASH_SOURCE[0]}" ]]`-style check), so
    sourcing it directly runs the sync process itself, not just defines
    functions."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index(f"{name}() {{")
    depth = 0
    i = start
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
        i += 1
    raise AssertionError(f"could not find end of function {name}")


def _run_atomic_append_snippet(dest: Path, mode: str, snippet: Path) -> subprocess.CompletedProcess[str]:
    """Helper for run atomic append snippet."""
    func_src = _extract_function("atomic_append_snippet")
    wrapper = f'set -euo pipefail\n{func_src}\natomic_append_snippet "{dest}" "{mode}" "{snippet}"\n'
    return subprocess.run(["bash", "-c", wrapper], capture_output=True, text=True)


def _run_repo_uses_githooks(repo: Path) -> subprocess.CompletedProcess[str]:
    """Helper for run repo uses githooks."""
    func_src = _extract_function("_repo_uses_githooks")
    wrapper = f'set -euo pipefail\n{func_src}\n_repo_uses_githooks "{repo}" && echo YES || echo NO\n'
    return subprocess.run(["bash", "-c", wrapper], cwd=repo, capture_output=True, text=True)


def _init_git_repo(repo: Path) -> None:
    """Helper for init git repo."""
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)


def test_repo_uses_githooks_rejects_directory_without_effective_hookspath(tmp_path: Path) -> None:
    """Verify repo uses githooks rejects directory without effective hookspath."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / ".githooks").mkdir()

    result = _run_repo_uses_githooks(repo)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "NO"


def test_repo_uses_githooks_accepts_effective_hookspath(tmp_path: Path) -> None:
    """Verify repo uses githooks accepts effective hookspath."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / ".githooks").mkdir()
    subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=repo, check=True)

    result = _run_repo_uses_githooks(repo)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "YES"


def test_repo_uses_githooks_accepts_explicit_marker(tmp_path: Path) -> None:
    """Verify repo uses githooks accepts explicit marker."""
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    hooks = repo / ".githooks"
    hooks.mkdir()
    (hooks / ".guard-sync-opt-in").write_text("intentional\n", encoding="utf-8")

    result = _run_repo_uses_githooks(repo)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "YES"


def test_append_snippet_creates_new_dest_when_missing(tmp_path: Path) -> None:
    """Verify append snippet creates new dest when missing."""
    dest = tmp_path / "new-file.txt"
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("snippet content\n", encoding="utf-8")

    result = _run_atomic_append_snippet(dest, "0644", snippet)

    assert result.returncode == 0, result.stderr
    assert dest.is_file()
    assert "snippet content" in dest.read_text(encoding="utf-8")


def test_append_snippet_preserves_existing_dest_content(tmp_path: Path) -> None:
    """Verify append snippet preserves existing dest content."""
    dest = tmp_path / "existing.txt"
    dest.write_text("original content\n", encoding="utf-8")
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("appended content\n", encoding="utf-8")

    result = _run_atomic_append_snippet(dest, "0644", snippet)

    assert result.returncode == 0, result.stderr
    final = dest.read_text(encoding="utf-8")
    assert "original content" in final
    assert "appended content" in final


def test_append_snippet_fails_closed_on_unreadable_dest(tmp_path: Path) -> None:
    """The specific bug this fixes: a dest that exists but can't be read
    must fail loudly, not silently produce a dest missing its original
    content while still reporting success. Skipped when running as root,
    since chmod 0o000 doesn't block root's own reads -- this sandbox
    happens to run as root; CI's actual runner does not, where this test
    genuinely exercises the fix."""
    if sys.platform == "win32":
        pytest.skip("chmod 0o000 does not make a file unreadable on Windows")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("running as root -- chmod 0o000 does not block root's reads")

    dest = tmp_path / "unreadable.txt"
    dest.write_text("content that must not be lost\n", encoding="utf-8")
    dest.chmod(0o000)
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("new content\n", encoding="utf-8")

    result = _run_atomic_append_snippet(dest, "0644", snippet)

    dest.chmod(0o644)  # restore for cleanup regardless of outcome
    assert result.returncode != 0, "must fail closed, not silently truncate dest"
    assert "failed reading" in result.stderr
    assert "content that must not be lost" in dest.read_text(encoding="utf-8"), (
        "original content must survive a failed append attempt"
    )


def test_append_snippet_fails_closed_when_dest_is_a_directory(tmp_path: Path) -> None:
    """Traced end to end (not assumed) before writing this test: without
    the type guard, `[[ -f "$dest" ]]` is false for a directory, so the
    function proceeds as if dest doesn't exist -- but the final
    `mv -f "$stage" "$dest"` doesn't fail or replace an existing
    directory, it moves the staged file INTO it (POSIX mv semantics).
    The un-fixed function returned exit 0, left dest's real content
    completely untouched, and silently dumped a stray staging-temp-named
    file inside the directory -- success reported, nothing actually
    appended, garbage left behind, zero signal anything went wrong.
    Verified this exact failure mode by hand before the fix existed."""
    dest = tmp_path / "actually-a-directory"
    dest.mkdir()
    real_content = dest / "AGENTS.md"
    real_content.write_text("real content that must survive untouched\n", encoding="utf-8")
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("new content\n", encoding="utf-8")

    before = sorted(p.name for p in dest.iterdir())
    result = _run_atomic_append_snippet(dest, "0644", snippet)
    after = sorted(p.name for p in dest.iterdir())

    assert result.returncode != 0, "must fail closed, not silently report success"
    assert "not a regular file" in result.stderr
    assert dest.is_dir(), "dest must remain a directory, not be replaced or removed"
    assert real_content.read_text(encoding="utf-8") == "real content that must survive untouched\n"
    assert after == before, (
        "no stray staging file should be left inside the directory -- "
        f"before={before} after={after}"
    )


def test_append_snippet_rejects_symlink_dest(tmp_path: Path) -> None:
    """Verify append snippet rejects symlink dest."""
    external = tmp_path / "external.txt"
    external.write_text("external-only\n", encoding="utf-8")
    dest = tmp_path / "symlink-dest"
    _symlink_or_skip(dest, external)
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("snippet\n", encoding="utf-8")

    result = _run_atomic_append_snippet(dest, "0644", snippet)

    assert result.returncode != 0
    assert "not a regular file" in result.stderr
    assert dest.is_symlink()
    assert external.read_text(encoding="utf-8") == "external-only\n"


def test_append_snippet_rejects_dangling_symlink_dest(tmp_path: Path) -> None:
    """Verify append snippet rejects dangling symlink dest."""
    nowhere = tmp_path / "nowhere"
    dest = tmp_path / "dangling"
    _symlink_or_skip(dest, nowhere)
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("snippet\n", encoding="utf-8")

    result = _run_atomic_append_snippet(dest, "0644", snippet)

    assert result.returncode != 0
    assert "not a regular file" in result.stderr
    assert dest.is_symlink()
    assert dest.readlink() == nowhere


GUARD_FILE = "scripts/git/audit_engine.py"
SYNC_TOOLS = (
    "guard-sync-manifest.sh",
    "resolve_sibling_git_repo.sh",
    "check-guard-sync-divergence.sh",
    "sync-attribution-guard-scripts.sh",
)


def _commit(repo: Path, files: dict[str, bytes], message: str) -> None:
    """Write and commit ``files`` in ``repo`` with a fixed identity."""
    for rel, content in files.items():
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        if dest.suffix == ".sh":
            dest.chmod(0o755)  # the sync refuses a checker that is not executable
    identity = ["-c", "user.name=Tester", "-c", "user.email=tester@example.com"]
    subprocess.run(["git", "add", "--", *files], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", *identity, "commit", "-m", message], cwd=repo, check=True, capture_output=True)


def _repo_with_sync_tools(repo: Path, *versions: bytes, canonical: bool = False) -> None:
    """Create a checkout that can run the sync, with one commit per guard file version."""
    _init_git_repo(repo)
    tools = {f"scripts/git/{name}": (SCRIPT.parent / name).read_bytes() for name in SYNC_TOOLS}
    if canonical:
        tools["bin/orama-system/SKILL.md"] = b"marker\n"
    _commit(repo, tools, "tools")
    for number, version in enumerate(versions, 1):
        _commit(repo, {GUARD_FILE: version}, f"v{number}")


def _sync(source: Path, target: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    """Run ``source``'s own sync script on ``target``, with the source's parent as workspace."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GUARD_SYNC_", "GIT_"))}
    env.update(WORKSPACE_ROOT=str(source.parent), **extra)
    return subprocess.run(
        ["bash", str(source / "scripts/git/sync-attribution-guard-scripts.sh"), str(target)],
        cwd=source, capture_output=True, text=True, encoding="utf-8", env=env, check=False,
    )


def test_sync_refuses_a_diverged_target_outside_the_workspace(tmp_path: Path) -> None:
    """The workspace scan cannot see this target, so the target itself must be checked."""
    canon, target = tmp_path / "ws/orama-system", tmp_path / "elsewhere/downstream"
    _repo_with_sync_tools(canon, b"# v1\n", b"# v2\n", canonical=True)
    _init_git_repo(target)
    _commit(target, {GUARD_FILE: b"# local improvement\n"}, "local")

    result = _sync(canon, target)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "GUARD_SYNC_E_DIVERGENCE" in result.stderr
    assert (target / GUARD_FILE).read_bytes() == b"# local improvement\n"
    assert not (target / "scripts/git/guard-sync-manifest.sh").exists(), "nothing may be written"


def test_sync_upgrades_a_lagging_target_outside_the_workspace(tmp_path: Path) -> None:
    """A copy that canonical history already holds is still replaced."""
    canon, target = tmp_path / "ws/orama-system", tmp_path / "elsewhere/downstream"
    _repo_with_sync_tools(canon, b"# v1\n", b"# v2\n", canonical=True)
    _init_git_repo(target)
    _commit(target, {GUARD_FILE: b"# v1\n"}, "old copy")

    result = _sync(canon, target)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (target / GUARD_FILE).read_bytes() == b"# v2\n"


def test_sync_from_a_downstream_copy_never_replaces_newer_canonical_files(tmp_path: Path) -> None:
    """The check compares with the checkout that is copied from, so canonical is not exempt."""
    canon, downstream = tmp_path / "ws/orama-system", tmp_path / "ws/downstream"
    _repo_with_sync_tools(canon, b"# v1\n", b"# v2\n", canonical=True)
    _repo_with_sync_tools(downstream, b"# v1\n")

    result = _sync(downstream, canon)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "GUARD_SYNC_E_DIVERGENCE" in result.stderr
    assert (canon / GUARD_FILE).read_bytes() == b"# v2\n"


def test_dirty_target_outside_the_workspace_keeps_its_skip_status(tmp_path: Path) -> None:
    """Startup callers rely on exit 2 for uncommitted work, not on a divergence failure."""
    canon, target = tmp_path / "ws/orama-system", tmp_path / "elsewhere/downstream"
    _repo_with_sync_tools(canon, b"# v1\n", canonical=True)
    _init_git_repo(target)
    _commit(target, {GUARD_FILE: b"# v1\n"}, "copy")
    (target / GUARD_FILE).write_bytes(b"# uncommitted\n")

    result = _sync(canon, target, GUARD_SYNC_ON_DIRTY="skip")

    assert result.returncode == 2, result.stdout + result.stderr
    assert (target / GUARD_FILE).read_bytes() == b"# uncommitted\n"

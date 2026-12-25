"""Exercise the write hook against new paths and repository ignore rules."""

import json
import os
import runpy
from pathlib import Path
import subprocess
import sys

import pytest


HOOK = (
    Path(__file__).resolve().parents[1]
    / "bin/orama-system/skills/shell-hygiene/hooks/no-workstation-paths.py"
)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("target", "expected"),
    [("nested/new/config.txt", 2), ("nested/ignored/config.txt", 0), ("../scratch/config.txt", 0)],
)
def test_hook_resolves_missing_target_parents(tmp_path: Path, target: str, expected: int) -> None:
    """Use the complete destination for repository membership and ignore matching."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("/nested/ignored/\n", encoding="utf-8")
    payload = {"tool_input": {"file_path": target, "content": "/Users/" + "Example/config"}}
    result = subprocess.run(
        [sys.executable, str(HOOK)], cwd=repo, input=json.dumps(payload),
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == expected, result.stderr
    assert ("BLOCKED" in result.stderr) == (expected == 2)
    assert not (repo / "nested").exists()


@pytest.mark.unit
def test_hook_normalizes_git_root_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alias = tmp_path / "repo-alias"
    try:
        alias.symlink_to(repo, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi  # a junction aliases a directory without the symlink privilege

        _winapi.CreateJunction(str(repo), str(alias))
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    hook = runpy.run_path(str(HOOK))
    original_run = subprocess.run

    def git_with_aliased_root(*args, **kwargs):
        result = original_run(*args, **kwargs)
        if args[0][-1] == "--show-toplevel" and result.returncode == 0:
            result.stdout = str(alias) + "\n"
        return result

    monkeypatch.setattr(subprocess, "run", git_with_aliased_root)
    assert hook["repository_target"](str(alias / "nested" / "config.txt")) == (
        str(repo.resolve()), "nested/config.txt"
    )


def _run_bytes(payload: bytes, where: Path) -> subprocess.CompletedProcess[bytes]:
    """Run the hook on raw stdin under a legacy locale."""
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
    return subprocess.run([sys.executable, str(HOOK)], cwd=where, input=payload, capture_output=True, env=env)


@pytest.mark.unit
def test_hook_reads_utf8_under_a_legacy_locale(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    content = "\u008f /Users/" + "Example/config"
    payload = json.dumps({"tool_input": {"file_path": "config.txt", "content": content}}, ensure_ascii=False)
    result = _run_bytes(payload.encode("utf-8"), tmp_path)
    assert result.returncode == 2, result.stderr


@pytest.mark.unit
def test_hook_warns_but_does_not_block_on_unreadable_input(tmp_path: Path) -> None:
    result = _run_bytes(b"not json", tmp_path)
    assert result.returncode == 1
    assert b"did not check this write" in result.stderr

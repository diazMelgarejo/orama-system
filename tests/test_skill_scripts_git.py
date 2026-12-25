"""Failure paths of scripts that skills tell agents to run: they must not report success."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from installer_testlib import BASH

ROOT = Path(__file__).resolve().parents[1]
SCAN = ROOT / "scripts/git/reanchor_scan.sh"
CRG = ROOT / "bin/orama-system/skills/code-review/scripts/crg-embed-mode"


def _bash(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a script in the Bash the tests use, adding its own tools to PATH."""
    if not Path(BASH).is_file():
        pytest.skip("Bash is unavailable")
    full = dict(os.environ if env is None else env)
    if os.name == "nt":
        full["PATH"] = os.pathsep.join([full.get("PATH", ""), str(Path(BASH).parent)])
    return subprocess.run([BASH, *args], capture_output=True, text=True, env=full, timeout=60)


def test_reanchor_scan_fails_on_an_unresolvable_reference(tmp_path: Path) -> None:
    """A reference that does not resolve means nothing was scanned."""
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(remote)], check=True)
    result = _bash([SCAN.as_posix(), repo.as_posix(), "origin/absent", "heads"])
    assert result.returncode == 3, result.stdout + result.stderr
    assert "no origin/absent" in result.stdout


def test_crg_embed_mode_fails_when_the_config_cannot_be_rewritten(tmp_path: Path) -> None:
    """A jq failure must not print the success line or leave a temporary file."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    jq = stubs / "jq"  # -e is the existence probe; every rewrite fails
    jq.write_bytes(b'#!/usr/bin/env bash\n[ "$1" = "-e" ] && exit 0\nexit 4\n')
    jq.chmod(0o755)
    config = tmp_path / ".mcp.json"
    config.write_text("not json", encoding="utf-8")
    (tmp_path / ".git").mkdir()  # pins the repository root, so no real checkout is read or written
    env = {**os.environ, "PATH": os.pathsep.join([str(stubs), os.environ.get("PATH", "")]),
           "HOME": str(tmp_path), "OPENCLAW_MCP_JSON": config.as_posix(), "ORAMA_REPO_ROOT": tmp_path.as_posix()}
    result = _bash([CRG.as_posix(), "local"], env)
    assert result.returncode != 0, result.stdout
    assert "CRG embedding: local mode" not in result.stdout
    assert config.read_text(encoding="utf-8") == "not json"
    assert not (tmp_path / ".mcp.json.crg-embed.tmp").exists()


@pytest.mark.parametrize("start", ["/", "C:/no/such/checkout"], ids=["posix", "windows-drive"])
def test_repo_root_search_ends_outside_a_checkout(start: str) -> None:
    """dirname of a drive path never reaches "/", so the search must also stop when it stalls."""
    env = {k: v for k, v in os.environ.items() if k not in {"ORAMA_REPO_ROOT", "ORAMA_INSTALL_DIR"}}
    lib = ROOT / "bin/orama-system/scripts/lib/openclaw-env.sh"
    result = _bash(["-c", 'source "$1"; cd /; PWD="$2"; orama_git_root', "_", lib.as_posix(), start], env)
    assert result.returncode == 1, result.stdout + result.stderr


def test_local_env_root_search_ends_outside_a_checkout(tmp_path: Path) -> None:
    """The same stalled search in a copy of load-local.sh that has no checkout above it."""
    copy = tmp_path / "scripts" / "env" / "load-local.sh"
    copy.parent.mkdir(parents=True)
    copy.write_bytes((ROOT / "scripts/env/load-local.sh").read_bytes())
    env = {**{k: v for k, v in os.environ.items() if k != "REPO_ROOT"}, "HOME": tmp_path.as_posix()}
    script = 'pwd() { if [ "$PWD" = / ]; then echo C:/no/such; else builtin pwd; fi; }; cd /; source "$1"; echo "root=[$REPO_ROOT]"'
    result = _bash(["-c", script, "_", copy.as_posix()], env)
    assert "root=[]" in result.stdout, result.stdout + result.stderr

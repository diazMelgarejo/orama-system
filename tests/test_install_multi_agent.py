"""scripts/install-multi-agent.sh, run for real against a temporary HOME."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from installer_testlib import BASH, shell_path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/install-multi-agent.sh"
ROLES = ("orchestrator", "context", "architect", "refiner", "executor", "verifier", "crystallizer")
INSTALLED = sorted(
    "ultrathink-orchestrator.md" if r == "orchestrator" else f"ultrathink-{r}-agent.md" for r in ROLES
)


def _run(script: Path, home: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=shell_path(home), USERPROFILE=str(home))
    return subprocess.run(
        [BASH, script.as_posix()], cwd=cwd, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False, stdin=subprocess.DEVNULL,
    )


@pytest.fixture(scope="module")
def twice(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    """Two runs of the real script, with a user file added between them."""
    tmp = tmp_path_factory.mktemp("multi-agent")
    home = tmp / "home"
    (home / ".openclaw").mkdir(parents=True)
    first = _run(SCRIPT, home, tmp)
    assert first.returncode == 0, first.stdout + first.stderr
    network = home / ".openclaw/agents/ultrathink-network"
    (network / "agents/mine.md").write_text("mine\n", encoding="utf-8")
    (network / "agents/README.md").write_text("stale\n", encoding="utf-8")
    second = _run(SCRIPT, home, tmp)
    assert second.returncode == 0, second.stdout + second.stderr
    return home, second.stdout


def test_global_agents_keep_their_installed_names(twice: tuple[Path, str]) -> None:
    home, _ = twice
    assert sorted(p.name for p in (home / ".claude/agents").iterdir()) == INSTALLED


def test_a_second_run_updates_in_place(twice: tuple[Path, str]) -> None:
    home, _ = twice
    network = home / ".openclaw/agents/ultrathink-network"
    assert not (network / "bin").exists()
    assert (network / "agents/mine.md").read_text(encoding="utf-8") == "mine\n"
    assert (network / "agents/README.md").read_bytes() == (ROOT / "bin/agents/README.md").read_bytes()


def test_listing_names_the_committed_agent_files(twice: tuple[Path, str]) -> None:
    _, out = twice
    listed = out.split("Files present:", 1)[1].split("✓", 1)[0]
    committed = sorted(p.name for p in (ROOT / ".claude/agents").glob("orama-*.md"))
    assert committed
    assert sorted(line.strip() for line in listed.splitlines() if line.strip().endswith(".md")) == committed


def test_every_printed_repo_path_exists(twice: tuple[Path, str]) -> None:
    _, out = twice
    assert not re.search(r"(?<!~/)\.claude/agents/ultrathink", out)
    paths = re.findall(r"bin/mcp_servers/\w+\.py", out)
    assert paths
    assert all((ROOT / path).is_file() for path in paths)


def test_the_printed_mcp_server_starts_as_a_script(twice: tuple[Path, str], tmp_path: Path) -> None:
    _, out = twice
    (path,) = set(re.findall(r"bin/mcp_servers/\w+\.py", out))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    done = subprocess.run(
        [sys.executable, str(ROOT / path)], cwd=tmp_path, env=env, capture_output=True,
        stdin=subprocess.DEVNULL, timeout=60, check=False,
    )
    assert done.returncode == 0, done.stderr


@pytest.fixture
def fake_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copyfile(SCRIPT, repo / "scripts" / SCRIPT.name)
    for role in ROLES:
        (repo / "bin/agents" / role).mkdir(parents=True)
        (repo / "bin/agents" / role / "agent.md").write_text(role, encoding="utf-8")
    (tmp_path / "home/.openclaw").mkdir(parents=True)
    return repo


def test_no_committed_agents_is_said_plainly(fake_repo: Path, tmp_path: Path) -> None:
    done = _run(fake_repo / "scripts" / SCRIPT.name, tmp_path / "home", tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "orama-*.md\n" not in done.stdout
    assert "none found" in done.stdout


def test_a_second_run_copes_with_symlinks_in_bin(fake_repo: Path, tmp_path: Path) -> None:
    try:
        os.symlink("context", fake_repo / "bin/agents/alias", target_is_directory=True)
        os.symlink("../context/agent.md", fake_repo / "bin/agents/architect/link.md")
    except OSError:
        pytest.skip("symlinks are not available on this host")
    for _ in range(2):
        done = _run(fake_repo / "scripts" / SCRIPT.name, tmp_path / "home", tmp_path)
        assert done.returncode == 0, done.stdout + done.stderr
    network = tmp_path / "home/.openclaw/agents/ultrathink-network"
    assert not (network / "agents/context/context").exists()

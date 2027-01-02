"""install.sh's opt-in flags, run against stub sub-installers and a temporary HOME."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from installer_testlib import BASH, shell_path, write_exec

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = {
    "--multi-agent": "scripts/install-multi-agent.sh",
    "--mcp-stack": "bin/orama-system/scripts/install-mcp-stack.sh",
    "--openclaw": "scripts/install-openclaw-skills.sh",
    "--skills": "scripts/install-skills.sh",
}


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "bin/orama-system/templates").mkdir(parents=True)
    (repo / "bin/orama-system/SKILL.md").write_text("stub\n", encoding="utf-8")
    (repo / "bin/orama-system/templates/task-plan.md").write_text("stub\n", encoding="utf-8")
    shutil.copyfile(ROOT / "install.sh", repo / "install.sh")
    for flag, rel in SCRIPTS.items():
        write_exec(repo / rel, f'#!/usr/bin/env bash\necho "{flag} $#" >> "$RUN_LOG"\npwd -P >> "$CWD_LOG"\nexit "${{STUB_EXIT:-0}}"\n')
    (tmp_path / "home").mkdir()
    return repo


def _env(tmp: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PERPETUA_", "OPENCLAW_", "ORAMA_"))}
    home = shell_path(tmp / "home")
    env.update(HOME=home, USERPROFILE=str(tmp / "home"), OPENCLAW_HOME=home + "/none",
               ORAMA_SKIP_HERMES_SYNC="1", RUN_LOG=shell_path(tmp / "run.log"),
               CWD_LOG=shell_path(tmp / "cwd.log"), **extra)
    return env


def _install(repo: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    tmp = repo.parent
    return subprocess.run(
        [BASH, (repo / "install.sh").as_posix(), *args], cwd=tmp, env=_env(tmp, **extra),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        stdin=subprocess.DEVNULL,
    )


def _runs(repo: Path) -> list[str]:
    log = repo.parent / "run.log"
    return log.read_text(encoding="utf-8").split("\n")[:-1] if log.exists() else []


def test_no_flags_runs_no_sub_installer(checkout: Path) -> None:
    done = _install(checkout)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _runs(checkout) == []
    assert (checkout.parent / "home/.claude/skills/orama-system/SKILL.md").is_file()


@pytest.mark.parametrize("flag", SCRIPTS)
def test_each_flag_runs_its_script_once(checkout: Path, flag: str) -> None:
    done = _install(checkout, flag, flag)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _runs(checkout) == [f"{flag} 0"]


def test_sub_installers_run_from_the_checkout(checkout: Path) -> None:
    """The Cursor sync finds its repository from the working directory."""
    done = _install(checkout, "--mcp-stack")
    assert done.returncode == 0, done.stdout + done.stderr
    (cwd,) = (checkout.parent / "cwd.log").read_text(encoding="utf-8").split("\n")[:-1]
    assert cwd.rsplit("/", 1)[-1] == checkout.name


def test_all_flags_together(checkout: Path) -> None:
    done = _install(checkout, *reversed(list(SCRIPTS)))
    assert done.returncode == 0, done.stdout + done.stderr
    assert _runs(checkout) == [f"{flag} 0" for flag in SCRIPTS]


@pytest.mark.parametrize("flag", SCRIPTS)
def test_a_failing_sub_installer_fails_the_install(checkout: Path, flag: str) -> None:
    done = _install(checkout, flag, STUB_EXIT="7")
    assert done.returncode != 0
    assert SCRIPTS[flag] in done.stdout + done.stderr


def test_a_flag_whose_script_is_missing_stops_before_installing(checkout: Path) -> None:
    (checkout / SCRIPTS["--skills"]).unlink()
    done = _install(checkout, "--skills")
    assert done.returncode != 0
    assert "local checkout" in done.stderr
    assert not (checkout.parent / "home/.claude").exists()


def test_a_piped_install_refuses_the_flags_even_inside_a_checkout(checkout: Path) -> None:
    """Piped from curl there is no script file, so the current folder must not be trusted."""
    with (checkout / "install.sh").open("rb") as script:
        done = subprocess.run(
            [BASH, "-s", "--", "--skills"], stdin=script, cwd=checkout, env=_env(checkout.parent),
            capture_output=True, check=False,
        )
    assert done.returncode != 0
    assert b"local checkout" in done.stderr
    assert _runs(checkout) == []
    assert not (checkout.parent / "home/.claude").exists()


def test_help_names_the_flags_and_the_mcp_script(checkout: Path) -> None:
    done = _install(checkout, "--help")
    assert done.returncode == 0
    for flag in SCRIPTS:
        assert flag in done.stdout
    assert SCRIPTS["--mcp-stack"] in done.stdout
    assert "symlink" in done.stdout
    assert ".cursor/mcp.json" in done.stdout


def test_an_unknown_flag_is_still_ignored(checkout: Path) -> None:
    done = _install(checkout, "--no-such-flag")
    assert done.returncode == 0, done.stdout + done.stderr
    assert _runs(checkout) == []

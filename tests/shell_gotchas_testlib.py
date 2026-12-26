"""Shared fixtures and helpers for shell-gotchas hook tests."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from installer_testlib import BASH

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "bin/orama-system/skills/shell-hygiene/hooks"
GOTCHAS = HOOKS / "shell-gotchas.py"

_spec = importlib.util.spec_from_file_location("shell_gotchas", GOTCHAS)
assert _spec is not None and _spec.loader is not None
sg = importlib.util.module_from_spec(_spec)
sys.modules["shell_gotchas"] = sg
_spec.loader.exec_module(sg)

@pytest.fixture
def cwd(tmp_path: Path) -> str:
    """A scratch working directory holding one file, for the glob rule."""
    (tmp_path / "exists.txt").write_text("x", encoding="utf-8")
    return str(tmp_path)


def _ids(command: str, where: str) -> set[str]:
    """Return the ids of the rules that fire for COMMAND run in WHERE."""
    return {rule.id for rule in sg.evaluate(command, where)}


def _clean_env() -> dict[str, str]:
    """The inherited environment minus the hook's own controls, so a developer's exports cannot change a test."""
    return {k: v for k, v in os.environ.items() if k not in {"SHELL_GOTCHAS_MODE", "SHELL_GOTCHAS_LOG"}}


def _hook(command: str, where: str, **env: str) -> subprocess.CompletedProcess[str]:
    """Run the hook as Claude Code would, with a Bash tool payload on stdin."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": where})
    full_env = {**_clean_env(), "SHELL_GOTCHAS_LOG": os.devnull, **env}
    return subprocess.run([sys.executable, str(GOTCHAS)], input=payload, capture_output=True, text=True, env=full_env)

def run_bash_control(script: str, where: str | Path) -> subprocess.CompletedProcess[str]:
    """Run a fixed shell test in the Bash the guard checks, without inherited startup configuration."""
    if not Path(BASH).is_file():
        pytest.skip("Bash is unavailable")
    blocked = {"BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS"}
    env = {k: v for k, v in os.environ.items() if k not in blocked and not k.startswith("BASH_FUNC_")}
    if os.name == "nt":  # usr/bin/bash.exe, unlike the bin/ wrapper, does not add its own tools to PATH
        env["PATH"] = os.pathsep.join([str(Path(BASH).parent), env.get("PATH", "")])
    args = [BASH, "--noprofile", "--norc", "-c", script]
    with subprocess.Popen(args, cwd=where, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as shell:
        try:
            out, err = shell.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            # Windows kills only bash; a grandchild then holds the pipes open and the wait never ends.
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(shell.pid)], capture_output=True, check=False)
            shell.kill()
            raise
    return subprocess.CompletedProcess(args, shell.returncode, out, err)

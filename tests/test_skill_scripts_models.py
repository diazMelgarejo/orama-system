#!/usr/bin/env python3
"""Behaviour tests for skill scripts and runnable card snippets. No network: curl is a stub."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.installer_testlib import BASH, shell_path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "bin" / "orama-system" / "skills"
SCRIPT = SKILLS / "openrouter-fallback" / "setup-openrouter.sh"
KEY = "sk-or-v1-" + "syntheticvalue0000"
GOOD = '{"choices":[{"message":{"content":"pong"}}]}'


def _stub(directory: Path, name: str, body: str) -> None:
    """Write an executable shell stub with LF line endings."""
    path = directory / name
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _run(
    tmp_path: Path, reply: str, *args: str, model: str = "openai/gpt-4o"
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the script with a stored synthetic key, a stub curl and a broken `timeout`."""
    home = tmp_path / "home"
    secrets = home / ".openclaw" / "secrets"
    secrets.mkdir(parents=True)
    (secrets / "openrouter-api-key").write_text(KEY + "\n", encoding="utf-8", newline="\n")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    (tmp_path / "reply.json").write_text(reply, encoding="utf-8")
    calls = tmp_path / "curl.calls"
    _stub(stubs, "curl", f"echo called >> '{shell_path(calls)}'\ncat '{shell_path(tmp_path / 'reply.json')}'\n")
    # Stock macOS has no `timeout`; a stub that fails like a missing command stands in for that.
    _stub(stubs, "timeout", "exit 127\n")
    env = dict(os.environ, HOME=shell_path(home), OPENROUTER_MODEL=model)
    env.pop("OPENROUTER_PERSIST_SHELL_PROFILE", None)
    done = subprocess.run(
        [BASH, "-c", f'PATH="{shell_path(stubs)}:$PATH" exec bash "$0" "$@"', shell_path(SCRIPT), *args],
        env=env,
        input="n\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    return done, calls


def test_completion_reply_passes_without_timeout_command(tmp_path: Path) -> None:
    done, _ = _run(tmp_path, GOOD)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Connection test PASSED" in done.stdout


@pytest.mark.parametrize("reply", ['{"error":{"message":"No auth","code":401}}', '{"choices":[]}', ""])
def test_error_or_empty_reply_fails(tmp_path: Path, reply: str) -> None:
    done, _ = _run(tmp_path, reply)
    assert done.returncode != 0, done.stdout
    assert "Setup Complete" not in done.stdout


@pytest.mark.parametrize("args", [(), ("--status",)])
def test_key_is_never_printed(tmp_path: Path, args: tuple[str, ...]) -> None:
    done, _ = _run(tmp_path, GOOD, *args)
    assert KEY[:12] not in done.stdout + done.stderr


def test_model_id_that_breaks_json_is_refused_before_the_request(tmp_path: Path) -> None:
    done, calls = _run(tmp_path, GOOD, model='x","max_tokens":999999,"y":"')
    assert done.returncode != 0
    assert not calls.exists()


def _block(card: str, language: str, marker: str) -> str:
    """Return the one fenced block of *language* in *card* that holds *marker*."""
    body = (SKILLS / card).read_text(encoding="utf-8")
    found = [b for b in re.findall(rf"^```{language}\n(.*?)^```$", body, re.M | re.S) if marker in b]
    assert len(found) == 1, (card, marker, len(found))
    return found[0]


def _bash(tmp_path: Path, script: str, curl: str) -> subprocess.CompletedProcess[str]:
    """Run *script* with *curl* as the stub's body."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    _stub(stubs, "curl", curl)
    (tmp_path / "block.sh").write_text(script, encoding="utf-8", newline="\n")
    return subprocess.run(
        [BASH, "-c", f'PATH="{shell_path(stubs)}:$PATH" exec bash "$0"', shell_path(tmp_path / "block.sh")],
        env=dict(os.environ, HOME=shell_path(tmp_path), OMNIROUTE_TOKEN="synthetic"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


def test_tier_timeout_pattern_escalates_on_curl_exit_28(tmp_path: Path) -> None:
    block = _block("fable5-tier-based-routing/SKILL.md", "bash", "--data")
    done = _bash(tmp_path, block + "echo still-alive\n", "exit 28\n")
    assert "escalate" in done.stdout, done.stdout + done.stderr
    assert "still-alive" in done.stdout
    assert "kill -9 $$" not in block


def test_python_timeout_pattern_takes_a_reply_larger_than_a_pipe(monkeypatch: pytest.MonkeyPatch) -> None:
    block = _block("fable5-tier-based-routing/references/python-timeout-pattern.md", "python", "def tier_call")
    real = subprocess.Popen
    big = [sys.executable, "-I", "-c", "import sys; sys.stdout.write('x' * 1_000_000)"]

    def _child(_argv: list[str], *args: object, **kwargs: object) -> "subprocess.Popen[bytes]":
        return real(big, *args, **kwargs)

    scope: dict[str, object] = {}
    exec(compile(block, "python-timeout-pattern.md", "exec"), scope)
    monkeypatch.setattr(subprocess, "Popen", _child)
    reply = scope["tier_call_with_timeout"]("http://localhost:1", timeout_secs=10)
    assert len(reply["result"]) == 1_000_000


@pytest.mark.parametrize(
    ("curl", "state"),
    [
        ("printf 400\n", "running"),  # a plain GET against a live stream endpoint
        ("printf 000\nexit 28\n", "running"),  # the stream is held open
        ("printf 401\n", "unavailable"),
        ("printf 000\nexit 7\n", "unavailable"),
    ],
)
def test_omniroute_probe_reads_the_endpoint_status(tmp_path: Path, curl: str, state: str) -> None:
    # `curl -sf` fails on 400; the stub copies that so the old probe is judged fairly.
    body = 'case " $* " in *" -sf "*) exit 22 ;; esac\n' + curl
    block = _block("omniroute/SKILL.md", "bash", "_OR_URL=")
    done = _bash(tmp_path, "omniroute() { :; }\ncommand() { return 1; }\n" + block, body)
    assert f"OMNIROUTE: {state}" in done.stdout, done.stdout + done.stderr


def test_omniroute_disable_step_keeps_unrelated_env_keys(tmp_path: Path) -> None:
    block = _block("omniroute/SKILL.md", "bash", "bak-omniroute-$(date")
    code = block.split("<<'EOF'\n", 1)[1].rsplit("\nEOF", 1)[0]
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    env = {
        "ANTHROPIC_BASE_URL": "http://localhost:20128",
        "ANTHROPIC_AUTH_TOKEN": "synthetic",
        "ANTHROPIC_MODEL": "cc/some-model",
        "UNRELATED": "kept",
    }
    settings.write_text(json.dumps({"env": env}), encoding="utf-8")
    subprocess.run(
        [sys.executable, "-I", "-c", code],
        env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)),
        check=True,
        capture_output=True,
        timeout=60,
    )
    assert json.loads(settings.read_text(encoding="utf-8"))["env"] == {"UNRELATED": "kept"}

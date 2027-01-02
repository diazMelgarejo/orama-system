"""ORAMASYS_OFFLINE=1 stops every direct cloud caller; unset, nothing changes.

No test reaches the network: cloud clients are fake modules or fake commands on PATH that only
record that they were called. No test starts cline.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import NoReturn

import pytest

from tests.installer_testlib import BASH, shell_path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "bin" / "orama-system" / "skills"
SCRIPTS = ROOT / "bin" / "orama-system" / "scripts"
CONFIG = ROOT / "bin" / "orama-system" / "config"
EXA = ROOT / "scripts" / "exa"
TOGGLE = SCRIPTS / "orama-offline-mode"
MESSAGE = "ORAMASYS_OFFLINE=1"
FAKE_TOOLS = ("curl", "npx", "pip3", "openclaw", "security", "codex")
HOSTED = ("exa", "firecrawl")


def _env(tmp_path: Path, offline: str | None, **extra: str) -> dict[str, str]:
    """A child environment with an empty HOME and only the flag value under test."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items()
           if k != "ORAMASYS_OFFLINE" and not k.endswith(("_API_KEY", "_WANDB", "_WANDB_PROJECT"))}
    # A dead proxy: a guard that regresses still cannot reach a real host from a child process.
    dead = "http://localhost:9"
    # Keep the shell resolvers out of the real checkouts around this one.
    nowhere = str(tmp_path / "no-checkout")
    env.update(ORAMA_SYSTEM_PATH=nowhere, ORAMA_SYSTEM_ROOT=nowhere,
               PERPETUA_TOOLS_PATH=nowhere, PERPETUA_TOOLS_ROOT=nowhere)
    env.update(HOME=str(home), USERPROFILE=str(home), HTTP_PROXY=dead, HTTPS_PROXY=dead,
               http_proxy=dead, https_proxy=dead, NO_PROXY="", no_proxy="", **extra)
    if offline is not None:
        env["ORAMASYS_OFFLINE"] = offline
    return env


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _bash(tmp_path: Path, script: Path, *args: str, offline: str | None,
          **extra: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a shell script with recording fakes first on PATH; return (process, recorded calls)."""
    fakes = tmp_path / "fakes"
    fakes.mkdir(exist_ok=True)
    calls = tmp_path / "calls"
    for name in FAKE_TOOLS:
        fake = fakes / name
        fake.write_text(f"#!/bin/sh\necho {name} >> '{shell_path(calls)}'\nexit 1\n",
                        encoding="utf-8", newline="\n")
        fake.chmod(0o755)
    env = _env(tmp_path, offline, **extra)
    env["HOME"] = shell_path(tmp_path / "home")
    done = subprocess.run(
        [BASH, "-c", f'PATH="{shell_path(fakes)}:$PATH" exec bash "$0" "$@"', shell_path(script), *args],
        env=env, input="", check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    return done, calls.read_text(encoding="utf-8").split() if calls.exists() else []


SHELL_CASES = [
    (EXA / "exa-mcp-wrapper.sh", (), {"EXA_API_KEY": "synthetic"}),
    (EXA / "setup-exa.sh", (), {}),
    (EXA / "setup-exa.sh", ("--key", "synthetic"), {}),
    (EXA / "setup-exa.sh", ("status",), {}),
    (SKILLS / "openrouter-fallback" / "setup-openrouter.sh", (), {}),
    (SKILLS / "glm52-fallback" / "setup-glm52.sh", (), {"GLM52_API_KEY": "synthetic"}),
    (ROOT / "scripts" / "verify-openrouter-models.sh", (), {"OPENROUTER_API_KEY": "synthetic"}),
    (SCRIPTS / "cline-provider-profiles" / "switch-cline-provider.sh",
     ("wandb-deepseek-v4-flash", "--resolve"), {"DEEPSEEK_V4_FLASH_WANDB": "synthetic"}),
    (SCRIPTS / "cline-provider-profiles" / "switch-cline-provider.sh",
     ("wandb-deepseek-v4-flash", "--verify-effort"), {"DEEPSEEK_V4_FLASH_WANDB": "synthetic"}),
]


@pytest.mark.parametrize("script,args,extra", SHELL_CASES)
def test_shell_script_refuses_offline_before_any_call(tmp_path: Path, script: Path, args: tuple[str, ...], extra: dict[str, str]) -> None:
    done, calls = _bash(tmp_path, script, *args, offline="1", **extra)
    assert done.returncode != 0
    assert MESSAGE in done.stderr
    assert calls == []
    assert not (tmp_path / "home" / ".openclaw").exists()


@pytest.mark.parametrize("flag", [None, "0", "true"])
@pytest.mark.parametrize("script,args,extra,expected", [
    (ROOT / "scripts" / "verify-openrouter-models.sh", (), {"OPENROUTER_API_KEY": "synthetic"}, "curl"),
    (SKILLS / "glm52-fallback" / "setup-glm52.sh", (), {"GLM52_API_KEY": "synthetic"}, "curl"),
    (EXA / "setup-exa.sh", (), {}, "pip3"),
])
def test_shell_script_still_calls_out_when_not_offline(tmp_path: Path, flag: str | None, script: Path, args: tuple[str, ...], extra: dict[str, str], expected: str) -> None:
    done, calls = _bash(tmp_path, script, *args, offline=flag, **extra)
    assert MESSAGE not in done.stderr
    assert expected in calls, done.stdout + done.stderr


def test_exa_wrapper_still_reaches_key_lookup_when_not_offline(tmp_path: Path) -> None:
    done, _ = _bash(tmp_path, EXA / "exa-mcp-wrapper.sh", offline=None)
    assert "EXA_API_KEY not set" in done.stderr


def test_local_subcommands_keep_working_offline(tmp_path: Path) -> None:
    done, calls = _bash(tmp_path, EXA / "setup-exa.sh", "stop", offline="1")
    assert done.returncode == 0 and calls == [], done.stderr
    openrouter = SKILLS / "openrouter-fallback" / "setup-openrouter.sh"
    done, calls = _bash(tmp_path, openrouter, "--status", offline="1")
    assert done.returncode == 0 and "curl" not in calls, done.stderr


def _fake_exa(tmp_path: Path) -> Path:
    package = tmp_path / "site" / "exa_py"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        "from pathlib import Path\n"
        "class Exa:\n"
        "    def __init__(self, key): (Path(__file__).parent / 'called').write_text('x')\n"
        "    def search(self, *a, **k): return type('R', (), {'results': []})()\n",
        encoding="utf-8")
    return package.parent


@pytest.mark.parametrize("flag", [None, "0", "1"])
def test_exa_search(tmp_path: Path, flag: str | None) -> None:
    site = _fake_exa(tmp_path)
    env = _env(tmp_path, flag, PYTHONPATH=str(site), EXA_API_KEY="synthetic")
    done = subprocess.run([sys.executable, str(EXA / "exa_search.py"), "query"], env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    called = (site / "exa_py" / "called").exists()
    if flag == "1":
        assert done.returncode != 0 and MESSAGE in done.stderr and not called
    else:
        assert done.returncode == 0 and called, done.stderr


def test_exa_search_help_works_offline(tmp_path: Path) -> None:
    done = subprocess.run([sys.executable, str(EXA / "exa_search.py"), "--help"],
                          env=_env(tmp_path, "1"), capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0


def test_exa_daemon_refuses_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = subprocess.run([sys.executable, str(EXA / "exa-mcp-daemon.py")], env=_env(tmp_path, "1"),
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode != 0 and MESSAGE in done.stderr
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("ORAMASYS_OFFLINE", raising=False)
    assert _load(EXA / "exa-mcp-daemon.py", "offline_exa_daemon")._refuse_when_offline() is None


@pytest.mark.parametrize("flag", [None, "1"])
def test_wanda_chat(tmp_path: Path, flag: str | None) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (site / "weave.py").write_text("def init(project): pass\n", encoding="utf-8")
    (site / "openai.py").write_text(
        "from pathlib import Path\n"
        "class APIError(Exception): pass\n"
        "class OpenAI:\n"
        "    def __init__(self, **k):\n"
        "        (Path(__file__).parent / 'called').write_text('x')\n"
        "        self.chat = self\n"
        "        self.completions = self\n"
        "    def create(self, **k):\n"
        "        return {'choices': [{'finish_reason': 'stop', 'message': {'content': 'pong'}}]}\n",
        encoding="utf-8")
    env = _env(tmp_path, flag, PYTHONPATH=str(site), DEEPSEEK_V4_FLASH_WANDB="synthetic",
               DEEPSEEK_V4_FLASH_WANDB_PROJECT="synthetic")
    script = SKILLS / "wanda-wandb" / "scripts" / "wanda_chat.py"
    done = subprocess.run([sys.executable, str(script), "ping"], env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    if flag == "1":
        assert done.returncode != 0 and MESSAGE in done.stderr and not (site / "called").exists()
    else:
        assert done.returncode == 0 and done.stdout.strip() == "pong", done.stderr


class _KeyRead(Exception):
    pass


@pytest.mark.parametrize("flag", [None, "1"])
def test_cline_launcher_refuses_before_the_key(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    launcher = _load(SKILLS / "cline-wandb" / "scripts" / "launch_cline_wandb.py", "offline_launcher")

    def read_key() -> str:
        raise _KeyRead

    def no_child() -> None:
        raise AssertionError("cline must never start in this test")

    monkeypatch.setattr(launcher, "read_key", read_key)
    monkeypatch.setattr(launcher, "ClineChild", no_child)
    monkeypatch.delenv("ORAMASYS_OFFLINE", raising=False)
    if flag:
        monkeypatch.setenv("ORAMASYS_OFFLINE", flag)
    argv = ["--max-requests", "1", "--max-total-output", "1", "--", "task"]
    if flag == "1":
        with pytest.raises(SystemExit, match=MESSAGE):
            launcher.main(argv)
        with pytest.raises(SystemExit) as help_exit:
            launcher.main(["--help"])
        assert help_exit.value.code == 0
    else:
        with pytest.raises(_KeyRead):
            launcher.main(argv)


@pytest.mark.parametrize("flag,reason", [(None, "gate-closed"), ("1", "offline")])
def test_biafra_live_cycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str | None, reason: str) -> None:
    cycle = _load(ROOT / "bin" / "agents" / "biafra_cycle.py", "offline_biafra_cycle")

    def no_launch(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("no launcher may start")

    monkeypatch.setattr(cycle, "_start_launcher", no_launch)
    for name in ("ORAMASYS_OFFLINE", cycle.GATE_ENV, cycle.ARM_ENV):
        monkeypatch.delenv(name, raising=False)
    if flag:
        monkeypatch.setenv("ORAMASYS_OFFLINE", flag)
    result = cycle.live_cycle("inner", "task", "prompt", tmp_path, no_launch, 1.0, evaluator_digest="0" * 64)
    assert result["reason"] == reason and result["ok"] is False and result["called_launcher"] is False


@pytest.mark.parametrize("flag,flags", [("1", ["--resolve"]), ("1", ["--verify-effort"]), ("1", []), (None, ["--resolve"])])
def test_switch_provider_live_checks(monkeypatch: pytest.MonkeyPatch, flag: str | None, flags: list[str]) -> None:
    folder = SCRIPTS / "cline-provider-profiles"
    switch = _load(folder / "switch_cline_provider.py", "offline_switch_provider")
    seen: list[object] = []

    def urlopen(*args: object, **kwargs: object) -> NoReturn:
        seen.append(args)
        raise OSError("blocked by test")

    monkeypatch.setattr(switch.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("DEEPSEEK_V4_FLASH_WANDB", "synthetic")
    monkeypatch.delenv("ORAMASYS_OFFLINE", raising=False)
    if flag:
        monkeypatch.setenv("ORAMASYS_OFFLINE", flag)
    tmpl = str(folder / "wandb-deepseek-v4-flash.json.tmpl")
    if not flags:
        assert switch._resolve_for_main(tmpl, flags) is None
    elif flag:
        with pytest.raises(SystemExit, match=MESSAGE):
            switch._resolve_for_main(tmpl, flags)
        assert seen == []
    else:
        with pytest.raises(switch.ProbeError):
            switch._resolve_for_main(tmpl, flags)
        assert seen


def test_toggle_prints_lines_to_eval_and_status(tmp_path: Path) -> None:
    done, calls = _bash(tmp_path, TOGGLE, "on", offline=None)
    assert done.stdout.strip() == "export ORAMASYS_OFFLINE=1" and calls == []
    assert _bash(tmp_path, TOGGLE, "off", offline="1")[0].stdout.strip() == "unset ORAMASYS_OFFLINE"
    assert "offline mode: off" in _bash(tmp_path, TOGGLE, "status", offline="true")[0].stdout
    assert "offline mode: on" in _bash(tmp_path, TOGGLE, "status", offline="1")[0].stdout
    assert _bash(tmp_path, TOGGLE, "--help", offline=None)[0].returncode == 0
    assert _bash(tmp_path, TOGGLE, "bogus", offline=None)[0].returncode == 2


def test_toggle_lists_the_hosted_entries(tmp_path: Path) -> None:
    out = _bash(tmp_path, TOGGLE, "list", offline=None)[0].stdout
    for stack in ("kimi-mcp.stack.json", "windsurf-mcp.stack.json"):
        servers = json.loads((CONFIG / stack).read_text(encoding="utf-8"))["mcpServers"]
        hosted = [name for name, spec in servers.items() if any(a.startswith("https://") for a in spec["args"])]
        assert hosted == list(HOSTED)
        for name in hosted:
            assert f"{stack}: {name}" in out
    assert "code-review-graph" not in out


@pytest.mark.skipif(shutil.which("jq") is None, reason="the sync scripts require jq")
@pytest.mark.parametrize("name,variable", [("kimi", "KIMI_MCP_JSON"), ("windsurf", "WINDSURF_MCP_JSON")])
def test_sync_leaves_hosted_entries_out_offline(tmp_path: Path, name: str, variable: str) -> None:
    target = tmp_path / "mcp.json"
    script = SCRIPTS / f"sync-{name}-mcp.sh"
    stack = json.loads((CONFIG / f"{name}-mcp.stack.json").read_text(encoding="utf-8"))["mcpServers"]

    def sync(offline: str | None) -> dict:
        done, _ = _bash(tmp_path, script, offline=offline, **{variable: shell_path(target)})
        assert done.returncode == 0, done.stderr
        return json.loads(target.read_text(encoding="utf-8"))["mcpServers"]

    online = sync(None)
    for hosted in HOSTED:
        assert online[hosted] == stack[hosted]
    # An earlier online sync left the hosted entries behind; unrelated and edited servers stay.
    online["mine"] = {"command": "local", "args": []}
    target.write_text(json.dumps({"mcpServers": online}), encoding="utf-8")
    offline = sync("1")
    assert set(offline) == {"code-review-graph", "ai-cli-mcp", "mine"}
    assert set(sync(None)) == {*stack, "mine"}

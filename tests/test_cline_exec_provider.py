"""Exercise Cline command arguments without invoking a provider."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "bin/orama-system/skills/cline-openclaw-agent/scripts"


def _write_stub(directory: Path) -> None:
    """Install a fake `cline` that prints its argv; on Windows, also npm's shim layout."""
    directory.mkdir(exist_ok=True)
    stub = directory / "cline"
    stub.write_text('#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n')
    stub.chmod(0o755)
    if os.name == "nt":  # native programs cannot start a shebang script
        entry = directory / "node_modules" / "cline" / "bin" / "cline"
        entry.parent.mkdir(parents=True)
        entry.write_text("console.log(JSON.stringify(process.argv.slice(2)));\n", encoding="utf-8")
        (directory / "cline.cmd").write_text(
            '@echo off\nnode "%~dp0node_modules\\cline\\bin\\cline" %*\n', encoding="ascii", newline="\r\n"
        )


def _env(path_dir: Path) -> dict[str, str]:
    """Put *path_dir* first on PATH and drop any configured real Cline."""
    env = {key: value for key, value in os.environ.items() if key != "CLINE_BIN"}
    env["PATH"] = f"{path_dir}{os.pathsep}{os.environ['PATH']}"
    return env


def _mcp_exec(env: dict[str, str], arguments: dict[str, str]) -> dict:
    """Call the cline_exec tool once and return its result record."""
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "cline_exec", "arguments": arguments}}
    process = subprocess.Popen(["node", str(SCRIPTS / "cline_mcp_server.mjs")], env=env,
                               encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    try:
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        response = json.loads(process.stdout.readline())
        return json.loads(response["result"]["content"][0]["text"])
    finally:
        process.terminate()
        process.communicate(timeout=10)


@pytest.mark.parametrize("provider,model,expected", [
    (None, None, "cline-pass/glm-5.3-flash"),
    ("cline-pass", None, "cline-pass/glm-5.3-flash"),
    ("openai", None, None),
    ("openai", "custom-model", "custom-model"),
])
@pytest.mark.parametrize("entrypoint", ["shell", "mcp"])
def test_provider_model_arguments(tmp_path: Path, provider: str | None, model: str | None,
                                  expected: str | None, entrypoint: str) -> None:
    """Only Cline Pass receives its default model; explicit models are preserved."""
    _write_stub(tmp_path)
    env = _env(tmp_path)
    if entrypoint == "shell":
        args = [shutil.which("bash") or "bash", str(SCRIPTS / "exec_cline.sh"), "test prompt"]
        if provider is not None:
            args += ["--provider", provider]
        if model is not None:
            args += ["--model", model]
        result = subprocess.run(args, env=env, text=True, capture_output=True, check=True, timeout=10)
        cli_args = json.loads(result.stdout)
    else:
        arguments = {"prompt": "test prompt"}
        if provider is not None:
            arguments["provider"] = provider
        if model is not None:
            arguments["model"] = model
        result = _mcp_exec(env, arguments)
        assert result["ok"], result
        cli_args = json.loads(result["stdout"])
    assert cli_args[cli_args.index("-P") + 1] == (provider or "cline-pass")
    if expected is None:
        assert "-m" not in cli_args
    else:
        assert cli_args[cli_args.index("-m") + 1] == expected


def test_mcp_server_runs_the_configured_cline_bin(tmp_path: Path) -> None:
    """CLINE_BIN selects the CLI even when it is not on PATH."""
    _write_stub(tmp_path / "configured")
    env = _env(tmp_path / "empty")
    env["CLINE_BIN"] = str(tmp_path / "configured" / ("cline.cmd" if os.name == "nt" else "cline"))
    result = _mcp_exec(env, {"prompt": 'say "hi" & echo %PATH%'})
    assert result["ok"], result
    assert json.loads(result["stdout"])[0] == 'say "hi" & echo %PATH%'

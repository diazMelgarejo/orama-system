"""Scripts shipped with the agent skills, run against stubs: no provider, model, Cline or network."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from test_cline_exec_provider import _env, _write_stub
from test_clinepass_deepseek_flash_wrapper import MODERN_HELP, _run
from test_wanda_chat import _install_client, _load_wanda

ROOT = Path(__file__).resolve().parents[1]
ORAMA = ROOT / "bin" / "orama-system"
OPENCLAW = ORAMA / "skills" / "cline-openclaw-agent" / "scripts"
KIMI = ORAMA / "skills" / "kimi-agent" / "scripts" / "kimi_status.sh"
EMBED = "skills/mcp-install/scripts/setup-embeddings"


def _bash() -> str:
    """Return bash, or skip."""
    found = shutil.which("bash")
    if found is None:
        pytest.skip("bash is not available")
    return found


def _system_path() -> str:
    """Return the directory list that holds only the system tools."""
    if os.name != "nt":
        return os.pathsep.join(["/usr/bin", "/bin"])
    usr_bin = Path(_bash()).resolve().parent
    if not (usr_bin / "grep.exe").is_file():
        usr_bin = usr_bin.parent / "usr" / "bin"
    return str(usr_bin)


def _script(path: Path, body: str) -> Path:
    """Write an executable shell stub."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return path


def _binder(tmp_path: Path, *args: str, **extra: str) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the binder against stubbed npm, jq and OpenClaw; return the result and the npm calls."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    bin_dir = tmp_path / "stubs"
    log = tmp_path / "npm.log"
    _script(bin_dir / "npm", f'echo "$*" >> "{log.as_posix()}"\n[ "$1" = view ] && echo 9.9.9\nexit 0\n')
    _script(bin_dir / "jq", """case "$*" in
  *'// empty'*) echo 0 ;;
  *'.workspace // ""'*) echo "" ;;
  "-c "*) echo '[]' ;;
  *) exit 1 ;;
esac
""")
    _script(bin_dir / "python3", f'exec "{Path(sys.executable).as_posix()}" "$@"\n')
    openclaw = tmp_path / "openclaw.js"
    openclaw.write_text('console.log("OpenClaw stub");\n', encoding="utf-8")
    home = tmp_path / "home"
    (home / ".openclaw").mkdir(parents=True)
    (home / ".openclaw" / "openclaw.json").write_text("{}", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key not in ("CLINE_BIN", "LOCALAPPDATA")}
    env.update(PATH=f"{bin_dir}{os.pathsep}{_system_path()}", HOME=str(home), OPENCLAW_HOME=str(home),
               OPENCLAW_NODE=node, OPENCLAW_ENTRY=str(openclaw), **extra)
    result = subprocess.run([_bash(), str(OPENCLAW / "bind_cline_backend.sh"), *args], env=env,
                            encoding="utf-8", capture_output=True, timeout=120, check=False)
    return result, log.read_text(encoding="utf-8") if log.exists() else ""


def test_binder_dry_run_leaves_npm_alone(tmp_path: Path) -> None:
    """A preview never installs or updates the CLI."""
    cli = _script(tmp_path / "chosen" / "cline", "echo 9.9.9\n")
    result, npm_calls = _binder(tmp_path, "--dry-run", CLINE_BIN=str(cli))
    assert result.returncode == 0, result.stderr
    assert npm_calls == ""
    assert json.loads(result.stdout)["backend"] == "openrouter/free"


@pytest.mark.parametrize("name", [
    "chosen cline",
    pytest.param('quote " cline', marks=pytest.mark.skipif(os.name == "nt", reason="not a Windows file name")),
])
def test_binder_reports_the_configured_cline_as_valid_json(tmp_path: Path, name: str) -> None:
    """CLINE_BIN is the CLI the binder reports, escaped for JSON."""
    cli = _script(tmp_path / name, "echo 9.9.9\n")
    result, _ = _binder(tmp_path, CLINE_BIN=str(cli))
    assert result.returncode == 0, result.stderr
    record = json.loads(result.stdout)
    assert record["status"] == "ok" and record["cline_cli"] == str(cli)


def test_generated_profile_names_the_bound_model_and_no_npx(tmp_path: Path) -> None:
    """The profile agrees with the binder's model and registers no unpinned package."""
    workspace = tmp_path / "workspace"
    result = subprocess.run(
        [sys.executable, str(OPENCLAW / "generate_cline_openclaw_profile.py"), "--workspace", str(workspace),
         "--effort", "medium"], capture_output=True, encoding="utf-8", timeout=60, check=False)
    assert result.returncode == 0, result.stderr
    text = "".join(path.read_text(encoding="utf-8") for path in workspace.rglob("*.md"))
    assert "model: openrouter/free" in text
    assert "z-ai/glm" not in text.replace("cline-pass/glm", "")
    assert "npx" not in text


def test_mcp_plan_tool_does_not_auto_approve(tmp_path: Path) -> None:
    """cline_plan sends --plan with auto-approval off."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    _write_stub(tmp_path / "configured")
    env = _env(tmp_path / "empty")
    env["CLINE_BIN"] = str(tmp_path / "configured" / ("cline.cmd" if os.name == "nt" else "cline"))
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "cline_plan", "arguments": {"prompt": "test prompt"}}}
    process = subprocess.Popen([node, str(OPENCLAW / "cline_mcp_server.mjs")], env=env, encoding="utf-8",
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        record = json.loads(json.loads(process.stdout.readline())["result"]["content"][0]["text"])
    finally:
        process.terminate()
        process.communicate(timeout=10)
    argv = json.loads(record["stdout"])
    assert "--plan" in argv and argv[argv.index("--auto-approve") + 1] == "false"


def test_clinepass_plan_run_does_not_auto_approve(tmp_path: Path) -> None:
    """--plan turns auto-approval off, also where approval is an opt-in flag."""
    planned = _run(tmp_path, MODERN_HELP, "--plan", "review")
    assert planned.returncode == 0, planned.stderr
    argv = json.loads(planned.stdout)
    assert argv[argv.index("--auto-approve") + 1] == "false"

    legacy = MODERN_HELP.replace("--auto-approve <boolean>", "--auto-approve-all")
    older = _run(tmp_path, legacy, "--plan", "review")
    assert older.returncode == 0, older.stderr
    assert not [arg for arg in json.loads(older.stdout) if arg.startswith("--auto-approve")]


def test_kimi_status_prints_valid_json_when_the_cli_misbehaves(tmp_path: Path) -> None:
    """A quote in the version and a failing `server ps` still give one JSON object."""
    _script(tmp_path / ".kimi-code" / "bin" / "kimi", """case "$1" in
  --version) echo 'kimi "beta" 1.0' ;;
  server) echo 'no server'; exit 1 ;;
esac
""")
    home = tmp_path.as_posix()
    if os.name == "nt":  # a drive colon would split the PATH entry
        home = f"/{home[0].lower()}{home[2:]}"
    env = {**os.environ, "HOME": home, "PATH": _system_path()}
    result = subprocess.run([_bash(), str(KIMI)], env=env, encoding="utf-8", capture_output=True, timeout=60,
                            check=False)
    record = json.loads(result.stdout)
    assert record["version"] == 'kimi "beta" 1.0' and record["server_clients"] == []


def test_setup_embeddings_reaches_the_prerequisite_check(tmp_path: Path) -> None:
    """The script finds its sourced library; with no tools it stops at the prerequisites."""
    tree = tmp_path / "orama-system"
    for name in (EMBED, "scripts/lib/openclaw-env.sh"):
        (tree / "bin" / "orama-system" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ORAMA / name, tree / "bin" / "orama-system" / name)
    (tree / ".git").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "PATH": f"{tmp_path / 'stubs'}{os.pathsep}{_system_path()}", "HOME": home.as_posix(), "ORAMA_REPO_ROOT": tree.as_posix(),
           "OPENCLAW_ROOT": (tmp_path / "openclaw").as_posix()}
    env.pop("OPENCLAW_MCP_JSON", None)
    (tmp_path / "openclaw").mkdir()
    (tmp_path / "openclaw" / ".mcp.json").write_text("{\"mcpServers\": {}}", encoding="utf-8")
    _script(tmp_path / "stubs" / "jq", "exit 0\n")  # the library reads that file with jq
    result = subprocess.run([_bash(), str(tree / "bin" / "orama-system" / EMBED)], env=env, cwd=tree,
                            encoding="utf-8", errors="replace", capture_output=True, timeout=60, check=False)
    assert "ERROR: gbrain not on PATH" in result.stdout, result.stderr


def test_first_run_install_points_at_the_embeddings_script() -> None:
    """Both references in the installer name the file that exists."""
    text = (ORAMA / "scripts" / "first-run-install.sh").read_text(encoding="utf-8")
    assert "$BIN_ROOT/" + EMBED in text
    assert "bin/orama-system/" + EMBED in text


def test_wanda_chat_bounds_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """One call is one request with a bounded wait."""
    captured: dict[str, object] = {}
    response = types.SimpleNamespace(choices=[types.SimpleNamespace(
        message=types.SimpleNamespace(content="PING"), finish_reason="stop")])
    _install_client(monkeypatch, lambda **_kwargs: response)
    client = sys.modules["openai"].OpenAI

    def record(**kwargs: object) -> object:
        """Keep the client options."""
        captured.update(kwargs)
        return client()

    sys.modules["openai"].OpenAI = record
    assert _load_wanda().main(["Reply with exactly PING"]) == 0
    assert captured["max_retries"] == 0 and captured["timeout"] == 120

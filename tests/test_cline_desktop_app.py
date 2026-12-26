"""The Cline desktop app keeps its CLI in %LOCALAPPDATA%\\Cline, off PATH; every direct lookup must find it.

Each test points LOCALAPPDATA at a temporary folder, so none can start a real Cline and spend credits.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import cline_autoresearcher as car
from cline_wandb_fixtures import part

from bin.agents import dispatcher

SKILLS = ROOT / "bin" / "orama-system" / "skills"
OPENCLAW = SKILLS / "cline-openclaw-agent" / "scripts"
CLINEPASS = SKILLS / "clinepass-deepseek-flash" / "scripts" / "run_clinepass_deepseek_flash.sh"
FALLBACK_SH = ROOT / "bin" / "orama-system" / "scripts" / "fallback-chain-verify.sh"
FALLBACK_PS1 = ROOT / "platform" / "windows" / "fallback-chain-verify.ps1"
UNREACHABLE = "192.0.2.1:9"  # TEST-NET-1
STUB = """#!/bin/sh
case "$1" in
  --help) echo "--auto-approve --provider --thinking medium" ;;
  version) echo "9.9.9" ;;
  *) printf 'desktop'; printf ' [%s]' "$@" ;;
esac
"""
windows_only = pytest.mark.skipif(os.name != "nt", reason="the desktop app location is Windows only")


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a stand-in desktop CLI and hide any configured or real Cline."""
    local = tmp_path / "Local App Data"
    cli = local / "Cline" / "cline-cli.exe"
    cli.parent.mkdir(parents=True)
    cli.write_text(STUB, encoding="utf-8", newline="\n")
    cli.chmod(0o755)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("CLINE_BIN", raising=False)
    return cli


def _bash(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a shell script with only the system tools on PATH, so no real ``cline`` can be found."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not available")
    env = {**os.environ, "PATH": os.pathsep.join(["/usr/bin", "/bin"])}
    if os.name == "nt":
        usr_bin = Path(bash).resolve().parent
        if not (usr_bin / "grep.exe").is_file():
            usr_bin = usr_bin.parent / "usr" / "bin"
        env["PATH"] = str(usr_bin)
    if shutil.which("cline", path=env["PATH"]):
        pytest.skip("a real cline is among the system tools")
    return subprocess.run([bash, str(script), *args], env=env, encoding="utf-8", capture_output=True, timeout=60,
                          check=False)


def test_controller_finds_the_desktop_app(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The controller finds it and still runs it in plan mode with auto-approve off."""
    monkeypatch.delenv("CLINE_ALLOW_ACT", raising=False)
    monkeypatch.setattr(car.shutil, "which", lambda name: None)
    monkeypatch.setattr(car, "_is_windows", lambda: True)
    assert car.cline_available() == {"available": True, "bin": str(desktop), "reason": "cline CLI found"}
    argv = car._cline_argv(str(desktop), "two words")
    assert argv[0] == str(desktop) and "--plan" in argv
    assert argv[argv.index("--auto-approve") + 1] == "false"


def test_controller_prefers_path(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Cline on PATH still wins over the desktop app."""
    monkeypatch.setattr(car.shutil, "which", lambda name: "on-path")
    assert car._find_cline() == "on-path"


def test_wandb_launcher_finds_the_desktop_app(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The W&B launcher uses PATH, then the desktop app, then the bare name."""
    process = part("cline_process")
    monkeypatch.setattr(process.sys, "platform", "win32")
    monkeypatch.setattr(process.win_tree, "on_path", lambda name: "on-path")
    assert process.find_cline() == "on-path"
    monkeypatch.setattr(process.win_tree, "on_path", lambda name: None)
    assert process.find_cline() == str(desktop)
    desktop.unlink()
    assert process.find_cline() == "cline"


@windows_only
def test_wandb_launcher_starts_the_desktop_app_it_found(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The found path is what starts, and a ``cline`` in the working directory is never used."""
    process, win_tree = part("cline_process"), part("win_tree")
    planted = tmp_path / "work"
    planted.mkdir()
    (planted / "cline.cmd").write_text("@echo ran> ran.txt\r\n")
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    desktop.unlink()
    shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", desktop)  # exits by itself
    found = process.find_cline()
    assert found == str(desktop)
    proc = win_tree.start([found, "/?"], dict(os.environ))
    try:
        assert proc.wait(timeout=10) == 0
        assert Path(proc.args[0]).samefile(desktop)
    finally:
        win_tree.stop(proc, 1.0)
    assert not (planted / "ran.txt").exists()


@windows_only
def test_preflight_finds_the_desktop_app(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The preflight reports the desktop app, but never in place of an invalid override."""
    monkeypatch.setenv("PATH", "")
    assert Path(dispatcher.resolve_binary_path("cline")).samefile(desktop)
    monkeypatch.setenv("CLINE_BIN", str(desktop.with_name("missing.exe")))
    with pytest.raises(ValueError, match="CLINE_BIN"):
        dispatcher.resolve_binary_path("cline")


def test_exec_wrapper_runs_the_desktop_app(desktop: Path) -> None:
    """exec_cline.sh starts the desktop CLI with the prompt intact."""
    result = _bash(OPENCLAW / "exec_cline.sh", 'say "hi" & stop', "--plan")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith('desktop [say "hi" & stop] [--json]') and "[--plan]" in result.stdout


@pytest.mark.parametrize("script", ["exec_cline.sh", "lib/cline_probe.sh"])
def test_openclaw_scripts_use_a_configured_cline_first(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str
) -> None:
    """CLINE_BIN wins over the desktop app, which never replaces an invalid CLINE_BIN."""
    chosen = tmp_path / "chosen cline"
    chosen.write_text(STUB.replace("desktop", "chosen").replace("9.9.9", "1.2.3"), encoding="utf-8", newline="\n")
    chosen.chmod(0o755)
    monkeypatch.setenv("CLINE_BIN", str(chosen))
    result = _bash(OPENCLAW / script, *(["test prompt"] if script == "exec_cline.sh" else []))
    assert result.returncode == 0, result.stderr
    if script == "exec_cline.sh":
        assert result.stdout.startswith("chosen [test prompt]")
    else:
        assert json.loads(result.stdout)["version"] == "1.2.3"
    monkeypatch.setenv("CLINE_BIN", str(tmp_path / "missing"))
    result = _bash(OPENCLAW / script, *(["test prompt"] if script == "exec_cline.sh" else []))
    if script == "exec_cline.sh":
        assert result.returncode == 1 and "CLINE_BIN" in result.stderr and not result.stdout
    else:
        assert json.loads(result.stdout) == {"present": False}


def test_clinepass_wrapper_runs_the_desktop_app(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ClinePass wrapper finds the desktop CLI, but never in place of an invalid CLINE_BIN."""
    result = _bash(CLINEPASS, "--plan", "test prompt")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("desktop [--json]") and result.stdout.endswith("[test prompt]")
    monkeypatch.setenv("CLINE_BIN", str(desktop.with_name("missing.exe")))
    assert _bash(CLINEPASS, "--plan", "test prompt").returncode == 127


def test_probe_reports_the_desktop_app(desktop: Path) -> None:
    """The probe prints valid JSON that names the desktop CLI, spelled as resolved, and its version."""
    result = _bash(OPENCLAW / "lib" / "cline_probe.sh")
    record = json.loads(result.stdout)
    assert record["present"] is True and record["version"] == "9.9.9"
    assert record["bin"] == f"{desktop.parents[1]}/Cline/cline-cli.exe"


def _probe_configured(cli: Path, monkeypatch: pytest.MonkeyPatch, stub: str) -> dict[str, object]:
    """Probe with CLINE_BIN set to a new stub at *cli* and return the parsed record."""
    cli.write_text(stub, encoding="utf-8", newline="\n")
    cli.chmod(0o755)
    monkeypatch.setenv("CLINE_BIN", str(cli))
    result = _bash(OPENCLAW / "lib" / "cline_probe.sh")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("name", [
    "plain cline",
    pytest.param("back\\slash cline", marks=pytest.mark.skipif(os.name == "nt", reason="not a Windows file name")),
    pytest.param('quote " cline', marks=pytest.mark.skipif(os.name == "nt", reason="not a Windows file name")),
])
def test_probe_reports_the_configured_path_it_ran(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The reported bin is the exact configured path, and the version proves that file was run."""
    record = _probe_configured(tmp_path / name, monkeypatch, STUB.replace("9.9.9", "1.2.3"))
    assert record == {"present": True, "bin": str(tmp_path / name), "version": "1.2.3",
                      "lastUsedProvider": record["lastUsedProvider"]}


def test_probe_escapes_every_special_character(
    desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quotes, backslashes and each control character U+0001-U+001F survive the JSON round trip."""
    version = 'v "q" C:\\new\\ ' + "".join(map(chr, range(1, 32))) + " \u00e9 end"
    cli = tmp_path / "odd cline"
    cli.with_name("odd cline.version").write_bytes(version.encode("utf-8"))
    record = _probe_configured(cli, monkeypatch, '#!/bin/sh\ncat "$0.version"\n')
    assert record["version"] == version


def test_shell_scripts_still_report_a_missing_cline(desktop: Path) -> None:
    """Without the desktop app and without PATH, nothing is started."""
    desktop.unlink()
    assert _bash(OPENCLAW / "exec_cline.sh", "test prompt").returncode == 1
    assert _bash(CLINEPASS, "test prompt").returncode == 127
    assert json.loads(_bash(OPENCLAW / "lib" / "cline_probe.sh").stdout) == {"present": False}


@pytest.mark.parametrize("installed", [True, False])
def test_shell_fallback_report_sees_the_desktop_app(
    desktop: Path, monkeypatch: pytest.MonkeyPatch, installed: bool
) -> None:
    """The shell fallback report counts the desktop app as an available Cline."""
    monkeypatch.setenv("LM_STUDIO_WIN_ENDPOINTS", UNREACHABLE)
    if not installed:
        desktop.unlink()
    result = _bash(FALLBACK_SH)
    line = next(line for line in result.stdout.splitlines() if "ClinePass (local Claude)" in line)
    assert ("AVAILABLE" in line) is installed, line


@windows_only
def test_mcp_server_runs_the_desktop_app(desktop: Path, tmp_path: Path) -> None:
    """The MCP server starts the desktop CLI. Node stands in for it, with a script path as the prompt."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    desktop.unlink()
    try:
        os.link(node, desktop)
    except OSError:
        shutil.copy2(node, desktop)
    script = tmp_path / "print args.js"
    script.write_text("console.log(process.execPath);\n", encoding="utf-8")
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "cline_exec", "arguments": {"prompt": str(script)}}}
    process = subprocess.Popen([node, str(OPENCLAW / "cline_mcp_server.mjs")], encoding="utf-8",
                               env={**os.environ, "PATH": str(tmp_path)},
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        result = json.loads(json.loads(process.stdout.readline())["result"]["content"][0]["text"])
    finally:
        process.terminate()
        process.communicate(timeout=10)
    assert result["ok"], result
    assert Path(result["stdout"].strip()).samefile(desktop)


@windows_only
@pytest.mark.parametrize("installed", [True, False])
def test_fallback_report_sees_the_desktop_app(desktop: Path, tmp_path: Path, installed: bool) -> None:
    """The PowerShell fallback report counts the desktop app as an available Cline."""
    powershell = shutil.which("powershell.exe")
    if powershell is None:
        pytest.skip("Windows PowerShell is not available")
    if not installed:
        desktop.unlink()
    env = {**os.environ, "PATH": str(tmp_path), "LM_STUDIO_WIN_ENDPOINTS": UNREACHABLE,
           "LM_STUDIO_MAC_ENDPOINT": UNREACHABLE, "OLLAMA_MAC_ENDPOINT": UNREACHABLE}
    result = subprocess.run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(FALLBACK_PS1)],
                            env=env, encoding="utf-8", errors="replace", capture_output=True, timeout=90,
                            check=False)
    line = next(line for line in result.stdout.splitlines() if "ClinePass (local Claude)" in line)
    assert ("AVAILABLE" in line) is installed, line

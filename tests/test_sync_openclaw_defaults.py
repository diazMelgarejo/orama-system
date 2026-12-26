"""The vendored copy only changes after a human confirms the diff on a terminal; nothing else can run the sync."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

try:
    import pty  # needs termios, which Windows does not have
except ImportError:
    pty = None

needs_pty = pytest.mark.skipif(pty is None, reason="no pseudo-terminals on this platform (pty/termios)")

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "scripts/sync-openclaw-defaults.py"
VENDORED = ROOT / "config/vendored/openclaw-defaults"


def _fake_pt(tmp: Path, **changes) -> Path:
    data = json.loads((VENDORED / "openclaw-defaults.json").read_text(encoding="utf-8"))
    data.pop("_vendor", None)
    data.update(changes)
    (tmp / "config").mkdir(parents=True)
    (tmp / "src/perpetua_tools").mkdir(parents=True)
    (tmp / "config/openclaw-defaults.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    (tmp / "src/perpetua_tools/openclaw_defaults.py").write_text((VENDORED / "openclaw_defaults.py").read_text(encoding="utf-8"), encoding="utf-8")
    return tmp


def _vendored(tmp: Path) -> Path:
    out = tmp / "vendored"
    out.mkdir()
    for name in ("openclaw-defaults.json", "openclaw_defaults.py"):
        (out / name).write_text((VENDORED / name).read_text(encoding="utf-8"), encoding="utf-8")
    return out


def _digest(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.iterdir()):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


def _run(*args: str, stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-I", str(SYNC), *args], capture_output=True, text=True, stdin=stdin)


def _drive_on_a_terminal(args: list[str], answer: str) -> tuple[int, str]:
    """Run the sync attached to a pseudo-terminal, as a human at a keyboard would, and type an answer to the prompt."""
    master, slave = pty.openpty()
    proc = subprocess.Popen([sys.executable, "-I", str(SYNC), *args], stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    out, sent, deadline = b"", False, time.time() + 30
    while time.time() < deadline:
        ready, _, _ = select.select([master], [], [], 0.2)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            if not sent and b"Type the phrase" in out:
                os.write(master, (answer + "\n").encode())
                sent = True
        elif proc.poll() is not None:
            break
    rc = proc.wait(timeout=10)
    os.close(master)
    return rc, out.decode(errors="replace")


def test_check_mode_is_read_only_and_reports_in_sync(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt"), _vendored(tmp_path)
    before = _digest(vend)
    done = _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend))
    assert done.returncode == 0 and "in sync" in done.stdout
    assert _digest(vend) == before


def test_check_mode_shows_the_diff_and_exits_1_when_the_live_file_moved_on(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    before = _digest(vend)
    done = _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend))
    assert done.returncode == 1
    assert "differs" in done.stdout and "-  \"updated\"" in done.stdout.replace("--- ", "") or "2026-12-01" in done.stdout
    assert _digest(vend) == before, "check must never write"


def test_apply_refuses_when_there_is_no_human_terminal_and_changes_nothing(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    before = _digest(vend)
    done = _run("--apply", "--pt-root", str(pt), "--vendored-dir", str(vend), stdin=subprocess.DEVNULL)
    assert done.returncode == 3
    assert "terminal" in (done.stdout + done.stderr).lower() and "human" in (done.stdout + done.stderr).lower()
    assert _digest(vend) == before


def test_apply_ignores_any_environment_bypass(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    before = _digest(vend)
    env = {**os.environ, "CI": "1", "YES": "1", "OPENCLAW_DEFAULTS_SYNC_CONFIRM": "yes", "FORCE": "1"}
    done = subprocess.run([sys.executable, "-I", str(SYNC), "--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)
    assert done.returncode == 3 and _digest(vend) == before


@needs_pty
def test_a_wrong_phrase_on_a_terminal_aborts_without_writing(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    before = _digest(vend)
    rc, out = _drive_on_a_terminal(["--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)], "yes")
    assert rc == 4 and "aborted" in out.lower()
    assert _digest(vend) == before


@needs_pty
def test_the_right_phrase_on_a_terminal_writes_both_files_and_the_stamp_verifies(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    probe = _drive_on_a_terminal(["--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)], "no")
    phrase = re.search(r"SYNC OPENCLAW DEFAULTS [0-9a-f]{8}", probe[1]).group(0)
    rc, out = _drive_on_a_terminal(["--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)], phrase)
    assert rc == 0, out
    new = json.loads((vend / "openclaw-defaults.json").read_text(encoding="utf-8"))
    assert new["updated"] == "2026-12-01" and "_vendor" in new
    check = _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend))
    assert check.returncode == 0 and "in sync" in check.stdout


def test_the_confirmed_write_keeps_lf_line_endings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The write path, in process so it also runs without pseudo-terminals: the terminal check is the only fake."""
    spec = importlib.util.spec_from_file_location("sync_openclaw_defaults_under_test", SYNC)
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    pt, vend = _fake_pt(tmp_path / "pt", updated="2026-12-01"), _vendored(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)

    def type_the_printed_phrase(_prompt: str = "") -> str:
        return re.search(r"SYNC OPENCLAW DEFAULTS [0-9a-f]{8}", capsys.readouterr().out).group(0)

    monkeypatch.setattr("builtins.input", type_the_printed_phrase)

    assert sync.main(["--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)]) == 0
    for name in ("openclaw-defaults.json", "openclaw_defaults.py"):
        assert b"\r" not in (vend / name).read_bytes(), name
    assert sync.main(["--check", "--pt-root", str(pt), "--vendored-dir", str(vend)]) == 0


def test_the_sync_script_has_no_yes_flag_and_no_force_flag() -> None:
    text = SYNC.read_text(encoding="utf-8")
    assert not re.search(r"--yes|--force|--assume|--non-interactive|AUTO_CONFIRM", text)
    assert "isatty" in text


@pytest.mark.parametrize("damage", ["edit", "unreadable"])
def test_a_damaged_copy_is_never_reported_in_sync(tmp_path: Path, damage: str) -> None:
    pt, vend = _fake_pt(tmp_path / "pt"), _vendored(tmp_path)
    assert _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend)).returncode == 0
    path = vend / "openclaw-defaults.json"
    if damage == "edit":
        data = json.loads(path.read_text(encoding="utf-8"))
        data["updated"] = "1999-01-01"
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    else:
        path.write_text("{not json", encoding="utf-8")

    done = _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend))

    assert done.returncode == 1 and "differ" in done.stdout and "Traceback" not in done.stderr
    assert _run("--apply", "--pt-root", str(pt), "--vendored-dir", str(vend)).returncode == 3, "repair needs a person"


def test_unreadable_live_defaults_cannot_be_compared(tmp_path: Path) -> None:
    pt, vend = _fake_pt(tmp_path / "pt"), _vendored(tmp_path)
    (pt / "config/openclaw-defaults.json").write_text("{not json", encoding="utf-8")

    done = _run("--check", "--pt-root", str(pt), "--vendored-dir", str(vend))

    assert done.returncode == 2 and "cannot sync" in done.stdout and "Traceback" not in done.stderr

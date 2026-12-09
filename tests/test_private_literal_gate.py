"""Unit tests for scripts/git/private_literal_gate.py (fake values only)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "scripts" / "git" / "private_literal_gate.py"
spec = importlib.util.spec_from_file_location("private_literal_gate_under_test", GATE)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gate
spec.loader.exec_module(gate)

WORD = "zzsample"
STEM = "zzmachinestem"
BASE_REGISTRY = f"forbidden_attribution={STEM}\nverboten_word={WORD}\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for name in ("OPENCLAW_VERBOTEN_LITERALS", "OPENCLAW_ROOT", "GITHUB_ACTIONS", gate.REQUIRED_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty-gitconfig"))


def _registry(tmp_path, monkeypatch, text=BASE_REGISTRY):
    path = tmp_path / "registry.local"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(path))
    return path


def test_word_blocked_whole_word_case_insensitive(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"ok\nuse {WORD} here\n", reg) == [2]
    assert gate.scan_text("a.md", f"{WORD.upper()}\n", reg) == [1]
    assert gate.scan_text("a.md", f"{WORD}extra and prefix{WORD}\n", reg) == []


def test_stem_blocked_as_substring_in_any_case(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"x{STEM}y\n", reg) == [1]
    assert gate.scan_text("a.md", f"{STEM.upper()}\n", reg) == [1]


def test_path_fragments_only_apply_under_agent(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, "verboten_path_fragment=zzfrag\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text(".agent/notes.md", "see zzfrag here\n", reg) == [1]
    assert gate.scan_text("docs/notes.md", "see zzfrag here\n", reg) == []


def test_identity_keys_only_with_opt_in_and_exemptions(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, "owner_name=zzowner\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "zzowner\n", reg) == []
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths=set()) == [1]
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths={"a.md"}) == []


def test_phone_matches_grouped(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, "private_phone=447700900456\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "call 44 7700 900456\n", reg) == [1]


def test_value_containing_hash_loads_whole_and_comments_skipped(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, "# a comment\n  # indented comment\nverboten_word=zz#word\n")
    reg = gate.load_registry(tmp_path)
    assert reg.get("verboten_word") == ("zz#word",)
    assert reg.key_count == 1


def test_cli_hit_report_has_path_line_and_no_values(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").write_text(f"clean\nline {WORD} and {STEM}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "doc.md"], check=True)
    result = subprocess.run(
        [sys.executable, str(GATE), "--staged", "--repo", str(repo)], capture_output=True, text=True, env=os.environ
    )
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert "private verboten literal in doc.md:2" in out
    assert WORD not in out and STEM not in out
    assert "configured (2 keys)" in out


def test_staged_scan_uses_index_not_worktree(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "doc.md"], check=True)
    (repo / "doc.md").write_text("clean\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    assert gate.main(["--tracked", "--repo", str(repo)]) == 0


def test_staged_scan_covers_a_type_change(tmp_path, monkeypatch):
    # A symlink replaced by a regular file is a type change (T), not a modification (M);
    # commit-tree still records the new file's bytes, so the gate must read them.
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").symlink_to("elsewhere")
    subprocess.run([*git, "add", "doc.md"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "link"], check=True)
    (repo / "doc.md").unlink()
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    subprocess.run([*git, "add", "doc.md"], check=True)
    status = subprocess.run([*git, "diff", "--cached", "--name-status"], capture_output=True, text=True, check=True)
    assert status.stdout.startswith("T")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1


def test_status_labels(tmp_path, monkeypatch):
    path = _registry(tmp_path, monkeypatch)
    assert gate.registry_status(root=tmp_path) == "configured (2 keys)"
    path.write_text("# only comments\n", encoding="utf-8")
    assert gate.registry_status(root=tmp_path) == "empty"
    path.write_bytes(b"\xff\xfe\xfa bad")
    assert gate.registry_status(root=tmp_path) == "unreadable"
    path.unlink()
    assert gate.registry_status(root=tmp_path) == "missing"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert gate.registry_status(root=tmp_path) == "not provisioned (CI)"


def test_required_with_missing_registry_exits_1(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1
    assert "private literal registry missing or incomplete" in capsys.readouterr().err


def test_required_with_incomplete_registry_exits_1(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, f"verboten_word={WORD}\n")
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_required_via_global_git_config(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.is_required() is False
    subprocess.run(["git", "config", "--global", gate.REQUIRED_GIT_CONFIG, "true"], check=True)
    assert gate.is_required() is True
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_not_required_with_missing_registry_exits_0_with_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 0
    assert "private-literal registry: missing" in capsys.readouterr().err

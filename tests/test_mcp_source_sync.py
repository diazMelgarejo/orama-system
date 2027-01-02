"""One MCP server source generates the five tracked config files, and --check catches drift."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from installer_testlib import BASH

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "bin/orama-system/config/mcp-servers.source.json"
SYNC = "bin/orama-system/scripts/sync-cursor-mcp.sh"
LIB = "bin/orama-system/scripts/lib/openclaw-env.sh"
READONLY = "bin/orama-system/config/cursor-mcp.stack.readonly.json"
FILES = (
    ".mcp.json",
    ".cursor/mcp.json",
    "bin/orama-system/config/mcp.json",
    "bin/orama-system/config/cursor-mcp.stack.json",
    READONLY,
)
needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="sync-cursor-mcp.sh requires jq")


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _merge(base: dict, extra: dict) -> dict:
    """The recursive object merge the script's ``*`` performs."""
    out = dict(base)
    for key, value in extra.items():
        both = isinstance(out.get(key), dict) and isinstance(value, dict)
        out[key] = _merge(out[key], value) if both else value
    return out


def test_source_lists_the_five_files() -> None:
    assert tuple(_json(ROOT / SOURCE)["files"]) == FILES


@pytest.mark.parametrize("rel", FILES)
def test_tracked_file_matches_the_source(rel: str) -> None:
    """Holds without jq, so a hand edit is caught on hosts that skip the script tests."""
    servers = _json(ROOT / SOURCE)["servers"]
    want = {
        name: _merge(entry["definition"], entry.get("overrides", {}).get(rel, {}))
        for name, entry in servers.items()
        if rel in entry["files"]
    }
    assert _json(ROOT / rel) == {"mcpServers": want}


def test_readonly_profile_is_limited_to_code_review_graph() -> None:
    servers = _json(ROOT / SOURCE)["servers"]
    assert {n for n, e in servers.items() if READONLY in e["files"]} == {"code-review-graph"}


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A throwaway copy of just the files the script reads and writes."""
    for rel in (*FILES, SOURCE, SYNC, LIB):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    return tmp_path


def _run(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH, (checkout / SYNC).as_posix(), *args],
        cwd=checkout, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )


def _snapshot(checkout: Path) -> dict[str, bytes]:
    return {p.relative_to(checkout).as_posix(): p.read_bytes() for p in checkout.rglob("*") if p.is_file()}


@needs_jq
def test_check_passes_on_the_tracked_files(checkout: Path) -> None:
    before = _snapshot(checkout)
    done = _run(checkout, "--check")
    assert done.returncode == 0, done.stdout + done.stderr
    assert _snapshot(checkout) == before


@needs_jq
@pytest.mark.parametrize("rel", FILES)
def test_a_hand_edit_fails_check_and_writes_nothing(checkout: Path, rel: str) -> None:
    data = _json(checkout / rel)
    data["mcpServers"]["hand-added"] = {"command": "true"}
    (checkout / rel).write_text(json.dumps(data), encoding="utf-8")
    before = _snapshot(checkout)

    done = _run(checkout, "--check")

    assert done.returncode == 1, done.stdout + done.stderr
    assert f"drift: {rel}" in done.stdout
    assert _snapshot(checkout) == before


@needs_jq
@pytest.mark.parametrize("damage", ["missing", "invalid"])
def test_a_missing_or_broken_file_is_drift(checkout: Path, damage: str) -> None:
    if damage == "missing":
        (checkout / ".mcp.json").unlink()
    else:
        (checkout / ".mcp.json").write_text("{", encoding="utf-8")
    done = _run(checkout, "--check")
    assert done.returncode == 1, done.stdout + done.stderr


@needs_jq
def test_generate_restores_drifted_files_and_leaves_the_rest(checkout: Path) -> None:
    before = _snapshot(checkout)
    (checkout / ".mcp.json").unlink()
    (checkout / READONLY).write_text('{"mcpServers": {}}', encoding="utf-8")

    done = _run(checkout, "--generate")

    assert done.returncode == 0, done.stdout + done.stderr
    after = _snapshot(checkout)
    assert set(after) == set(before)
    for rel in FILES:
        assert json.loads(after[rel]) == json.loads(before[rel]), rel
    for rel in (".mcp.json", READONLY):
        assert b"\r" not in after[rel]
    untouched = set(before) - {".mcp.json", READONLY}
    assert all(after[rel] == before[rel] for rel in untouched)


@needs_jq
def test_generate_dry_run_writes_nothing(checkout: Path) -> None:
    (checkout / ".mcp.json").unlink()
    before = _snapshot(checkout)
    assert _run(checkout, "--generate", "--dry-run").returncode == 0
    assert _snapshot(checkout) == before


@needs_jq
def test_a_source_naming_an_unlisted_file_is_an_error(checkout: Path) -> None:
    data = _json(checkout / SOURCE)
    data["servers"]["exa"]["files"].append("typo.json")
    (checkout / SOURCE).write_text(json.dumps(data), encoding="utf-8")
    before = _snapshot(checkout)
    assert _run(checkout, "--generate").returncode == 2
    assert _snapshot(checkout) == before


@needs_jq
@pytest.mark.parametrize("args", [("--check", "--generate"), ("--check", "--also-user"),
                                  ("--generate", "--include-gemini")])
def test_source_modes_refuse_sync_options(checkout: Path, args: tuple[str, ...]) -> None:
    before = _snapshot(checkout)
    assert _run(checkout, *args).returncode == 2
    assert _snapshot(checkout) == before

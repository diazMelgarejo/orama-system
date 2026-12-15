"""Orama-side C4/C5/C5a tests. Synthetic fixtures only — no live gossip rows."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

from orama_system.coordination_hygiene import (
    LEGACY_REDACTED,
    classify_payload,
    export_portable_rows,
    inventory_payloads,
    portable_payload,
    render_inventory,
)
from orama_system.fleet_recovery_manager import FleetRecoveryManager

ROOT = Path(__file__).resolve().parents[1]

_SECRET_BRANCH = "feature/acme-merger-secret"
_PRIVATE_DIR = "/" + "/".join(["home", "alice", "worktrees", "acme-merger"])
_LEGACY_LABEL = f"{_SECRET_BRANCH}@{_PRIVATE_DIR}"
_UNCLASSIFIED_LABEL = "alice-laptop:" + "/".join(["", "Users", "alice", "repo"])
_FORBIDDEN = ("acme-merger", "alice", "/home/", "/Users/")
_OPAQUE = "ptp-" + "0" * 32


def test_classification_vocabulary() -> None:
    """Rows are opaque, legacy_label, no_topology or unclassified."""
    assert classify_payload({"worktree": _OPAQUE}) == "opaque"
    assert classify_payload({"worktree": _LEGACY_LABEL}) == "legacy_label"
    assert classify_payload({"kind": "agent_pulse"}) == "no_topology"
    assert classify_payload({"worktree": _UNCLASSIFIED_LABEL}) == "unclassified"
    assert classify_payload("not-a-mapping") == "unclassified"


def test_portable_export_blocks_unclassified_fail_closed() -> None:
    """Unclassified topology is omitted, not passed through."""
    rows = [
        {"kind": "agent_claim", "worktree": _LEGACY_LABEL, "notes": f"from {_LEGACY_LABEL}"},
        {"kind": "agent_register", "worktree": _UNCLASSIFIED_LABEL, "agent_id": "helper"},
        {"kind": "agent_pulse", "worktree": _OPAQUE},
        {"kind": "note", "message": f"at {_PRIVATE_DIR}"},
    ]
    exported, blocked, counts = export_portable_rows(rows)
    dumped = json.dumps(exported)
    for forbidden in _FORBIDDEN:
        assert forbidden not in dumped
    assert "helper" not in dumped
    assert blocked == 2
    assert counts["unclassified"] == 1
    assert counts["legacy_label"] == 1
    assert counts["opaque"] == 1
    kinds = sorted(row["kind"] for row in exported)
    assert kinds == ["agent_claim", "agent_pulse"]
    assert exported[0]["worktree"] == LEGACY_REDACTED


def test_inventory_is_counts_only() -> None:
    """Inventory JSON never echoes stored topology values."""
    counts = inventory_payloads(
        [
            {"worktree": _LEGACY_LABEL},
            {"worktree": _UNCLASSIFIED_LABEL},
            {"kind": "pulse"},
        ]
    )
    rendered = render_inventory(counts)
    for forbidden in _FORBIDDEN:
        assert forbidden not in rendered
    assert json.loads(rendered)["unclassified"] == 1
    assert portable_payload({"worktree": _UNCLASSIFIED_LABEL}) is None


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
@pytest.mark.parametrize(
    "path",
    (
        "state/gossip.db",
        "runtime/coordination.sqlite",
        ".state/claim-board.sqlite3",
        "gossip_events.jsonl",
        ".verboten-literals.local",
    ),
)
def test_raw_coordination_and_registry_paths_are_gitignored(path: str) -> None:
    """Raw history and the private-literal registry stay untracked."""
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", path],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, f"{path} is not ignored"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_tracked_tree_has_no_raw_history_or_registry() -> None:
    """Tracked files must not include gossip DBs, JSONL dumps, or the registry."""
    listed = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
    names = [Path(item.decode()) for item in listed if item]
    suffixes = {".db", ".sqlite", ".sqlite3"}
    leaked = [
        str(path)
        for path in names
        if path.suffix.lower() in suffixes
        or path.name == ".verboten-literals.local"
        or path.name.endswith(".jsonl") and "docs/v2/references/biafra/live-cycle" not in path.as_posix()
    ]
    assert leaked == []


def test_portable_payload_does_not_mutate_input() -> None:
    """Sanitization copies; the source row stays local."""
    payload = {"worktree": _LEGACY_LABEL}
    portable_payload(payload)
    assert payload["worktree"] == _LEGACY_LABEL


@pytest.mark.asyncio
async def test_recovery_restart_does_not_reemit_duplicate_events(tmp_path: Path) -> None:
    """C5: restart reloads persisted state and stays idempotent."""
    state_file = tmp_path / "recovery.json"
    first = FleetRecoveryManager(state_file)
    await first.init()
    events = await first.update_peer("peer-a", is_stale=True, last_seen=1.0)
    assert [event["type"] for event in events] == ["fleet_topology_stale"]
    restarted = FleetRecoveryManager(state_file)
    await restarted.init()
    again = await restarted.update_peer("peer-a", is_stale=True, last_seen=1.0)
    assert again == []


@pytest.mark.asyncio
async def test_reordered_recovery_events_do_not_double_acknowledge(tmp_path: Path) -> None:
    """C5: recovered-then-stale replay cannot invent a second recovery."""
    state_file = tmp_path / "recovery.json"
    manager = FleetRecoveryManager(state_file)
    await manager.init()
    recovered_first = await manager.update_peer("peer-b", is_stale=False, last_seen=10.0)
    stale = await manager.update_peer("peer-b", is_stale=True, last_seen=1.0)
    recovered = await manager.update_peer("peer-b", is_stale=False, last_seen=10.0)
    assert recovered_first == []
    assert [event["type"] for event in stale + recovered] == [
        "fleet_topology_stale",
        "fleet_topology_recovered",
    ]
    duplicate_recovered = await manager.update_peer("peer-b", is_stale=False, last_seen=10.0)
    assert duplicate_recovered == []


def test_sqlite_contention_commits_exactly_one_winner(tmp_path: Path) -> None:
    """C5: under a unique claim key, concurrent writers produce one winner."""
    db_path = tmp_path / "claims.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE task_claims (task_id TEXT PRIMARY KEY, agent_id TEXT NOT NULL)")
    conn.commit()
    conn.close()
    results: list[str] = []
    lock = threading.Lock()

    def attempt(agent_id: str) -> None:
        """Try one exclusive insert; record won or lost."""
        local = sqlite3.connect(db_path, timeout=5)
        local.isolation_level = "DEFERRED"
        try:
            local.execute("BEGIN IMMEDIATE")
            try:
                local.execute(
                    "INSERT INTO task_claims(task_id, agent_id) VALUES (?, ?)",
                    ("task-1", agent_id),
                )
                local.commit()
                outcome = "won"
            except sqlite3.IntegrityError:
                local.rollback()
                outcome = "lost_race"
        finally:
            local.close()
        with lock:
            results.append(outcome)

    workers = [threading.Thread(target=attempt, args=(f"agent-{index}",)) for index in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert results.count("won") == 1
    assert len(results) == 8
    assert set(results) <= {"won", "lost_race"}
    holders = sqlite3.connect(db_path).execute("SELECT agent_id FROM task_claims").fetchall()
    assert len(holders) == 1


@pytest.mark.skipif(os.name != "posix", reason="C5a POSIX SIGSTOP schedule; Windows is pending")
def test_c5a_posix_sigstop_schedule_is_owned_by_perpetua_tools() -> None:
    """C5a live pause/cleanup/reclaim/resume is PT L-1r; orama records the skip here."""
    heartbeat = shutil.which("true")
    assert heartbeat is not None
    try:
        import orchestrator.heartbeat_monitor as heartbeat_monitor
    except ImportError:
        pytest.skip("Perpetua-Tools orchestrator not on PYTHONPATH; POSIX SIGSTOP lives in PT")
    assert hasattr(heartbeat_monitor, "cleanup_stale_claims")


@pytest.mark.skipif(os.name == "posix", reason="Windows pending documentation marker")
def test_c5a_windows_native_evidence_is_pending() -> None:
    """Native Windows L-1r evidence is not collected in this repository."""
    assert os.name != "posix"

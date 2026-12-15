# C4 / C5 / C5a — orama-system v1-side inventory (2026-12-15)

**Register rows:** C4, C5, C5a in the
[master closure plan](../MASTER-CLOSURE-AND-IMPLEMENTATION-PLAN-2026-11-06.md).
**Baseline:** orama-system `main` `c82ced02` (#541) and Perpetua-Tools `main`
`0c8049da` (#538). **This record is counts, owners and paths only.** It does
not print raw GossipBus rows, claim-board payloads, or private-literal
registry values.

PT remains the v1 coordination owner. Orama-system owns this inventory, derived
export fail-closed checks for orama-owned JSON, and the private-literal commit
gate (#540). Runtime claim/cleanup code is not copied here.

## 1. Protected raw coordination history (keep LOCAL)

| Store | What it is | Where it lives | Who reads it |
| --- | --- | --- | --- |
| GossipBus SQLite | Append-only event log (`gossip` table) plus `task_claims` | Node-local PT state (`*.db` / `*.sqlite`); never tracked | PT `GossipBus`, `memory_node` recall, heartbeat cleanup, LAN bridge |
| Claim / heartbeat events | `agent_claim`, `agent_pulse`, `task_claim`, cleanup holds | Same SQLite | PT `task_queue`, `heartbeat_monitor`, CLI |
| Fleet recovery JSON | Peer stale/recovered flags | gitignored `.state/` or `~/.openclaw/state/` | `FleetRecoveryManager` |
| Episodic JSONL | Agent learnings / snapshots | gitignored `*.jsonl` (except the sealed Biafra live-cycle pair) | Memory tools; inventory counts only |
| Private-literal registry | Forbidden stems and fragments | gitignored `.verboten-literals.local` or `OPENCLAW_VERBOTEN_LITERALS` | `private_literal_gate.py`, `repo_hygiene.py` |

This checkout had **no live gossip database**. Inventory of an operator store is
owner-held: run PT `python -m orchestrator.coordination.topology_hygiene inventory --db PATH`
on that host. The command prints **class counts only**.

Tracked orama memory under `.agent/memory/` is Markdown, not the SQLite log.
Do not commit raw rows, exports of those rows, or registry contents.

## 2. Derived exports (C4)

Unclassified topology **blocks** the row (`portable_payload` returns `None`).
Legacy `<branch>@<absolute path>` labels are redacted; residual private-looking
paths also block. Opaque `ptp-<32 hex>` identifiers may export when no
residual private path remains.

Orama implementation: `src/orama_system/coordination_hygiene.py` (in-memory
derived rows only). Canonical gossip export remains PT
`orchestrator/coordination/topology_hygiene.py`.

LAN `/gossip/tail` still serving unsanitized historical rows is an **owner
decision** (PT portable-identity doc, “Not covered”).

## 3. Concurrency (C5)

Exactly one committed claim winner, lock retries, duplicate event UUIDs, and
shuffled replay are covered in PT
`tests/test_coordination_concurrency_replication.py`. Orama adds: recovery
restart idempotence, reordered stale/recovered transitions, and a unique-key
contention check. Replica arrival-order claim folding is characterized in PT,
not treated as authority (doc 68).

## 4. Cleanup liveness race (C5a / L-1r)

**Expected outcome (pre-generation, written before the POSIX run):** cleanup
**holds** (empty release list). A different-name or same-name reclaim **loses**.
The resumed worker is **not** execution-fenced; complete and an external
effect can still occur while the hold lasts. After V1-2, a generation fence
is required; that step is not this batch.

POSIX SIGSTOP schedule (pause → cleanup → reclaim attempt → SIGCONT) belongs
in Perpetua-Tools `tests/test_l1r_cleanup_runtime_race.py`. A first run
froze an in-flight embedding thread and SQLite returned `database is locked`
to cleanup; the test now drains embeddings before SIGSTOP so the L-1r hold
is observable. **Native Windows is pending** (D3); this batch does not
implement it.

## 5. Private-literal registry

Canonical gate: orama-system #540 (`scripts/git/private_literal_gate.py`).
The registry stays local. This work does not add registry files, copy
literals into fixtures, or weaken the gate.

## Seth decisions still open

1. Whether LAN gossip tail is an export boundary (sanitize vs node-local only).
2. Whether to tighten orama joint-mode control-plane token union (V1-0 inventory).
3. Native Windows L-1r evidence host and when to collect it.
4. Merge/activation of this draft; drafts must not be merged by agents.

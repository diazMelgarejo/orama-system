# C12 v1 to v2 feature parity inventory

**Register row:** C12 in the
[master closure plan](MASTER-CLOSURE-AND-IMPLEMENTATION-PLAN-2026-11-06.md)
("Capability inventory first; offline artifact/verifier parity; separately reviewed
retrieval/provider, continuation and distributed-runtime increments"). This file is
the capability inventory and the Gate 0 item of the
[local workspace plan](../plans/2026-10-16-local-workspace.md)
("reproducible capability inventory with code, tests, package SHAs, and limits").

**Date:** 2026-12-16. **Kind:** documentation only. It changes no runtime, serving,
pin, governed flag or generation pointer, ratifies no owner, and claims no host
qualification. It does not authorize merging any referenced work.

Standing rules this inventory keeps:

- v1 never calls v2. A row that says "v2 verifies v1 output" is a statement about v2
  accepting v1 bytes, never about v1 importing v2.
- SQLite `PRAGMA user_version = 2` is a storage schema marker. It is not product v2
  and is not evidence for any row.
- Docs and CI inputs in orama-system are not runtime dependencies of v1 or v2.

## Source commits

Every statement below was read at these revisions. Nothing newer was consulted.

| Repository | Revision read | How obtained |
| --- | --- | --- |
| `diazMelgarejo/orama-system` | `7cbfa67878430e8538f3be0998ac4ec55cd91c4a` (`origin/main`) | fetched; worktree at this commit |
| `oramasys/oramasys` | `d620d1b0f32275cafbf949c9d96a5650aef37240` (`origin/main`) | fetched; read with `git show`/`git archive` |
| `diazMelgarejo/Perpetua-Tools` | `7609dcc2b6786dee6777ebd30c8ad27665bb9ccd` (`origin/main`) | fetched; read with `git show` |
| `oramasys/perpetua-core` | `6d75cfe08af95992dddffab13ae3019aa9c41350` (production pin; also remote HEAD) | GitHub API |
| `oramasys/telos` | `ab92a644911215e6af1ad4a2dee00e7402e51177` (HEAD) | GitHub API |
| `oramasys/phylax` | `a03d8f492c0405f1ab048797f1481462e4dbb869` (HEAD) | GitHub API |
| `oramasys/agate` | `d7ad2688a656a01f583572e2c3a80e3d42ed1e8c` (HEAD) | GitHub API |
| `oramasys/anamnesis` | `99bc10650083b5fec3080912acb0e774ccf2ffda` (HEAD; scaffold) | GitHub API |
| `diazMelgarejo/periscope` | `948a445089d4b7aee5e9c4782b7c2a3261fac6e5` (HEAD) | GitHub API |
| `diazMelgarejo/AlphaClaw` | `e6e1ed7db3e1143c45160e1c1c9e92b674d435c6` (HEAD; a fork) | GitHub API |
| `diazMelgarejo/agentic-stack` | `4f50262d5056f00a0d17a410f0d19bdeed85219e` (HEAD) | GitHub API |
| `diazMelgarejo/perpetua-core` | `5dcbf915545d371f74dfca61e90858f7dd0fc916` (HEAD; see section 6) | GitHub API |

Phylax HEAD is six commits ahead of `2c11d158`, the head named in the closure plan's
2026-12-16 replay note. The Phylax rows below cite file paths at `a03d8f49`.

## Status vocabulary and evidence bar

- **SHIPPED:** a cited commit that is an ancestor of the repository's `main` above,
  and a cited test file. A passing run is stated only where this inventory ran it.
- **PARTIAL:** a v2 owner exists and part of the behavior is present, or both sides
  exist without a cross-version parity test.
- **DEFERRED:** no ratified or implemented v2 owner for the behavior, or the v2 side is
  a plan or scaffold. The reason is given.
- **RETIRED:** a merged removal decision exists. **No row is RETIRED.** D2 retains
  compatibility shims until a separate decision, and no merged removal decision was
  found.

"Ancestor of main" was checked with `git merge-base --is-ancestor`. Oramasys `main`
reaches many v2 commits through merge-sync commits rather than first-parent PR merges,
so this inventory cites commit SHAs, not PR numbers, for Oramasys evidence.
Owners are those in the
[architecture status note](architecture-status-2026-11-06.md) and the
[Oramasys ownership map](https://github.com/oramasys/oramasys/blob/d620d1b0f32275cafbf949c9d96a5650aef37240/ARCHITECTURE.md):
Core structures; Oramasys composes; Telos endpoint authority; Phylax
principal/capability authority; Agate hardware placement; Perpetua-Tools (PT) the v1
runtime owner with shims retained under D2. Where no document assigns an owner, the
row says so and does not invent one.

## 1. What this inventory ran

| Check | Result |
| --- | --- |
| orama-system `tests/test_local_workspace.py` at `7cbfa678`, v1 offline-artifact venv, native Windows | 24 passed |
| Oramasys `src/tests/test_local_workspace.py`, `test_verify_route.py`, `test_artifact_admission.py` at `d620d1b0` (exported tree, dev venv, native Windows, test-only POSIX-permission shim on) | 96 passed, 1 failed |
| Native Windows re-run, 2026-12-20 (UTC), CPython 3.11.15, Oramasys dev venv: Oramasys `src/tests/test_local_workspace.py` at `main` `d620d1b0` (detached temporary worktree, since removed) | 28 passed, 1 failed (`test_offline_run_...`) |
| Same, on Oramasys PR #109 branch `cursor/c6-windows-tier2-argv-failopen` at `bbf4918` (unmerged; its guard exempts only connects inside `socket.socketpair()`) | 29 passed |
| orama-system `tests/test_local_workspace.py` at this PR's branch head `f0aa90bb`, native Windows, CPython 3.11.15, a v1 virtual environment that already had its dependencies; `ORAMA_WIN_SHIM` not set | 24 passed |
| Same v1 test file, Oramasys dev venv with `PYTHONPATH=src` | 24 passed |
| One-off cross-version run: the same synthetic fixture through v1 `run_task` and v2 `run_task`, then each verifier on both outputs (not committed; see section 2) | CSV byte-equal; v2 verifier accepts v1 output with a note; v1 verifier rejects v2 receipt |

The one v2 failure is
`test_offline_run_delivers_bound_csv_and_canonical_receipt`. On native Windows the test
monkeypatches `socket.socket.connect` to fail, and asyncio's Windows self-pipe makes a
loopback `connect` inside `socket.socketpair()`, so the test client cannot start. The
v1 copy of the test exempts only connects issued inside `socketpair()` (v1 commit
`fa25349`); the v2 copy does not. This is a test-harness defect, not an egress defect,
and it was observed on one host. The Oramasys `ci.yml` job reads `ubuntu-latest` and the
only Windows workflow covers private-store tests, so hosted CI does not appear to run it.
The native Windows re-run on 2026-12-20 (UTC) reproduces the failure on Oramasys `main`
(`d620d1b0`) and shows it passing on PR #109 at `bbf4918`, which narrows the exemption
to loopback connects issued inside `socket.socketpair()`, matching v1. So the defect is
fixed on PR #109 only; it is unmerged and `main` still fails. An earlier PR #109 head
(`97ee0d94`) is an ancestor of `bbf4918`; the branch's test change is now the narrowed
form. A search of all remote-tracking branches of both repositories
found the connect guard only inside `test_offline_run_...`, none in a fixture or
autouse fixture, so no guard covering all four privacy profiles exists yet (A7). This
is single-host evidence and not a host qualification, and no other test was run for the
other rows.

## 2. Offline artifact and verifier parity (start here)

Scope: the bounded offline chain "task plus selected source passages plus extractive
records, to CSV, to a separate verifier, to a receipt". v1 code is
`src/orama_system/workspace.py`, `workspace_verify.py`, `workspace_api.py`. v2 code is
`src/orama/workspace/{workflow,verify,api}.py`. Owner: Oramasys (workspace workflow,
API); the kernel gap analysis in the plan found none for this slice.

Merged-commit evidence:

- v1: `cae8bf9` (adds all four files, including the test), ancestor of orama-system
  `7cbfa678`.
- v2: `cf4c9c4` (adds the workflow and test), `78204da` ("bind receipt to hashed input,
  cap inputs, expose limits") and `daa153f` ("quote bare CR rows on Python 3.11; version
  receipts with a legacy path"), all ancestors of Oramasys `d620d1b0`.

| ID | v1 capability | v2 owner and location | Status | Evidence | Required proving test |
| --- | --- | --- | --- | --- | --- |
| A1 | Deterministic CSV artifact from validated sources and records | Oramasys `src/orama/workspace/workflow.py` | PARTIAL | `cae8bf9`; `cf4c9c4`; v1 24 passed; v2 `test_offline_run_...` fails on native Windows because of its network guard (section 1) and was not run on POSIX here; one-off run: CSV text byte-equal for the shared fixture | PENDING, not yet written: a committed golden test in Oramasys that vendors the v1-produced CSV bytes for the synthetic fixture and asserts v2 output byte-equal, so the CSV parity is enforced and not merely observed once. It must also pass on native Windows, where the existing `test_offline_run_...` fails on `d620d1b0`. Oramasys PR #109 (branch head `bbf4918`, not on `main`; the full file passes 29 on native Windows there, section 1) exempts the Windows self-pipe loopback in that test and is relevant to the Windows half only; it adds no golden test |
| A2 | Receipt contents and hash binding | Oramasys `workflow.py` | PARTIAL | v1 receipt schema `workspace-artifact-v1` already carries `input_sha256`, produced in `run_task` from the canonical task, but has no `source_order`, and the v1 verifier does not check `input_sha256` (its checks are artifact hash, CSV shape, source integrity, row count, quote support, spreadsheet safety and schema version). v2 schema is `workspace-artifact-v2` (`78204da`, `daa153f`); its verifier rebuilds the input from `source_order` and verifies `input_sha256`. Hash production is therefore at parity, hash verification is not | Owner decision first: backport `source_order` and an `input_sha256` verification check to v1, or freeze v1 as produced-but-unverified legacy. Then a test pinning whichever is chosen. The plan's "same fields and synthetic parity fixtures" promise holds for CSV only |
| A3 | Independent verifier: reparses CSV, checks schema, rows, source bindings, quote support, artifact hash | Oramasys `src/orama/workspace/verify.py` | SHIPPED | v1 `workspace_verify.py` and `test_verifier_rejects_tampering_independently`; v2 same test name plus `test_a_legacy_v1_receipt_still_verifies_with_an_explicit_note` and `test_an_unknown_receipt_version_fails_closed`. One-off run: v2 verifier accepted genuine v1 output with the note that `input_sha256` was not independently checked | Replace the v2 legacy test's synthesized legacy receipt (a v2 receipt with fields removed) with vendored bytes from a real v1 run. Direction is v2 accepts v1; v1 never imports v2 |
| A4 | v1 verifier on v2 output | none (not required) | n/a (recorded non-parity, not a status) | One-off run: v1 verifier on a v2 receipt fails `receipt_schema`. Consistent with "v1 never calls v2" | None needed. Record that downloaded v2 artifacts must be checked with the v2 verifier |
| A5 | Input refusal: extra fields, duplicate IDs, blank text, unsupported quotes, spreadsheet formulas, oversize body | Oramasys `workflow.py`, `api.py` | SHIPPED | Both repos: `test_invalid_or_unsupported_inputs_do_not_publish`, `test_spreadsheet_formula_cells_are_refused`, `test_oversized_request_is_refused_before_validation` | Existing tests suffice for the shared refusals |
| A6 | Published numeric limits in `capabilities` | Oramasys `workflow.py` | PARTIAL | v2 `test_capabilities_expose_the_numeric_limits` (256 KiB body, 32 sources, 100 records, 12000 and 500 character caps). v1 `capabilities()` returns no numeric limits, but v1 enforces them: `workspace.py` caps sources at 32 (33 gives HTTP 422), records at 100, claim, passage and quote at 12000 characters, task and source title at 500, and `workspace_api.py` rejects a body over 262144 bytes with HTTP 413 | Same decision as A2, then either publish these enforced v1 limits in v1 `capabilities()` or record them in the contract as v1 enforced but unpublished, with a v1 test pinning 33 sources to 422 and an oversize body to 413 |
| A7 | Privacy profiles (local, sources, redacted, open) with no egress in any profile | Oramasys `workflow.py` | PARTIAL | Both: `test_sharing_opt_in_does_not_create_egress` asserts `receipt["actual_disclosure"] == "none"` for each profile, a disclosure claim and not an egress check. The `client` fixture (`src/tests/test_local_workspace.py` at `d620d1b0`) only sets loopback-only environment variables and installs no network guard. The only `socket.socket.connect` guard is inside `test_offline_run_...` (profile `local`, row A1), and it fails on native Windows (section 1) | Install the egress guard where all four profiles run (for example an autouse fixture). The v1 guard in `test_offline_run_...` already rejects every `connect`, loopback included, except on win32 when the calling thread is inside `socket.socketpair()` and the address is a loopback tuple (v1 `fa25349`); it is not a blanket loopback allowance. The v2 guard should be the same: reject every connection for all four privacy profiles, so a profile that called a local model service would fail, except that narrow Windows asyncio `socketpair()` self-pipe case. That makes it pass on native Windows Oramasys PR #109 (branch head `bbf4918`, not on `main`; the full file passes 29 on native Windows there, section 1) only loosens the guard inside `test_offline_run_...` and does not cover the other profiles |
| A8 | Authenticated endpoints (`/api/workspace/run`, `/api/workspace/capabilities`) | Oramasys `api.py` | SHIPPED | Both: `test_control_plane_auth_remains_required` | Existing |
| A9 | Metadata-only observation envelope (no task, source or private text) | Oramasys `workflow.py`; PT Periscope adapter stays shim-only | SHIPPED | Both: `test_observation_excludes_task_source_and_private_text` | Existing. The PT adapter's reading of the envelope is row B24 |
| A10 | Browser workspace front door (`web/src/features/workspace/Workspace.tsx`, `Workspace.test.tsx`) | Oramasys; no UI exists | DEFERRED | Oramasys tree at `d620d1b0` has `src/orama/workspace/{api,verify,workflow}.py` and no front-end; the plan calls the v2 UI "a later slice". v1 keeps the operator console as the front door | Component and rendered-state tests in Oramasys when the slice is chosen; until then v1 stays the only UI |

Findings from this part:

1. The synthetic fixture produces identical CSV from both implementations, so the
   artifact itself has parity.
2. Receipts have diverged. Both produce `input_sha256`, but only v2 verifies it
   (via `source_order`) and versions the receipt as v2; the v1 verifier does not
   check it. The plan's wording that both contracts "have the same fields" is no
   longer true for the receipt.
3. v2 handles v1 receipts but its proof of that is synthetic (A3). A frozen byte
   fixture from a real v1 run would make the claim durable.
4. The v2 egress guard lives only in the `local`-profile offline test, which does not run
   on native Windows, and the four-profile egress test has no guard (A1, A7).

## 3. Rest of the v1 inventory

Inventory basis: orama-system `src/orama_system/*.py`, `bin/` (agents, MCP servers,
shared), `web/`, `scripts/`; PT `orchestrator/*` and `orchestrator/coordination/*`;
and the v1 hacks listed in [doc 10](10-v1-hacks-automation-orbit.md). Each row names
the v1 files, the v2 owner, and the status. File lists for the v2 repositories are
from the revisions in the header. A passing test run is not claimed for these rows.

### 3.1 Coordination and leases

| ID | v1 capability | v2 owner | Status | Evidence and reason | Required proving test |
| --- | --- | --- | --- | --- | --- |
| B1 | Claim board, task queue, claims (`orchestrator/coordination/claims.py`, `task_queue.py`, `cli.py`) | Oramasys orchestrator controller, `src/orama/orchestrator_controller/{store,service,envelope}.py` | PARTIAL | Owner table: "partial implementation; not reviewed, wired or deployed". Oramasys tests `orchestrator_controller/test_store.py`, `test_service.py`, `test_conformance.py`. Closure rows C3a to C3d remain open. PT stays manual (D1) | Doc 68 sections 10 and 10.1 invariant coverage (IC-1 to IC-29) including same-key replay and changed-key rejection, then C3d review |
| B2 | Stale-claim cleanup and liveness (`liveness.py`, `heartbeat_monitor.py`) | Controller expiry worker, `orchestrator_controller/expiry.py` | PARTIAL | PT: `test_coordination_manual_cleanup_characterization.py`, `test_l1r_cleanup_runtime_race.py`. v2: `orchestrator_controller/test_expiry.py`. Native Windows L-1r evidence is pending (C5a) | Real-process pause past the DEAD threshold, cleanup, reclaim, resume, on POSIX and native Windows |
| B3 | Reorder buffer and out-of-order claim folding (`reorder_buffer.py`) | none | DEFERRED | Replica arrival-order folding is characterized in PT and is not authority (doc 68). v2 has an outbox, not replication ([C4/C5 inventory](closure/c4-c5-c5a-legacy-coordination-2026-12-15.md)) | Duplicate and reordered event tests against the real buffer capacity |
| B4 | GossipBus event log (`orchestrator/gossip_bus.py`, SQLite with FTS5 and optional embeddings) | `perpetua-core` `src/perpetua_core/gossip.py` exists; mesh transport is [doc 43](43-gossipbus-mesh-transport.md) "Planned, v2.1+" | DEFERRED | Core's file is a smaller aiosqlite log; the Oramasys map states legacy Core modules "do not transfer satellite authority". No Core test file for gossip in the file list at `6d75cfe` | Schema and query parity test (FTS5 search, event identity) before any claim; PT `test_gossip_bus.py` is the v1 reference |
| B5 | Producer identity and topology hygiene (`producer_identity.py`, `topology_hygiene.py`; orama `coordination_hygiene.py`) | none ratified; [doc 61](61-pt-coordination-principal-identity-design.md) is "design only, nothing implemented" | DEFERRED | v1 side has tests (`tests/test_legacy_coordination_c4_c5_c5a.py` here; PT `test_coordination_portable_identity.py`). C4 owner is PT | Export-scan tests over derived views; synthetic legacy labels absent from portable output |
| B6 | Agent envelope (`envelope_standard.py`) | Core ownership is planned (doc 69); Oramasys has `orchestrator_controller/envelope.py` | PARTIAL | PT `test_envelope_standard.py`; Oramasys `orchestrator_controller/test_envelope.py`. Doc 69 note: no envelope code in Core `6d75cfe` | A cross-implementation vector file consumed by both test suites |
| B7 | Typed handoff and dispatch admission (`handoff_validation.py`, `dispatch_guard.py`) | Phylax `dispatch_composition.py`, `dispatch_permit_store.py`, `dispatch_wire.py` with Oramasys consumers | PARTIAL | PT `test_handoff_validation.py`, `test_dispatch_guard.py`; Phylax `test_dispatch_*`; Oramasys `test_dispatch_*`. Different mechanisms (v1 duplicate suppression, v2 signed permits); no mapping table exists | A written mapping of v1 refusal reasons to v2 permit refusals, with one negative test per reason |
| B8 | Peer fleet health, recovery and split-brain (`fleet_health_monitor.py`, `fleet_recovery_manager.py`, `split_brain_resolver.py`; PT `fleet_topology.py`, `membership.py`) | none | DEFERRED | No v2 owner document or implementation found. `perpetua_core.discovery` and Oramasys `discovery/` cover backend discovery only (B14) | Two-peer partition and heal test on real hosts; hosted CI cannot substitute |

### 3.2 Security, authority and approval

| ID | v1 capability | v2 owner | Status | Evidence and reason | Required proving test |
| --- | --- | --- | --- | --- | --- |
| B9 | One human gate (PT `human_gate.py`) | Phylax `human_gate.py`, `human_gate_github.py` | PARTIAL | PT docstring: kept "until it moves to Phylax". Tests exist on both sides (PT `test_human_gate.py`; Phylax `test_human_gate.py`, `test_human_gate_github.py`). No test runs one scenario against both | Shared scenario vectors: approve once, replay refused, unconfigured gate refuses everything |
| B10 | Swarm launch approval, P5 (`swarm_approval.py`) | Phylax `p5_approval.py`, `model_launch_approval.py`, `fast_launch_gate.py` | PARTIAL | orama tests `test_swarm_approval.py`, `test_swarm_launch.py`; Phylax `test_p5_approval.py`, `test_model_launch_approval.py`, `test_fast_launch_gate.py`. v1 "legacy grandfathering" has no stated v2 equivalent | Mapping of grandfathering cases to v2 refusals |
| B11 | Redaction and memory governance (`redaction.py`, `memory_governance.py`) | Phylax `redaction.py` | PARTIAL | Phylax `test_redaction.py`; PT `test_audit_log.py` family. v2 redaction is scoped to dispatch-boundary details, not stored memory payloads | Same payload corpus through both redactors; diff of what leaks |
| B12 | Append-only audit log, P19 (`audit_log.py`) | Oramasys `api/denial_audit.py` and `providers/outbound_ledger.py` | PARTIAL | PT `test_audit_log.py`, `test_audit_engine.py`. Oramasys ledger is explicitly a per-run decision journal, not a second policy authority; `test_outbound_decision_ledger.py`, `test_verify_route.py` cover denial audit | Define whether P19 immutability is required in v2; if so a tamper test on the v2 store |
| B13 | Endpoint policy and endpoint security (PT endpoint rules; `connectivity.py`, `backend_resolver.py`) | Telos `address.py`, `authorizer.py`, `dialer.py`, `resolver.py`, `transport.py`, `identity.py` | PARTIAL | ADR 62 places v2 endpoint security in Telos; PT keeps v1. Oramasys imports Telos in `gateway/dialer.py`, `gateway/lifecycle.py`, `discovery/probe.py`. Telos tests: `test_authorizer.py`, `test_dialer.py`, `test_resolver.py`, `test_transport.py`. Oramasys `test_gateway_telos_conformance.py` | One conformance table: each PT endpoint rule against a Telos decision |
| B14 | LAN peer authentication, control-plane PKI and TLS proxies (`mesh_auth.py`, `lan_control_plane_pki.py`, `portal_tls_proxy.py`; orama `lan_peer_channel.py`) | Telos `identity.py`, `transport.py`, `bridge.py` for endpoint admission; no owner for the LAN CA and peer-channel ceremony | DEFERRED | [Doc 49](49-peer-mesh-auth-tls-v2-plan.md) "Partially implemented" and [doc 50](50-mesh-security-migration-ladder.md) say Phase D is a v2 launch item. Peer TLS evidence is PT/operator-held | Bidirectional peer handshake on real hosts; hosted CI cannot substitute |
| B15 | Control-plane operator authentication (`control_plane*.py`, orama `session_secrets.py`, `session_secret_routes.py`) | Oramasys `src/orama/api/authz/*`, `auth/*` | PARTIAL | Oramasys `test_api_authz.py`, `test_auth_providers.py`. Write-only session-key entry (operator ruling D5) has no v2 counterpart found | Session-key route parity test or an explicit decision that it stays v1-only |
| B16 | Witness quorum, reputation decay, equivocation, provenance bucketing, distance buckets, monotonic gate, state-transition manager (PT) | none ratified | DEFERRED | PT tests exist for each (`test_witness_quorum.py`, `test_reputation.py`, `test_equivocation.py`, `test_provenance.py`, `test_monotonic_gate.py`, `test_state_transition_manager.py`). The architecture map treats the related PT wiki as "historical STM/mesh-security" specification. No v2 document assigns these | Owner decision first; then per-mechanism parity tests |
| B17 | Dangerous-worker gate and CLI launch/kill (PT `dangerous_workers.py`, `cli_launch.py`; orama `l1_child_registry.py`) | none | DEFERRED | No v2 counterpart found | Kill-switch and spawn-gate tests on native Windows and POSIX |

### 3.3 Routing, hardware and providers

| ID | v1 capability | v2 owner | Status | Evidence and reason | Required proving test |
| --- | --- | --- | --- | --- | --- |
| B18 | Hardware policy and affinity (`model_hardware_policy.yml`, `hardware_policy_cli.py`, `HardwareAffinityError`) | Agate `policy.py`, `fit.py`, `profiles.py`, `evidence.py` | PARTIAL | [Doc 04](04-build-order.md) lifted the error class and schema; `HardwareAffinityError` exists in Core `policy.py` at `6d75cfe`, and Oramasys `graph/perpetua_graph.py` imports it from Agate. Tests: Agate `test_policy.py`, `test_fit.py`; Oramasys `test_route_node_hardware_affinity.py`; PT `test_hardware_policy_cli.py`, `test_hardware_routing.py`. Core still carries a legacy policy module | One YAML policy fixture evaluated by PT and Agate with equal allow/deny |
| B19 | Backend and model discovery and selection (`backend_resolver.py`, `model_registry.py`, `connectivity.py`; orama `model_governance.py`) | `perpetua-core` `discovery/*`; Oramasys `src/orama/discovery/*`; Telos for dialing | PARTIAL | Core tests `test_discovery_selector.py`, `test_discovery_adapter.py`; Oramasys `test_discovery_health_probe.py`, `test_core_telos_discovery_contract.py`; PT `test_backend_resolver.py`, `test_backend_routing.py`. Model-governance pins have no v2 owner (B20) | Same endpoint set resolved by PT and by Core with the same selection |
| B20 | Model governance pins and policy stacks (orama `model_governance.py`; PT `policy_stacks.py`, `legacy_model_names.py`) | none; Phylax `fast_launch_gate.py` covers only the fast-mode exception | DEFERRED | orama `test_model_governance.py`, `test_model_governance_roles.py`. No v2 owner found for pins or stacks | Owner decision, then pin-set parity test |
| B21 | Spend gate, cost guard, frugality router, Tier-5 budget and execution (`spend_gate.py`, `cost_guard.py`, `frugality_router.py`, `tier5_*.py`, `provider_limits.py`, `model_transport.py`) | Oramasys `providers/foreign_transport.py`, `providers/ledger.py`, `providers/outbound_ledger.py` with Telos dial port | PARTIAL | Oramasys transport "ships dark": default config refuses every call, with call and cost caps and held, uncredited unknown outcomes (`docs/foreign-provider-transport.md`; `test_foreign_transport.py`, `test_multi_unit_ledger.py`). The Tier-5 reservation/settlement ledger is a separate authority ([doc 52](52-tier5-frugality-storage-consumer-mapping.md)) with no v2 port. PT tests: `test_spend_gate.py`, `test_cost_guard*.py`, `test_tier5_*.py` | Tier-5 settlement vectors replayed against the v2 ledger; this is the provider increment in section 5 |
| B22 | Local model runtime adapters (LM Studio and Ollama discovery; `scripts/discover-lm-studio.sh`, `lm_link_*`) | Gate 2 of the local workspace plan; Core `llm.py` is an OpenAI-compatible dispatcher | DEFERRED | The plan: "capability-tested GGUF/Ollama adapters" are future. No capability matrix exists | Per-adapter capability tests; unsupported capabilities must refuse |

### 3.4 Execution, memory and knowledge

| ID | v1 capability | v2 owner | Status | Evidence and reason | Required proving test |
| --- | --- | --- | --- | --- | --- |
| B23 | Graph and loop execution, supervisor and tiered pipeline (`supervisor.py`, `worker_registry.py`, `tiered_pipeline.py`; orama `pt_pipeline_client.py`) | `perpetua-core` `graph/*` (structure); Oramasys `graph/*` (composition) | PARTIAL | Core tests `test_minigraph.py`, `test_graph_spec_r3.py`, `test_engine_*`; Oramasys `test_perpetua_graph_spec.py`, `test_execution_guard.py`. The v1 supervisor's file-based persistence and worker registry semantics are not mapped; the owner map says run-lease fencing exists and job-claim leases do not | A mapped v1 supervisor scenario run as a v2 graph with checkpoints and recovery |
| B24 | Observability adapter (PT `periscope_adapter.py`; `diazMelgarejo/periscope`) | PT shim-only; Oramasys emits the metadata-only envelope (A9) | PARTIAL | [Doc 55](55-oramasys-agent-observability-contract-adr.md) "Accepted (Implemented in Perpetua-Tools)". PT `test_periscope_adapter.py` | One envelope sample parsed by the PT adapter in PT CI (direction: PT reads, v2 only emits) |
| B25 | Memory: store, embeddings, RRF, recall, `memory_node` (`memory_store.py`, `memory_embed.py`, `memory_rrf.py`, `gbrain_search.py`) | `oramasys/anamnesis` | DEFERRED | The repository holds `README.md` and `pyproject.toml` only at `99bc1065`. [Doc 56](56-anamnesis-runtime-memory-migration.md): runtime capture fails closed with `ORAMASYS_LESSON_E_ANAMNESIS_UNAVAILABLE`; PT `.agent` stays the v1 authority | Retrieval-grade and provenance tests (PT `test_memory_recall_grade.py` is the v1 reference) against a provisioned backend |
| B26 | Lessons, self-improve and instincts (docs `LESSONS`, `capture_lesson.py`, PT `.agent/tools/learn.py`) | Anamnesis for runtime evidence; PT for development memory | DEFERRED | Same as B25; doc 56 states development memory remains in PT | The controller exit-code and refusal contract tests named in doc 56 |
| B27 | Read-only docs search over HTTP, MCP and A2A (`knowledge_gateway.py`) | Oramasys `src/orama/knowledge/*` | PARTIAL | Both exist: orama `tests/test_knowledge_gateway.py`; Oramasys `test_knowledge.py` (27 cases). [Doc 70](70-portal-knowledge-hitl-development-ladder.md) note separates the two modules. No shared query fixture | One shared corpus and query set with equal ranked results, in both CI suites |

### 3.5 Operator surfaces, agents and tooling

| ID | v1 capability | v2 owner | Status | Evidence and reason | Required proving test |
| --- | --- | --- | --- | --- | --- |
| B28 | API server (`api_server.py`; PT `fastapi_app.py`) | Oramasys `src/orama/api/server.py`, `contracts.py` | PARTIAL | Doc 04: "husk recycled, internals replaced", request/response shapes lifted. orama `test_api_server.py`; Oramasys `test_api.py`, `test_api_authz.py` | Route-by-route table of v1 endpoints with a v2 equivalent, deliberate omission, or refusal |
| B29 | Operator portal (`portal_server.py`, `portals/*`, notifications, restart plan, jobs proxy, CSRF) | Oramasys per doc 70 ladder | DEFERRED | v2 has a knowledge page only. orama has about 20 `test_portal_*.py` files with no v2 counterpart | Per-surface tests when a slice is chosen; v1 stays the operator console |
| B30 | Agent roster, personas, dispatcher, seat contracts, sandbox and spend guard (`bin/agents/*`) | none | DEFERRED | Docs 25 and 53 are plans and critique; no v2 owner implementation found | Registry-to-graph mapping with one executed agent seat |
| B31 | MCP servers and bridges (`bin/mcp_servers/*`; PT `orama_mcp_client.py`, `orama_bridge.py`) | Oramasys knowledge MCP only; oramaclaw lifecycle is [doc 40](40-oramaclaw-lifecycle-plugin.md) "does not claim that the complete control engine exists" | DEFERRED | Standing rule applies: PT calling orama v1 is allowed; v1 calling v2 is not | A v2 MCP tool surface decision first |
| B32 | AutoResearcher loops and backend lock (`bin/agents/autoresearcher`, `autoresearch-inner`, `metaresearch-outer`; PT `autoresearch_bridge.py`; `scripts/autoresearcher_lock.py`) | none | DEFERRED | [Doc 25](25-autoresearcher-doctrine-and-againtra-flagship.md) is an approved plan; 12 orama `test_autoresearcher_*` files are v1 only | Meta-autoresearch is gated by the plan on fixed evaluators and held-out data |
| B33 | OpenClaw, AlphaClaw and gstack/gbrain/ECC integrations (PT `alphaclaw_manager.py`, `alphaclaw_tls_proxy.py`, `ecc_tools_sync.py`, `openclaw_skill_resolver.py`; scripts `install-gstack.sh`) | PT shim-only; [doc 40](40-oramaclaw-lifecycle-plugin.md), [19](19-gstack-optional-integration.md), [41](41-agentic-stack-gstack-gbrain-memory-blend.md) are targets | DEFERRED | PT `test_alphaclaw_*` and orama `test_oramaclaw_portal_routes.py` are v1. Docs 19 and 41 are planning with v1 as the operational path | Lifecycle start, status and stop tests under doc 40 |
| B34 | Method skills: 5-stage process, AFRP, CIDF, `oramasys-method` (`bin/orama-system/*`) | orama-system keeps method authority per the owner table and the PT unbundling map section 2 | DEFERRED | The `oramasys-method` skill already lives in this repository; no v2 port was decided. Whether this is a C12 item at all is an owner decision | `scripts/review/check_orama_skills.py` for v1; nothing new until the decision |
| B35 | Install, bootstrap and platform scripts (`install.sh`, `start.sh`, `setup_macos.py`, `platform/*`, `scripts/bootstrap-environment.sh`) | none; Oramasys `deploy/*` is identity and binding evidence, not an installer | DEFERRED | v1 tests: `test_install_mcp_stack.py`, Windows launcher tests | Fresh-install tests on POSIX and native Windows with host evidence |
| B36 | v1 hacks: path sed, bytecode purge, port conflicts, node version gate, IP discovery, symlink drift (doc 10) | "Orbit" satellites, [doc 10](10-v1-hacks-automation-orbit.md) | DEFERRED | Doc 10 is a plan (Phase 2.5); no satellite code found in the Oramasys tree | One test per hack once a satellite exists, using the doc 11 guard patterns |
| B37 | Repository governance gates (`private_literal_gate.py`, `repo_hygiene.py`, docs pointer sync, architecture-map parity) | none; each repository keeps its own | DEFERRED | `architecture-map-parity.yml` exists in both repositories and compares graph names and shared meaning only. Retirement would need a decision | None until the v1 repositories have a retirement decision |

## 4. Counts

Rows A1 to A10 and B1 to B37 (the A4 row is a recorded non-parity, not a status).

| Status | Rows |
| --- | --- |
| SHIPPED | A3, A5, A8, A9 (4) |
| PARTIAL | A1, A2, A6, A7, B1, B2, B6, B7, B9, B10, B11, B12, B13, B15, B18, B19, B21, B23, B24, B27, B28 (21) |
| DEFERRED | A10, B3, B4, B5, B8, B14, B16, B17, B20, B22, B25, B26, B29, B30, B31, B32, B33, B34, B35, B36, B37 (21) |
| RETIRED | none |

SHIPPED here means the offline chain only. No v1 capability outside section 2 has
cross-version parity evidence, and none was marked SHIPPED on the strength of a v2
file merely existing.

## 5. C12 increments, in order

The closure plan calls C12 "a program of bounded follow-on slices; it is not
authorization for an unreviewable kernel rewrite". Each slice needs its own owner
contract, acceptance command, independent verifier and operator decision. None is
started here.

1. **Offline artifact and verifier parity** (section 2). Smallest work: fix the v2
   native-Windows test guard; vendor real v1 bytes as a v2 golden fixture; decide A2/A6.
2. **Retrieval and provider.** Rows B19, B21, B22, B25, B27. Gate 2 of the workspace
   plan: capability-tested local adapters, then citations binding claim to passage,
   source and acquisition time, then optional web through Telos, then hosted options
   with disclosed cost. The v2 transport ships dark; enabling it needs operator
   configuration, a real Telos dial port and durable admission, and a capability record
   bit (`transport`) that is signed by the operator.
3. **Continuation.** Bounded generate/verify/repair loops, durable attempts, idempotency,
   interrupted publication and uncertain effects (Gate 3). Rows B2, B23. Checkpoints
   alone do not prove safe replay. The capability record schema reserves a
   `continuation` bit that defaults to false.
4. **Distributed runtime.** Rows B1, B3, B4, B8, B14, B16. Blocked on the controller's
   C3d review, on C5a native Windows evidence, and on a mesh transport owner for B4.
   Real-host evidence is separate from hosted CI.

## 6. Other repositories and discrepancies

Other `diazMelgarejo/*` repositories named by the sources read:

- `periscope`: consumed by the PT adapter only (B24). No standalone inventory.
- `AlphaClaw` (a fork) and `agentic-stack`: named in docs 19, 40, 41 and the module
  smoke test. Treated as integration targets under B33, not inventoried as v1 products.
- `perpetua-core`: a repository of that name also exists under `diazMelgarejo` with a
  different head (`5dcbf915`). Every pin and owner document read uses
  `oramasys/perpetua-core` at `6d75cfe`. No document read ratifies the
  `diazMelgarejo` copy as an owner, and it was not inventoried.

Discrepancies found while building this:

1. The C1 dispositions file listed in the task is a documentation-finding ledger, not
   a capability list. The task's "legacy v1 capability" scope has no existing inventory
   in the three reuse documents; this file is the first. The C1 ledger does not name
   repositories beyond orama-system, PT and Oramasys.
2. The workspace plan states v1 and v2 share fields and fixtures. They have not since
   `78204da` (A2, A6).
3. The Oramasys test `test_offline_run_delivers_bound_csv_and_canonical_receipt` fails
   on native Windows (section 1). Hosted CI cannot reveal it.
4. Oramasys evidence commits are reachable from `main` only through merge-sync
   commits, so "merged PR" cannot be cited as a first-parent fact for them.

## 7. Open owner decisions this inventory does not make

- Backport `source_order` and `input_sha256` verification to v1, or freeze v1
  receipts as legacy (A2, A6).
- Whether B16, B17, B20 and B30 to B37 have any v2 owner or are simply v1-retained.
- Whether any v1 repository is retired. Until then, no row can be RETIRED and D2
  shims stay.
- When and where to collect native Windows and POSIX evidence for B2, B8 and B14.

## How to repeat the cross-version check

Use a CPython environment with the Oramasys test dependencies. Put the v1 `src`
directory and the Oramasys `src` directory on the import path. Import
`orama_system.workspace`, `orama_system.workspace_verify`, `orama.workspace.workflow`
and `orama.workspace.verify`. Build the synthetic fixture used in both suites
(one source, one record whose claim equals its quote). The v1 `FIXTURE` in
`tests/test_local_workspace.py` is a plain dict, so build the v1 task first with
`WorkspaceTask.model_validate(FIXTURE)` and call v1 `run_task` on that; build the v2
task with the v2 model and call v2 `run_task`. Compare `csv`, then call each
`verify_artifact(csv, receipt)` on both outputs. `verify_artifact` returns a non-empty
dict even on failure, so judge each outcome from `result["passed"]` (and inspect
`result["checks"]`), not dictionary truthiness. Assert `result["passed"]` for
v1-on-v1, v2-on-v1, and v2-on-v2; assert `not result["passed"]` for the expected
v1-on-v2 rejection (A4).
Expected today: equal CSV; v2 passes on both; v1 passes only on its own.

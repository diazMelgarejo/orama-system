# QF V2-1 — Read-Only Audit Report (oramasys Controller)

> **Published 2026-12-26 as a historical record.** Written 2026-11-11 against oramasys
> `f33d809`; line numbers and "absent today" statements describe that revision, not current
> `main`. Later changes there include schema version 2 and the bounded token replay
> (oramasys PR 102). Only line wrapping, one table cell and one time (now UTC) were changed.
> It approves nothing. Current status is in the [README](README.md).

- **Audit id:** V2-1, per the Queue Fencing and Recovery consolidated plan (2026-11-11), section 5
  row V2-1.
- **Method:** read-only inspection of source, tests and architecture docs in this clone. No test, no
  state-changing command, no runtime change was run. No tracked file was modified, created or
  deleted; the only files written are the three V2-1 report files at the clone root.
- **Labels:** **V** = verified against this clone's source/docs at the audited revision. **U** =
  unverified here (external repository, plan text only, owner-held, or out of scope). Every claim
  carries one.
- **Scrub:** no secrets, addresses, host names or user paths appear; all paths are
  repository-relative.
- **Conflict rule:** where plan text and source disagreed, the item would be stopped and the
  conflict recorded. Section 7: no conflict was found.

## 1. Audited revision (V)

| Item | Value | Basis |
| --- | --- | --- |
| Clone head SHA | `f33d809ac77e708d925d2180c0564e5d8a262484` | `git rev-parse HEAD` in this clone (V) |
| Branch | `main` | git branch query (V) |
| Head commit | Merge of PR #98 from a 2026-11-07 windows C6 slice branch; committed 2026-11-07 14:49:10 UTC | `git log -1` (V) |
| Working tree | Clean at audit time (`git status --porcelain` empty before report files were written) | (V) |
| Cross-check | Plan section 2.1 records oramasys main at `f33d809` with no open PRs — matches this clone head | (V; plan line 37 vs git) |

## 2. IC-1 … IC-29: definition sites and evidence map

### 2.1 Where the ICs are defined in this repository (V)

- `docs/architecture/orchestrator-controller-invariants.md` lines 20–32 is the only in-repo
  definition of the IC identifiers: a family table with one-line rules for IC-1…IC-29 in nine
  families — Authority IC-1…IC-6; Identity and envelope IC-7…IC-10; Atomicity IC-11…IC-14; Leases
  IC-15…IC-18; Provenance IC-19/IC-20; Egress and privacy IC-21…IC-23; Outcomes IC-24/IC-25;
  Dependency direction IC-26/IC-27; Projections IC-28/IC-29. It is self-described as the module-side
  index (lines 34–36).
- `docs/architecture/orchestrator-controller-claim-contract.md` section 9, lines 246–280, gives the
  per-IC coverage statement for this slice ("Partial / Covered / Not in this slice") and the
  evidence pointer per IC.
- **Normative full text is external (U):** doc 68 §3 and §10.1 in the orama-system repository
  (`docs/v2/68-orchestrator-controller-satellite.md`). That document is not in this clone, so its
  full per-invariant text could not be verified here; only the index and contract wording were.

### 2.2 Per-IC map (implementation → test)

Tests live in `src/tests/orchestrator_controller/` (V). "Coverage" summarizes contract §9 (V). Rule
text is the family one-liner indexed in this repo (V); the full normative rule text is external (U).

| IC | Rule (indexed one-liner) | Implementation | Evidence test | Coverage per §9 | Label |
| --- | --- | --- | --- | --- | --- |
| IC-1 | one writer | `store.py:1-13` (sole claim-state writer), `store.py:235-256` `_tx` BEGIN IMMEDIATE; `migrations.py` is the only other SQL writer | `test_conformance.py::test_ic1_only_the_store_and_migrations_write_sql` (238); `test_ic27_*` (250) | Partial; single-process enforcement is a C3d deployment decision | V (deployment half U) |
| IC-2 | observations never mutate state | `store.py:227-231` `task()` read-only; `store.py:220-225` `_read_all` inspection only; `store.py:655-667` mark touches only `outbox.published_at` | `test_conformance.py::test_ic2_observations_leave_every_record_unchanged` (268); `test_envelope.py:46-49` refuses `availability` | Covered | V |
| IC-3 | fail closed | `service.py:70-79` transport (non-attestation, raising port, non-`True` decision → denial); `service.py:94-102` capability (missing/raising/unusable/revoked → denial) | `test_ports.py:103,128,136,142,148,163,188` | Covered | V |
| IC-4 | capability before task lookup | `service.py:58-65` fixed order envelope→transport→capability→store; `store.py:362-376` lookups only after admission | `test_ports.py::test_ic4_capability_precedes_task_lookup` (195) | Covered | V |
| IC-5 | gossip is never a second writer | `outbox.py:8-13` (no entry point ingests events); `store.py:655-667` mark touches only `outbox.published_at` | `test_outbox.py::test_ic5_*` (264, 277, 302) | Covered | V |
| IC-6 | no topology-as-authentication | `ports.py:1-11,45-58` — a channel/host cannot create a principal, capability or lease; `CapabilityQuery` carries no transport/topology data; `service.py:86-93` | `test_ports.py::test_ic6_verified_transport_alone_never_authorizes` (110); `::test_ic6_capability_queries_carry_no_topology` (118) | Covered | V |
| IC-7 | tier-U fields carry no default | `envelope.py:51-60` `_REQUIRED` (no defaults); `envelope.py:200-202` missing-field refusal | `test_envelope.py::test_required_field_has_no_default` (40) | Partial (claim panel); common-header Tier-U validator is Core's — not in this slice | V (panel); U (Core part) |
| IC-8 | tier-C fields declared explicitly | `envelope.py:71` `_ALLOWED` closes the field set; `envelope.py:197-199` unknown fields refused | `test_envelope.py::test_unknown_fields_are_forbidden` (47) | Partial (claim panel); Tier-C declaration is Core's | V (panel); U (Core part) |
| IC-9 | `lineage` required when author ≠ actor; actor never inherits author authority | Not implemented here by design: `envelope.py:26-28,131` validates allowlisted lineage keys; `store.py:613-624` persists supplied lineage in audit; `store.py:627-633` in outbox | `test_conformance.py::test_lineage_is_persisted_when_present_and_never_inferred` (288) | Not in this slice; the requirement is a Core header validator | V (persistence); U (requirement, external) |
| IC-10 | successor needs its own capability | `service.py:105-118` (decision must cover the requesting principal/scope); `store.py:354-355` admission principal must equal request principal | `test_ports.py::test_ic10_successor_needs_its_own_capability` (233) | Covered | V |
| IC-11 | one transaction decides a claim | `store.py:235-256` `_tx`; `store.py:288-302` refusal commits only the clock mark; `store.py:347-389` `apply_admitted` | `test_store.py:99,322`; ten-worker races `test_conformance.py:73,106,166` (threads, connections, processes) | Covered | V |
| IC-12 | claim-scope idempotency is the controller's | `store.py:362-370` key `(principal_id, operation, idempotency_key)`; `migrations.py:72-75` PK; `envelope.py:257-274` request digest; no workflow table exists | `test_store.py::test_ic12_claim_scope_is_principal_operation_and_key` (206); `test_conformance.py::test_ic12_claim_key_after_workflow_rerun_stays_in_claim_scope` (305); `test_envelope.py:121` | Covered | V |
| IC-13 | same key + different content rejected | `store.py:368-369` digest compare → `idempotency.key_reused` | `test_store.py::test_same_key_with_different_content_is_rejected` (198); `test_envelope.py:129` digest covers the lease token | Covered | V |
| IC-14 | stale version cannot mutate | `store.py:397-398,443-448` version/fence compare; `store.py:403-407,468-477` compare-and-set updates via `_exactly_one` (`store.py:704`) | `test_store.py:136,258` | Covered | V |
| IC-15 | lease-bound execution with an unguessable token | `store.py:400-401` `secrets`-derived lease id/token; `store.py:408-411` leases store only `sha256_hex(token)`; `store.py:438-440` constant-time compare | `test_store.py:112,238` | Covered | V |
| IC-16 | conservative recovery | `store.py:575-601` `_expire_one` (pure → `pending`, external → `reconcile`; never reissued); `expiry.py:10-12` | `test_expiry.py::test_external_effects_are_held_for_reconciliation` (138); `test_conformance.py:398,409` | Covered | V |
| IC-17 | restart safety | `test_store.py:352` reopen keeps the active lease; `test_outbox.py:321,333` pending outbox survives restart and process kill | `test_conformance.py::test_ic17_restart_never_reissues_an_unexpired_lease` (327) | Covered | V |
| IC-18 | `recover-expired` is controller-only; clock rule | No client operation `recover-expired` (`envelope.py:22-24`; `test_envelope.py:62` refuses it); `store.py:532-573` recovery requires the live maintenance owner/epoch; `store.py:258-270` `max(clock, high-water)` | `test_expiry.py:98-179,260-299`; `test_store.py:310` backward clock step | Covered | V |
| IC-19 | `source_ref` + `expected_base_sha` for every new job | `envelope.py:58-59` required; `store.py:375-376` source-line compare; `store.py:306-343` `declare_task` validation | `test_store.py:147,87`; isolated-worker base proof `test_conformance.py:374-395` | Partial; worker-side fresh-worktree base proof is outside the controller | V (controller half); U (worker half) |
| IC-20 | legacy rows need an explicit disposition | **Not locatable in this clone**: no implementation and no test exist. Contract §9 line 271 marks it "Not in this slice: legacy-job disposition is owner-held under C3d" with evidence "—" | none (evidence field is "—") | Not in this slice | **Unlocatable (V of absence; owner-held under C3d)** |
| IC-21 | redact before egress | `outbox.py:27-38` `PAYLOAD_ALLOWLIST`; `outbox.py:67-72` `build_redacted_payload`; `store.py:618-624` audit carries lineage only | `test_outbox.py::test_ic21_payloads_are_allowlisted` (90); `test_ports.py::test_ic25_*` (266) | Covered | V |
| IC-22 | no topology/paths/identity in artifacts | `envelope.py:36-49` `_TOPOLOGY`; `envelope.py:74-80` `contains_topology`; `envelope.py:83+` opaque ids refuse topology; `outbox.py:51-64` egress scan aborts the transition (`store.py:628`) | `test_outbox.py:114,134,157` | Covered for module-emitted artifacts; published-document scans are repo hygiene | V (module part) |
| IC-23 | tamper evidence on the card | `outbox.py:39` `ALLOWLIST_DIGEST`; `outbox.py:86-95` `from_row` refuses digest-mismatched rows; `store.py:629-632` writes both digests | `test_outbox.py::test_tampered_payload_is_not_delivered` (244) | Partial; card-level tamper evidence is Core's header | V (outbox rows); U (Core part) |
| IC-24 | explicit statuses, never generic success | `refusals.py:11-38` closed vocabulary (400/401/403/404/409/503); `refusals.py:51-60` unknown code is a programming error | `test_ports.py::test_ic24_status_classes` (255); `test_conformance.py::test_ic24_vocabulary_is_closed_and_has_no_success_code` (428) | Covered | V |
| IC-25 | denials audited without proof material | `store.py:669-688` `record_refusal` (opaque actor or `unknown`; no proof/tokens); `service.py:66-68`; `ports.py:49-52` proof excluded from repr | `test_ports.py::test_ic25_denials_are_audited_without_proof_material` (266; scans table dump and database file bytes); `test_service.py:54` | Covered | V |
| IC-26 | one-way imports (Core only) | Controller modules import stdlib, this package and `orama.graph.private_store` only (`store.py:28-40`); `ports.py:1-11` imports nothing from telos/phylax | `test_conformance.py::test_ic26_imports_are_stdlib_and_this_package_only` (211) | Covered | V |
| IC-27 | this application composes; never a second job-state writer | Repo-wide search: `orchestrator_controller` is imported only by its own modules and its tests; no other `src/orama` module touches the claim tables | `test_conformance.py::test_ic27_no_other_application_module_uses_the_controller_store` (250) | Partial; application composition not built yet | V (scan); U (future composition) |
| IC-28 | projections match canonical exactly, reject before lookup | `envelope.py:174-190` projection equality checked in `from_mapping` before any lookup (`envelope.projection_mismatch`, 400); `envelope.py:214-216` opaque validation | `test_envelope.py::test_projection_mismatch_is_its_own_400` (113); `test_ports.py::test_ic28_projection_mismatch_precedes_capability` (203) | Partial; round projections do not occur on claims | V |
| IC-29 | common header is additive to §4.2 | `envelope.py:197-199` refuses `header` as an unknown field, so it cannot alter §4.2 semantics | `test_envelope.py::test_header_not_accepted_until_core_validator_exists` (52) | Not in this slice; Core's header validator is the owner | V (refusal); U (Core part) |

**Unlocatable ICs: IC-20 only.** Its rule is defined in the in-repo index and contract, but no
implementing code or test exists anywhere in this clone; the contract records it as owner-held under
C3d with an empty evidence field. All other 28 ICs map to source and at least one test in this clone
(V).

## 3. ControllerStore replay and migration behavior

All items in this section are **V** (verified at the audited head) and match the plan's claims (§2.1
lines 55–58; §6.2 Persistence row).

1. **Idempotency row stores the full receipt including the raw lease token.** `ClaimReceipt` carries
   `lease_token` excluded from `repr` (`store.py:92-109`); `to_json()` serializes it into the
   receipt (`store.py:111-125`); `apply_admitted` inserts that JSON as `receipt_json` into
   `idempotency` (`store.py:381-386`); the table is defined in migration version 1
   (`migrations.py:72-75`). The `leases` table itself stores only `sha256_hex(token)`
   (`store.py:408-411`), and the token never enters `audit` or `outbox` (`test_outbox.py:90-98`;
   `test_ports.py:266-285`).
2. **Rebuild on replay.** `from_json` rebuilds the stored receipt and marks it `replayed=True`
   (`store.py:127-132`); an identical key + request digest returns the rebuilt receipt without a new
   mutation (`store.py:362-370`); `test_store.py:186`. The `replayed` flag is a runtime marker on
   the returned object; the stored JSON does not persist it. Only committed transitions create
   idempotency rows — a refusal creates none (`store.py:347-353`; `test_store.py:219`), and the same
   key with a different digest is refused `idempotency.key_reused` (`store.py:368-369`;
   `test_store.py:198`).
3. **Replay still passes the transport and capability ports first.** `ControllerService.submit` runs
   `_check_transport` and `_check_capability` before `apply_admitted` on every call, replays
   included (`service.py:58-65`); a revoked principal cannot read back an earlier receipt
   (`test_ports.py:222`; contract doc lines 123–124). This matches the plan's C3 correction (plan
   §2.3 lines 82–86).
4. **Release returns to pending.** The operation map sends `release` to lease state `released` and
   task state `pending` (`store.py:462-466`); `test_store.py:277`. The contract records this as the
   narrower reading of doc 68 (contract doc lines 83–86).
5. **Reconcile terminal.** `reconcile` is written only by `_expire_one` for `external`-effect tasks
   (`store.py:579`); no transition out of `reconcile` exists in the store (search: only
   `store.py:542,579` mention it); terminal states refuse claims `task.not_claimable`
   (`store.py:395-396`); `test_expiry.py:138`; `test_conformance.py:409`. Reconcile resolution
   tooling is out of slice (contract doc lines 156–158; plan line 156) — consistent, nothing in the
   source resolves it.
6. **Schema version 1 with no recipient field.** Exactly one migration, `version=1
   name="claim_store_v1"`, pinned by its reviewed digest (`migrations.py:48-96`); `SCHEMA_VERSION =
   "1"` with an exact-match check (`envelope.py:29,203-204`); the envelope field set contains no
   recipient field and a repo search for `recipient` finds none (V of absence).
7. **Migration/reopen discipline (supporting).** Unreviewed digests are refused before any statement
   runs (`migrations.py:106-109`); a database recording a newer schema refuses older code
   (`migrations.py:112-113`); a tampered recorded digest refuses at open (`migrations.py:114-116`);
   each migration runs in its own `BEGIN IMMEDIATE` (`migrations.py:121-133`);
   `test_migrations.py:20-101`. Rollback: a code rollback below a recorded migration is refused at
   open; a database holding `active` leases or `reconcile` tasks must be exported, not deleted
   (contract doc §10 lines 295–302).
8. **Clock and busy behavior (supporting).** Effective controller time is `max(clock, stored
   high-water mark)`, persisted in the same transaction (`store.py:258-270`); a refusal commits only
   the mark (`store.py:272-302`); a write-lock timeout refuses `controller.busy` 503
   (`store.py:236-256`); `test_store.py:161,310,336`; `test_service.py:69-119` — capability expiry
   elapsing during verification or during the lock wait refuses (`401 capability.expired`) and
   preserves the high-water mark. This implements the contract's CL-1 timing rule (contract doc
   lines 182–188).

## 4. Telos transport port and Phylax capability port (V)

- **Telos transport port.** `TransportAttestation` (opaque `channel_ref`; adapter-specific
  `evidence` excluded from `repr`), `TransportDecision(verified: bool)`, and the `TransportVerifier`
  protocol whose `verify` returns the decision — raising is treated as a denial (`ports.py:19-42`).
- **Phylax capability port.** `CapabilityQuery` (`proof` excluded from `repr`; carries
  `principal_id`, `operation`, `task_id`, `audience`, `at` — and deliberately **no transport or
  topology data**, `ports.py:8-10,45-58`), `CapabilityDecision` (`allowed`, `denial_code` drawn from
  `CAPABILITY_DENIAL_CODES`, binding fields
  `principal_id`/`operations`/`task_ids`/`audience`/`expires_at`, `revoked`), and the
  `CapabilityVerifier` protocol — raising is treated as unverifiable (`ports.py:60-83`;
  `refusals.py:40-48`).
- **Deny-all defaults.** `DenyAllTransportVerifier` verifies nothing (`ports.py:86-91`);
  `DenyAllCapabilityVerifier` refuses everything as `capability.unverifiable` (`ports.py:94-99`);
  `ControllerService` composes these by default when adapters are absent (`service.py:52-56`);
  `test_ports.py::test_default_ports_deny_everything` (75–82).
- **Fail-closed behavior.** A missing attestation, a raising port, or a non-`True`/unusable decision
  is a denial (`service.py:70-79,94-102`); the controller re-checks every binding of an allowed
  decision — revocation, principal equality, aware expiry sampled at a post-verify clock read,
  operation/task/audience coverage (`service.py:103-119`).
- **CL-1 timing rule.** `Admission.expires_at` is re-checked under the write lock before idempotency
  or task lookup (`store.py:360-361`); expiry elapsing during verification or during the lock wait
  refuses `401 capability.expired` and preserves the clock high-water mark
  (`test_service.py:69-119`); contract doc lines 182–188.
- The ports import nothing from telos or phylax; real adapters are to be composed outside
  `src/orama` (`ports.py:1-11`);
  `test_conformance.py::test_ic26_imports_are_stdlib_and_this_package_only` (211) enforces the
  import discipline.

## 5. Admission composition status

**Exists inside `src/orama` (V):**

- The nine package modules: `__init__.py` (side-effect-free import, lines 1–12), `envelope.py`,
  `refusals.py`, `migrations.py`, `store.py` (720 lines), `ports.py`, `service.py`, `expiry.py`,
  `outbox.py` — claim store, strict envelope, closed refusal vocabulary, reviewed migrations, ports,
  admission pipeline, opt-in expiry worker, redacted outbox.
- Their tests: `src/tests/orchestrator_controller/` — nine test modules plus `doubles.py` (test
  doubles only, "no real adapters", line 1) and `support.py`.
- The architecture docs: `docs/architecture/orchestrator-controller-invariants.md` (module index)
  and `docs/architecture/orchestrator-controller-claim-contract.md` (executable contract), plus
  `ARCHITECTURE.md` rows 28 and 85 recording the module as partial and unwired.

**Missing outside `src/orama` (V of absence, unless noted U):**

- No real Telos-backed `TransportVerifier` adapter exists anywhere in the repository — only the
  deny-all default and the test double (`doubles.py:68-79`). (V)
- No real Phylax-backed `CapabilityVerifier` adapter exists — same evidence; the repo-wide
  `orchestrator_controller` import search finds only the package's own modules and its tests. (V)
- No composing application: nothing constructs `ControllerStore` + `ControllerService` (+
  `ExpiryWorker`, `OutboxPublisher`) into a serving path; there is no network API surface for
  claims; `declare_task` is an in-process composition call and a network-facing task-submission
  authority is explicitly outside this slice (`store.py:306-321`; contract doc lines 88–91,
  322–327). (V)
- Single-writer enforcement across processes for IC-1 remains a deployment decision under C3d
  (contract doc line 252). (U, owner-held)
- IC-20 legacy-job disposition: not implemented anywhere in this clone (see section 2). (V of
  absence)
- IC-29 common-header acceptance: owned by Core's header validator — external to this repository.
  (U)
- Idempotency/audit retention clock and `reconcile` resolution tooling: absent, out of this slice
  (contract doc §12 lines 322–327). (V of absence)
- Nuance: `ports.py:3-4` cites `scripts/serve_with_effect_grants.py` as the composition *pattern*;
  the script exists but composes the API effect-grant path, not the controller. Pattern reference
  only. (V)

## 6. C3d packet outline (per plan row V2-1; draft, U for acceptance)

- **Inputs:** the exact-head SHA (section 1); the claim contract and invariants index; the IC-by-IC
  evidence map (section 2); the replay/migration behavior record (section 3); the port/interface
  record (section 4); the composition-gap statement (section 5).
- **C3d requires** (contract doc §11 lines 316–321; handoff doc lines 26–33): accepted security
  review; legacy-job disposition (IC-20); accepted rollback (§10 draft) and operational runbook (§11
  draft); Telos/Phylax contract review; real adapters composed outside `src/orama`; operator
  acceptance of the exact final SHA.
- **Per the plan:** POSIX and native Windows evidence before any promotion; missing evidence stays
  blocked, not checked (plan §10 and §12 item 4).

## 7. Conflicts between plan text and source

None found. Every plan claim about oramasys source that this audit checked — §2.1 lines 55–64 where
applicable to this repository, the §6.2 old-contract column, and the V2-1 row's premises — matched
the source at `f33d809`. Items that could not be checked here are external (doc 68, doc 69, doc 61
in the orama-system repository) or owner-held gates; those are labeled U, not conflicts.

---

## Deliverable verdict (one line)

**qf-v2-1-audit-report.md: PASS** — audited revision `f33d809ac77e708d925d2180c0564e5d8a262484`
recorded; 28 of 29 ICs mapped to source and tests (IC-20 unlocatable, owner-held under C3d); replay,
migration, port and composition findings match the plan; no plan/source conflicts.

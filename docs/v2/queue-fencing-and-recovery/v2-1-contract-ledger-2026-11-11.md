# QF V2-1 — Section 6.2 Contract-Migration Ledger (six rows)

> **Published 2026-12-26 as a historical record.** Written 2026-11-11 against oramasys
> `f33d809`; line numbers and "absent today" statements describe that revision, not current
> `main`. Later changes there include schema version 2 and the bounded token replay
> (oramasys PR 102). Only line wrapping, one table cell and one time (now UTC) were changed.
> It approves nothing. Current status is in the [README](README.md).

- **Audit id:** V2-1. **Audited revision:** clone head `f33d809ac77e708d925d2180c0564e5d8a262484`,
  branch `main`, clean tree (V).
- **Source of the rows:** consolidated plan section 6.2, lines 228–233. Columns in the plan: Layer |
  Old contract | New contract | Owner | Proving test. This ledger verifies the **old contract**
  column against source and records any deviation; the new-contract column is quoted only to mark
  what is absent today.
- **Method:** read-only. No tests were run; "proving evidence" lists the tests that exist and would
  prove the row, not a run receipt.
- **Labels:** **V** = verified against this clone at the audited revision. **U** = plan text only,
  external repository, or owner-held.

---

## Row 1 — Persistence (plan line 228)

**Old contract (plan, quoted):** "Schema 1; idempotency row stores the full receipt including the
raw lease token; `release` returns to `pending`; `reconcile` terminal"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| Schema 1 | `src/orama/orchestrator_controller/migrations.py:48-96` — `MIGRATIONS` holds exactly one `Migration(version=1, name="claim_store_v1")`; `REVIEWED_MIGRATION_DIGESTS` (94–96) pins only version 1 | V |
| Idempotency row stores the full receipt including the raw lease token | `store.py:111-125` — `ClaimReceipt.to_json()` serializes `lease_token` into the receipt; `store.py:381-386` — `apply_admitted` inserts `receipt.to_json()` as `receipt_json`; `migrations.py:72-75` — `idempotency` table, `receipt_json TEXT NOT NULL`, PK `(principal_id, operation, idempotency_key)`. Matches plan §2.1 lines 55–56 | V |
| `leases` stores only the token digest | `store.py:408-411` (`sha256_hex(token)`), `migrations.py:62-69`; `test_store.py::test_lease_token_is_stored_only_as_a_digest` (112) | V |
| Rebuild on replay | `store.py:127-132` — `from_json` rebuilds the stored receipt and marks `replayed=True`; `store.py:362-370` — identical key + digest returns the rebuilt receipt; `test_store.py::test_identical_replay_returns_the_original_receipt` (186) | V |
| `release` returns to `pending` | `store.py:462-466` — operation map `{"release": ("released", "pending")}`; `store.py:468-477` compare-and-set updates; `test_store.py::test_release_returns_to_pending_and_fences_the_old_lease` (277); contract doc §3 lines 79, 83–86 (narrower reading of doc 68) | V |
| `reconcile` terminal | `store.py:579` — the only writer of the `reconcile` state (`_expire_one`, external effect class); a search of `store.py` for `reconcile` finds lines 542 and 579 only — no transition out of `reconcile` exists; `migrations.py:56` state CHECK includes it; `test_expiry.py::test_external_effects_are_held_for_reconciliation` (138); contract doc §3 line 83 and §6 lines 154–158 | V |

**Deviation:** none found.

**Proving evidence today (not run):** `test_store.py` 99–118, 186–218, 277–287; `test_expiry.py`
138–155; `test_migrations.py` 20–37.

**New-contract dependency (U):** "Versioned reservation fields (Q-68). Token handling per Q-68b. No
change to lease-token digest storage in `leases`" — none of this exists in the source (V of
absence); it belongs to V2-2/V2-3 per plan lines 196–197.

## Row 2 — Contract (plan line 229)

**Old contract (plan, quoted):** "Six operations; envelope schema 1 with no recipient; handoff is
release then claim"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| Six operations | Five client operations `claim/renew/complete/release/fail` (`envelope.py:22-24`) plus the controller-only `recover-expired` (`store.py:532-573`; the envelope refuses it as a client operation — `test_envelope.py` parametrize line 62). Counting note: the plan's IC-18 says `recover-expired` is controller-only, so "six operations" counts five client operations + the controller-only recovery action | V (counting convention recorded) |
| Envelope schema 1 | `envelope.py:29` `SCHEMA_VERSION = "1"`; exact-match check `envelope.py:203-204` (any other value → `ValueError` → `envelope.invalid` via `envelope.py:180-183`); `test_envelope.py:60-61` refuses `"2"` and integer `1` | V |
| No recipient field | `envelope.py:51-71` — `_REQUIRED`/`_OPTIONAL`/`_ALLOWED` contain no recipient field; case-insensitive search for `recipient` across `src/orama/orchestrator_controller/`, its tests and `docs/architecture/` returns no matches | V |
| Handoff is release then claim | Contract doc lines 84–86 ("A handoff is `release` then a fresh `claim` by the next principal with its own capability"); `test_ports.py::test_ic10_successor_needs_its_own_capability` (233–249) | V |

**Deviation:** none found. The only nuance is the operation count above, recorded as a counting
note, not a conflict.

**Proving evidence today (not run):** `test_envelope.py` (whole file), `test_ports.py:233-249`,
`test_store.py:258-294`.

**New-contract dependency (U):** "Reservation on release; schema version bump with old-client
refusal; admission result may carry `verified_at` (Q-AGE)" — absent today (V of absence); see the
Q-68/Q-68b amendment draft deliverable.

## Row 3 — Callers (plan line 230)

**Old contract (plan, quoted):** "No application composition yet; `submit` has tests only"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| `submit` has tests only | `service.py:58-68` defines `ControllerService.submit`; repo-wide search for `orchestrator_controller` finds imports only from the package's own modules and `src/tests/orchestrator_controller/` | V |
| No application composition | No module, script or `bin/` file constructs `ControllerStore` + `ControllerService` (+ `ExpiryWorker`, `OutboxPublisher`) into a serving path; `ARCHITECTURE.md:28` ("not wired") and `ARCHITECTURE.md:85` ("not reviewed, wired or deployed"); no console/entry-point reference to the controller in `pyproject.toml` (search found none) | V |
| Contract's own statement | Contract doc §1 lines 33–36 (ports composed by "composition (scripts, tests)"; service by "the composing application"); §11 lines 316–321 ("real adapters composed outside `src/orama`" is missing for C3d); §12 lines 322–327 (network API and real adapters out of this slice) | V |
| Docstring pointer nuance | `ports.py:3-4` cites `scripts/serve_with_effect_grants.py` as "the pattern": the script exists and composes the API effect-grant path, not the orchestrator controller (it contains no `orchestrator_controller` import). Pattern reference only — recorded, not a deviation | V |

**Deviation:** none found.

## Row 4 — Transport (plan line 231)

**Old contract (plan, quoted):** "Telos transport port and Phylax capability port, deny-all
defaults"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| Telos transport port | `ports.py:19-42` — `TransportAttestation` (opaque `channel_ref`), `TransportDecision`, `TransportVerifier` protocol; raising is treated as a denial | V |
| Phylax capability port | `ports.py:45-83` — `CapabilityQuery` (proof repr-excluded; carries no transport/topology data per `ports.py:8-10`), `CapabilityDecision`, `CapabilityVerifier` protocol; raising treated as unverifiable | V |
| Deny-all defaults | `ports.py:86-91` `DenyAllTransportVerifier`; `ports.py:94-99` `DenyAllCapabilityVerifier` (`denial_code="capability.unverifiable"`); `service.py:52-56` composes them when no adapter is given; `test_ports.py::test_default_ports_deny_everything` (75–82) | V |
| Replay re-passes both ports (already true) | `service.py:58-65` runs transport and capability before `apply_admitted` on every submit, replays included; `test_ports.py::test_revoked_principal_cannot_read_back_a_replay` (222); contract doc lines 123–124; plan §2.3 lines 82–86 | V |

**Deviation:** none found. The byte-identical captured-request-from-another-channel regression test
named in the plan (plan lines 91, 152–153, 231) does not exist yet — it is the proving test for the
Q-68b change; the underlying mechanism (full re-admission on every submit) is present (V), the
dedicated regression test is absent (V of absence).

## Row 5 — Lifecycle (plan line 232)

**Old contract (plan, quoted):** "Opt-in fenced expiry worker; `max(clock, high-water)` rule"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| Opt-in worker | `expiry.py:1-12,43-97` — nothing runs unless an `ExpiryWorker` is constructed and `start()` is called; `test_expiry.py:75-86` (subprocess import check: no thread started), `test_expiry.py:89-92` (no install-time entry point) | V |
| Fenced worker | One owner per database via the `maintenance_owner` row with epoch compare-and-set (`store.py:489-530`; `expiry.py:82-97`); each sweep re-verifies ownership in the same transaction (`store.py:549-556`) and a superseded epoch is refused `worker.fenced` (`store.py:571-572`); `test_expiry.py:246-299,334-344` | V |
| `max(clock, high-water)` rule | `store.py:258-270` `_now` returns `max(observed, mark)` and persists the mark in the same transaction; the mark survives refusals (`store.py:272-302`); `test_store.py:310-316` (backward clock step cannot revive a lease); `test_service.py:90-119` (capability expiry elapsing during verification or lock wait refuses; high-water preserved) | V |

**Deviation:** none found.

**New-contract dependency (U):** "Reservation expiry and refusal policy; forced takeover
controller-only" — absent today (V of absence); belongs to V2-3 (plan line 197).

## Row 6 — Operations (plan line 233)

**Old contract (plan, quoted):** "C3d open; partial implementation not composed"

**Verified against source:**

| Claim | Evidence | Label |
| --- | --- | --- |
| C3d open | Contract doc status block lines 3–6 ("C3d … is **not closed**"); §11 lines 316–321 lists what is missing for C3d | V |
| Partial implementation not composed | `ARCHITECTURE.md:28,85`; invariants doc status line 3 ("partial implementation … not reviewed, not deployed"); the row-3 composition search | V |
| Rollback and runbook are drafts | Contract doc §10 lines 295–302 ("draft, C3d not closed") and §11 lines 304–314 ("draft, C3d not closed") | V |

**Deviation:** none found.

**New-contract dependency (U):** "Renewed exact-head C3d on the final head; runbook and rollback;
reconcile tooling out" — operator-held.

---

**Ledger verdict:** every old-contract claim in plan section 6.2 matches this clone at `f33d809`; no
deviation found in any of the six rows. All new-contract column items are correctly absent from the
source today (V of absence) and are downstream work (V2-2/V2-3, plan lines 196–197).

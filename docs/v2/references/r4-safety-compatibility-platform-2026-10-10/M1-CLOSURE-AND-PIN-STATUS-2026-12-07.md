# M1 closure and current Core pin status (2026-12-07)

**Status:** M1 is **accepted for its defined scope**. "Accepted" means merged, CI-green and
qualified as a hosted-Ubuntu installed set. It does **not** mean production-serving.

This is a forward, dated record. It corrects stale status lines without rewriting the
historical records they sit in. Earlier documents stay as written.

## Operator decision: what "M1 qualified" means (2026-12-07)

M1 is the merged P0, T1 and T2 work plus the `m1-gen2` hosted-Ubuntu Python 3.11 and 3.12
installed-set qualification recorded below. Real-host evidence (R4, R5) and independent
review (R6) are **release gates after M1**. They are not part of M1.

## Legend

- **VERIFIED**: re-checked directly in this review; the run, SHA or digest is given.
- **CLAIMED-ONLY**: stated by an earlier record or PR text; not independently re-verified here.

## Core pin timeline (Oramasys `pyproject.toml`)

| Core pin | Oramasys change | Merge | Status |
| -------- | --------------- | ----- | ------ |
| `04759a5` | initial pin (2026-10-10) | `8e01249` | VERIFIED |
| `4d217f6` | oramasys #26 | `9e90ac4` | VERIFIED |
| `609ff0e` | oramasys #30 | `1388661` | VERIFIED |
| `6d75cfe08af95992dddffab13ae3019aa9c41350` | oramasys #53 with #55 (2026-10-17) | `0081cd4`, `3a447d6` | VERIFIED |

- CI was green on every head and merge. `final-producers` was skipped at the merge.
- Core `main` HEAD is `6d75cfe`, so the production pin is Core's current `main`. VERIFIED.
- Oramasys #56 (`b5f3821`) relabelled the promotion record to `pins-merged`. VERIFIED.

## Generation and evidence

| Claim | Evidence | Status |
| ----- | -------- | ------ |
| Active generation is `m1-gen2` | `requirements/ACTIVE-GENERATION.json` matches the `generation.json` sha256 `661371f533c9a9f3ec1d9de070580ffaef95076db79597d90de22a81290efb17` | VERIFIED |
| Inventory and sealed digests intact | All digests recomputed, 0 mismatches | VERIFIED |
| Transition receipt | `0002-activate-m1-gen2.json` chains to `0001`; marked `retroactive: true` | VERIFIED |
| Qualification run | Run `39070456148`, harness `902d2a8edc3fb1b9f7a91fe93a8aca6f4f000100`, consumer `133553a6` | VERIFIED |
| Artifact, Python 3.11 | `final-producer-evidence-3.11`, 75240 bytes, digest `d50486ca…81600cf` | VERIFIED |
| Artifact, Python 3.12 | `final-producer-evidence-3.12`, 75420 bytes, digest `069ef886…29422234` | VERIFIED |
| Digest chain | Zip sha256 equals the API digest equals the receipt digest (downloaded 2026-12-07) | VERIFIED |
| Sealed files | All 19 sealed files per cell match `sealed-digests.json` | VERIFIED |
| Extra file | An unsealed `evidence-status.json` is present in each artifact | VERIFIED |

The artifacts expire **2027-01-15T21:19:34Z**. A prerelease `m1-gen2-evidence-2026-10-17`
(target `902d2a8e…`) to preserve them is staged but **not yet created**. The session API
refused release creation, so the operator must create it.

## PEP 610 fresh install of `6d75cfe`

| Claim | Evidence | Status |
| ----- | -------- | ------ |
| Clean non-editable install of Core `6d75cfe08af95992dddffab13ae3019aa9c41350` | Oramasys CI [run `39072373596`](https://github.com/oramasys/oramasys/actions/runs/39072373596) (push, merge `3a447d6`), jobs [`test (3.11)`](https://github.com/oramasys/oramasys/actions/runs/39072373596/job/117512453337) and [`test (3.12)`](https://github.com/oramasys/oramasys/actions/runs/39072373596/job/117512453169), step "Verify clean non-editable production install from outside the checkout" prints `OK: clean non-editable install of Core 6d75cfe08af95992dddffab13ae3019aa9c41350` | VERIFIED |
| Same result on the PR | [Run `39074960305`](https://github.com/oramasys/oramasys/actions/runs/39074960305), jobs [`test (3.11)`](https://github.com/oramasys/oramasys/actions/runs/39074960305/job/117520080729) and [`test (3.12)`](https://github.com/oramasys/oramasys/actions/runs/39074960305/job/117520081098) | VERIFIED |
| Verifier behaviour | `scripts/verify_production_install.py` checks `direct_url.json` `vcs_info.commit_id` and rejects editable installs | VERIFIED |

## T1, T2 and later merges

| Item | Merges | Status |
| ---- | ------ | ------ |
| T1 | Core #10 (`f7a443e4`), Phylax #4 (`22dc030d`), oramasys #29 (`edb03457`) | VERIFIED merged |
| T2 | Core #11 (`609ff0ed`), Core #12 (`013d6600`), oramasys `99283f78` | VERIFIED merged |
| Later work | Phylax #30, #31, #33 and oramasys #92 merged CI-green; oramasys `main` `4b34462` has 25/25 green | VERIFIED |
| Phylax pin in production | Verify-only pin `0c3e860` | VERIFIED |

## Still CLAIMED-ONLY (not independently verified here)

- Agate #5 and Telos #7 merges.
- T2-A test counts.
- The #55 approval comment `6241262040`.
- T2-B conformance to REV3 section 6. `budget_ledger.py` named in the plan does not exist;
  `run_control.py` and others do.
- The T1 receipt's open items: client-chosen run and session IDs fencing other leases,
  `StopSignal` reachability, 503 detail leakage, and a missing `UnknownDisposition`.

## Independence

The receipt's seal and digest check was done by the H2 author. **R6 independent review is
open.** Release gates R4 to R8 are open, and `ORAMA_GRANT_SERVING` is unset.

## Operator actions pending

The consumer tracks these tasks in the [Oramasys preservation plan](https://github.com/oramasys/oramasys/pull/105).

1. Verify both original qualification ZIPs against the generation inventory
   and all sealed digests before creating the prerelease. After upload, fetch
   the assets again and record the release link, target and verified digests
   here. Artifact expiry is January 15, 2027. Retain the exact fresh-install
   job links above and distinguish those logs from the frozen qualification run.
2. On December 7 the branch endpoint reported protected, and the effective
   rules listed all eight P0 checks plus two Core gate checks. Preserve them.
   Classic protection details returned HTTP 403. An authorized operator should
   verify admin enforcement and required reviews are disabled, reconcile only
   a confirmed discrepancy and record the readback here. If access is refused,
   return the exact pending command and error to the operator.
   [Effective rules](https://api.github.com/repos/oramasys/oramasys/rules/branches/main)

## Out of M1

- Serving of any kind (`ORAMA_GRANT_SERVING` stays unset).
- T3 to T5.
- Windows, macOS and hardware evidence (R4, R5).
- Independent review (R6) and the remaining release gates through R8.
- Phylax stays verify-only.

## Supersedes

This record supersedes these stale status lines. Each now carries a forward pointer here.

- [docs/v2/README.md](../../README.md): "P0 pin promotion still gated".
- [ADR-D-LG-6](../loop-graph-compatibility-2026-10-09/ADR-D-LG-6-R3-REDUCERS-JOINS-FANOUT.md):
  "remains pinned to pre-R3 Core until P0 requalification".
- [P0 activated closure](P0-ACTIVATED-CLOSURE-2026-10-10.md): "main pins `4d217f6`".

The pin is now `6d75cfe`. See also
[architecture status 2026-11-06](../../architecture-status-2026-11-06.md).

## Preservation update (2026-12-14)

Both original run `39070456148` archives were recovered. Their bytes match
the Actions digests, the `m1-gen2` inventory, and all 19 sealed-file
digests per cell. Each archive retained its extra unsealed
`evidence-status.json`. The six source logs were read again. Four CI cells
showed the non-editable install assertion for Core `6d75cfe`. The two
evidence cells corroborate installed-set inputs within their own scope.
Allowlisted provenance summaries preserve the observed job metadata while
the source logs remain at the original Actions links.

The prerelease draft (ID `482001194`) targets harness `902d2a8e`. The
upload endpoint refused this session with HTTP 401. Preservation remains
open until every asset has been uploaded, redownloaded, and verified. The
original artifacts expire at `2027-01-15T21:19:34Z`.

The active ruleset still lists all ten required contexts and no bypass
actors. The classic protection endpoint returned HTTP 403. Admin
enforcement and any classic review requirements remain pending readback.

Agate [#5](https://github.com/oramasys/agate/pull/5) and Telos
[#7](https://github.com/oramasys/telos/pull/7) were verified merged at the
pinned producer revisions. Treat the standalone native Windows private
store CI as additional component evidence. Its results leave the separate
serving-host and independent-review gates open.

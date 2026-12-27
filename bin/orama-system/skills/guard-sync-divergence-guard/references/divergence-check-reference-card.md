# Guard sync divergence — reference card

## Problem this solves

2026-08-01 guard epic: Perpetua-Tools hardened `audit_engine.py` on PR #319 while
orama canonical still carried the old copy. Running `sync-attribution-guard-scripts.sh`
orama → PT would **clobber** PT improvements. Parity checks reported DRIFTED but
did not distinguish *safe lag* from *sibling ahead*.

## Algorithm (per manifest path)

```text
canon_hash = hash(canonical HEAD file)
sib_hash   = hash(sibling HEAD file)

if canon_hash == sib_hash: SAFE
if sib_hash in canonical git history for path: SAFE (sibling lags — upgrade OK)
if canon_hash in sibling history only: BLOCK (canonical behind — promote sibling)
else: BLOCK (forked / sibling innovations absent from canonical)
```

## Execution surfaces

| Surface | When |
| ------- | ---- |
| `sync-attribution-guard-scripts.sh` | Runs checker `--workspace`, then on the exact target against the checkout it copies from (unless `GUARD_SYNC_SKIP_DIVERGENCE_CHECK=1`) |
| `.githooks/pre-push` | Outgoing commits touch manifest paths: orama checks parity only; a mirror repo runs this check on itself |
| Agent manual | Before any harmonization wave |

## Order of a guard change

Fix in orama-system first, copy byte for byte, compare blob ids. Two draft PRs; the orama one
merges first; the operator merges.

## Emergency bypass

```bash
GUARD_SYNC_SKIP_DIVERGENCE_CHECK=1 bash scripts/git/sync-attribution-guard-scripts.sh <target>
```

Requires explicit operator acknowledgment — never default for agents.

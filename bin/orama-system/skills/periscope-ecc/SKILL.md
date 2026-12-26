---
name: periscope-ecc
description: >
  Optional LAZY SIDECAR for periscope ECC artifacts (repo-local skills + instincts).
  Activates ONLY when a periscope clone with ECC bundle paths is present; skip entirely
  if absent. Neither required by nor a dependency of any other skill — pure sidecar in
  v1; v2 treats periscope as an orbiting satellite that owns its ECC bundle while orama
  only probes and verifies mirror integrity.
metadata:
  type: reference
  optional: true
  sidecar: true
  satellite_v2: true
  verified: 2026-07-28
version: 1.0.0
compatibility: claude-code, cursor, codex, openclaw, hermes-harness, orama-system
allowed-tools: Bash(bash scripts/periscope/*), file-operations
triggers:
  - periscope ECC
  - periscope instinct sync
---

# Periscope ECC — lazy sidecar (optional, repo-local)

## When to Use

Only when a periscope clone with ECC bundle paths is present.

## Activation guard — skip if periscope ECC is absent

Run first; if it prints `SKIP`, do nothing else:

```bash
ORAMA_SYSTEM_ROOT="${ORAMA_SYSTEM_ROOT:-${OPENCLAW_ROOT%/}/orama-system}"
if [[ ! -f "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh" ]]; then
  echo "periscope ECC: set ORAMA_SYSTEM_ROOT to the orama-system checkout" >&2
  exit 1
fi
bash "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh"
```

Expected when absent:

```text
periscope ECC: not present — SKIP sidecar
```

## What this sidecar covers

Periscope owns its ECC bundle under the periscope repo:

| Path | Role |
| --- | --- |
| `.agents/skills/periscope/SKILL.md` | Codex-facing repo skill |
| `.claude/skills/periscope/SKILL.md` | Claude Code repo skill (must mirror Agents copy) |
| `.claude/homunculus/instincts/inherited/periscope-instincts.yaml` | Continuous-learning instincts |

orama-system does **not** vendor or install these files. It only documents the
contract and provides an idempotent mirror verifier.

## v1 vs v2 placement

| Version | Model | orama role |
| --- | --- | --- |
| **v1** | True sidecar | Probe + verify; never install; never fail if absent |
| **v2** | Orbiting satellite | Periscope repo remains ECC SSoT; orama may add transport hooks but does not duplicate bundle content |

## Mirror invariant (Agents ↔ Claude skills)

The two skill files must remain **byte-identical**:

- `.agents/skills/periscope/SKILL.md`
- `.claude/skills/periscope/SKILL.md`

Verify after any ECC harmonization or integrative merge:

```bash
ORAMA_SYSTEM_ROOT="${ORAMA_SYSTEM_ROOT:-${OPENCLAW_ROOT%/}/orama-system}"
if [[ ! -f "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh" ]]; then
  echo "periscope ECC: set ORAMA_SYSTEM_ROOT to the orama-system checkout" >&2
  exit 1
fi
export PERISCOPE_REPO="${PERISCOPE_REPO:?set to the periscope checkout}"
bash "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh"
```

Exit `0` = in sync or absent (SKIP). Exit `1` = drift detected.

## Dependency-update instinct pair (intentional coexistence)

Keep **both** instincts; they serve different trigger granularities:

| ID | Trigger | Shape |
| --- | --- | --- |
| `periscope-workflow-dependency-update` | `when doing dependency update` | Numbered workflow steps |
| `periscope-instinct-dependency-update` | `When updating dependencies for a package or language ecosystem` | Concise action summary |

Each block cross-references its companion in `## Related`. Do not dedupe into one
instinct during harmonization merges.

## PR branch replay (when base already has overlapping ECC)

When the integration base (`merged`) already contains PR #10's bundle and an open PR
still carries pre-merge commits, do **not** merge or rebase wholesale. Use path-scoped
replay:

```bash
ORAMA_SYSTEM_ROOT="${ORAMA_SYSTEM_ROOT:-${OPENCLAW_ROOT%/}/orama-system}"
if [[ ! -d "$ORAMA_SYSTEM_ROOT/.git" ]]; then
  echo "periscope ECC: set ORAMA_SYSTEM_ROOT to the orama-system checkout" >&2
  exit 1
fi
REPLAY_WORKTREE="$(mktemp -d "${TMPDIR:-/tmp}/periscope-pr-replay.XXXXXX")"
cleanup_replay_worktree() {
  git -C "$ORAMA_SYSTEM_ROOT" worktree remove --force "$REPLAY_WORKTREE" >/dev/null 2>&1 \
    || rm -rf "$REPLAY_WORKTREE"
}
trap cleanup_replay_worktree EXIT

git -C "$ORAMA_SYSTEM_ROOT" fetch origin merged
git -C "$ORAMA_SYSTEM_ROOT" worktree add --detach "$REPLAY_WORKTREE" origin/merged
# apply harmonized paths only; git add; commit-clean; force-with-lease
```

Canonical procedure:
[`git-history-surgery/references/path-scoped-pr-replay-reference-card.md`](../git-history-surgery/references/path-scoped-pr-replay-reference-card.md).

Unique path set for the 2026-07-28 ECC fusion:

```text
.agents/skills/periscope/SKILL.md
.claude/skills/periscope/SKILL.md
.claude/homunculus/instincts/inherited/periscope-instincts.yaml
```

## Post-merge ECC sync (periscope repo only)

After an ECC PR merges into periscope `merged`:

```bash
ORAMA_SYSTEM_ROOT="${ORAMA_SYSTEM_ROOT:-${OPENCLAW_ROOT%/}/orama-system}"
if [[ ! -f "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh" ]]; then
  echo "periscope ECC: set ORAMA_SYSTEM_ROOT to the orama-system checkout" >&2
  exit 1
fi
export PERISCOPE_REPO="${PERISCOPE_REPO:?set to the periscope checkout}"
bash "$ORAMA_SYSTEM_ROOT/scripts/periscope/verify-ecc-skill-mirror.sh"
```

Then in Claude Code, from the periscope checkout:

```text
/instinct-import .claude/homunculus/instincts/inherited/periscope-instincts.yaml
/instinct-status
```

If `/instinct-import` is unavailable, import manually or skip — do not block the
merge on orama-side tooling.

## Related

- [`docs/plans/2026-05-24-periscope-l4-integration-plan.md`](../../../../docs/plans/2026-05-24-periscope-l4-integration-plan.md) — L4 sidecar architecture (canonical; design canon + revalidation + epilogue)
- [`docs/reference/periscope-cursor-repo-rules.md`](../../../../docs/reference/periscope-cursor-repo-rules.md) — cursor rules install
- [`scripts/periscope/install-cursor-rules.sh`](../../../../scripts/periscope/install-cursor-rules.sh) — attribution guards + rules (separate from ECC)
- [`git-history-surgery/references/path-scoped-pr-replay-reference-card.md`](../git-history-surgery/references/path-scoped-pr-replay-reference-card.md) — canonical path-scoped PR replay procedure
- [`cidf/references/integrative-editing-examples.md`](../../cidf/references/integrative-editing-examples.md) §9 — good/bad path-scoped PR replay curriculum
- [`afrp/failure-modes.md`](../../afrp/failure-modes.md) §6–8 — CONFLICTING PR, empty-commit, and synthetic SHA replay failure modes
- orama-system **ecc-sync** handles this repo's own ECC bundle post-merge (not periscope); use `/ecc-sync` when available

## Boundaries

### Always Do

- Run the mirror check and skip the sidecar if periscope is absent.

### Ask First

- Editing the periscope ECC bundle.

### Never Do

- Make another skill depend on this one, or target periscope `main`.

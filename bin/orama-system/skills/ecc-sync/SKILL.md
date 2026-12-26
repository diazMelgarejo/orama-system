---
name: ecc-sync
description: Post-merge ECC Tools sync — run after any ECC Tools PR merges into orama-system
disable-model-invocation: true
version: 1.0.0
compatibility: claude-code, cursor, codex, openclaw, hermes-harness, orama-system
allowed-tools: Bash(git *), Bash(gh pr create *), file-operations
triggers:
  - /ecc-sync
  - ECC Tools PR merged
---

# ecc-sync

Run immediately after any ECC Tools PR is merged.

**Dirty worktree?** Stash first — [`../git-history-surgery/references/safe-cross-host-sync-reference-card.md`](../git-history-surgery/references/safe-cross-host-sync-reference-card.md).

```bash
git pull origin main
```

## When to Use

Right after an ECC Tools PR merges into this repo.

## Harmonization rules (periscope pattern)

| Rule | Detail |
| ------ | -------- |
| Supplement, don't replace | Add session YAML under `instincts/inherited/`; append to `*-instincts.yaml` bundle |
| Exclude timestamp churn | Skip `ecc-tools.json` / `identity.json` unless intentional |
| Quality gate | 2–4 curated instincts per stack — no bulk auto-dumps |

Full ritual: [`../../references/learn-eval-ecc-ritual-reference-card.md`](../../references/learn-eval-ecc-ritual-reference-card.md)

Then in Claude Code:

```bash
/instinct-import .claude/homunculus/instincts/inherited/orama-system-instincts.yaml
/instinct-status
```

Or import a session file first, then merge triggers into the bundle:

```bash
/instinct-import .claude/homunculus/instincts/inherited/guard-sync-pr251-2026-08-01.yaml
```

Then commit:

```bash
git switch -c <yyyy-mm-dd-NNN-ecc-sync>
git add .claude/homunculus/instincts
TZ=UTC0 git commit -m "chore(ecc): post-merge instinct import sync"
git push -u origin HEAD && gh pr create --draft --fill   # push once; the operator merges
```

If `/instinct-import` is unavailable, check that ECC Tools MCP is running; otherwise skip the import and
report it as not done.

Related: `.claude/lessons/LESSONS.md` · `.claude/commands/ecc-sync.md` (legacy alias)

## Boundaries

### Always Do

- Stage only the instinct files and report a skipped import.

### Ask First

- Importing an instinct bundle that did not come from the merged ECC PR.

### Never Do

- `git add -A`, a push to `main`, or merging the PR.

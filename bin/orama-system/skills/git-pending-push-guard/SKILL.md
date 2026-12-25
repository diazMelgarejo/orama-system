---
name: git-pending-push-guard
description: >-
  Block git push while MERGE_HEAD, CHERRY_PICK_HEAD, or REVERT_HEAD is set after a
  --no-commit merge/cherry-pick/revert, or during MERGE_MSG, squash, rebase or am. KB exit codes 1–8, conflict vs clean merge
  detection, periscope PR #39 remediation. Triggers on: MERGE_HEAD, pre-push blocked,
  empty PR after merge, no-commit merge, CHERRY_PICK_HEAD, REVERT_HEAD, pending git
  operation before push, GIT_PUSH_E_PENDING.
version: 1.0.0
license: Apache 2.0
compatibility: cursor, claude-code, codex, openclaw, hermes-harness, orama-system
parent_skill: git-history-surgery
triggers:
  - MERGE_HEAD
  - CHERRY_PICK_HEAD
  - REVERT_HEAD
  - pre-push blocked
  - empty PR after merge
  - no-commit merge
  - pending git operation
  - GIT_PUSH_E_PENDING
allowed-tools: Bash(scripts/git/check_no_pending_merge.sh *), file-operations
---

# Git Pending Push Guard

> **Thin entrypoint.** Full invariant, diagrams, KB table, and decision log:
> [`../git-history-surgery/references/pending-operation-push-guard-reference-card.md`](../git-history-surgery/references/pending-operation-push-guard-reference-card.md)

## When to Use

- Before `git push` after any `--no-commit` merge, cherry-pick, or revert
- When pre-push prints `GIT_PUSH_E_PENDING_*`
- When a PR describes a merge but `git diff base...head` is near-empty

## Quick check

```text
scripts/git/check_no_pending_merge.sh
# exit 0 = OK; 1–8 = see reference card KB table
```

Pre-push hook runs this automatically (`.githooks/pre-push`).

## Exception: active history surgery

While a rewrite/expunge is **in progress** (`filter-repo`, `filter-branch`,
`expunge-*.sh`, post-rewrite force-push), **disable hooks** for that window —
do not rely on pre-push to block or validate. Hooks are preventive for normal
commits; during surgery they false-block and stall multi-branch publishes.

```bash
git -c core.hooksPath=/dev/null push --force-with-lease=refs/heads/<branch>:<recorded-sha> origin <branch>
bash scripts/git/install-local-hooks.sh   # before the next ordinary commit
```

Full protocol:
[`../git-history-surgery/references/history-surgery-hooks-safeguard-reference-card.md`](../git-history-surgery/references/history-surgery-hooks-safeguard-reference-card.md).

After surgery completes, this skill's pending-operation checks apply again to
every normal push.

## KB exits (summary)

| Exit | Symbol |
|------|--------|
| 0 | `GIT_PUSH_OK` |
| 1 | `GIT_PUSH_E_PENDING_MERGE_CLEAN` |
| 2 | `GIT_PUSH_E_PENDING_MERGE_CONFLICT` |
| 3 | `GIT_PUSH_E_PENDING_CHERRY_PICK` |
| 4 | `GIT_PUSH_E_PENDING_REVERT` |
| 5 | `GIT_PUSH_E_PENDING_MERGE_MSG` |
| 6 | `GIT_PUSH_E_PENDING_SQUASH` |
| 7 | `GIT_PUSH_E_PENDING_REBASE` |
| 8 | `GIT_PUSH_E_PENDING_AM` |

## Boundaries

### Always Do

- Run the quick check before any push that follows a no-commit merge, cherry-pick or revert.

### Ask First

- Bypassing the guard (document why).

### Never Do

- Push while `MERGE_HEAD`, `CHERRY_PICK_HEAD` or `REVERT_HEAD` is set.

## Parent skill

[`../git-history-surgery/SKILL.md`](../git-history-surgery/SKILL.md) — decision item 11.

Before any push, verify reports against live origin and local code:
[`../../references/integration-synthesis-and-verification.md`](../../references/integration-synthesis-and-verification.md).

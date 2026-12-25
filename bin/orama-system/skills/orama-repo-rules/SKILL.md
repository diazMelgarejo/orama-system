---
name: orama-repo-rules
description: "Mandatory behavioral ruleset for working in the orama-system repo. Read before any code change. Covers: reading docs/LESSONS.md first each session, rules derived from real prior bugs, and links into docs/wiki/ for full rule context. Use when starting a new session in this repo, before making any change, or when unsure which repo-specific convention applies. Don't use for general coding questions unrelated to this repo's own history and conventions."
version: 1.0.0
compatibility: claude-code, cursor, codex, openclaw, hermes-harness, orama-system
allowed-tools: Bash(git fetch *), Bash(git status *), file-operations
triggers:
  - repo rules
  - before any change in orama-system
---

# orama-repo-rules

This is a thin wrapper. The canonical skill lives in this repo at the path below
(resolve the repo root at runtime — paths are never hardcoded).

- Canonical skill path (repo-relative): `SKILL.md`

## When to Use

Starting a session in this repo, before any change.

## Before Use

Before relying on the canonical card, check whether the canonical repository can safely sync:

```bash
ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
cd "$ROOT/."
git fetch origin --prune
git status --short --branch
```

If the repo is on a tracking branch and the worktree is clean:

```bash
git pull --ff-only
```

If the worktree is dirty, use [`git-history-surgery/references/safe-cross-host-sync-reference-card.md`](../git-history-surgery/references/safe-cross-host-sync-reference-card.md) (stash → `pull --ff-only` → pop → commit → push). If the branch is not tracking origin or fast-forward is impossible, report drift — never `git reset --hard` or force-push `main`.

## Load Canonical Skill

Open and follow `SKILL.md` (relative to the repo root). Do not copy behavior from this wrapper.

## Standing rules

Other skills link here instead of repeating these.

- Draft PR before push (`gh pr ready <n> --undo` on an open one), then push once.
- `TZ=UTC0` for every commit.
- After the push, reply to each inline thread: `@{{BotName}} We fixed this in commit {{SHA}}`.
- Base branch: AlphaClaw `clean/macos-26`, periscope `merged`; never `main` in either.
- Guards are fixed in orama-system first, then copied byte for byte.
- Lessons only through Perpetua-Tools `.agent/tools/learn.py`.
- Merges, serving, trust and qualification stay with the operator.

Background: [engineering baseline from v1](../../../../docs/v2/78-engineering-baseline-from-v1.md).

## Windows UTF-8 Note

On Windows PowerShell, set UTF-8 explicitly before reading or writing skill files:

```powershell
[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8='1'
```

## Boundaries

### Always Do

- Read the canonical `SKILL.md` and keep the standing rules.

### Ask First

- Any step the standing rules leave to the operator.

### Never Do

- `git reset --hard` or a force-push of `main`.

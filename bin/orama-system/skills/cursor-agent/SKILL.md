---
name: cursor-agent
description: >-
  Install, configure, and operate the Cursor Agent CLI (`cursor-agent`) for
  fanning out light tasks in parallel alongside the main Sonnet 5.5 session.
  Fallback and alternate paths follow model governance (grok-4.7 medium,
  fast off); grok-4.5 and grok-4.6 are outdated and never launched.
  Cross-platform: macOS/Linux via bash installer, Windows via PowerShell.
  DO NOT confuse with `agent` (Grok Build TUI at ~/.grok/bin/agent) — different tool.
version: 1.2.0
license: Apache 2.0
compatibility: darwin, linux, windows, orama-system, openclaw, hermes-harness
parent_skill: orama-system
triggers:
  - cursor agent
  - cursor-agent
  - fan out tasks
  - cursor cli
  - cursor background agent
allowed-tools: bash, file-operations
---

# Cursor Agent Skill

## Purpose

Operate Cursor's background CLI for bounded, reviewable coding work while
preserving the repository's model-governance, worktree-isolation, and
verification requirements.

## When To Use

Use when a task specifically needs the `cursor-agent` CLI, such as a
file-disjoint implementation subtask or a remote Cursor worker. For ordinary
local editing, use the current harness directly instead of adding a Cursor
dependency.

## Boundaries

### Always Do

- Use an isolated worktree for any task that writes files; never reuse another
  agent's dirty checkout.
- Treat agent output as untrusted until the changed files and required tests
  are independently verified.

### Ask First

- Ask before granting credentials, approving destructive actions, or merging
  and pushing work attributed only to an agent self-report.

### Never Do

- Do not launch an outdated model id (`grok-4.5`, `grok-4.6`).

## Disambiguation

**`cursor-agent`** (`~/.local/bin/cursor-agent`) is Cursor's native background agent CLI.
It is **NOT** the same as `agent` (`~/.grok/bin/agent`, the Grok Build TUI).
Always invoke Cursor agents as `cursor-agent`, never as bare `agent`.

| Command | Binary | What it is |
|---------|--------|------------|
| `cursor-agent` | `~/.local/bin/cursor-agent` | Cursor's background agent — use this |
| `agent` | `~/.grok/bin/agent` | Grok Build TUI — separate product |

## Install

### macOS / Linux

```bash
# Private mode-700 temp dir — see shell-hygiene §7 and integrative-editing-examples §3.
install_dir="$(mktemp -d -t cursor-install.XXXXXX)"
chmod 700 "$install_dir"
install_script="${install_dir}/install.sh"
trap 'rm -rf "$install_dir"' EXIT
curl https://cursor.com/install -fsS -o "$install_script" && bash "$install_script"
# Installs to ~/.local/bin/cursor-agent; adds ~/.local/bin to PATH
```

Verify:

```bash
cursor-agent --version    # e.g. 2026.06.24-00-45-58-9f61de7
cursor-agent models       # list available models
```

### Windows (PowerShell 5+)

```powershell
iwr -UseBasicParsing https://cursor.com/install.ps1 | iex
# Installs to %LOCALAPPDATA%\cursor-agent\ (versioned shims under versions\)
```

Canonical paths (cross-platform):

| OS | `cursor-agent` binary | Permanent PATH entry |
|----|----------------------|----------------------|
| macOS / Linux | `~/.local/bin/cursor-agent` | `~/.local/bin` |
| Windows | `%LOCALAPPDATA%\cursor-agent\cursor-agent.cmd` | `%LOCALAPPDATA%\cursor-agent` |

Idempotent PATH bootstrap (orama-system repo root):

```powershell
.\platform\windows\ensure-partner-cli-paths.ps1
```

Verify (PowerShell):

```powershell
cursor-agent --version
cursor-agent models
```

### Authentication

```bash
cursor-agent login          # browser OAuth flow; tokens stored in OS keychain
cursor-agent status         # verify login, show account info
```

Set API key via env var instead of browser flow:

```bash
export CURSOR_API_KEY="sk-..."   # never commit; load from macOS Keychain or your shell exports
cursor-agent models              # confirms key is accepted
```

## Available Models

Key models for task fanout (from `cursor-agent models`; re-check exact strings there,
since Cursor renames model ids between releases):

| Model string | Display name | When to use |
|---|---|---|
| `composer-2.5` | Composer 2.5 | **Default for all light/parallel tasks** |
| `grok-4.7[effort=medium,fast=false]` | Grok 4.7 | Fallback when composer-2.5 is unavailable or the task is ambiguous (`auto` is editor-only: its router can pick gated models with the choice hidden) |
| `claude-opus-5-5[effort=low]` | Opus 5.5 Low (**escalation-only**, approval per [Escalation approval regimes](../../../../docs/standards/model-governance.md#escalation-approval-regimes)) | Mechanical tasks (format, rename, scaffold) |
| `claude-opus-5-5[effort=medium]` | Opus 5.5 Medium (**escalation-only**, approval per [Escalation approval regimes](../../../../docs/standards/model-governance.md#escalation-approval-regimes)) | Standard coding tasks |
| `claude-opus-5-5[context=1m,effort=high]` | Opus 5.5 1M (**escalation-only**, approval per [Escalation approval regimes](../../../../docs/standards/model-governance.md#escalation-approval-regimes)) | Complex refactors |
| `gpt-5.6-terra` | GPT-5.6 Terra | Fast, cheap file edits |
| `claude-sonnet-5-5[effort=medium]` | Sonnet 5.5 | **Orchestrator-override only** — dispatched exclusively when Opus 5.5 Ultracode / Fable 5.1 workflow explicitly demands it |

Parameterised model override syntax (bracket notation):

```bash
# Escalation-only: run only with the approval [Escalation approval regimes](../../../../docs/standards/model-governance.md#escalation-approval-regimes) requires for Opus.
cursor-agent --model 'claude-opus-5-5[context=1m,effort=high,fast=false]' ...
```

## Model Selection Policy

Three tiers — apply in order:

| Tier | Model | When |
|------|-------|------|
| 1 — Default | `composer-2.5` | All light/parallel tasks; use unless there is an explicit reason not to |
| 2 — Fallback | `grok-4.7[effort=medium,fast=false]` | When `composer-2.5` is unavailable or the task is ambiguous. Never `auto` for agent work (editor-only), and no silent self-selection |
| 3 — Orchestrator-override | `claude-sonnet-5-5[effort=medium]` | ONLY when an orchestrator (Opus 5.5 Ultracode or Fable 5.1 workflow) explicitly demands it for a fan-out subtask. NOT a general default. |

**Never use `claude-sonnet-5-5` as a default.** If no orchestrator has demanded it, use `composer-2.5` (or the Tier 2 fallback; stop and report if neither can run).

### Fallback and alternate paths (supplement)

The tiers above stay the policy for this skill. When they cannot decide, or a
tier cannot run, use the Cursor-path default or an allowed alternative from
[Alexandria model-governance](https://github.com/oramasys/alexandria/blob/docs/mig-pack-ingest-20260925/docs/standards/model-governance.md)
(PR #1, tip `d6da6781`, status Proposed; local pin
`docs/standards/model-governance.md`). Set effort and fast explicitly on these launches.

| Model string | When to use |
|---|---|
| `grok-4.7` | Cursor-path harness default: `{effort: medium, fast: false}` (usage `cursor-grok-4.7-medium`) |
| `composer-2.5` | Allowed alternative: `{fast: false}` only. Fast-on is not a tuple this pin defines |
| `gpt-5.6-terra` | Allowed alternative (explicit operator pick): `{effort: medium, fast: false}` |
| `claude-opus-5-5`, `claude-fable-5-1` | Operator approval per [Escalation approval regimes](../../../../docs/standards/model-governance.md#escalation-approval-regimes) (Fable also needs a hard budget cap) |

```bash
cursor-agent --model 'grok-4.7[effort=medium,fast=false]' ...
cursor-agent --model 'composer-2.5[fast=false]' ...
```

- `grok-4.5` and `grok-4.6` are outdated ids; never launch them.
- `auto` is editor-only, because its router can pick gated Claude models with the choice hidden. It is not a fallback for agent work.
- A fallback never self-escalates: no raised effort, fast mode, or Opus/Fable.

## Key Options (from `cursor-agent --help`)

| Option | Purpose |
|--------|---------|
| `--print` / `-p` | Headless single-turn — prints result to stdout (all tools: write, shell) |
| `--model <id>` | Override model |
| `--output-format <fmt>` | `text` \| `json` \| `stream-json` (with `--print`) |
| `--mode plan` | Read-only planning mode (no file edits) |
| `--mode ask` | Q&A explanations, read-only |
| `--auto-review` | Smart Auto: auto-run safe tool calls, prompt on risky ones |
| `--force` / `--yolo` | Auto-approve all tool calls (trusted CI only) |
| `--worktree [-w] [name]` | Isolated git worktree at `~/.cursor/worktrees/<repo>/<name>` |
| `--worktree-base <ref>` | Branch/ref to base new worktree on |
| `--trust` | Trust workspace without prompting (headless mode only) |
| `--sandbox enabled\|disabled` | Override sandbox mode |
| `--resume [chatId]` | Resume a previous session |
| `--continue` | Continue most recent session |

## Light Task Fanout Pattern

**Composer 2.5** (`composer-2.5`) is the default model for parallelising light work
alongside the main orchestration session. Use the Tier 2 fallback when `composer-2.5`
is unavailable.

```bash
# Parallel single-turn jobs (background) -- write to a repo-relative
# artifact dir, not /tmp: Fan-out Safety § 2 below only permits verifying
# repository-relative paths.
mkdir -p .cursor-agent-artifacts
cursor-agent -w cursor-annotate-$(date +%s) \
  --print --model 'composer-2.5[fast=false]' \
  "Add type annotations to scripts/discover.py; only functions, no variables" \
  --output-format json > .cursor-agent-artifacts/task-a.json &

cursor-agent -w cursor-rename-$(date +%s) \
  --print --model 'gpt-5.6-terra[effort=medium,fast=false]' \
  "Rename all snake_case variables in tests/test_foo.py to camelCase" \
  --output-format json > .cursor-agent-artifacts/task-b.json &

wait   # collect when done
```

**Division of labour:**

| Main session (Sonnet 5.5 full orchestration) | cursor-agent (composer-2.5 default) |
|----------------------------------------------|-------------------------------------|
| Architecture decisions | Mechanical file edits |
| CIDF write discipline | Grep-and-replace tasks |
| Cross-repo synthesis | Doc generation |
| Security & policy review | Test scaffolding |
| Final crystallisation | Format / lint fixes |
| AFRP gate | Single-file refactors |

**Budget note:** `cursor-agent` consumes Cursor credits (not Anthropic API tokens).
Light tasks = `--model 'composer-2.5[fast=false]'` (default) or `--model 'grok-4.7[effort=medium,fast=false]'` (fallback) or `--model 'gpt-5.6-terra[effort=medium,fast=false]'`. Never `--model auto`.

## Fan-out Safety

Three practices proven across a multi-day cross-repo session running many
concurrent cursor-agent/codex/Cline dispatches — apply all three whenever
`wait`-collecting parallel jobs, not just when something visibly goes wrong:

1. **File-disjoint clustering.** Before fanning out, partition tasks so no
   two concurrent jobs write the same file or overlapping region of the
   same file. Two agents editing the same file concurrently is not a "merge
   it later" problem — it silently produces whichever write lands last, with
   no conflict marker and no error, and the loser's fix simply disappears.
   If two tasks genuinely must touch the same file, run them sequentially
   (pipeline, not parallel) instead of trusting a post-hoc merge.
2. **Verify self-reports, don't trust them.** A cursor-agent job's own
   `--output-format json` summary ("done", "3 tests added", "fixed") is a
   claim, not a result. After `wait`, re-check the actual artifact directly
   — but only from **repository-owned, repository-relative** paths. Reject
   absolute paths and any path containing `..`. `git ls-files
   --error-unmatch` alone is not sufficient — it accepts tracked symlinks
   that resolve outside the repo. Canonicalize each claimed path
   (`realpath`) and require the resolved path to remain under
   `$REPO_ROOT` before treating it as verified, in addition to checking it
   with `git ls-files --error-unmatch -- <path>` (or confining reads to an
   explicitly approved output directory under the repo) before `cat`,
   `git diff`, or re-running tests on it. This mirrors the session-wide
   discipline of verifying claims over labels (`lesson_70713965dc1b` in
   Perpetua-Tools `.agent/memory` — originally about a merge tool's
   "clean" label, the same principle applies to any subagent's own
   completion report).
3. **Concurrent-job-race awareness.** Two cursor-agent (or cursor-agent +
   Cline/codex) jobs dispatched in the same fan-out round can both open a
   PR, both edit the same lesson/config file, or both act on the same
   GitHub issue within the same minute — seen repeatedly this session as
   PR sprawl (a stacked PR merged by one run while another run opened a
   duplicate against `main` for the identical fix). Before merging or
   closing anything a fan-out job produced: `git fetch --prune`, then
   `gh pr list --state all` (open alone misses siblings that already
   merged or closed), and compare changed files + commits against every
   sibling. Overlap is **blocking** — stop the merge/close and reconcile
   through the merge protocol below; don't assume the dispatch list from
   when you kicked off the round is still accurate.

See [`../git-history-surgery/SKILL.md` § Multi-Agent Branch Merge](../git-history-surgery/SKILL.md)
for the full simulate-before-touching protocol once two fanned-out branches
need reconciling, and Perpetua-Tools `perpetua-memory` skill § Concurrent-agent
collisions for the memory-file-specific version of practice 3.

## Worktree Isolation

For tasks that write files and must not collide with the main session:

```bash
cursor-agent -w cursor-fix-$(date +%s) \
  --print --model 'composer-2.5[fast=false]' \
  "Refactor scripts/foo.py to add structured logging"
# Runs in ~/.cursor/worktrees/<repo>/cursor-fix-<ts>/
# Review and merge back with git after the agent completes
```

## orama-system Stage 4 Integration

In Stage 4 (Masterful Execution), dispatch mechanical subtasks as cursor-agent
headless jobs while the main session handles judgment work:

```bash
# Example Stage 4 parallel dispatch -- repo-relative artifact dir, see § Fan-out Safety
mkdir -p .cursor-agent-artifacts
_JOBS=()

cursor-agent --print --model 'composer-2.5[fast=false]' \
  "Scan bin/ for TODO comments; output as JSON list" \
  --output-format json > .cursor-agent-artifacts/todos.json &
_JOBS+=($!)

cursor-agent --print --model 'gpt-5.6-terra[effort=medium,fast=false]' \
  "Generate pytest stubs for every function in scripts/new_module.py" \
  --trust > .cursor-agent-artifacts/test-stubs.py &
_JOBS+=($!)

# Main session does judgment work here ...

wait "${_JOBS[@]}"
```

## MCP Integration

Cursor agents inherit the MCP servers configured in the workspace `.cursor/mcp.json`.
**CRG (`code-review-graph`) endpoint is platform-specific** — macOS/Linux use Ollama
`:11434`; Windows uses LM Studio `:1234`. See
[`../code-review/references/crg-platform-endpoints.md`](../code-review/references/crg-platform-endpoints.md).
On Windows after ECC install, run `bash bin/orama-system/scripts/sync-cursor-mcp.sh`.

Manage MCP servers:

```bash
cursor-agent mcp list
# Register via MCP UI: command npx, args ["-y", "ai-cli-mcp@<PINNED_VERSION>"]
# Never bare @latest — registry contents can change between installs (rug-pull).
# Pin after explicit review; bump deliberately (see firecrawl-cli pin pattern).
```

Approve all MCPs automatically in headless mode:

```bash
cursor-agent --print --approve-mcps --model 'composer-2.5[fast=false]' "..."
```

## Windows / Hermes Harness

On Windows, invoke from PowerShell or Git Bash:

```powershell
cursor-agent --print --model 'composer-2.5[fast=false]' "task here" --trust
```

From a Hermes-scripted workflow:

```bash
# In Git Bash on Windows
cursor-agent --print --model 'gpt-5.6-terra[effort=medium,fast=false]' \
  "List all .py files modified in the last 24h" --output-format json
```

## Update

```bash
cursor-agent update      # update to latest version
cursor-agent about       # show version + system info
```

## Commands Summary

| Command | Purpose |
|---------|---------|
| `cursor-agent login` | Authenticate via browser OAuth |
| `cursor-agent logout` | Sign out and clear stored auth |
| `cursor-agent status` | Show auth status and account |
| `cursor-agent models` | List available models |
| `cursor-agent mcp` | Manage MCP servers |
| `cursor-agent worker` | Start private cloud worker |
| `cursor-agent update` | Update to latest version |
| `cursor-agent about` | Version + system info |
| `cursor-agent ls` | Resume a chat session |
| `cursor-agent resume` | Resume latest chat session |

## PR body updates (Cloud agents)

Before pushing to an existing PR: check `isDraft`, convert to draft, push once. Reply
to each review comment with `@{{BotName}} We fixed this in commit {{SHA}}`.

When a Cloud agent updates an **existing** PR after harmonization, review fixes, or CI notes:

1. **Default:** `post_comment` / `gh pr comment` only (Layer 0).
2. **Body append:** only after the **operator** minted `operator-grant-v2` (HMAC + digest bind)
   via `grant-pr-body-human-override.sh` in an operator terminal.
3. Run **only** `append-pr-body.sh` with the same `--file` or `--message` as the grant.

Load: [`../cursor-pr-body/SKILL.md`](../cursor-pr-body/SKILL.md)  
Rules: `.cursor/rules/pr-body-comment-only.mdc`, `.cursor/rules/append-only-pr-body.mdc`  
Scripts: `scripts/cursor/grant-pr-body-human-override.sh`, `scripts/cursor/append-pr-body.sh`

## References

- Platform affinity (when to use cursor-agent vs Hermes vs OpenClaw): [`../hermes-harness/references/platform-affinity-routing.md`](../hermes-harness/references/platform-affinity-routing.md)
- orama-system Stage 4: [`../../SKILL.md § MODE 2 Stage 4`](../../SKILL.md)
- Win PATH bootstrap: [`../hermes-harness/SKILL.md § Windows Bring-Up`](../hermes-harness/SKILL.md)
- [`../git-history-surgery/SKILL.md`](../git-history-surgery/SKILL.md) § Multi-Agent Branch Merge —
  reconciliation protocol once fanned-out branches need merging; § Decision Flow,
  item 13 — patch-equivalence rebase recovery for a stacked fan-out family


## Optional: Interactive Provider Setup

Idempotent, opt-in onboarding for provider selection (Claude, Codex,
Antigravity/Gemini, Cline, BigModel, Perplexity API) — same pattern vanilla
OpenClaw/Hermes onboarding uses.

- **Agent-mediated run:** use `AskUserQuestion` to pick a primary provider;
  already-configured providers are auto-added as fallback.
- **Human terminal:** `bash bin/orama-system/scripts/interactive-provider-setup.sh`
  (60s opt-in prompt, `[ -t 0 ]`-gated).
- **Non-interactive (CI/subagent):** skipped automatically; unset providers
  get `null` placeholders, never a blocking prompt.

Full doctrine: [`references/interactive-provider-setup.md`](../../references/interactive-provider-setup.md)

---
name: cline-openclaw-agent
description: Create or reconcile the dedicated OpenClaw Cline sub-agent at `~/.openclaw/agents/cline-agent` and wire the Cline CLI (v3.x) as an agentic coding backend via exec, ACP, and MCP bridges. Use when installing, repairing, delegating to, or validating the explicit `cline-agent` without changing the Main Agent, global default routing, or the existing `codex-agent`/`coder` agents. Covers all Cline CLI modes — act, plan, TUI, zen/hub, ACP, JSON one-shot, worktree, kanban, hooks, schedule, history, plugin, skill, connect, doctor, auth, config.
version: 1.0.0
compatibility: openclaw, cline-cli
allowed-tools: bash, file-operations
triggers:
  - cline agent
  - cline-agent
  - cline openclaw
  - bind cline backend
  - cline cli backend
  - cline acp bridge
---

<!-- wandb-inference-working-config -->
## W&B inference

`invalid model ID` from the Cline CLI is stale provider metadata, not a
bad model id. `tokenSource` must be `manual` (or Cline's `oauth` or
`migration`) and `updatedAt` must be UTC with millisecond precision and a
trailing `Z`. Repair a shared entry with
`bin/orama-system/scripts/cline-provider-profiles/switch_cline_provider.py`.
When two routes run side by side, use
`bin/orama-system/skills/cline-wandb/scripts/launch_cline_wandb.py`.
Use the OpenAI client and Weave only if that error remains after the
metadata is current. Do not send a CoreWeave team/project string.
Shell-source the operator W&B env file before reading
`DEEPSEEK_V4_FLASH_WANDB`.

The union worker is [Wanda](../wanda-wandb/SKILL.md): Cline coding discipline plus Agnes fan-out, on that client.


# Cline OpenClaw Agent

## Purpose

Maintain one explicit Cline-backed coding sub-agent. It is never the default
route. The Main Agent (or any allowlisted parent) delegates coding tasks to it;
the agent either reasons with its own OpenClaw model or shells out / bridges to
the `cline` CLI for agentic tool loops.

## Architectural Note (read first)

Unlike `codex-agent` — which binds `codex/gpt-5.5` as a **native OpenClaw model
provider** because `codex serve` exposes an OpenAI-compatible app-server —
**Cline does not expose an OpenAI completions endpoint.** The Cline hub daemon
(`ws://127.0.0.1:25463/hub`) speaks Cline's own protocol, and `cline --acp`
speaks ACP, not OpenAI completions. The actual upstream API
(`https://api.cline.bot/api/v1/chat/completions`) is OpenAI-compatible but is
fronted by a short-lived WorkOS OAuth token that only the Cline CLI can refresh.

Therefore `cline-agent` is **not** a model-provider binding. It is an OpenClaw
agent that uses the **ClinePass path as the better default** for coding tasks:

1. **Default coding execution: `cline` CLI via `cline-pass/glm-5.3-flash`** (Cline
   Credits through `api.cline.bot`). This is the preferred path because:
   - **No rate limits** — OpenRouter free tier is limited to 50 req/day, 20 RPM
   - **1M context window** — full glm-5.3-flash capability with reasoning + tool loops
   - **Dedicated billing** — Cline Credits are separate from OpenRouter credits
   - **Auto-refreshing auth** — the Cline CLI refreshes its WorkOS token automatically
2. **glm-5.3-flash Ultimate Fallback**: When ClinePass is unavailable, agents fall back to
   `bin/orama-system/skills/glm52-fallback/` which provides:
   - Direct glm-5.3-flash API access via BigModel GLMs
   - Environment vars: `GLM52_API_KEY` and `GLM52_ENDPOINT`
   - See [glm-5.3-flash fallback setup](../glm52-fallback/setup-glm52.sh) in the canonical root skill
3. **Lightweight agent model: `openrouter/free`** (free auto-router) — used only
   for routing/triage/quick replies that don't need tool loops. This is the
   limited/restricted fallback, not the primary coding path.
4. Delegates agentic execution to the `cline` CLI through three bridges:
   **exec** (one-shot shell-out), **ACP** (`openclaw acp client --server cline
   --server-args --acp`), and **MCP** (`openclaw mcp serve` → `cline mcp
   install`).

See [references/cline-backend-binding.md](references/cline-backend-binding.md)
for the full contract and the reasoning behind each decision.

## Canonical State

| Field | Required value |
| --- | --- |
| Agent id | `cline-agent` |
| Workspace | `~/.openclaw/agents/cline-agent` |
| Agent state directory | `~/.openclaw/agents/cline-agent/agent` |
| Agent model (lightweight) | `openrouter/free` (free auto-router — routing/triage only) |
| Default coding execution | `cline` CLI via `cline-pass/glm-5.3-flash` (Cline Credits — **preferred**) |
| Thinking | `medium` by default; `high`/`xhigh` only when requested |
| Tool profile | `coding` |
| Delegation allowlist | `agents.defaults.subagents.allowAgents` contains `cline-agent` |
| Channel routing | None; invoke explicitly or delegate through the allowlist |
| Cline CLI | the executable named by `CLINE_BIN` if set, else `cline` v3.x on PATH (resolved via `command -v cline`), or the Windows desktop app's `%LOCALAPPDATA%\Cline\cline-cli.exe`. The ACP bridge needs PATH |
| Cline provider | `cline-pass` with model `cline-pass/glm-5.3-flash` (Cline Credits, `api.cline.bot`) |

Use the current OpenClaw shape, not legacy fields:

```json
{
  "id": "cline-agent",
  "name": "cline-agent",
  "workspace": "~/.openclaw/agents/cline-agent",
  "agentDir": "~/.openclaw/agents/cline-agent/agent",
    "model": "openrouter/free",
  "thinkingDefault": "medium",
  "tools": {"profile": "coding"}
}
```

The parent allowlist is a separate managed field:

```json
{
  "agents": {
    "defaults": {
      "subagents": {"allowAgents": ["cline-agent"]}
    }
  }
}
```

Preserve every other existing allowlisted agent (e.g. `codex-agent`). Do not use
`agents.bindings.*.allowAgents`.

## Procedure

Run the binder from the skill directory:

```bash
bash scripts/bind_cline_backend.sh --effort medium
```

The binder must:

1. Resolve the running OpenClaw CLI through the repository resolver.
2. Verify the Cline CLI is present (`CLINE_BIN`, PATH or the desktop app); outside
   `--dry-run` it first installs or updates the CLI from npm. Report `needs_cline`
   without modifying config if absent.
3. Create the agent with `openclaw agents add` only when its id is absent.
4. Refuse an existing `cline-agent` whose workspace differs from the canonical path.
5. Reconcile only `model`, `thinkingDefault`, `tools.profile`, `agentDir`, and the
   preserved delegation allowlist (union-merge `cline-agent` into `allowAgents`).
6. Create or update only OramaClaw marker regions in `CLINE.md`, `IDENTITY.md`,
   `AGENTS.md`, and `TOOLS.md`; create `SECURITY.md` only when missing.
7. Restart the gateway only after agent configuration changed, validate the
   config, and report `ok`.

Use `--dry-run` to preview. The normal rerun must make no configuration or
workspace write when state already matches.

## Workspace Template

```bash
python scripts/generate_cline_openclaw_profile.py \
  --workspace ~/.openclaw/agents/cline-agent \
  --effort medium
```

| Flag | Default | Effect |
| --- | --- | --- |
| `--workspace PATH` | `~/.openclaw/agents/cline-agent` | Target workspace directory |
| `--effort medium\|high\|xhigh` | `medium` | Sets `thinkingDefault` in the `IDENTITY.md` marker |
| `--dry-run` | off | Reports which files would change without writing |

### Bridge 1 — Exec one-shot (simplest, works now)

```bash
cline "refactor lib/foo.js to add a cache" \
  --json --auto-approve true \
  -c /path/to/repo \
  --thinking medium \
  -P cline-pass -m cline-pass/glm-5.3-flash \
  --timeout 600 --retries 3
```

Resume: `cline --id <session-id> "continue" --json`. See
[references/exec-one-shot.md](references/exec-one-shot.md).

### Bridge 2 — ACP (structured, streaming)

```bash
openclaw acp client \
  --server cline --server-args --acp \
  --cwd /path/to/repo \
  --session agent:cline-agent:main
```

See [references/acp-bridge.md](references/acp-bridge.md).

### Bridge 3 — MCP (tool-level)

```bash
openclaw mcp serve        # expose OpenClaw channels over MCP stdio
# In Cline: register MCP server "openclaw" with launch command `openclaw mcp serve`
# (resolved local binary — never `npx -y openclaw`, which is unpinned)
```

See [references/mcp-bridge.md](references/mcp-bridge.md).

## Boundaries

### Always Do

- Preview with `--dry-run` when state is unknown; a rerun must make no
  configuration or workspace write when state already matches.
- Verify the `cline` CLI is installed (`command -v cline`) and report
  `needs_cline` without modifying config if it is absent.
- Reconcile only `model`, `thinkingDefault`, `tools.profile`, `agentDir`, and
  the preserved delegation allowlist; touch only OramaClaw marker regions in
  workspace files.
- Validate the configuration after a change and restart the gateway only after
  agent configuration actually changed.

### Ask First

- Changing an existing `cline-agent` whose workspace differs from the
  canonical path (the binder refuses it).
- Enabling `acp.enabled` globally, even once an ACP runtime backend plugin is
  registered.

### Never Do

- Do not modify `agents.defaults.model`, the Main Agent, `codex-agent`, `coder`,
  or gateway/LaunchAgent settings.
- Do not add a channel binding or a custom Cline endpoint to `models.providers`
  (Cline's `api.cline.bot` is not a stable OpenAI-compatible provider for
  OpenClaw — its token expires in ~12 min and only the Cline CLI can refresh it).
- Do not enable `acp.enabled` globally without a registered ACP runtime backend
  plugin; use the one-shot `openclaw acp client --server cline` bridge instead.
- Do not delete bootstrap files, workspace memory, sessions, or
  operator-authored content.
- Do not record secrets in generated files, logs, or binding records.

## Verification

```bash
openclaw config validate
openclaw agents list
openclaw models status --agent cline-agent
command -v cline && cline version
```

The target is configured only when the resolved default is `openrouter/free`
and `cline-agent` is in the allowlist. It is executable only when the `cline`
CLI is on PATH and Cline Credits are funded (for `cline-pass` exec calls) or
the OpenRouter provider is authenticated (for the lightweight agent model).

## CLI constraints

On CLI 3.0.49 and later there is no `task` subcommand. Do not pass a prompt
through `cline.cmd`. Do not print a provider settings file. Its auth block
holds live tokens. `glm-5.2` and `deepseek-v4-flash` are retired on the live
ClinePass roster. The model picker no longer lists them. A vendor page that
still documents hosting is not a selectable model in this program. The default
coding model is `cline-pass/glm-5.3-flash` and the provider id is `cline-pass`.

## Related

- [Cline backend binding contract](references/cline-backend-binding.md)
- [Cline CLI reference (all commands/flags)](references/cline-cli-reference.md)
- [Modes matrix (exhaustive)](references/modes-matrix.md)
- [ACP bridge](references/acp-bridge.md)
- [MCP bridge](references/mcp-bridge.md)
- [Exec one-shot](references/exec-one-shot.md)
- [Hub daemon](references/hub-daemon.md)
- [Provider auth](references/provider-auth.md)
- [glm-5.3-flash Ultimate Fallback](../glm52-fallback/)
- [Codex OpenClaw Agent (sibling skill)](../codex-openclaw-agent/SKILL.md)
- [OpenClaw new-agent skill](../openclaw-new-agent/SKILL.md)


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

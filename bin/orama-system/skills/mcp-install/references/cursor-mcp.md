# Cursor MCP stack (orama-system)

## Source of truth

| File | Role |
|------|------|
| `bin/orama-system/config/cursor-mcp.stack.json` | Elevated stack (CRG + ai-cli-mcp) |
| `bin/orama-system/config/cursor-mcp.stack.readonly.json` | Readonly stack (CRG only — security fix 6) |
| `orama-system/.cursor/mcp.json` | Project config — auto-loaded when the workspace root is this repo |
| `~/.cursor/mcp.json` | User-global config (legacy home for `ai-cli-mcp` only) |
| `OpenClaw/.mcp.json` | Claude Code / OpenClaw hub (CRG only; not Cursor) |

## Editing the tracked MCP files

`bin/orama-system/config/mcp-servers.source.json` lists each server once, with the
tracked files that include it. Do not edit those files by hand:

```bash
bash bin/orama-system/scripts/sync-cursor-mcp.sh --generate  # rewrite files from the source
bash bin/orama-system/scripts/sync-cursor-mcp.sh --check     # exit 1 on drift, writes nothing
```

A plain sync patches `.cursor/mcp.json` with host values, so `--check` reports that file
as drifted afterwards on a host whose values differ. Do not commit those values.

## Sync (idempotent)

`sync-cursor-mcp.sh` patches `CRG_OPENAI_BASE_URL` for the host OS at sync time
(**macOS/Linux** → `http://localhost:11434/v1`; **Windows** → `http://localhost:1234/v1`).
See [`../../code-review/references/crg-platform-endpoints.md`](../../code-review/references/crg-platform-endpoints.md).

```bash
# Readonly (default): CRG only — no ai-cli-mcp subprocess workers
bash bin/orama-system/scripts/sync-cursor-mcp.sh --profile readonly

# Elevated: CRG + ai-cli-mcp (codex/gemini/claude workers via npx)
bash bin/orama-system/scripts/sync-cursor-mcp.sh --profile elevated
# Or: ORAMA_MCP_ENABLE_AI_CLI=1 bash bin/orama-system/scripts/sync-cursor-mcp.sh

# Also add code-review-graph to ~/.cursor/mcp.json (OpenClaw parent workspace)
bash bin/orama-system/scripts/sync-cursor-mcp.sh --profile readonly --also-user

# Optional Gemini analyzer lane
bash bin/orama-system/scripts/sync-cursor-mcp.sh --profile elevated --include-gemini
```

**Env:** `ORAMA_MCP_PROFILE=readonly|elevated` (default readonly). `ORAMA_MCP_ENABLE_AI_CLI=1` forces elevated.

Wired from:

- `install-mcp-stack.sh` (Step 5b)
- `ensure_orama_cursor_crg_mcp` in `scripts/lib/openclaw-env.sh`
- `crg-embed-mode` (via `sync_orama_cursor_crg_from` for CRG env only)

## Cursor merge behavior

Cursor loads **user** and **project** MCP configs together. To avoid duplicate `ai-cli-mcp` processes:

1. Open **orama-system** as the workspace root → project file supplies the full stack.
2. Keep `ai-cli-mcp` in `~/.cursor/mcp.json` for other repos; do not duplicate it in the user file when the project already defines it (project wins for same name — reload MCP if tools look doubled).
3. Use `--also-user` only to add **code-review-graph** globally when the workspace is the OpenClaw parent folder.

## After changes

Reload MCP in **Cursor Settings → MCP**, or restart Cursor. Confirm tools: `code-review-graph` MCP (`*_tool` suffix in Cursor) and `ai-cli-mcp`.

## CLI fallback

If MCP tools are absent in a session, use:

```bash
uvx code-review-graph status --repo "$ORAMA_REPO_ROOT"
uvx code-review-graph detect-changes --repo "$ORAMA_REPO_ROOT" --base <sha>
```

See `bin/orama-system/skills/code-review/references/mcp-tools-crg.md`.

# First-Run Installation Reference

> **Owner:** orama-system (`bin/orama-system/`)
> **Script:** [`../scripts/first-run-install.sh`](../scripts/first-run-install.sh)
> **Sub-skill:** [`../skills/first-run-setup/SKILL.md`](../skills/first-run-setup/SKILL.md)
> **Navigator (outline only):** `OpenClaw/CLAUDE-instru.md` § 0
> **Last updated:** 2026-05-23

Run components **in order**. The installer is idempotent: satisfied components are skipped on
re-run. `--force` re-validates and repairs configuration only — it never reinstalls components
already marked satisfied.

## Path variables

| Variable | Detection |
| -------- | --------- |
| `ORAMA_REPO_ROOT` | Git root of orama-system (parent of `bin/`; script auto-detects via `git rev-parse` fallback) |
| `OPENCLAW_ROOT` / `ORAMA_OPENCLAW_ROOT` | Explicit override, else parent of `ORAMA_REPO_ROOT` (package install: `…/OpenClaw/orama-system` → `…/OpenClaw`) |
| `ORAMA_INSTALL_DIR` | Same as `ORAMA_REPO_ROOT` when set — package install discovery |
| `NVM_NODE_BIN` | `$NVM_NODE_BIN` or `$HOME/.nvm/versions/node/v22.22.2/bin` |
| `MCP_JSON` | `$OPENCLAW_ROOT/.mcp.json` |

## State markers

| Path | Purpose |
| ---- | ------- |
| `~/.orama-system/first-run.done` | Set when all mandatory components pass |
| `~/.orama-system/first-run.json` | Per-component status (`ok` / `warn` / `fail` / `skip` / `running`) and timestamps; `ollama.models` tracks per-model pull resume |

## Resume and progress (run only)

`status` is **fast** (&lt;5s): live probes only — no `ollama pull`, no `setup-embeddings`.

`run` performs heavy steps with **visible output**:

| Step | Progress | Resume |
| ---- | -------- | ------ |
| 0.3 Ollama models | `ollama pull` streams progress to the terminal | Per-model entries in `first-run.json` → `components.ollama.models.<name>` (`pulling` / `interrupted` / `ok` / `fail`). Re-run `run` after Ctrl+C resumes only missing models. |
| 0.5.1 Embeddings | `setup-embeddings` prints step banners to stdout | Skipped when `embeddings` status is `ok`. Set `embeddings` to `warn` or delete the key to retry. |

`--force` **re-validates** config-only checks (node, CRG, gbrain, etc.) but **does not** re-pull
Ollama models or re-run `setup-embeddings` when those components are already `ok`.

## Idempotency matrix

| ID | Component | Satisfied when | `--force` behavior |
| --- | -------- | -------------- | ------------------- |
| 0.1 | Node.js (NVM) | NVM node ≥ v20 active; `node --version` matches expected major | Re-check PATH hint in shell profile only |
| 0.2 | Python 3.13+ | `python3.13 --version` succeeds | Re-check only |
| 0.3 | Ollama + models | Ollama API up; `qwen3.5:9b-mlx` and `bge-m3` in `/api/tags` | Re-probe only; **does not** re-pull if component `ok` |
| 0.4 | code-review-graph | `uvx code-review-graph --version`; CRG entry in `.mcp.json` | Re-validate MCP env block only |
| 0.5 | gbrain | `gbrain` on PATH; `~/.gbrain/config.json` has `embedding_model` | Re-validate config keys only |
| 0.5.1 | Unified embeddings | `setup-embeddings` reports bge-m3 wired | Re-probe only if `ok`; re-run `setup-embeddings` manually to heal |
| 0.6 | Claude Code + profiles | `claude` on PATH; profiles dir exists under code-review skill | Re-check only |
| 0.7 | PreCompact hook | `PreCompact` present in `.claude/settings.local.json` | Re-check only |
| 0.8 | Shell-safety hooks | `install-shell-hooks.sh --check --mode enforce` passes: `shell-gotchas.py` and `no-workstation-paths.py` match the canonical copies, are registered in `~/.claude/settings.json`, and `shell-gotchas.py` is registered in enforce mode (a warn registration reports drift) | `install` runs `--apply --mode enforce` (idempotent, settings backed up first; enforce is requested explicitly, so a fresh install blocks on deny rules and an existing warn registration is promoted on every run; use `--mode warn` by hand for report-only); an installer failure is recorded as a warning and never blocks first-run |
| 0.9 | OpenClaw runtime | `install-openclaw-runtime.sh --check` passes: node 24.22.3 is the nvm default, the global openclaw equals the version AlphaClaw pins, the fork build is installed in `~/.alphaclaw`, and the gateway service uses the stable node link | `--apply` repoints and reloads only on change; macOS only; `OPENCLAW_RUNTIME=skip` opts out |
| — | MCP orchestration stack | **Separate** — see [`install-mcp-stack.sh`](../scripts/install-mcp-stack.sh) | Not part of first-run.done |
| A.1 | OmniRoute (optional) | Probe only — never blocks first-run | Probe only |

Hardware policy (fail closed for orchestration startup) matches
[`orama-system/CLAUDE.md`](../../../CLAUDE.md) and
[`CLAUDE-instru.md`](../../../../CLAUDE-instru.md) § 5:

- **Mac hard:** Ollama `localhost:11434` with `qwen3.5:9b-mlx` + `bge-m3`
- **Windows hard:** LM Studio at `$LM_STUDIO_WIN_ENDPOINTS` (see `scripts/ensure_requirements.ps1`)

---

## 0.1 Node.js — Explicit Path Policy

> **HARD RULE:** System node at `/usr/bin/node` is often v14 (wrong). Prefer NVM node:

```bash
# Verify the correct node is active
"${NVM_NODE_BIN}/node" --version   # expect v22.x
"${NVM_NODE_BIN}/npm" --version

# Add to shell profile (~/.zshrc or ~/.zprofile) if missing:
export PATH="${NVM_NODE_BIN}:$PATH"
```

**Idempotent satisfied:** Active `node` resolves to NVM path and major version ≥ 20.

---

## 0.2 Python 3.13

`code-review-graph` requires Python 3.13+.

```bash
python3.13 --version          # must print 3.13.x
# If missing (macOS):
brew install python@3.13
```

**Idempotent satisfied:** `python3.13 --version` exits 0.

---

## 0.3 Ollama + Required Models (Hard Requirements)

> **Fail closed** for orama orchestration if absent — do not start without these on Mac.

```bash
brew install ollama    # if binary missing
# Prefer the installer (shows pull progress + resume):
bash "${ORAMA_REPO_ROOT}/bin/orama-system/scripts/first-run-install.sh" run
# Manual equivalent:
ollama pull qwen3.5:9b-mlx
ollama pull bge-m3

curl -s http://localhost:11434/api/tags | grep -q "qwen3.5:9b-mlx" || echo "MISSING: inference model"
curl -s http://localhost:11434/api/tags | grep -q "bge-m3"           || echo "MISSING: embedding model"
```

Deeper auto-install: [`../../../scripts/ensure_requirements.sh`](../../../scripts/ensure_requirements.sh).

**Idempotent satisfied:** Both models appear in Ollama tags API.

---

## 0.4 code-review-graph (MCP Knowledge Graph)

```bash
uvx code-review-graph --version
# Register MCP (from OPENCLAW_ROOT) — first-run-install.sh and setup-embeddings
# create $OPENCLAW_ROOT/.mcp.json when missing (template fallback if install fails):
code-review-graph install --platform claude-code --repo "$OPENCLAW_ROOT"

# Initial graph (once per machine / after large moves):
cd "$OPENCLAW_ROOT"
code-review-graph build-graph --repo .
```

PostToolUse hooks in `.claude/settings.json` keep the graph fresh during normal work.

**Idempotent satisfied:** `uvx code-review-graph --version` OK and `.mcp.json` contains
`code-review-graph` server entry.

---

## 0.5 gbrain (Semantic Memory + Code Search)

```bash
pip3.13 install gbrain   # or uv tool install gbrain

mkdir -p ~/.gbrain
# embedding_model: ollama:bge-m3, embedding_dimensions: 1024
chmod 0600 ~/.gbrain/config.json

# Per-worktree pins (run /sync-gbrain in each repo):
#   AlphaClaw/.gbrain-source
#   orama-system/.gbrain-source
#   Perpetua-Tools/.gbrain-source

gbrain autopilot --install   # optional incremental refresh
```

**Idempotent satisfied:** `gbrain` on PATH and config file exists with embedding settings.

---

## 0.5.1 Unified Embeddings (gbrain + CRG, bge-m3)

Both gbrain and code-review-graph use **Ollama bge-m3** (1024-dim) in the same vector space.

**Idempotent setup:**

```bash
bash "${ORAMA_REPO_ROOT}/bin/orama-system/skills/mcp-install/scripts/setup-embeddings"
bash "${ORAMA_REPO_ROOT}/bin/orama-system/skills/code-review/scripts/crg-embed-mode" status
```

After `.mcp.json` changes: restart the IDE, then re-embed via MCP `embed_graph_tool`.

**Full plan:** [`../../../docs/plans/2026-05-19-gbrain-crg-embedding-integration.md`](../../../docs/plans/2026-05-19-gbrain-crg-embedding-integration.md)

---

## 0.6 Claude Code + Profiles

```bash
npm install -g @anthropic-ai/claude-code    # uses NVM node
claude doctor
```

Default agentic profiles (canonical in repo):

- `bin/orama-system/skills/code-review/profiles/J-drona23-v5/`
- `bin/orama-system/skills/code-review/profiles/CLAUDE.coding.md`
- `bin/orama-system/skills/code-review/profiles/CLAUDE.agents.md`

**Idempotent satisfied:** `claude` on PATH; profiles directory present.

---

## 0.7 PreCompact Hook (Auto-Save Before Context Compaction)

Configured in `$OPENCLAW_ROOT/.claude/settings.local.json` (local-only, not committed).

```bash
grep -A5 '"PreCompact"' "$OPENCLAW_ROOT/.claude/settings.local.json"
```

**Idempotent satisfied:** `PreCompact` hook block found in settings.local.json.

---

## 0.8 Shell-Safety Hooks (zsh and macOS traps, workstation paths)

Canonical hooks live in [`skills/shell-hygiene/hooks/`](../skills/shell-hygiene/hooks/); the installer
copies them to `~/.claude/hooks/` and registers them under `hooks.PreToolUse` in
`~/.claude/settings.json`. Rules, controls and the generated rule table:
[`skills/shell-hygiene/SKILL.md`](../skills/shell-hygiene/SKILL.md) § Enforced by hooks.

```bash
bash bin/orama-system/scripts/install-shell-hooks.sh --check --mode enforce   # read-only; exit 1 on drift
bash bin/orama-system/scripts/install-shell-hooks.sh --apply --mode enforce   # idempotent; backs up settings first
```

**Idempotent satisfied:** the installed copies (`shell-gotchas.py`, its two sibling modules and
`no-workstation-paths.py`) match the canonical files, both hooks are registered, enforce mode is set, the
superseded `zsh-reserved-vars.py` registration is gone, and `shell-gotchas.py --self-test` passes.

---

## 0.9 OpenClaw runtime (node, openclaw, AlphaClaw build, stable node link)

Perpetua-Tools owns these steps (the runtime and state authority); first-run only calls them. Step
list, gotchas, the
staged restore and the operator provider order: `docs/openclaw-setup.md` § Reproducible install in Perpetua-Tools.

```bash
bash "$PT_DIR/scripts/install-openclaw-runtime.sh"          # --check: read-only; exit 1 on drift
bash "$PT_DIR/scripts/install-openclaw-runtime.sh" --plan   # print the exact commands, run nothing
bash "$PT_DIR/scripts/install-openclaw-runtime.sh" --apply  # nvm node, global openclaw pin, stable link
```

**Manual, never part of first-run:** the AlphaClaw fork build needs a tarball
(`--alphaclaw-tarball`; build it with `pnpm install --frozen-lockfile` then `npm pack` in the
AlphaClaw worktree), and a
clean gateway state needs `--fresh-gateway --accept-risk`, which renames `~/.openclaw` aside and
onboards fresh on loopback.
Restore state afterwards in baby steps with a gateway check after each stage.

The full fresh-install procedure, the staged restore order, the dated provider and seat rulings,
credential handling and the backup and recovery process live in
[`openclaw-staged-restore-and-recovery.md`](openclaw-staged-restore-and-recovery.md).

An optional drift watcher alerts (and never fixes) every 30 minutes:
`bash scripts/install_openclaw_runtime_watch.sh` (`--status`, `--uninstall`).

**Idempotent satisfied:** the check prints OK for all four steps and `openclaw gateway status` shows
the service running.

---

## MCP orchestration stack (separate installer)

First-run does **not** install ai-cli-mcp or Gemini. After first-run completes:

```bash
bash "${ORAMA_REPO_ROOT}/bin/orama-system/scripts/install-mcp-stack.sh" --mirror-skills
# Optional analyzer lane:
# bash "${ORAMA_REPO_ROOT}/bin/orama-system/scripts/install-mcp-stack.sh" --include-gemini
```

When AntiGravity (`~/.antigravity`) or Gemini (`~/.gemini`) are detected, the installer harmonizes
the ECC runtime overlay (`~/.antigravity/ANTIGRAVITY.md`) and registers cross-stack MCP endpoints
without overwriting native configs.

See [`../skills/mcp-install/SKILL.md`](../skills/mcp-install/SKILL.md) and [`../skills/mcp-orchestration/references/antigravity-claude-client-reference-card.md`](../skills/mcp-orchestration/references/antigravity-claude-client-reference-card.md).

---

## Appendix A — OmniRoute (Optional, Never Required)

> **NEVER install in first-run. NEVER fail closed. NEVER add to mandatory checklist.**

OmniRoute is a user-managed HTTP MCP sidecar (ports 20128 MCP, 20129 UI). Skills probe at session
start; workflow continues unchanged when absent.

```bash
# Probe only (first-run-install.sh does this automatically):
curl -sf --max-time 2 "http://127.0.0.1:20128/api/mcp/stream" \
  -H "Authorization: Bearer ${OMNIROUTE_TOKEN:-}" >/dev/null && echo "omniroute: up" || echo "omniroute: unavailable"
```

Full install and daisy-chain documentation: user-managed; defer to operator docs and
[`../skills/mcp-install/SKILL.md`](../skills/mcp-install/SKILL.md) — not duplicated here to avoid drift.

---

## Heal / resume

| Situation | Action |
| --------- | ------ |
| Fresh machine | `bash bin/orama-system/scripts/first-run-install.sh run` |
| Check only | `bash bin/orama-system/scripts/first-run-install.sh status` |
| After partial failure / interrupted pull | Re-run `run` — resumes per-model pulls from `first-run.json` |
| Re-validate configs (no re-pull) | `bash bin/orama-system/scripts/first-run-install.sh run --force` |
| Check only (no heavy work) | `bash bin/orama-system/scripts/first-run-install.sh status` |
| Embeddings drift | `bash bin/orama-system/skills/mcp-install/scripts/setup-embeddings` |
| MCP workers missing | `bash bin/orama-system/scripts/install-mcp-stack.sh` |

---

## Open TODOs (installer)

- [x] **`uvx code-review-graph --help`** — `first-run-install.sh` uses `uvx code-review-graph
  --version` in `status` (not `--help`); cold `uvx` download can take ~60s once per machine
- [ ] Cursor agents: CRG MCP registration is **not** part of `first-run.done` — see [`docs/reference/agent-first-open-visibility.md`](../../../docs/reference/agent-first-open-visibility.md)

## Appendix B — SKILL.md First-Run Bootstrap (moved verbatim from the mother skill)

<!-- Moved from bin/orama-system/SKILL.md `## First-Run Bootstrap` (OSSF-1 500-line ceiling). Link targets rebased; paths in code spans are relative to the repo root. -->

New machine or fresh checkout:

```bash
bash bin/orama-system/scripts/first-run-install.sh status    # fast probe
bash bin/orama-system/scripts/first-run-install.sh install  # idempotent §0 checklist
bash bin/orama-system/scripts/install-mcp-stack.sh          # MCP workers (separate)
```

Full steps: [`references/first-run-install.md`](../references/first-run-install.md) · Agent workflow: [`skills/first-run-setup/SKILL.md`](../skills/first-run-setup/SKILL.md) · **E2E (install → MCP → code review):** [`../../docs/how-to/first-run-and-code-review.md`](../../../docs/how-to/first-run-and-code-review.md) · **Host surfaces:** [`../../docs/reference/agent-first-open-visibility.md`](../../../docs/reference/agent-first-open-visibility.md)

---

## See also

- [`../../../docs/reference/agent-first-open-visibility.md`](../../../docs/reference/agent-first-open-visibility.md) — Cursor vs Claude Code vs OpenClaw surfaces
- [`../../../docs/how-to/first-run-and-code-review.md`](../../../docs/how-to/first-run-and-code-review.md) — **E2E:** fresh machine → first-run → MCP → CRG graph → code-review skill
- [`../../../docs/local-env-catch-up.md`](../../../docs/local-env-catch-up.md) — `.env.local`,
  OpenClaw secrets after redaction, `check-local-env.sh`
- [`../skills/code-review/references/tool-chain.md`](../skills/code-review/references/tool-chain.md)
  — code exploration order
- [`../../../CLAUDE.md`](../../../CLAUDE.md) — repo navigator + hardware summary
- [`../../../docs/v2/17-hardware-policy-enforcement.md`](../../../docs/v2/17-hardware-policy-enforcement.md) — D14 mirror policy

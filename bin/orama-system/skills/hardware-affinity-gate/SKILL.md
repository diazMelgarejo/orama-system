---
name: hardware-affinity-gate
description: >-
  Use when enforcing hardware-model affinity before dispatch on Mac or Windows.
  Provides fail-closed pre-dispatch validation, live model inventory verification,
  and canonical Mac/Windows routing rules for LM Studio and Ollama backends.
  This skill lives in orama-system but imports scripts and rules from
  Perpetua-Tools one-way. Perpetua-Tools is the source of truth for
  hardware routing logic; orama-system references it.
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [hardware, affinity, routing, lm-studio, mac, windows, dispatch]
    related_skills: [oramasys-method, hermes-harness]
compatibility: claude-code, codex, hermes, cursor
allowed-tools: bash, file-operations
triggers:
  - hardware affinity
  - model routing gate
  - lm studio dispatch
  - mlx vs gguf
  - pre-dispatch validation
---

# Hardware Affinity Gate

## Purpose

Enforce hardware-model affinity before dispatch on Mac or Windows LM Studio and Ollama backends.

> **Hermes / orama agents:** Do not execute affinity logic from this skill's embedded
> reference Python. Consume Perpetua-Tools canonical policy only:
> [`config/model_hardware_policy.yml`](https://github.com/diazMelgarejo/Perpetua-Tools/blob/main/config/model_hardware_policy.yml) →
> [`src/utils/hardware_policy.py`](https://github.com/diazMelgarejo/Perpetua-Tools/blob/main/src/utils/hardware_policy.py) →
> [`scripts/hardware_policy_cli.py`](https://github.com/diazMelgarejo/Perpetua-Tools/blob/main/scripts/hardware_policy_cli.py).
> Cross-repo link policy: [`../oramasys-method/references/cross-repo-links.md`](../oramasys-method/references/cross-repo-links.md).
> On Windows Hermes, use
> `hermes-harness` → `commands/pt-hardware-policy/SKILL.md` or
> `.\platform\windows\start.ps1 --hardware-policy`.

Hardware-model affinity enforcement for the PT-orama/ECC stack.
Imports flow **one-way**: this skill (in orama-system) references scripts and
rules from Perpetua-Tools. Perpetua-Tools is the source of truth; orama-system
never re-declares those rules independently.

## The Rule (non-negotiable)

| Platform | Allowed Model Format | Canonical Model | Never |
|---|---|---|---|
| **Mac** (Apple Silicon, unified memory) | MLX only | `Qwen3.5-9B-MLX-4bit` (LM Studio Metal) | Any Windows/CUDA/GGUF-only model |
| **Windows** (x86-64 / CUDA) | GGUF only | `Qwen3.5-27B-Claude-4.6-Opus-Reasoning-Distilled-v2` (LM Studio, `gpu_offload=40`) | Any MLX model, Metal path, or Mac-only quantization |
| **Shared / fallback** | GGUF CPU-capable | `qwen3-coder:14b`, `gemma-4-26b-a4b-it`, Ollama `qwen3.5:35b-a3b-q4_K_M` | Models that require GPU offload unavailable on the target tier |

A host holds one local model at a time, whatever the engine; a load needs a person's approval
(PT `src/perpetua_tools/local-model-gate.json`; its code gate enforces this on macOS only).

**Affinity verdicts:**

| Verdict | Meaning | Enforcement |
|---|---|---|
| `PREFER` | Optimal target tier | Route here when available and healthy |
| `ALLOW` | Functional secondary | Use only when `PREFER` tier is unreachable, overloaded, or failing |
| `NEVER` | Hard exclusion | **Fail-closed.** Raise an explicit error. No silent fallback. |

## Why This Exists

No existing framework (LangGraph, CrewAI, AutoGen, smolagents, Pydantic AI)
enforces hardware affinity as a pre-dispatch gate. They assume uniform
API-callable agents. The RTX 3080 OOM incident (2026-04-07) proved that
`PREFER`-vs-`ALLOW` is recoverable (slower inference) but `NEVER` violation
is not — it produces crashes and driver resets.

This skill turns the pattern into a reusable, testable, auditable gate.

## When to Use

- Before spawning or dispatching any agent that loads a local model
- Before routing a task to LM Studio or Ollama on a specific host
- When building or reviewing orchestration code that touches model selection
- Whenever a config file contains model names tied to a hardware tier

## When NOT to Use

- Cloud-only tasks (Perplexity, OpenAI, Anthropic endpoints)
- Tasks routed through `cloud_enabled: true` with budget remaining
- Discovery / probe tools (e.g. `discover.py`, network watchers) — these
  degrade gracefully and are exempt from hard failures
- Tests that mock hardware and intentionally exercise fallback paths

## Canonical Model IDs

> **Rule:** Never hardcode model IDs in application code. Query the live
> `/v1/models` (LM Studio) or `/api/tags` (Ollama) endpoint at runtime.
> The IDs below are the **expected canonical names** used in policy files
> and tests.

```bash
# LM Studio inventory (live probe)
curl -s http://<host>:1234/v1/models | jq -r '.data[].id'

# Ollama inventory (live probe)
curl -s http://<host>:11434/api/tags | jq -r '.models[].name'
```

### Mac tier (Apple Silicon)

| ID | Backend | Notes |
|---|---|---|
| `Qwen3.5-9B-MLX-4bit` | LM Studio (Metal) | Primary orchestrator / verifier |
| `glm-5.3-flash:cloud` | Ollama (local client) | Thin orchestrator fallback when probe succeeds |

### Windows tier (RTX 3080 / CUDA)

| ID | Backend | Notes |
|---|---|---|
| `Qwen3.5-27B-Claude-4.6-Opus-Reasoning-Distilled-v2` | LM Studio (CUDA) | Primary coder / critic / heavy reasoning |
| `qwen3-coder:14b` | Ollama (CUDA) | Fallback when 27B unreachable |
| `gemma-4-26b-a4b-it` | Ollama (CUDA) | Secondary fallback |
| `qwen3.5:35b-a3b-q4_K_M` | Ollama (CUDA) | Last-resort local fallback |

### Shared / fallback tier

| ID | Backend | Notes |
|---|---|---|
| `qwen3.5:35b-a3b-q4_K_M` | Ollama (any) | CPU-capable fallback |
| `qwen3-30b-critic` | Ollama (Dell / CPU) | Offline critic + orchestrator fallback |

## Implementation

The gate is Perpetua-Tools code. Check one model on one platform (`mac` or `win`) with its CLI;
exit 0 is allowed and exit 1 is `NEVER`:

```bash
python "$PERPETUA_TOOLS_PATH/scripts/hardware_policy_cli.py" --validate <model_id> <mac|win>
```

## Readiness Gates (LM Studio Canary)

Before relying on a local model endpoint for production dispatch, run the
canary probe and enforce these thresholds:

| Tier | Model type | Threshold | Approved | Required `max_tokens` |
|---|---|---|---|---|
| Mac 9B | Non-reasoning | `< 10s` | PASS | `>= 4096` |
| Windows 27B | Reasoning (thinking) | `<= 180s` | PASS | `>= 4096` |
| Windows 27B | Non-reasoning | `<= 90s` | PASS | `>= 4096` |

**Why `max_tokens >= 4096` for reasoning models:** LM Studio reasoning
models return empty `finish_reason=length` if `max_tokens` is below the
model's internal chain-of-thought buffer. The test always passes with
`max_tokens=4096` or higher.

## Integration with Perpetua-Tools

This skill (in orama-system) **imports hardware routing rules and scripts
from Perpetua-Tools** as its source of truth. Perpetua-Tools owns the
enforcement logic; orama-system references it for methodology.

### Hermes harness entry points (absorbed from `local-inference` + `perpetua-hardware`)

| Host | Launcher | Command skill |
|------|----------|---------------|
| macOS / Linux OpenClaw | `./start.sh --hardware-policy` | N/A (launcher resolves PT) |
| Windows Hermes | `.\platform\windows\start.ps1 --hardware-policy` | [`../hermes-harness/commands/pt-hardware-policy/SKILL.md`](../hermes-harness/commands/pt-hardware-policy/SKILL.md) |
| Hermes operator docs | — | [`../hermes-harness/references/lan-endpoint-contract.md`](../hermes-harness/references/lan-endpoint-contract.md) |

Absorption map: [`../hermes-harness/references/hermes-skill-absorption-map.md`](../hermes-harness/references/hermes-skill-absorption-map.md).

Redirect stubs `perpetua-hardware` and `local-inference` are directory
symlinks to this skill — do not add procedure to those paths.

### What This Skill Gets from Perpetua-Tools

- `config/model_hardware_policy.yml` — single source of truth for the NEVER lists
- `check_affinity(model_id, platform)` — the pre-dispatch check
- `HardwareAffinityError` — explicit exception, never silent

### What This Skill Must NOT Do

- Re-declare Mac/Windows NEVER rules inside its own SKILL.md (duplication drifts)
- Override or shadow Perpetua-Tools policy files — PT is the canonical runtime
- Import orama-system Python modules that create a circular dependency
  (PT is the top-level orchestrator; orama-system is the reasoning/methodology layer)

## Agate Alignment

This skill is the **reference implementation** of the `agate` hardware affinity
specification. The schema and verdict semantics (`PREFER` / `ALLOW` / `NEVER`)
match the draft spec in `ultrathink-system/docs/v2/07-agate-vision.md` and
the target repo `github.com/oramasys/agate`.

When `agate` publishes as a standalone package (v2.1+),
the rules will come from `agate` instead of Perpetua-Tools.

## Common Pitfalls

1. **Silent fallback on NEVER.** A `HARDWARE_MISMATCH` must raise an explicit
   exception or exit non-zero. Never log a warning and continue.
2. **Hardcoding IPs in source defaults.** Production code defaults to
   `127.0.0.1`. Real LAN IPs belong in the gitignored environment file only.
3. **Skipping live probe.** A cached model inventory is stale the moment a
   model is unloaded. Query `/v1/models` or `/api/tags` at dispatch time.
   **But note the catalog-vs-residency distinction:** `/v1/models` and
   `/api/tags` list *installed* models, not what is *loaded in GPU memory
   right now*. For Ollama, the GPU-residency ground truth is `ollama ps` (CLI)
   or `GET /api/ps` (HTTP) — filter entries with `size_vram > 0`. LM Studio has
   no residency equivalent (`:1234/api/ps` errors; `/v1/models` is catalog
   only). This asymmetry is why Ollama is the precedence backend on Mac and
   LM Studio Mac is MIRROR ONLY (D14): you can verify Ollama's residency but
   not LM Studio's, so the device must not run both. The residency check is
   read-only and idempotent — re-probing changes nothing when residency is
   unchanged.
4. **`max_tokens` too low on reasoning models.** Below 4096 the model returns
   empty content with `finish_reason=length`. Always set `>= 4096` for 27B
   reasoning variants.
5. **Cross-platform model listing.** Listing a Mac-only MLX model on Windows,
   or a Windows GGUF model on Mac, is a configuration bug, not a routing bug.
   The gate catches it before dispatch.

## Post-Edit Validation

If you update this skill file, run the quick guard before declaring DONE:

```python
import pathlib
content = pathlib.Path("bin/orama-system/skills/hardware-affinity-gate/SKILL.md").read_text(encoding="utf-8")
assert content.startswith("---")
assert len(content) <= 100_000
```

Keep changes additive. Do not erase prior entries or rewrite history.

## Verification Checklist

- [ ] The PT CLI exits 1 on every `NEVER` rule
- [ ] LM Studio canary passes for all active tiers with `max_tokens >= 4096`
- [ ] No hardcoded LAN IPs in this skill's scripts
- [ ] PT root `SKILL.md` references this skill, not the reverse
- [ ] All NEVER rules are explicit in code or env, never implicit in comments

## One-Shot Recipes

### Bootstrap a new Mac host

```bash
# 1. Verify LM Studio inventory contains the Mac primary (catalog — installed)
curl -sf http://127.0.0.1:1234/v1/models | jq -r '.data[].id' | grep -i "Qwen3.5-9B"

# 2. Check GPU residency ground-truth — which model is loaded in memory right now
ollama ps
# or: curl -sf http://127.0.0.1:11434/api/ps | jq '.models[] | {name, size_vram}'
# If non-empty with size_vram > 0 → Ollama owns the GPU; LM Studio Mac is mirror-only (D14)

# 3. Run gate check (exit 0 = allowed)
python "$PERPETUA_TOOLS_PATH/scripts/hardware_policy_cli.py" --validate qwen3.5-9b-mlx mac
```

### Bootstrap a new Windows host

```bash
# 1. Verify LM Studio inventory contains the Windows primary
curl -sf http://127.0.0.1:1234/v1/models | jq -r '.data[].id' | grep -i "Qwen3.5-27B"

# 2. Run gate check (NEVER test first: this one must exit 1)
python "$PERPETUA_TOOLS_PATH/scripts/hardware_policy_cli.py" --validate qwen3.5:9b-mlx win

# 3. The Windows primary must exit 0
python "$PERPETUA_TOOLS_PATH/scripts/hardware_policy_cli.py" --validate qwen3.5-27b-claude-4.6-opus-reasoning-distilled-v2 win
```

### Emergency fallback when primary tier is down

```bash
# 1. Flip tier in PT config (mac → windows or vice versa)
# 2. Re-run the gate check for the fallback model and platform
# 3. Do NOT bypass the gate under pressure; the fallback is explicit
```

## Boundaries

### Always Do

- Import routing rules from Perpetua-Tools canonical policy; never re-declare them here.
- Query live `/v1/models` or `/api/tags` at runtime instead of hardcoding model IDs.
- Fail closed on `NEVER` verdicts with explicit errors.

### Ask First

- Adding a new hardware tier or changing canonical model IDs in PT policy.
- Bypassing the gate for production dispatch when primary tier is overloaded.

### Never Do

- Hardcode LAN IPs or workstation-specific paths in affinity scripts.
- Silently fall back when `NEVER` rules fire or D14 mirror routing would cross tiers.
- Treat cloud-only API tasks as requiring local affinity checks.

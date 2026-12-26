---
name: pt-orama-delegate
description: >-
  Act as a bounded Hermes local specialist for PT-orama subtasks without
  committing or leaking private state.
version: 1.1.0.0
license: Apache 2.0
compatibility: hermes, codex, windows, lm-studio
parent_skill: hermes-harness
triggers:
  - pt-orama-delegate
  - hermes delegate
  - local specialist
allowed-tools: bash, file-operations
---

# PT-orama Delegate

## Purpose

Use this command when Hermes is asked to handle a narrow PT-orama subtask as a
local/private specialist.

## Boundaries

### Always Do

- Prefer canonical orama-system skills and docs over one-off procedures.

### Ask First

- Before anything outside the delegated subtask.

### Never Do

- Do not commit, delete, deploy, force-push, or change provider/account settings.
- Do not reveal or request secrets.
- Do not copy raw Hermes home state or personal memory into repos.

## Execution Contract

1. Restate the subtask and assumptions.
2. Identify the canonical source docs or skills needed.
3. If local LM Studio is requested, verify a fast chat-completions canary first.
4. If AGY is requested, do not install or launch it: dispatch through Gossip
   ([antigravity-agent](../../../antigravity-agent/SKILL.md)).
5. If Codex is requested for mechanical work, use
   [`codex-cli-v142-dispatch.md`](../../../../references/codex-cli-v142-dispatch.md)
   or `dispatch_codex_partner.py` — never `--approval-mode` or hardcoded host paths.
6. Return focused output only for the delegated subtask.

## Response Shape

```text
SUBTASK:
ASSUMPTIONS:
RESULT:
VERIFICATION:
RISKS:
NEXT HANDOFF:
```

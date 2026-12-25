---
name: cidf
description: Content Insertion Decision Framework v1.3 — sub-skill. Provides the executable decide(), lint_strict(), and execute_with_fallback() API for content insertion decisions. Activates whenever content must be inserted, written, pasted, uploaded, or scripted.
version: 1.3.0
license: Apache 2.0
compatibility: claude-code, cowork, open, codex, clawdbot
allowed-tools: bash, file-operations
---

# CIDF Sub-Skill — Content Insertion Decision Framework v1.3

**Sub-skill of `bin/orama-system/SKILL.md`. Load on demand for any content insertion task.**

---

## Purpose

Give every agent one deterministic, testable decision procedure for inserting
content — instead of ad hoc judgment calls about whether to type, paste,
upload, or script. `decide()` always starts at the lowest-complexity eligible
method (rank 1) and only appends scripting as a last-resort fallback when the
automation gate is open; `lint_strict()` catches policy violations (premature
scripting, skipped verification, complexity bias) before execution;
`execute_with_fallback()` runs the chosen chain and enforces that every
success is confirmed by a non-empty verification signature, never a visual
check.

## When to Use

- Any time content must be inserted, written, pasted, uploaded, or scripted
  by an agent, in any language integration (Python or TypeScript core)
- Before choosing between a form field, direct typing, clipboard paste, file
  upload, or a scripted/automated insertion path
- When reviewing or writing a new integration wrapper (like
  `bin/agents/executor/execution_tools.py`'s `cidf_insert()`) that must stay
  aligned with the policy's current `framework_version`

---

## The One Rule
>
> Use the simplest tool that works. Complexity is a cost, not a feature.

When orchestration shape is unclear, consult the on-demand
[skill, chain, loop, and graph escalation card](references/skill-chain-loop-graph-reference-card.md)
before insertion planning. It preserves the ranked methods and automation gate below.

---

## Quick API

```python
from cidf.core.content_insertion_framework import Task, Env, decide
from cidf.linter.policy_linter import lint_strict

decision = decide(task, env)      # always starts at rank 1
lint_strict(decision, task, env)  # raises LintError on LINT-001–005
```

---

## Method Priority (always top-to-bottom, stop at first eligible)

| Rank | Method | Eligible When | Complexity |
| ------ | -------- | --------------- | ----------- |
| 1 | `direct_form_input` | `field_accessible == True`, content < 10k | ★☆☆☆☆ |
| 2 | `direct_typing` | `editor_visible == True`, content < 5k | ★★☆☆☆ |
| 3 | `clipboard_paste` | `paste_supported == True` | ★★☆☆☆ |
| 4 | `file_upload` | `upload_available == True` | ★★★☆☆ |
| 5 | `scripting` | **Automation gate open only** | ★★★★★ |

---

## Automation Gate

```text
OPEN (any one true):   frequency ≥ 5 · conditional_logic · transformation · external_integration
CLOSED (any one true): one_time + static · simpler_method_available · setup_time > run_time
```

When gate is CLOSED and ranks 1–4 all fail → notify user. Do NOT script.

---

## Verification (mandatory)

```text
execute → visual_ok? ──no──→ refresh() → verify_programmatically(signature)
                                              ↓
                                    found? → ✅ complete
                                    missing → log + try next rank
```

**Never trust visual confirmation alone.**

For Git/API writes, a returned commit SHA is not the verification signature.
Read the target ref and confirm the expected blob/content marker. When the task
claims a content change, also require the new commit tree to differ from its
parent. Periscope PR #49 proved why: `214b0c03` carried the real 45-line change,
while a blind retry produced `faf515e4` with the same tree and zero file delta.

### Remote content-integrity gate (text and generated records)

When a write path serializes, encodes, chunks, or transports file content, run
four independent gates. A local diff, a returned blob SHA, or a successful API
response satisfies none of the later gates by itself:

1. **Before commit:** parse or compile the local target and record its Git blob
   SHA and byte size.
2. **After branch write:** fetch the exact remote branch/ref, confirming the
   fetched head SHA matches the expected source/base SHA before trusting
   anything else about the fetch (stop if the branch head has moved); require
   the same path blob SHA, expected byte size, recognizable source marker,
   and the parser/compiler appropriate to that file type.
3. **Immediately before merge:** repeat gate 2 against the exact PR head SHA.
4. **After merge:** re-read the destination ref and repeat the same blob/size/
   parser checks against it.

For text, prefer an explicit UTF-8 content path. Base64 is permitted only when
the transport requires it and only with byte-for-byte remote verification.
Never merge after a local-only check. Terminology note: these are the four
independent integrity *facts*; the lifecycle has five checkpoints (A-E), where
checkpoint D revalidates Fact 3 before merge rather than adding a fifth fact.
See the normative card for the full model:
[`references/remote-content-integrity-reference-card.md`](references/remote-content-integrity-reference-card.md)
— 4 facts / 5 checkpoints (A-E).

## Target Verification (pre-insert) — Mandatory

Before inserting content **anywhere**, verify the *destination*, not just the method:

1. **An explicit user-given target is authoritative.** If the user named a path / dir /
   file (e.g. `.agent/memory`), write to exactly that — never silently "correct" it to a
   tidier guess. Mismatch between your instinct and the instruction → STOP and ask (AFRP
   Intent-Verification trigger 3).
2. **Read the area's conventions first.** If the destination has an `AGENTS.md` / `_index` /
   README, read it before writing — it may dictate a rendered-vs-hand-edited rule, a tool
   (`learn.py`), or a different file entirely.
3. **Confirm you are current.** On a repo target, verify you are not on a stale branch
   (compare HEAD tree to origin) so you do not write into a directory the canonical tree has
   already migrated away from.

> **Reference DO-NOT example (2026-06-22).** Asked to write memory to `.agent/memory`, the
> agent inserted into `.agents/memory` (a guessed, tidier-looking name) on a stale branch,
> never reading `.agent/AGENTS.md` — which defined `.agent/` as the canonical brain and
> required `learn.py` (rendered `LESSONS.md`, never hand-edited). Result: a wrong commit in a
> dead directory. Root cause = skipped Target Verification + [[afrp]] Intent-Verification
> trigger 3. Full write-up: orama [`docs/LESSONS.md` §2026-06-22](../../../docs/LESSONS.md).

## Markdown Write Rule

When the content is markdown:

- Read the repo markdown index and lessons log before editing repo guidance.
- Keep links relative and GitHub-renderable.
- **Paths: relative in-repo links + GitHub URLs only — NEVER absolute workstation paths.** A literal home-directory path or the `…/claude/OpenClaw` tree doxes the owner and fails CI (`scripts/review/repo_hygiene.py`). For **cross-repo** references prefer `https://github.com/diazMelgarejo/<repo>/blob/main/…` URLs (local agents resolve to a checkout); for **in-repo** references use relative paths. See [`oramasys-method/references/cross-repo-links.md`](../skills/oramasys-method/references/cross-repo-links.md). For runtime paths use `$OPENCLAW_ROOT`/`$REPO_ROOT`/`$PERPETUA_TOOLS_PATH`/`~`. Same rule as the git-hygiene "no workstation paths" check.
- If a markdown file moves or gets renamed, preserve the redirect trail with a canonical-path note or an updated index link before commit.
- Warn and ask the user before adding a new markdown file over 200 lines or growing an existing markdown file over 500 lines; suggest moving detail to `references/`, `docs/wiki/`, or a sub-skill.
- Format all markdown tables with spaces inside the pipe characters to comply with MD060 table-column-style (compact). Delimiter rows must use `| ----- | --------- |` instead of `|-------|-----------|` to avoid lint warnings. Remove one ("-") and add one space (" ") on each side of the pipe.
- Review the diff for stale anchors and broken relative links before the final write.

## Integrative Editing Doctrine (modifying existing corpus)

CIDF rank-1 applies to **edits**, not just inserts: **synthesize; never amputate.**

When updating a document that is a historical record — PR titles/bodies, lessons
ledgers, operator plans, memory files — treat the existing corpus as canonical
and **append** new truth below it. This is the same ethic as
[`integrative-merge.md`](../skills/oramasys-method/references/integrative-merge.md)
(mode 1 additive / mode 2 union). The branch-scale form of this same
discipline — reconciling git conflicts by verified content instead of by
which side looks more current — lives in
[`git-history-surgery/references/clustering-discipline-file-and-branch-scale.md`](../skills/git-history-surgery/references/clustering-discipline-file-and-branch-scale.md).

### Append-only rule (mandatory)

| Do | Don't |
| --- | --- |
| Keep the original purpose and scope at the top | Replace the full summary with the latest job delta |
| Add dated `## Follow-up:` sections below for CodeRabbit, CI, merge notes | Open with a side quest (e.g. aguara-only) as if it were the branch purpose |
| Label ancillary work explicitly ("side quest", "CI plumbing") | Delete tier tables, merge-order tables, or operator prerequisites |
| Leave the PR title unchanged unless the user asks | Retitle to match only the most recent commit theme |

**Incident anchor:** orama PR #222 (2026-07-27) — agent twice overwrote the Hermes
staging hardening summary with aguara CI follow-up only. Recovery = reconstruct
original scope from branch docs + commits, then append all follow-ups below.
Perpetua-Tools `lesson_3b13ab0a45d4` states the same rule for PR descriptions.

### Recovery workflow when corpus was clobbered

```text
1. Read current state     gh pr view <n> --json title,body  (or read the file)
2. Search prior exports   session/agent-tools cache if available (do not guess)
3. Reconstruct original   from authoritative sources only:
                          branch docs, first commits, mesh ladder, review gate
4. Write append-only      original Summary at top → chronological Follow-up blocks
5. Verify                 title unchanged; opening states true branch purpose;
                          side quests are not the headline
```

Agents updating PR bodies via API (`ManagePullRequest`, `gh pr edit`) must pass the
**full** reconstructed body (original + follow-ups), not only the latest delta —
the tool replaces the whole field, so the write itself must be integrative.

**`ManagePullRequest update_pr`:** pass raw markdown only (Summary + Follow-up
sections). Do **not** include `CURSOR_AGENT_PR_BODY_BEGIN/END` markers or Cursor
footer HTML — the API rejects them and adds its own wrapper.

Prefer `bash scripts/cursor/append-pr-body.sh` for follow-up appends after the
operator minted `operator-grant-v2` (see [`../skills/cursor-pr-body/SKILL.md`](../skills/cursor-pr-body/SKILL.md)).

**Worked examples (good vs bad):**
[`references/integrative-editing-examples.md`](references/integrative-editing-examples.md)
(§1 PR bodies append-only; §9 path-scoped PR replay when integration base moved)

### Git branch replay (integrative delta, not wholesale merge)

When an open PR conflicts because the integration base already landed overlapping
content, CIDF rank-1 applies to the **replay write**: synthesize the harmonized
artifact first, then apply only the proven unique path set onto a fresh base.
Do not amputate either input by picking one PR's version wholesale.

See integrative-editing-examples §9 and
[`path-scoped-pr-replay-reference-card.md`](../skills/git-history-surgery/references/path-scoped-pr-replay-reference-card.md).

When two sides wrote the same content, keep the stronger guarantee from each, drop duplicate mechanisms, and record the decision:
[`integration-synthesis-and-verification.md`](../references/integration-synthesis-and-verification.md).

---

## Lint Rules (pre-execution guard)

| Rule | What it catches |
| ------ | ---------------- |
| LINT-001 | Scripting chosen while simpler rank eligible |
| LINT-002 | `verification_required == False` — hard block |
| LINT-003 | Complexity bias (chosen rank > min eligible) |
| LINT-004 | Scripting for one-time static task |
| LINT-005 | No fallback chain defined (warning) |
| LINT-006 | Absolute workstation path in tracked content (a home-directory path or `…/claude/OpenClaw`) — use relative/GitHub link or `$REPO_ROOT` |
| LINT-007 | **UTF-8 mojibake** — a multibyte lead char (U+00C2–U+00EF) followed by a continuation byte (U+0080–U+00BF) or a cp1252 high-punctuation codepoint. Caused by UTF-8 bytes read as Windows-1252/Latin-1 then re-saved (e.g. an em-dash U+2014 becoming `a-circumflex+euro+quote`); most often a tool reading/writing without explicit `encoding="utf-8"` on a cp1252-default platform (Windows). **Fix:** repair the bytes (per-char cp1252→latin-1 re-encode → decode UTF-8); always pass `encoding="utf-8"` to `open()`. **When documenting mojibake, describe it by codepoint — never paste a literal example, or you trip this rule.** |
| LINT-008 | **Unapproved `Co-authored-by:` co-author** — a `Co-authored-by:` trailer whose email domain is not in `WELL_KNOWN_COAUTHOR_DOMAIN_SUFFIXES` AND whose name contains no substring from `WELL_KNOWN_COAUTHOR_NAME_MARKERS` in `scripts/git/check_commit_message.sh`. **Fix:** add the agent's domain + name to BOTH arrays in that file (single source of truth in orama-system), verify with a `check_commit_message.sh` smoke test, then sync to PT via `sync-attribution-guard-scripts.sh`. |
| LINT-009 | **zsh word-splitting in a scripted insertion** — `set -- $var`, `for x in $var`, or a command stored in a variable in any script the `scripting` rank (5) writes or runs through the Bash tool. zsh does not split, so arguments are silently swallowed (2026-11-17: `set -- $spec` made a `gh api` call return 404). **Fix:** explicit arguments, a function, an array, or `printf '%s\n' "$x" \| while IFS= read -r line`. **Advisory, agent-side** — not enforced by `repo_hygiene.py`. Card: [`shell-portability-invariants.md`](../references/shell-portability-invariants.md) invariant 4. |
| LINT-010 | **Bash 4 construct in a committed shell script** — `${v,,}`/`${v^^}`, `mapfile`/`readarray`, `declare -A`, `&>>`, `\|&`, `${a[-1]}` and similar on a line added to a `*.sh`, `.githooks/*` or bash-shebang file. macOS `/bin/bash` is 3.2, so the script fails there, and a test script can end with status 0 having skipped its checks (2026-12-09). **Fix:** the portable form in the card, or `# bash32: ok (<reason>)` for Linux-only tooling. **Enforced, forward-only** (added lines only) by `scripts/git/check_bash32_compat.py`. Card: [`bash-32-git-script-portability.md`](../skills/git-history-surgery/references/bash-32-git-script-portability.md). |

> LINT-006 and LINT-007 are enforced by `scripts/review/repo_hygiene.py`
> (`scan_personal_paths` / `scan_openclaw_workstation_layout`, `scan_mojibake`),
> which the **pre-commit hook and CI both run** — single source of truth, zero
> fragmentation. Root cause + repair recipe: `docs/LESSONS.md` 2026-06-10.
>
> Relocating a repo tree out of iCloud and re-portablizing its paths afterward: see [[icloud-escape-move]].
>
> LINT-008 is enforced by `scripts/git/check_commit_message.sh` (pre-commit hook +
> `audit_attribution.sh` pre-push). **Single source of truth in orama-system —
> never hand-edit the downstream copy in PT or AlphaClaw.** Sync via
> `sync-attribution-guard-scripts.sh <target>`.
>
> LINT-010 is enforced by `scripts/git/check_bash32_compat.py` (orama-system canonical,
> byte-synced to PT): `--staged` from both repos' pre-commit hooks and from
> `commit-clean.sh`, `--range <base> HEAD` in CI on pull requests. Only lines a commit
> adds are checked; existing lines are never re-flagged.

### LINT-008 — Co-Author Attribution Policy

The canonical allowlist lives in `scripts/git/check_commit_message.sh` (orama-system
repo root). Two arrays control approval:

| Array | Purpose |
| ----- | ------- |
| `WELL_KNOWN_COAUTHOR_DOMAIN_SUFFIXES` | Email domain suffix → always allowed |
| `WELL_KNOWN_COAUTHOR_NAME_MARKERS` | Substring in name or email → always allowed |

#### Adding a new AI contributor

1. Edit `scripts/git/check_commit_message.sh` (orama-system single source of truth —
   never the copy in PT or AlphaClaw).
2. Add the email domain to `WELL_KNOWN_COAUTHOR_DOMAIN_SUFFIXES` AND the agent
   name substring to `WELL_KNOWN_COAUTHOR_NAME_MARKERS` (belt + suspenders).
3. Smoke-test:
   ```bash
   tmp=$(mktemp)
   printf 'test\n\nCo-authored-by: Agent Name <agent@vendor.example>\n' > "$tmp"
   bash scripts/git/check_commit_message.sh "$tmp" && echo PASS
   rm "$tmp"
   ```
4. Sync to downstream repos:
   ```bash
   bash scripts/git/sync-attribution-guard-scripts.sh "$PT_PATH"
   ```
5. Commit message convention:
   `chore(attribution): add <AgentName> (vendor.example) to co-author allowlist`

#### Current approved AI contributors

| Agent | Email | Added |
| ----- | ----- | ----- |
| Claude (Anthropic) | `noreply@anthropic.com` | founding |
| Codex (OpenAI) | `codex@openai.com` | founding |
| CursorAgent | `cursoragent@cursor.com` | 2026-05-xx |
| Gemini / Google agents | `*@google.com`, `*@google.dev` | founding |
| GitHub Copilot | `*@github.com` | founding |
| Hermes Agent (NousResearch) | `hermes@nousresearch.com` | 2026-06-21 |

Hermes is the orama-system cross-harness operator shell for Windows PT workflows.
Its commits are produced by the `hermes-harness` skill and are indistinguishable
from authorized agent work — treating them as `bad_coauthor` is a false positive.

### IMPERATIVE — fresh Claude install: install the write-time path guard

`repo_hygiene.py` catches LINT-006 at **commit/CI** (late). Relying on memory still
let a workstation path re-leak into a tracked skill (2026-06-12). The durable fix is
a **write-time** guard the harness runs on every edit. **On a fresh Claude install,
verify it exists — if absent, create and register it:**

1. Create `~/.claude/hooks/no-workstation-paths.py` — a **PreToolUse** guard that, for
   `Write`/`Edit` whose `tool_input.file_path` is inside a git work tree and is **not**
   gitignored, scans the incoming `content`/`new_string` and **exits 2 (blocks)** if it
   injects: an absolute Unix home prefix where the home segment starts with a real
   letter, the synced-Documents OpenClaw working tree, or a `code/OpenClaw` path under a
   home prefix. It must **allow** doc placeholders (segment not starting with a letter),
   scratch/`/tmp`, and gitignored files (`.env`, `pyvenv.cfg`). Build the match patterns
   in code — same "describe, don't paste a real literal" rule as LINT-007 mojibake.
2. Register it in `~/.claude/settings.json` under `hooks.PreToolUse`, matcher `Write|Edit`
   → `python3 "$HOME/.claude/hooks/no-workstation-paths.py"` (merge, don't overwrite
   existing hooks; validate the JSON round-trips).
3. Block message must redirect the writer to **repo-relative** paths
   (`"$(git rev-parse --show-toplevel)/…"` or sibling `"../../<repo>/…"`).
   `repo_hygiene.py` stays the commit/CI backstop.

Global on purpose (`~/.claude/`, not the repo) so it protects every repo on the
machine; the repo's `repo_hygiene.py` is the portable committed backstop.

---

## Package Contents

```text
bin/orama-system/cidf/
├── SKILL.md                          ← this file (sub-skill)
├── FRAMEWORK.md                      ← canonical v1.3 spec
├── references/
│   └── integrative-editing-examples.md  ← good/bad corpus (PR #222 PR bodies; PR #12 path-scoped replay §9)
├── core/
│   ├── content_insertion_framework.py  ← decide(), verify(), execute_with_fallback()
│   ├── content_insertion_policy.json   ← machine policy + 6 test vectors
│   └── contentInsertionFramework.ts    ← TypeScript port
├── linter/
│   ├── policy_linter.py                ← LINT-001–005 guard
│   └── policyLinter.ts
└── tests/
    ├── test_conformance.py             ← 34 pytest tests (all must pass)
    └── conformance.test.ts
```

---

## Version Alignment (all must match)

| File | Must say |
| ------ | --------- |
| This SKILL.md `version:` | `1.3.0` |
| `cidf/FRAMEWORK.md` header | `Version: 1.3` |
| `cidf/core/content_insertion_policy.json` → `framework_version` | `"1.3"` |
| `cidf/tests/test_conformance.py` assertion | `== "1.3"` |

**Never update the policy without bumping all four in the same commit.**

---

## Run Conformance Tests

```bash
pytest bin/orama-system/cidf/tests/test_conformance.py -v   # must be 34 passed, 0 failed
```

---

## Boundaries

### Always Do

- Start `decide()` at rank 1 and let scripting fall out only as a
  last-resort, never the initial choice, when ranks 1–4 are eligible.
- Run `lint_strict()` before execution and treat a `LintError` as a hard stop.
- Verify success via `execute_with_fallback()`'s non-empty-signature check —
  never accept a visual/UI-appears-updated confirmation as ground truth.
- Bump all four version-alignment surfaces (SKILL.md, FRAMEWORK.md, the
  policy JSON, and the test assertion) together in the same commit.
- Before a merge-write or push, verify reports against live origin and local code ([card](../references/integration-synthesis-and-verification.md)).

### Ask First

- Changing `automation_justified()`'s gate conditions (the open/closed
  thresholds) — this changes when every downstream caller may script.
- Adding a new rank between existing tool_priority_order entries.

### Never Do

- Choose `scripting` as the initial method when any rank 1–4 tool is
  eligible — that is the `premature_scripting` anti-pattern this framework
  exists to prevent.
- Treat an empty or missing verification signature as a valid success,
  including on a blocked decision path.
- Let the Python core, the TypeScript port, and the policy JSON drift out
  of behavioral sync — they must implement one identical contract.

# 78 - Engineering Baseline from v1

## 1. Status

Proposal until the operator merges it. It qualifies no repository, host or release, and it changes
no setting. It lists what v1 (`orama-system`, `Perpetua-Tools`) had to add late, so that a new
`oramasys/*` repository starts with it.

It adds to, and does not repeat:

- [46 - Repository Standard](46-repository-standard.md): layout under `/src`.
- [27 - Git Governance](27-git-governance-zero-fragmentation.md): one canonical guard copy.
- [24 - Security-First Platform](24-security-first-platform.md): security requirements.
- [47 - Portable Memory](47-portable-memory-local-topology-invariant.md): private literals.
- [11 - Idempotency and Guards](11-idempotency-and-guard-patterns.md): filesystem guard states.

Evidence names: "PR n" is an `orama-system` pull request unless it says otherwise. "Lesson" ids are
in Perpetua-Tools `.agent/memory/semantic/lessons.jsonl`. "Test" means a check that runs where the
test runs. "Person" means nothing automatic stops a miss. Code added by PR 550 counts only once
PR 550 is merged.

## 2. From the first commit

| Rule | What v1 had to add late | Enforced by | v1 evidence |
| --- | --- | --- | --- |
| Run one gate twice: on staged content before the commit, and on the whole PR range in CI. | Shell portability and private-literal checks. | `.githooks/pre-commit` and the `git-hygiene` job in `.github/workflows/ci.yml`. | PR 540; `scripts/git/check_bash32_compat.py` (`--staged`, `--range`). |
| Test behaviour, not the presence of a name. A new test must fail on the old code. | Green tests that did not run the path. | Person. | Lesson `0243b49fd5d0`. |
| Annotate every new or edited Python signature. Check added code only. | Missing annotations found by review. | `scripts/review/check_added_code.py`, pre-commit and CI. | PR 550, review 6507218595. |
| Emit structured output with an encoder. Where none exists, escape fully and test the round trip. | A shell script built JSON by hand. | The same checker (shell lines, limited) and tests. | PR 550, `cline_probe.sh`. |
| Test platform differences on the platform: paths, Bash 3.2, access lists, locale, line endings. | Native Windows failures; a text-mode locale crash. | `.gitattributes`, the Bash 3.2 gate, tests. CI is Ubuntu only. | PRs 548 and 550; lessons `2f4e1642302e`, `48fe0b72eceb`. |
| Refuse to store a secret where it cannot be protected. Restoring the old file must not depend on the publishing check. | A volume without access lists; a rollback that reused the publish path. | `tests/test_session_secrets.py`. | PR 550, `src/orama_system/session_secrets.py`. |
| Keep one canonical copy of each shared guard, listed in a manifest. | Downstream copies drifted. | `scripts/git/verify-guard-parity.sh` in CI; `tests/test_guard_sync_manifest.py`. | [Doc 27](27-git-governance-zero-fragmentation.md); lesson `598529488e13`. |
| Pin cross-repository partners to full commit ids. | A moving partner branch in CI. | `.github/pt-dispatch-test-ref`, `config/docs-pointer-peers.json`, `tests/test_docs_pointer_peer.py`. | PRs 477 and 481. |
| Keep private data out with a check that fails closed once the operator opts in. | Names, paths and addresses in tracked text. | `scripts/git/private_literal_gate.py`, `scripts/review/repo_hygiene.py`, `scripts/hooks/no_committed_lan_topology.py`. CI skips the private list when its secret is absent. | PR 540; [doc 47](47-portable-memory-local-topology-invariant.md). |
| Change a schema or stored state as one full slice: storage, contract, callers, transport, lifecycle, tests. | A leaf caller passing was read as a finished migration. | Person, with the `contract-migration.md` method. | PR 311; lesson `c5a27e219768`. |
| Bound every wait. Kill the whole process tree, then check that pipes close. | Orphaned children and hung pipes. | Tests; `scripts/ci/run_with_subreaper.py` in CI. | PRs 481 and 550; lesson `79ba3f2791c0`. |
| Report `passed`, `failed`, `skipped`, `missing` or `blocked`. A skip is not a pass. | Skips that spent a CI budget or hid a path. | Person; skip allowances in oramasys manifests. | Lesson `48fe0b72eceb`. |
| Test that a dry run changes nothing: stub tools log their calls; nothing is installed, written or started. | A dry run installed a tool. | Tests per script; no repository-wide gate. | Lesson `b7fee57ca013`. |
| A check or retry loop exits non-zero when it gives up, gets an error reply or cannot look at its input. | An error reply was reported as a passed check. | Tests per script; no repository-wide gate. | Lesson `9734ae552fd8`. |
| A hook that reads JSON from stdin reads bytes and decodes UTF-8; a crash must not let a denied command through. | A locale decode crashed a guard, and the command passed. | Tests per hook; no repository-wide gate. | Lesson `ced7319d9ac6`. |

The method file is
[`contract-migration.md`](../../bin/orama-system/skills/oramasys-method/references/contract-migration.md).

## 3. Agent harness rules

These are corrected from a draft "Agent Harness Constitution". One layer is not another: written
instructions explain, hooks check some calls, tests show behaviour, CI checks the committed result.

| Rule | Enforcement today |
| --- | --- |
| Before acting, resolve repository, remote, branch, PR base and head, worktree and index. Never assume `main`. | Person. |
| Declare the scope of each task or review (section 4). | Person; the `code-review` skill states it. |
| Give workers least privilege. Approval for external writes and serving stays with the operator. | Permission mode of the client. No repository allow or deny list covers this. |
| Never log credentials or raw secret files. | Secret and literal gates check tracked text only, not logs. |
| Never bypass a hook or weaken a failing check to get green. Never force-push. | `pre-push` checks deletions and attribution. A bypass with `--no-verify` is not blocked locally; CI reruns part of the gates. |
| Guard tool calls before they run. | Cursor only, for PR body edits: `scripts/cursor/hooks.json.template`, installed per user. Claude: not enforced (`.claude/settings.json` has no `PreToolUse`). |
| Re-check after edits. | Claude `PostToolUse` runs Ruff and only prints. Stale evidence is not invalidated: not enforced yet. |
| At stop, show evidence or report blocked. | Claude `Stop` only reminds about lessons. Not enforced yet. |
| Before context compaction, save a checkpoint: ref, worktree, file owners, done checks, blockers. | Not enforced yet (no `PreCompact` hook). |
| Parallel work: one writer per shared file; subagents edit, one committer integrates. | Person. |
| Merge a stacked PR only when its base is `main`; a branch below it may require no checks. | Person. |
| Record lessons with Perpetua-Tools `.agent/tools/learn.py` and `graduate.py`; regenerate with `.agent/memory/render_lessons.py`. Never edit generated files. | Person. |
| A receipt names repository, base and head or staged tree, platform, check, result, open items. A proposed fix is not a receipt. | Person. |
| An exception names who approved it, its exact scope and when it ends. | Person. |

The `.claude/hookify.*.local.md` files only warn, and only where that plugin runs.

### Where a rule lives

The same rule is stronger the further down this list it lives. Move a rule down one step when it has
been missed, instead of only repairing the output.

1. A person remembers it.
2. An instruction file states it. It can be dropped when the context is compacted.
3. A hook or CI check refuses the case and says why, so the next attempt can be corrected.
4. A permission denies the action before it runs.

Use these with it:

- Write a hook for one case that can be named in a sentence. A hook on every shell call gets turned off.
- Keep instruction files short. Move what a script can check into the script.
- Write decisions to a file, with the reason. A decision kept only in the conversation is lost.
- Say what "done" looks like before delegating. No hook can supply that.
- A check finds only what it was written to find. It does not replace a review (section 4).

When something goes wrong, ask first which part of the harness missed it: context (what the model
sees), tools (what it may touch), triggers (code that runs without the model), checks (what counts
as done) or state (what survives a reset). Repair the output, then put the rule in that part.

### Work that spans sessions

A new session starts without the memory of the last one. Nothing in this list is enforced by a
script yet.

1. Start by confirming the directory and branch, then read the git log, the progress file and the
   open items. Run one basic check of the whole product before new work, to catch what the last
   session broke.
2. Keep the list of required behaviours in a structured file such as JSON, each entry starting as
   failing. A worker may change an entry's status, never delete or reword the entry.
3. Take one item at a time. Commit it, and update the progress file in the same step.
4. Mark an item done only after an end-to-end check, as a user would meet it. Unit tests alone do
   not show that.
5. End with a tree that another session can build on, and write down what is unfinished.

Sources, summarised here:

- [anstap on harnesses](https://x.com/anstapnever/status/2117588016529371530), one practitioner's
  account with its pictures. Its costs and event counts were not checked.
- [Effective harnesses for long-running agents](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents),
  Anthropic, 2025-11-26. Its evidence is from web application work, and it leaves open whether the
  practices carry over to other fields.

## 4. What a review must cover

1. State the scope: a plan, a commit, or the whole PR. A narrow review does not clear a PR.
2. "PR reviewed" means the whole base...head diff, with callers, tests and open review threads.
3. Walk the failure path of every new branch.
4. Run every fallback with its precondition removed: no hard links, no `/bin/bash`, no optional
   tool, no access lists.
5. Mark each finding `confirmed`, `disproved`, `inconclusive` or `already fixed`, with evidence.
6. Reproduce a finding before fixing it, and check an attached plan against the current code
   (lesson `07da0c3757fb`).

Worked case: on PR 550 only a fix plan and one commit were reviewed, and the reply did not say that
the rest of the PR was unread. Review 6507218595 then found six faults elsewhere in the diff: the
`.env` restore, two in `cline_probe.sh`, the Bash lookup, missing annotations, and no check that a
Windows volume stores access lists. The last is tested with a simulated answer only, not on a real
FAT volume.

The `code-review` skill carries the short form of this rule.

## 5. First steps for a new v2 repository

1. Lay out the tree by [doc 46](46-repository-standard.md): code under `src/`.
2. Copy the guards with `scripts/git/sync-attribution-guard-scripts.sh <repo>`; do not edit the
   copies (doc 27). Open operator decision: the sync writes root-level `scripts/` and `tests/`,
   which doc 46 forbids without a documented exception. Which layout wins is not decided.
3. Run `scripts/git/install-local-hooks.sh`, then `scripts/git/verify-git-guards.sh`.
4. Copy `.gitattributes` and `.markdownlint-cli2.jsonc`.
5. Add a CI hygiene job from the `git-hygiene` job in `.github/workflows/ci.yml`. Give it the PR
   head commit, not the synthetic merge commit.
6. Copy `scripts/review/repo_hygiene.py` and `check_added_code.py` with what they import, and
   adapt the path lists. They are not all in the guard sync.
7. Add the minimal Ruff settings used by the v2 repositories (`E4`, `E7`, `E9`, `F`, `B`; no
   formatter). Lint new and edited code only.
8. Add native Windows and macOS jobs before the first platform-dependent line.
9. Pin every partner repository to a full commit id.
10. Turn on code scanning for Actions, Python and JavaScript/TypeScript where present.
11. Add `AGENTS.md` with the scope rule, the evidence words and the operator-only actions.

## 6. Not enforced yet

- Native Windows and macOS runs: every `orama-system` workflow runs on Ubuntu.
- `scripts/git/commit-clean.sh` does not run `repo_hygiene.py`, the skill-format check or the
  added-code check. On that route CI is the first place they run.
- The added-code shell rule cannot see variables, heredocs or other commands.
- No Claude tool-call, compaction or completion guard (section 3).
- No stored, machine-checked evidence receipt.
- Review scope is a written rule only.
- A new v2 repository gets no guard until someone runs section 5.

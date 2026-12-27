# 08. Git Hygiene and Branching — Orama Recovery Guardrails

**TL;DR:** Prevent future identity drift, broken config commits, and orphan
branches by following dated branch names, stash-first discipline, explicit
credential confirmation, and minimal workflow permissions.

---

## Branch Naming

Standalone feature, fix, and recovery branches must use the dated monotonic format:

```text
yyyy-mm-dd-NNN-brief-summary
```

Examples:

- `2026-04-24-001-orama-salvage`
- `2026-04-25-001-fix-gateway-discovery`

Rules:

- Use the date the branch was created, not the anticipated merge date.
- Start at `001` and increment for same-day branches.
- Keep the summary lowercase and hyphenated.
- Never create a branch from a detached HEAD or another agent-created branch.

### Stacked PRs (`stack/NN`)

Dependent PR chains **do not** use the dated format. Use the OSSF-1 atomic skill
[`bin/orama-system/skills/stacked-pr-naming/SKILL.md`](../../bin/orama-system/skills/stacked-pr-naming/SKILL.md)
and card
[`bin/orama-system/skills/git-history-surgery/references/stacked-pr-naming-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/stacked-pr-naming-reference-card.md):

```text
stack/NN-short-topic
[NN/TT → <integration-base>] <type>: <summary>
```

`PR0` bases on the repo integration branch (`main`, periscope `merged`, AlphaClaw
`feature/MacOS-post-install`). `PR(N+1)` bases on `PR(N)`. Merge `00` first.

---

## Official commit identity policy (2026-05-25)

Canonical policy for **primary commit authors** and **`Co-authored-by`**
trailers in this repo (and the OpenClaw stack). Enforcement is local via
repo hooks — not honor system.

| Role | Rule |
| --- | --- |
| **Approved primary authors** | Any configured `user.name` with `diazMelgarejo@gmail.com`, `Lawrence@cyre.me`, or the configured private owner email from local-only configuration; `Codex <codex@openai.com>`, `Claude <noreply@anthropic.com>` and `Claude <claude@anthropic.com>` are also allowed (listed in `scripts/git/identity-policy.json`; listed addresses only, never a whole vendor domain) |
| **Co-authored-by — allowed** | Well-known public AI/vendor domains (`openai.com`, `anthropic.com`, `cursor.com`, `cursor.sh`, `google.com`, `github.com`, `microsoft.com`, `azure.com`, `cline.bot`, subdomains) and matching name markers (`codex`, `claude`, `anthropic`, `cursor`, `cline`, …) |
| **Co-authored-by — additionally allowed AI/vendor signals** | `google.dev`, `perplexity.ai`, `x.ai`; matching name markers `gemini`, `google`, `copilot`, `perplexity`, `grok` |
| **Co-authored-by — allowed Gmail** | `diazMelgarejo@gmail.com` plus the configured private owner email from local-only configuration |
| **Co-authored-by — rejected** | Any other `@gmail.com` / `@googlemail.com` (unattributable personal inboxes) |
| **Agent sessions (default)** | Do not add `Co-authored-by` to commits you author; use an approved primary identity only |

**Install once per clone:**

```bash
bash scripts/git/install-local-hooks.sh
```

**Enforcement scripts:**

| Script | Hook / use |
| --- | --- |
| [`scripts/git/check_identity.sh`](../../scripts/git/check_identity.sh) | `pre-commit` — primary `user.name` / `user.email` |
| [`scripts/git/check_commit_message.sh`](../../scripts/git/check_commit_message.sh) | `commit-msg` — `Co-authored-by` allowlist |
| [`scripts/git/install-local-hooks.sh`](../../scripts/git/install-local-hooks.sh) | Sets `core.hooksPath` → `.githooks/` |

Manual preflight:

```bash
bash scripts/git/check_identity.sh
bash scripts/git/check_commit_message.sh /path/to/COMMIT_EDITMSG
```

Cross-repo Cursor cloud guards: [`12-cursor-cloud-commit-attribution.md`](12-cursor-cloud-commit-attribution.md).

---

## Identity Confirmation

Approved **primary commit author** identities (any one):

| Email | Typical `user.name` |
| --- | --- |
| <diazMelgarejo@gmail.com> | `cyre` |
| <Lawrence@cyre.me> | `cyre` or a name containing `Lawrence` |
| configured private owner email | `cyre` or configured private owner name |
| <codex@openai.com> | `Codex` |

After each fresh clone, run once:

```bash
bash scripts/git/install-local-hooks.sh
```

Local hooks enforce identity on `pre-commit` and validate
**`Co-authored-by`** trailers on `commit-msg`: well-known public AI/vendor
co-authors are allowed; unknown `@gmail.com` co-authors are rejected (see
table below). Using **Codex** as the primary author is allowed. Verify
config before committing:

```bash
bash scripts/git/check_identity.sh
```

If this fails, do not commit. Correct your Git identity first:

```bash
git config user.name "cyre"
git config user.email "Lawrence@cyre.me"  # or diazMelgarejo@gmail.com / configured private owner email
# or for Codex-authored commits:
git config user.name "Codex"
git config user.email "codex@openai.com"
```

### Co-authored-by policy (commit-msg hook)

| Category | Rule |
| --- | --- |
| **Primary author** | See the approved primary authors in the official commit identity policy above; the canonical list is `scripts/git/identity-policy.json`, enforced by `scripts/git/check_identity.sh` |
| **Allowed co-author domains** | `openai.com`, `anthropic.com`, `cursor.com`, `cursor.sh`, `google.com`, `github.com`, `microsoft.com`, `azure.com` (and subdomains) |
| **Additional allowed AI/vendor domains** | `google.dev`, `perplexity.ai`, `x.ai`, `coderabbit.ai`, `mistral.ai`, `deepseek.com`, `cohere.com`, `meta.com`, `sourcegraph.com`, `devin.ai`, `codeium.com`, `nousresearch.com`, `kimi.ai`, `cline.bot`, `all-hands.dev` (and subdomains) |
| **Allowed co-author name markers** | `codex`, `claude`, `anthropic`, `cursor`, `cursoragent`, `gemini`, `google`, `copilot`, `openai`, `github`, `microsoft`, `perplexity`, `grok`, `coderabbit`, `coderabbitai`, `mistral`, `deepseek`, `cohere`, `llama`, `devin`, `cody`, `codeium`, `windsurf`, `qwen`, `openhands` (in the trailer line) |
| **Allowed `@gmail.com` co-authors** | `diazMelgarejo@gmail.com` plus the configured private owner email from local-only configuration |
| **Rejected** | Any other `Co-authored-by` line with `@gmail.com` (unattributable personal inboxes) |

Corporate and vendor agent domains are identifiable; random Gmail
co-authors are not attributable and were used for mistaken or non-policy
attribution.

**Policy (2026-06-03): mainstream AI models and autonomous coding agents are allowed**
as authors, committers, and `Co-authored-by` — including `Cursor Agent <cursoragent@cursor.com>`
and `CodeRabbit <noreply@coderabbit.ai>`. The agent *identity* is never the thing we ban.
The single hard ban is the VERBOTEN auto-injected pattern (held in the gitignored private
pattern lib, stripped by `commit-msg.strip-coauthor` and caught by `audit_attribution.sh`
`banned_attribution_hit`). Cursor-environment detection (`is_cursor_environment` /
`is_cursor_agent`) is only a *proxy* for when to run the guard, since the Cursor environment
is where the VERBOTEN gets injected. Extend the allowlists above as new mainstream agents
appear; keep `check_commit_message.sh`, `check_identity.sh`, and `repo_hygiene.py` in sync.

### Allowed bot committers (history scans only)

Automated commits from GitHub bots are **not** policy violations in
`scripts/git/audit_attribution.sh` history scans (`bad_author` is not
incremented for these emails):

| Repo | Bot author email |
| --- | --- |
| **orama-system** | `cursor[bot]@users.noreply.github.com`, `coderabbitai[bot]@users.noreply.github.com`, `dependabot[bot]@users.noreply.github.com`, `claude[bot]@users.noreply.github.com` |
| **Perpetua-Tools** | `dependabot[bot]@users.noreply.github.com`, `coderabbitai[bot]@users.noreply.github.com`, `github-actions[bot]@users.noreply.github.com`, `claude[bot]@users.noreply.github.com` |

The audit script (`scripts/git/audit_engine.py`) scopes this lookup **per repo**
by name (`repo_bot_identities[repo_root.name]`) — it does not union bot
addresses across repos, so a bot approved for one repo is not automatically
approved for another; add it explicitly to each repo's list in
`scripts/git/identity-policy.json`. `scripts/git/check_identity.sh` still
applies only to **your next commit** (human/cyre/Codex identity) — it does
not rewrite historical bot authors.

### Banned identities (private list — never in tracked docs)

Forbidden author, committer, and `Co-authored-by` tokens live only in **gitignored**
`.cursor/private/banned-attribution-patterns` (synced from `~/.cursor/openclaw/`).
They must **not** appear in code, commit messages, author fields, PR text, or wiki on GitHub.

If a branch fails scan, rewrite history before push:

```bash
bash /path/to/Perpetua-Tools/scripts/git/expunge-all-workspace-repos.sh
bash scripts/git/scan-tracked-banned-tokens.sh
GIT_AUDIT_RANGE=origin/main..HEAD GIT_AUDIT_STRICT=1 bash scripts/git/audit_attribution.sh
```

Re-introducing a banned identity after an expunge forces another full `main` + all-branch rewrite.

### Explicit co-author allowlist and domain-gate caveat

`Co-authored-by: Cursor <cursoragent@cursor.com>` is **always allowed** —
listed explicitly in `scripts/git/check_commit_message.sh`
(`ALLOWED_EXACT_COAUTHOR_EMAILS`), not only via the `cursor.com` domain
suffix.

**`ALLOWED_GMAIL_COAUTHORS` only fires for `@gmail.com` / `@googlemail.com`
addresses.** Any personal or org domain address (e.g. `user@cyre.me`,
`user@bettermind.ph`) placed in `ALLOWED_GMAIL_COAUTHORS` will be silently
denied — the `gmail_allowed()` gate is guarded by a `*@gmail.com` domain
check and never runs for other domains. Fix: put all non-Gmail personal or
org-domain addresses in `ALLOWED_EXACT_COAUTHOR_EMAILS` instead. (Learned
2026-06-22: `lawrence@cyre.me` was in `ALLOWED_GMAIL_COAUTHORS`; commits
were rejected until it was moved to `ALLOWED_EXACT_COAUTHOR_EMAILS`.)
Private owner email literals belong in local-only configuration, not
tracked allowlists.

### Why only known @gmail.com in co-author lines?

Public AI helpers use stable, identifiable domains (`@openai.com`,
`@anthropic.com`, `cursor.com`, and similar), so `Co-authored-by` trailers
are auditable and match how those tools sign commits. A random
`@gmail.com` in `Co-authored-by:` is usually a person or an unreviewed
address — easy to add by mistake and hard to tie to our approved author
policy. Letting every Gmail address through would weaken the hook;
allowing only known Gmail addresses plus well-known agent domains keeps
attribution clear without blocking Codex-, Cursor-, and Claude-style
co-authors we want.

Manual check:

```bash
bash scripts/git/check_commit_message.sh /path/to/COMMIT_EDITMSG
```

### Local commit hooks (once per clone)

Install repo-local hooks (identity pre-commit + forbidden `Co-authored-by` commit-msg gate):

```bash
bash scripts/git/install-local-hooks.sh
```

This sets `git config --local core.hooksPath .githooks` only in this repository.

### Merge → Push → PR discipline (context-check, confirm, verify)

Three checks, run in this order, every time — not just when something already
feels risky. Incident that motivated this: a fully conflict-resolved
`git merge --no-commit --no-ff` was never finalized with `git commit`; the
branch was pushed and a PR opened describing the merge, but the pushed tip
was still the pre-merge commit (periscope PR #39, 2026-07-30). No git error
fired at any step — pushing an uncommitted index is not something git can
warn about, since there's nothing staged to reject.

1. **Context-check first (which tree, which repo) — CIDF discipline applied to git state, not content.**
   Before any push, confirm you are in the checkout/worktree you think you
   are — juggling several worktrees for the same repo in one session is
   exactly how a command lands in the wrong tree:

   ```bash
   pwd; git remote get-url origin; git branch --show-current
   ```

2. **Confirm before pushing — AFRP applied to the push itself, not just the PR body.**
   Resolve merge/cherry-pick/revert state and re-verify with git's own
   authoritative markers before the push, not a text-marker grep (`<<<<<<<`
   misses add/add, rename/delete, and delete/modify conflicts entirely):

   ```bash
   git diff --name-only --diff-filter=U   # must be empty
   for marker in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD; do
     if git rev-parse -q --verify "$marker" >/dev/null; then
       echo "STOP: pending $marker"
       exit 1
     fi
   done
   ```

   `.githooks/pre-push` now runs this automatically via
   [`scripts/git/check_no_pending_merge.sh`](../../scripts/git/check_no_pending_merge.sh)
   (checks `MERGE_HEAD`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`; KB exit codes 1–4) —
   but treat it as a backstop, not a substitute for checking yourself first.

   **KB exit codes** (script + hook propagate numeric exit):

   | Exit | Symbol | Meaning |
   | ------ | -------- | --------- |
   | 0 | `GIT_PUSH_OK` | No pending operation |
   | 1 | `GIT_PUSH_E_PENDING_MERGE_CLEAN` | `MERGE_HEAD`, ready to `git commit` |
   | 2 | `GIT_PUSH_E_PENDING_MERGE_CONFLICT` | `MERGE_HEAD` + unmerged paths |
   | 3 | `GIT_PUSH_E_PENDING_CHERRY_PICK` | `CHERRY_PICK_HEAD` |
   | 4 | `GIT_PUSH_E_PENDING_REVERT` | `REVERT_HEAD` |

   Full invariant, state diagram, and decision log:
   [`pending-operation-push-guard-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/pending-operation-push-guard-reference-card.md).

3. **Check commits before opening a PR — verify the diff, don't describe it from memory.**
   Before writing a PR body, re-derive its claims from the actual diff you're
   about to push, not from notes on what you resolved:

   ```bash
   base=origin/main head=HEAD
   git diff "${base}...${head}" --stat | tail -1
   ```

   A near-empty diff when you're about to describe hundreds of resolved
   conflicts is the same signal as step 2's `MERGE_HEAD` — believe the git
   state over your own summary of what you did.

4. **Prove file-removal scope at both boundaries.** A `D`-status path deserves
   an explicit review even when the rest of the diff is expected. Before
   commit, inspect the index; before push, inspect the actual outgoing range:

   ```bash
   git diff --cached --name-status
   bash scripts/git/check_file_deletion_guard.sh --staged
   git diff --name-status origin/main..HEAD
   bash scripts/git/check_file_deletion_guard.sh --range origin/main..HEAD
   ```

   The hooks run these checks automatically, but they are a backstop. If a
   removal is intentional, use the documented two-variable justification for
   that command—never a routine `--no-verify` bypass. For Git data/tree API
   publication, require the remote constructed tree SHA to match local
   `HEAD^{tree}` before updating a branch ref. Full protocol:
   [`file-deletion-preflight-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/file-deletion-preflight-reference-card.md).

5. **Writing or changing a post-write integrity check on a PR/issue body or
   comment, not a tracked file:** exact-byte hashing across two
   serialization paths (a locally-written temp file vs. a re-fetched JSON
   text field) produces false positives, since helper-added bytes like a
   trailing newline are not preserved by the round-trip. Normalize before
   hashing, and run the whole neighboring test file before calling the fix
   GREEN. Full protocol:
   [`text-metadata-integrity-and-review-completeness-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/text-metadata-integrity-and-review-completeness-reference-card.md).

---

## Stash-First Discipline

Before any risky Git operation (rebase, history inspection, branch surgery,
cross-repo sync), capture state including untracked files:

```bash
git status --short --branch
git stash push --include-untracked -m "preserve work before <operation>"
git rev-parse --is-shallow-repository
git config user.name
git config user.email
```

Never run destructive cleanup until the stash has been verified.

### Cross-host sync reference card (Mac ↔ Win)

For the common case — **dirty worktree + fast-forward `main` + push to
peer** — use the full step-by-step card (bash + PowerShell, multi-repo,
forbidden commands):

[`bin/orama-system/skills/git-history-surgery/references/safe-cross-host-sync-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/safe-cross-host-sync-reference-card.md)

Summary: stash → `git pull --ff-only origin main` → `git stash pop` →
review → commit intentional files → `git push origin main` → peer runs
`git pull --ff-only`. Never `git reset --hard` or force-push `main`.

### Perpetua-Tools local runtime overlay

Discovery may write operator LAN addresses into **working-tree** `config/devices.yml` and
`config/models.yml` (last-known DHCP cache). That is intentional — **never** `git checkout`
those paths to clean up; **never** commit the overlay values. Stash before pull/rebase:

```bash
git stash push -m "runtime overlay" -- config/devices.yml config/models.yml
```

Policy:
[`Perpetua-Tools/config/LOCAL-RUNTIME-OVERLAY.md`](https://github.com/diazMelgarejo/Perpetua-Tools/blob/main/config/LOCAL-RUNTIME-OVERLAY.md)
· skill card:
[`local-runtime-overlay-reference-card.md`](../../bin/orama-system/skills/using-git-worktrees/references/local-runtime-overlay-reference-card.md)

On pop/apply, use
[`stash-hooks-safeguard-reference-card.md`](../../bin/orama-system/skills/git-history-surgery/references/stash-hooks-safeguard-reference-card.md)
(`git -c core.hooksPath=/dev/null stash pop` → `install-local-hooks.sh`).

### Fresh-main integrity diff (CLAYGO)

Post-merge regression checks and stale-branch triage: ephemeral `origin/main` baseline,
diff true unique branch contribution, **clean last run before and after**. Skill card:
[`fresh-main-integrity-diff-claygo.md`](../../bin/orama-system/skills/using-git-worktrees/references/fresh-main-integrity-diff-claygo.md)

### Live GitHub state before PR decisions

Conversation memory, plans, local tracking refs, and earlier API responses are
snapshots. Before creating, updating, rejecting, or calling a PR duplicate,
query GitHub again and capture the exact state, head, and base:

```bash
git fetch origin
gh pr view <PR> \
  --json state,mergedAt,headRefName,headRefOid,baseRefName,baseRefOid,headRepositoryOwner,headRepository
git ls-remote --heads origin <head-branch>
```

`origin` only holds the head branch for a same-repository PR. For a fork PR,
query `headRepositoryOwner`/`headRepository` above and fetch/list from that
repository specifically -- do not assume `origin` has the commits.

A duplicate exists only when an **open** PR already has the same head
repository, head branch, and intended base. A closed or merged PR is
historical, but the two are not the same condition: a **merged** PR only
needs a new PR when its branch has a unique **post-merge** delta (commits
added after merge are not retroactively included in the old merge commit); a
**closed, never-merged** PR needs a new PR when it has **any** unique delta
relative to the intended base, since it has no merge point for "post-merge"
to be relative to.

Fail closed when the lookup is unavailable or omits decisive fields. Search
summaries with null state are discovery aids, not authorization to act. After a
write, fetch the PR again and verify the state, base, head SHA, and intended file
set. The canonical decision matrix is in the [branch-local remediation card][branch-matrix].

[branch-matrix]: ../../bin/orama-system/references/branch-local-pattern-remediation.md

Bind writes to the state just observed when possible (`content_sha`, parent
commit, or non-force fast-forward ref update). If the ref moves, re-read and
re-decide; do not force or blindly retry. Creating a PR grants no authority to
merge it, update `main` directly, force-update a ref, or delete a branch.

---

## Commit Message Quality

Use detailed conventional commits. Every non-trivial commit must include:

```text
type(scope): short summary

Why:
- what was broken or risky

What changed:
- concrete files/components touched

Risk:
- known compatibility or migration concern

Verification:
- exact commands run
```

Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `recovery`

---

## Private and Generated Config

- `.env` is private and ignored.
- `.env.local` is private and ignored.
- `.env.example` is the only tracked environment template.
- `.paths` is generated runtime-local state and ignored.
- `.paths.example` is the only tracked path template.
- Do not commit shell-substitution-only values as the sole configuration representation.

---

## Private-literal commit gate

`scripts/git/private_literal_gate.py` is the canonical gate that keeps workstation-private
literals (machine stem, account token, local path fragments) out of commits. The values live
only in the gitignored local registry (`OPENCLAW_VERBOTEN_LITERALS`, else
`.verboten-literals.local` at the OpenClaw workspace root); never write them in tracked files.

- `scripts/git/commit-clean.sh` runs `private_literal_gate.py --staged` before `git write-tree`.
  It scans the full staged blob of every staged path, so a literal staged and then removed from
  the worktree is still refused. CI uses the same matching rules through `scripts/review/repo_hygiene.py`.
  The target text of a tracked symbolic link is checked too; the link is not followed for it.
- `forbidden_attribution` is a case-insensitive substring; `verboten_word` is a case-insensitive
  whole word. Reports are `path:line` and never print the value.
- Registry grammar, one `key=value` per line:
  - A full-line comment starts with `#` after optional whitespace.
  - An unquoted value ends at the first `#` that is preceded by whitespace, so
    `key=token # note` stores `token`. A `#` with no whitespace before it stays in the value.
  - A double-quoted value (`key="..."`) is taken literally, with `\"` and `\\` as the only
    escapes. It is the only way to store a value that contains a space followed by `#`.
  - Empty values are ignored.
- Fail-closed opt-in: set `OPENCLAW_PRIVATE_LITERALS_REQUIRED=1` or run
  `bash scripts/git/install-local-hooks.sh --operator-machine` (sets global git config
  `openclaw.privateLiteralsRequired`). Required mode exits 1 with
  `private literal registry missing or incomplete` when the registry is missing, unreadable,
  empty, or lacks either key. The default install never sets it, so cloud agents are unaffected.
- Required mode is enforced on both hook routes: the installed `.githooks/pre-commit` runs
  `private_literal_gate.py --staged` before the hygiene gate, and `scripts/review/repo_hygiene.py`
  reports the same problem as an error when the gate is required. In optional mode neither adds
  an error for a missing registry.
- Path-fragment keys apply only under `.agent/`, except for the path redactor source
  (`.agent/memory/path_hygiene.py`), whose own patterns contain such fragments. Word,
  attribution, and phone checks (and identity, where enabled) still apply to that file.
- Status line on stderr (no contents): `private-literal registry: configured (<n> keys)`, with
  `, <m> inline comments` appended when inline comments were stripped (a count only), or
  `missing`, `unreadable`, `empty`, or `not provisioned (CI)`.
- Perpetua-Tools carries a byte-identical copy through `sync-attribution-guard-scripts.sh`; see
  its runbook, `docs/coordination/private-literal-gate.md` in that repository.

## Portable paths in tracked files (no workstation leaks)

`scripts/review/repo_hygiene.py` runs in CI
(`tests/test_repo_hygiene.py::test_repo_hygiene_script_runs_clean`) and
**fails the build** on any tracked file containing a hardcoded workstation
path. This applies to docs, comments, and example commands — not just
code. Two patterns are blocked:

- **Personal absolute paths** — `/Users/<name>/…` or `/home/<name>/…`
  where `<name>` is a real login. Use `~`, `$REPO_ROOT`, or a relative path.
- **Machine-specific OpenClaw layout** — the literal `…/claude/OpenClaw`
  workstation tree (with or without a `~`/`$HOME` prefix). Use
  `$OPENCLAW_ROOT`, `detect_openclaw_root()`, or `ORAMA_INSTALL_DIR`.

**`<name>` placeholder is NOT enough.** Swapping the login for `<name>`
still exposes the parent directory tree (e.g.
`/Users/<name>/Downloads/SKILLS.md/ultrathink/…`), which is also
identifying. Same problem on Windows: `%USERPROFILE%\specific-subdir\subtree\`.
Use the form that fits the context:

| Situation | Correct form |
| ----------- | ------------- |
| Path to a file inside this repo | Relative from the referencing file — `../filename` or `../../dir/file` |
| Path to repo root or sibling repos | `$OPENCLAW_ROOT`, `$REPO_ROOT`, `~` |
| Local-only reference with no repo anchor | Filename only — strip the entire parent path tree |
| Runnable shell example | Variable substitution (`"$OPENCLAW_ROOT/orama-system"`) |

**Workspace-level operator docs:** `$OPENCLAW_ROOT/references/` holds
OpenClaw-side runbooks and migration drafts **outside** any git repo
(sibling to `orama-system` under the OpenClaw parent). Use
`$OPENCLAW_ROOT/references/<filename>` — never the literal path
`OpenClaw/references/`.

Rule of thumb when writing a runnable example or recovery command in any
`*.md`, script, or comment — substitute the root with a variable:

```bash
# WRONG — a literal /Users/<login>/…/claude/OpenClaw/orama-system leaks the
#         developer name + directory layout and fails CI.
# ALSO WRONG — <name> still exposes the Downloads/SKILLS.md/ultrathink subtree
# RIGHT — portable, passes hygiene:
git clone <url> "$OPENCLAW_ROOT/orama-system"
../Cross-Repo-Memory-Seed.md          # relative from the referencing file
```

Abbreviated placeholders like `/Users/.../foo` are fine (the segment after
`/Users/` must start with a letter to match). The script and its own test
are the only allowlisted files (they must name the pattern to test it).
**Run `python3 scripts/review/repo_hygiene.py .` before committing docs
that contain shell commands** — it is the same check CI runs. (Learned
2026-06-02: the #1802 incident write-ups themselves leaked workstation
paths and red-CI'd `main`. Reinforced 2026-06-22 PR #123: even placeholder
forms and Windows env vars expose subdirectory trees.)

**The real CLI accepts only an optional repository-path argument** — `python3
scripts/review/repo_hygiene.py [repo]`, defaulting to `.`. There are no
`--scan`, `--report`, or category-filter flags; confirmed directly against
the script's own `argparse` definition. A preserved historical document in
this repo's `docs/v2/references/` illustrates a hypothetical
`src/tools/repo_hygiene.py --scan "$SNAP" --report categories` invocation as
part of a larger sanitization procedure — that block is pseudocode
describing an intended future interface, not the current executable command
above, and that document is kept byte-for-byte unmodified as historical
input (its provenance is SHA-256-pinned) rather than corrected in place.
This note is the correction; the source document is not.

**Prevention (catch it before history, not after).** The pre-commit hook
(`.githooks/pre-commit`, activated by `bash scripts/git/install-local-hooks.sh`)
runs the full `repo_hygiene.py` — the *same* check as CI — so a leaked
path or token is blocked at commit time and never enters history. That
makes the
[`git-history-surgery`](../../bin/orama-system/skills/git-history-surgery/SKILL.md)
scrub a last resort (only if something already landed before the hook was
installed), not the routine. Install the hooks once per clone; CI is the
backstop, the hook is the gate.

---

## GitHub Actions Permissions

Workflow permissions must be minimal and explicit.

- Release jobs need `contents: write`.
- PR automation needs `pull-requests: write`.
- Read-only CI should use default read behavior or an explicit read-only block.
- Avoid broad top-level write permissions.

---

## Windows batch file line endings (CRLF)

Windows `.cmd` and `.bat` files **MUST** use CRLF (`\r\n`) line endings.
A file with LF-only (`\n`) endings will silently fail or produce garbled output
because `cmd.exe` tokenises on `\r\n`.

**Git attributes — declare CRLF explicitly** in `.gitattributes`:

```gitattributes
*.cmd  text  eol=crlf
*.bat  text  eol=crlf
```

Without this, `core.autocrlf` may strip `\r` silently on checkout, breaking
files that work on the author's machine.

**Writing `.cmd` files from Python** — always open in binary mode and join with `\r\n`:

```python
lines = ["@echo off", "rem my script", "exit /b 0"]
with open("my.cmd", "wb") as f:
    f.write("\r\n".join(lines).encode("utf-8"))
```

**Verification:**

```bash
xxd my.cmd | grep -c "0d 0a"   # should equal line count
xxd my.cmd | grep -c "0d$"     # 0 = no stray bare CR
```

*Root cause discovered in PR #108 (`gstack-brain-sync.cmd` was LF-only, silently
broke cmd.exe shell dispatch on Windows).*

---

## Cursor Cloud commit attribution

Cloud agents may inject `Co-authored-by` trailers via managed git hooks. **`CURSOR_AGENT=0` is not supported.**

Run on VM boot (all three repos):

```bash
bash scripts/git/apply-attribution-guard-all-repos.sh
```

See [12. Cursor Cloud — commit attribution guards](12-cursor-cloud-commit-attribution.md).

**PR body updates:** append-only workflow — skill
[`cursor-pr-body`](../../bin/orama-system/skills/cursor-pr-body/SKILL.md),
rule `.cursor/rules/append-only-pr-body.mdc`, script
`scripts/cursor/append-pr-body.sh`. See wiki §12 for the full workflow.

---

## Related

- [Git Safety Guardrails](../recovery/2026-04-24-003-git-safety-guardrails.md)
- [Multi-Agent Collaboration](06-multi-agent-collab.md)
- [Commit Salvage Matrix](../recovery/2026-04-24-002-commit-salvage-matrix.md)
- **Concurrent-commit contention (`.git/index.lock`, "nothing to commit"
  after a stolen `add`):** operational retry-loop guidance lives in
  [`bin/orama-system/skills/shell-hygiene/SKILL.md`](../../bin/orama-system/skills/shell-hygiene/SKILL.md)
  § 6 — this doc covers identity/branching conventions, that skill covers
  execution mechanics.
- **Multiple open PRs conflicting with each other (not just with
  `main`):** GitHub only checks each PR against current `main`, never
  against a sibling PR that might land first — see
  [`../../SECURITY.md`](../../SECURITY.md) § "Case study: append-only
  shared-file conflicts across independent PRs (2026-07-12)" for the
  `git merge-tree --write-tree --merge-base="$BASE"` simulation technique
  (set `BASE` to the shared merge-base SHA first) and the union-merge
  resolution used for `Perpetua-Tools` PRs #205/#206/#208.

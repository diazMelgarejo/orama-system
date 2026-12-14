# Bash 3.2 portability for `scripts/git/` hooks

> Applies to all git skills (`git-history-surgery`, `using-git-worktrees`,
> `icloud-escape-move`) and TDD commit enforcement (`oramasys-method` → `tdd-gate.md`).

## Root cause

macOS ships **bash 3.2** as `/bin/bash`. It does **not** include `mapfile` / `readarray`
(bash 4+). Hook scripts invoked from `.githooks/` run under that shell unless the
user explicitly uses a newer bash.

## `check_tdd_commit.sh` fix (2026-06-27)

`scripts/git/check_tdd_commit.sh` originally used `mapfile` to read staged paths.
On macOS that failed with `mapfile: command not found` (exit 127).

**Fix:** replace `mapfile` with a bash 3.2–safe loop:

```bash
staged=()
while IFS= read -r line; do
  staged+=("$line")
done < <(git diff --cached --name-only --diff-filter=ACMRT 2>/dev/null || true)
```

Regression coverage: `tests/test_check_tdd_commit.py`.

## Authoring rule for new `scripts/git/*.sh`

- Prefer `while IFS= read -r` over `mapfile` / `readarray`.
- Avoid associative arrays (`declare -A`) unless the script pins `#!/usr/bin/env bash`
  and documents a minimum version, or uses `#!/bin/sh` POSIX patterns.
- Run `bash -n scripts/git/<script>.sh` and pytest hook tests before commit.
- Install hooks once per clone: `bash scripts/git/install-local-hooks.sh`
  (wires `commit-msg` → `check_tdd_commit.sh` for the web TDD gate).

## Enforced at commit time (2026-12-09)

`scripts/git/check_bash32_compat.py` (orama-system canonical, byte-synced to
Perpetua-Tools) enforces this card on shell scripts (`*.sh`, `*.bash`, `.githooks/*`, or a
`bash`/`sh` shebang). It is forward-only: a finding needs a *logical line* (backslash
continuations joined) that contains at least one line the change adds, so legacy
statements are never re-checked, a pure `git mv` adds nothing, and an added `-A seen=()`
continuation under an old `declare \` is judged together with it. It runs from:

| Entry point | Mode |
| --- | --- |
| orama-system `.githooks/pre-commit` | `--staged` |
| Perpetua-Tools `.githooks/pre-commit` (`run_gates.sh bash32`) | `--staged` |
| `scripts/git/commit-clean.sh` (both repos, before `commit-tree`) | `--staged` |
| CI on pull requests (both repos) | `--range <base> HEAD` |

`--staged --base REV` compares the index with REV instead of HEAD; `commit-clean.sh` passes
the recorded branch tip so the scan and the commit share one parent. A bad REV exits 1.

How it reads a change (lossless and lexical, no diff body is interpreted):

- Paths and blob ids come from `git diff --raw -z -M` (staged, or `<base>...HEAD`), so
  spaces, tabs, quotes and `diff.noprefix` / `diff.mnemonicPrefix` cannot break it. Only
  regular files (modes 100644/100755) are scanned; symlinks and submodules are skipped,
  a symlink replaced by a script (type change) is scanned. The whole blob is read with
  `git cat-file blob`.
- Added line numbers come only from the `@@` hunk headers of `git diff -U0 --text`
  of the entry's own preimage and postimage blobs, so a rename is judged against its own
  source and never borrows another path's hunks. A file Git classes as binary (a NUL byte)
  is still checked; it is never skipped silently.
- Single-quoted and `$'..'` strings, comments and quoted-delimiter heredoc bodies
  (`<<'EOF'`) are ignored; double quotes count only for their expansions (`"${v,,}"` is
  refused, `'${v,,}'` is not). An unquoted heredoc body keeps only its `${..}`, `$(..)` and
  backtick parts, lexed like code (also across lines, with physical line numbers), so
  `$(printf '%s' '${v,,}')` passes and a multiline `$( mapfile ... )` is refused.
- `<<<` is one here-string operator, not a heredoc. A backslash-newline joins words
  (`map\` + `file` is `mapfile`). `bash32: ok` counts only inside a real comment.
- Command words are recognised at line start, after `; & | && || ( {`, `$(`, a backtick,
  and after `if elif while until then do else ! time`, so `if mapfile ...`,
  `if ! mapfile ...` and `! mapfile ...` are refused.
- For `declare` / `local` / `typeset`, every option word up to `--` or the first
  non-option word is inspected: `-A` or `-n` anywhere (`declare -r -A x`) is refused,
  `-a` is allowed.
- Every git call checks its exit status; any failure exits 1 with a message on stderr.

Refused on an added logical line:

| Construct | Portable form |
| --- | --- |
| `${v,,}` `${v^^}` `${v,}` `${v^}` (also `${1,,}`, `${@^^}`) | `tr '[:upper:]' '[:lower:]'`, `grep -qi` |
| `${v@Q}` and other `@` transformations | `printf '%q'` |
| `declare -A` / `local -n` (associative arrays, namerefs) | parallel indexed arrays, `eval`-free lookups |
| `mapfile` / `readarray` | `while IFS= read -r line; do a+=("$line"); done` |
| `&>>`, `\|&` | `>>file 2>&1`, `2>&1 \|` |
| `${a[-1]}` | `${a[${#a[@]}-1]}` |
| `shopt -s globstar` / `lastpipe`, `wait -n`, `coproc` (command position only) | explicit loops, `wait "$pid"` |
| case fallthrough `;&`, `;;&` | `;;` with a repeated or shared command |

A logical line that must stay bash 4 (Linux-only tooling) carries `# bash32: ok (<reason>)`.

Out of static scope, so covered by running scripts under native `/bin/bash` 3.2 in tests:

- an empty array expanded as `"${a[@]}"` under `set -u` is "unbound" in bash 3.2. Write
  `${a[@]+"${a[@]}"}` or guard with `if ((${#a[@]})); then`;
- several heredocs on one line, arithmetic and array-subscript contexts, `eval`, sourcing
  generated files, and indirect `declare`;
- a bash-4 expansion error inside a test script can also end the run with status 0, so
  assert the script's final summary line, not only its exit code (see
  `tests/test_commit_clean_bash32.py`).

## Cross-references

| Topic | Location |
| --- | --- |
| TDD commit gate policy | `docs/TDD.md`, `oramasys-method/references/tdd-gate.md` |
| Evidence report | `docs/testing/2026-06-26-vite-frontend-tdd-gate.tdd.md` |
| Hook installer | `scripts/git/install-local-hooks.sh` |
| Enforcing gate | `scripts/git/check_bash32_compat.py` (tests: `tests/test_check_bash32_compat.py`) |
| Shell traps in agent commands | `bin/orama-system/skills/shell-hygiene/SKILL.md` (`bash4-in-zsh` hook rule) |
| Git hygiene wiki | `docs/wiki/08-git-hygiene-and-branching.md` |

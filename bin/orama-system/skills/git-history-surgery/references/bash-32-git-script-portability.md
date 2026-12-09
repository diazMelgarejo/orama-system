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
Perpetua-Tools) enforces this card. It checks only the lines a commit adds to shell
scripts (`*.sh`, `*.bash`, `.githooks/*`, or a `bash`/`sh` shebang), so existing lines
are never re-checked. It runs from:

| Entry point | Mode |
| --- | --- |
| orama-system `.githooks/pre-commit` | `--staged` |
| Perpetua-Tools `.githooks/pre-commit` (`run_gates.sh bash32`) | `--staged` |
| `scripts/git/commit-clean.sh` (both repos, before `commit-tree`) | `--staged` |
| CI on pull requests (both repos) | `--range <base> HEAD` |

Refused on an added line:

| Construct | Portable form |
| --- | --- |
| `${v,,}` `${v^^}` `${v,}` `${v^}` (also `${1,,}`, `${@^^}`) | `tr '[:upper:]' '[:lower:]'`, `grep -qi` |
| `${v@Q}` and other `@` transformations | `printf '%q'` |
| `declare -A` / `local -n` (associative arrays, namerefs) | parallel indexed arrays, `eval`-free lookups |
| `mapfile` / `readarray` | `while IFS= read -r line; do a+=("$line"); done` |
| `&>>`, `\|&` | `>>file 2>&1`, `2>&1 \|` |
| `${a[-1]}` | `${a[${#a[@]}-1]}` |
| `shopt -s globstar` / `lastpipe`, `wait -n`, `coproc` | explicit loops, `wait "$pid"` |

A line that must stay bash 4 (Linux-only tooling) carries `# bash32: ok (<reason>)`.

Not checkable per line, so covered by running the script under `/bin/bash` in tests:
an empty array expanded as `"${a[@]}"` under `set -u` is "unbound" in bash 3.2. Write
`${a[@]+"${a[@]}"}` or guard with `if ((${#a[@]})); then`. A bash-4 expansion error
inside a test script can also end the run with status 0, so assert the script's final
summary line, not only its exit code (see `tests/test_commit_clean_bash32.py`).

## Cross-references

| Topic | Location |
| --- | --- |
| TDD commit gate policy | `docs/TDD.md`, `oramasys-method/references/tdd-gate.md` |
| Evidence report | `docs/testing/2026-06-26-vite-frontend-tdd-gate.tdd.md` |
| Hook installer | `scripts/git/install-local-hooks.sh` |
| Enforcing gate | `scripts/git/check_bash32_compat.py` (tests: `tests/test_check_bash32_compat.py`) |
| Shell traps in agent commands | `bin/orama-system/skills/shell-hygiene/SKILL.md` (`bash4-in-zsh` hook rule) |
| Git hygiene wiki | `docs/wiki/08-git-hygiene-and-branching.md` |

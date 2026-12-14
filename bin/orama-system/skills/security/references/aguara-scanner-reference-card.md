# Aguara agent-surface scan — reference card

Use this card when the `aguara (agent-surface)` CI job fails, or before adding code or prose under
a scan root. The PR #540 incident on 2026-12-12 is the worked example.

Following the security skill's prime invariant, this card names trigger **categories**. It never
spells the strings that trigger them, because quoting them in a scanned file would recreate the
finding it describes.

## What CI runs

- Script: `scripts/ci/run_agent_security_scans.sh aguara`. The scan roots are `bin/agents` and
  `bin/orama-system/skills`. Nothing outside those two trees is scanned.
- Binary: built by the script's `scan_aguara()` from the pinned `AGUARA_REF` commit, `2ad546a9…`,
  which is module `v0.27.0`. The script owns the build command; this card does not repeat it. The
  binary is cached under `aguara-Linux-<ref>`. `aguara --version` prints only `dev`, so the commit
  and the cache key identify the build.
- Skills root: `scan <root> --ci --baseline config/agent-security/aguara-skills.baseline.json
  --disable-rule TOXIC_CROSS_002`. The agents root uses `aguara-agents.baseline.json`, and its
  accepted findings are justified in `aguara-agents.baseline.md`.

## How to read the summary line

| Term | Meaning |
| --- | --- |
| `new` | Not in the baseline. This does not fail the job by itself. |
| `gating` | In the gate set (new plus non-baselineable). This does not fail the job by itself. |
| `non-baselineable` | Redacted, so it can never be baselined. "Always reported" does not mean fatal. |
| Exit status | `--ci` means `--fail-on high`. Only a gate-set finding at **High or Critical** fails the job. |

The passing run on 2026-12-12 showed `158 new · 160 gating (incl. 2 non-baselineable)` because
every one of those findings was Low or Medium. The one-line message that marks a failure is
`Error: findings exceed severity threshold`.

## TOXIC_002: private data read with code execution

- **Scope:** the whole file, matched as plain regex over raw text. Strings, comments, docstrings and
  a detection rule's own test examples all count.
- **It fires when one file contains both:**
  - a **private-read signal**: a read, open, load or display verb within about 30 characters of a
    credential-store word or path (SSH keys, cloud credentials, env files, keyrings), or a system
    password-file path; and
  - a **code-execution signal**: a direct call of the `exec` or `eval` builtin (the name followed
    by an opening parenthesis), a subprocess or child-process call, an `os` system or popen call,
    or the shell-true flag.
- **Not code execution:** importlib, `exec_module`, `runpy`, a plain `import`, or the compile builtin
  on its own.
- **Reported line:** the line of the private-read match, not the line of the call. In #540 the
  report named line 312, an old negative example in the hook's secret-file rule. The trigger was a
  new loader call on line 43.
- **Sensitive:** it is never baselineable and it is High, so one occurrence always fails `--ci`.

## Diagnose in this order

1. **Diff the logs.** Compare the failing job's skills-scan section with the last passing run, line
   by line. Counts, rule total and the cache key show at once whether the scanner changed. On
   2026-12-12 they had not, despite a report claiming an "unpinned upstream release".
2. **Rebuild the pinned binary.** Use a scratch `GOBIN`/`GOPATH`. Record its sha256 and run the
   exact CI arguments on copies of both trees, keeping symlinks (`cp -a`). Expect the CI counts
   exactly. A copy that dereferences symlinks scans hundreds of extra files.
3. **Diff findings by rule, file and line,** using `--format json`. Find the finding at High or
   above. Usually there is exactly one.
4. **Read the rule source** in the Go module cache (`internal/engine/toxicflow/`,
   `internal/baseline/`, `cmd/aguara/commands/scan.go`). Do not infer the rule from its title.
5. **Probe on copies.** Remove each signal in turn and rescan, so the fix rests on observed rule
   behaviour.

## Fix choices, best first

1. **Remove the real hazard.** Replace a dynamic source `exec` with importlib and a source-only
   loader. See
   [`../../shell-hygiene/references/source-only-sibling-loading-reference-card.md`](../../shell-hygiene/references/source-only-sibling-loading-reference-card.md).
2. **Move data out of the executing file,** if the execution must stay. Detection examples can live
   in a data module, but scan the whole root again, because findings follow the text.
3. **Never** silence the finding with a baseline (impossible for sensitive rules), a global
   `--disable-rule`, a scanner re-pin or a wholesale baseline refresh.

## Before pushing anything under a scan root

- Build the pinned binary once per session. Scan a clean export of the commit being pushed, never
  the working tree, which can hold untracked `__pycache__` files.
  - Resolve the pushed ref to a commit id first (`git rev-parse --verify "<pushed-ref>^{commit}"`),
    then extract `git archive <id> <root> config/agent-security | tar -x -C <scan-directory>`
    into an empty scan directory.
    The matching baseline files must come from that same commit, not the checkout.
  - `HEAD` names the checked-out branch, so it is right only when the push is of `HEAD`. Pushing
    branch B while A is checked out must export B.
  - Export and scan one id per updated ref. A deletion has nothing to scan.
  - Scan again if the ref is amended or rebased after the scan.
- Exit 0 is necessary but not enough: new or edited files must add **zero** findings. Compare the
  `new` count with the base, and list any finding in a changed file.
- A document must not mention what it must not mention. Prose under a scan root is scanned like
  code. A spelled-out install command, a quoted trigger pattern or an example credential path is a
  finding. Describe the category and point to the file that owns the exact text.

Related: [`../SKILL.md`](../SKILL.md) (prime invariant) and the pre-push checks in
[`../../../references/ci-parity-prepush-reference-card.md`](../../../references/ci-parity-prepush-reference-card.md).

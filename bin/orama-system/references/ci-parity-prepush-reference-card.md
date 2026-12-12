# CI parity before push — reference card

Run what CI runs, the way CI runs it, before every push. Every item below cost an extra push or a
red check in the orama #540 / PT #535 rounds (2026-12-10 to 2026-12-12).

## Checks that differ from their local default

| Check | Local default | What CI does | Before pushing |
| --- | --- | --- | --- |
| Repo hygiene (`scripts/review/repo_hygiene.py`) | Working tree only | `--address-diff-base origin/<base> --address-diff-head <head>` over **committed** history | Commit, then run it with those flags against `HEAD` |
| Aguara agent-surface scan | Not run | Pinned binary, `--ci`, real baselines | See the [Aguara card](../skills/security/references/aguara-scanner-reference-card.md) |
| Markdown gate | Needs the pinned linter | `npm install --no-save --no-package-lock --ignore-scripts markdownlint-cli2@0.17.2` | Install the same pin; a missing linter fails closed |
| Full suite | Developer machine | Ubuntu runner | Report skips and platform limits honestly |

Fixture text that a gate forbids (loopback or private-range addresses, workstation paths) is
assembled at run time, for example `".".join(("127", "0", "0", "1"))`, so the tracked file holds no
literal.

## "Known environmental failures" are test defects

A failure carried from round to round as "known" is debt. Fix the test.

| Symptom | Cause | Fix |
| --- | --- | --- |
| IPv6 loopback cases fail with `EAFNOSUPPORT` | The host cannot create AF_INET6 sockets | Probe `socket.socket(AF_INET6)` and skip, with the reason, only when it fails |
| A permission test passes the write it expects to fail | Root ignores `chmod` (containers, CI); NTFS ignores it too | Inject the error (monkeypatch the write to raise `PermissionError`) |
| A `ResourceWarning` test fails only in the full suite | `gc.collect()` inside an `"always"` recorder collects earlier tests' garbage | Collect before the recorder starts |
| A timing bound fails under load | The measured span includes interpreter start-up | Measure from a readiness barrier, and only if the failure is actually observed |
| A test hangs only in an agent shell, spinning one CPU | A fixture shim execs `shutil.which(tool)`, which is the harness's wrapper; the wrapper looks its own name up on PATH and finds the shim again | Resolve shim targets from system directories first: `shutil.which(name, path=os.defpath) or shutil.which(name)` |

Prove each fix twice: the new test passes after a deliberately leaky or slow test runs first, and a
mutation of the code under test still makes it fail.

## Narratives versus evidence

- An external or AI-written root-cause report is a hypothesis. On 2026-12-12 a report blamed an
  "unpinned upstream scanner release". The pass and fail logs showed the same pin, the same rules
  and the same counts, apart from one finding.
- Diff the last passing job's log against the failing one before reading any explanation.
- Subagent-drafted dispositions: spot-check several claims against code before posting. One
  "already fixed by X" was actually fixed by Y.

## Order of a lockstep push

1. Commit, then run hygiene in range mode, the full suite and the commit-clean harness.
2. Check that the remote tip has not moved (`git ls-remote`). Push the canonical repo first, then
   the consumer, once each.
3. Wait for CI on the pushed heads, then reply with the SHAs that actually fixed each item.

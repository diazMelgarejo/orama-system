# PR 540: native Bash 3.2 evidence for the AlphaClaw realign replay

CodeRabbit asked, before merge, for the AlphaClaw no-replay case to be run under a native
Bash 3.2 `/bin/bash`, because the earlier suite totals did not name the Bash version.

## Run

- Code commit tested: `91d433a9c617b936de05834f142de7ea2045c870`; this file is
  committed after it.
- Host: macOS 27.2.1, arm64, where `/bin/bash` is the system Bash 3.2.
- Python 3.13.18. Run at 2026-12-12T07:22:17Z.

```text
$ /bin/bash --version
GNU bash, version 3.2.57(1)-release (arm64-apple-darwin26)
$ python3 -m pytest -q tests/test_legacy_bash32_scripts.py -k realign
....                                                                     [100%]
4 passed, 18 deselected in 2.64s
```

With `-v -rs`, every selected test ran and none was skipped:

```text
test_every_line_is_bash32_compatible[scripts/git/alphaclaw-realign-contrib-branches.sh] PASSED
test_realign_has_no_unguarded_array_expansion PASSED
test_realign_replay_empty_and_non_empty_under_nounset[/bin/bash-0] PASSED
test_realign_replay_empty_and_non_empty_under_nounset[/bin/bash-2] PASSED
```

## What the cases cover

- `/bin/bash-0` is the no-replay path: the contrib branch has no commits to replay, so the replay
  list is empty under `set -u`. Bash 3.2 aborts on an unguarded empty-array expansion there; the
  test asserts exit 0, no "unbound variable" on stderr, the aligned message, and that the contrib
  branch ends zero commits ahead of integration.
- `/bin/bash-2` replays two contrib commits with the same assertions, ending two commits ahead.
- The two static tests check every line of the script for Bash 3.2 syntax and for unguarded array
  expansions.

The same four tests also passed at `cdfc7ccd`, the head CodeRabbit last commented on.

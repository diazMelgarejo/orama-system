# macOS and BSD tool quirks

One table of the macOS and BSD differences that have broken agent commands, scripts or tests in this
workspace. The ones a hook can catch before the command runs are enforced by `shell-gotchas.py` (see
the hook table in [`../SKILL.md`](../SKILL.md)); the rest are listed here with the portable fix.

Measured on macOS 27.2 (`sw_vers -productVersion`), `/bin/bash` 3.2.57, BSD grep 2.6.0-FreeBSD.

## Not caught by a hook

| Tool | What goes wrong | Do instead |
| --- | --- | --- |
| `grep` in the agent shell | Claude Code's shell snapshot defines `grep` as a function that runs ugrep. In ugrep a `$` inside the pattern is an end anchor even mid-pattern, so `grep -q 'x "$SNAP"' f` never matches. `/usr/bin/grep` (BSD, what scripts get) reads that `$` literally, so a one-liner and a script disagree on the same pattern. | Use `grep -F` for literal text, or escape it as `\$`. Check which grep runs with `type -a grep` (PT lesson `lesson_ce3189a19f5c`). |
| `rsync` | `/usr/bin/rsync` is openrsync (protocol 29). Its `--itemize-changes` codes are 9 characters (`YXcstpogu`), not GNU rsync's 11, so a parser that demands 11 sees no drift at all. | Accept both widths; the `c`, `s`, `t` and `p` flags sit at the same offsets in both. Test with a stub that prints the 9-character form (PT lesson `lesson_38a2b360d284`). |
| `sha256sum` | Not in `/usr/bin`. macOS 27 has `/sbin/sha256sum`; older releases have none. `shasum -a 256` is always there. | `command -v sha256sum` first, else `shasum -a 256`, else refuse. Never compare against an empty digest (PT lesson `lesson_a1bc9d7a456f`). |
| Tool paths | `gzip` is `/usr/bin/gzip`, not `/bin/gzip`; other tools differ between Linux and macOS too. Test shims that hardcode a Linux path fail on macOS. | Resolve each tool on the host (`command -v`, `shutil.which`) and fail with the tool's name when it is missing. |
| `$TMPDIR` | `/var/folders/...` is reached through the `/var` to `/private/var` symlink, so a logical path and the physical path Git reports differ. | Compare physical paths: `cd "$d" && pwd -P`, or `os.path.realpath` (PT lesson `lesson_8a566373c83a`). |
| `/bin/bash` | Version 3.2.57: no `mapfile`, `${v,,}`, `declare -A`; an empty `"${arr[@]}"` under `set -u` is an unbound variable. | Bash 3.2 syntax, `${arr[@]+"${arr[@]}"}`, and `check_bash32_compat.py` in the commit gate. |
| `flock` | The GNU `flock(1)` command is not installed. | `mkdir`-based or Python `fcntl` locking (PT lesson `lesson_a10088cab4ae`). |
| `openssl` | `/usr/bin/openssl` is LibreSSL: it rejects `-no-CAstore` and ignores `SSL_CERT_DIR`. | Pass `-CAfile` explicitly (PT lesson `lesson_c2479ee93f5c`). |
| `find` | GNU-only flags (`-printf`, `-regextype`) are unknown; a swallowed error looks like an empty result. | Python `os.walk`/`pathlib`; never treat an empty inventory as proof (PT lesson `lesson_4894c94af395`). |
| Node tools | A fresh worktree has no `node_modules`; CI installs pinned tools before the tests. | Install the pinned version into the worktree with `npm install --no-save --prefix <worktree> markdownlint-cli2@0.17.2`; never without `--prefix`. |

## rsync: GNU rsync 3.x versus macOS openrsync

`/usr/bin/rsync` reports `openrsync: protocol version 29` and `rsync version 2.6.9 compatible`.
Each option below was run against it (`rsync -n <option> a/ b/`).

| Area | GNU rsync 3.x | macOS openrsync |
| --- | --- | --- |
| `--itemize-changes` | 11 characters, `YXcstpoguax` | 9 characters, `YXcstpogu`; shared flags in the same order; `*deleting` lines identical |
| ACLs and xattrs (`-A`, `-X`) | supported | rejected: extended attributes and ACLs are not copied (use `ditto` when they matter) |
| `--mkpath` | creates missing destination parents | rejected: `mkdir -p` the destination first |
| `--chown=U:G` | supported | rejected: `--chmod` works; `chown` afterwards |
| `--info=progress2` | whole-transfer progress | rejected: `--progress` works |
| `--iconv`, `--zc`, `--protect-args` | supported | rejected (`-z` works; quote remote paths yourself) |
| Protocol | 31 or 32 | 29: newer protocol features are not negotiated, even with GNU rsync on the far end |

Accepted by both: `-a`, `--checksum`, `--delete` and `--delete-excluded` (with `-r`/`-a`), `--exclude`,
`--include`, `--exclude-from`, `--files-from`, `--progress`, `--partial`, `--inplace`, `--append`,
`--backup`, `--link-dest`, `-z`, `-H`, `-8`, `--remove-source-files`, `--size-only`,
`--ignore-existing`, `--max-size`, `--out-format`, `--log-file`, `--stats`, `--no-motd`. A script that
needs GNU behaviour should feature-check (`rsync --version`) rather than assume either one.

## Caught by a hook (deny or warn)

`cat -A`, `grep -P`, `sed -i` without a suffix, `sed` `\b`, `date -d` and `%N`, `stat -c`,
`find -printf`, backslashes in `echo`, and the bash 4 syntax typed into zsh. Each row, with its fix,
is in the hook table of [`../SKILL.md`](../SKILL.md).

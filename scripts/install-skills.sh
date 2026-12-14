#!/usr/bin/env bash
# install-skills.sh — keep the user-global Claude skills on the canonical source.
#
# Usage: install-skills.sh [--check]
#
# Source of truth: the CANONICAL REF, not the working tree. By default that is
# origin/main (override with ORAMA_SKILLS_REF, e.g. origin/release). The checkout
# running this script is often parked on an unrelated feature branch, so copying
# its working tree made ~/.claude/skills go stale or even regress.
#
# ONE RESOLVED COMMIT: the ref is resolved exactly once to a commit OID
# (`git rev-parse --verify "<ref>^{commit}"`). That OID is used for the path
# probes, for `git archive` into a temp dir, and for the stamp, so a ref that
# moves mid-run can never make the archive and the stamp name different commits.
# The display ref is kept only as metadata in the stamp ("<ref> <oid>").
# HEAD is never substituted for a requested ref.
#
# Install mode refreshes the ref with a bounded fetch of that one branch (skip
# with ORAMA_SKILLS_NO_FETCH=1; a fetch failure warns and uses the last fetched
# ref). --check NEVER fetches and never updates any Git ref or FETCH_HEAD.
#
# Unresolvable ref:
#   - ORAMA_SKILLS_REF set explicitly: error (exit 2), nothing is installed.
#   - default ref (origin/main) in install mode: falls back to the working tree
#     and says UNPINNED (stderr and the final line). start.sh depends on this for
#     exported tarballs / checkouts without a remote. No stamp is written.
#   - default ref in --check mode: error (exit 2), because an unpinned tree is
#     not canonical proof. ORAMA_SKILLS_ALLOW_UNPINNED=1 opts in; the output is
#     then labelled UNPINNED.
#
# Copy + auto-resync model (decided 2026-06-10): the global skills under
# ~/.claude/skills are real-dir COPIES, not symlinks. This keeps them available
# even when the (volatile) orama-system checkout briefly vanishes. start.sh runs
# this (install mode) every session start so the copies stay current.
#
# Additive by design: rsync WITHOUT --delete, so destination-only content (e.g. a
# locally-installed sub-skill not tracked here) is preserved and is NOT drift.
#
# Comparison is tri-state: clean / drift / error. rsync output AND exit status
# are captured first; a non-zero exit is an error even with empty output. Only on
# success is the itemized output parsed: new/changed/type-changed entries, size or
# checksum changes, and permission (incl. executable-bit) changes are drift;
# directory/symlink timestamp-only noise is ignored. A failed comparison never
# installs, never rewrites a stamp and never prints "unchanged".
#
# Idempotent: each skill prints "unchanged" or "synced"; a rerun with no upstream
# change touches no file. The stamp $HOME/.claude/skills/<name>/.canonical-source
# is one line, "<ref> <oid>", written only when it changes.
#
# Exit codes:
#   install mode: 0 ok (also the documented skip when HOME is unset or rsync is
#                 missing: start.sh must never fail), 2 any error.
#   --check:      0 clean, 1 drift ("DRIFT: <name>" per skill), 2 error
#                 (comparison failed, unresolvable ref, HOME unset, rsync
#                 missing). A setup skip is NOT a qualification, so it is 2.
#   either mode:  2 for an unknown argument.
#
# Callers: start.sh (install mode, `|| true`, relies on the 0-exit skip and the
# UNPINNED working-tree fallback). No caller currently consumes --check; CI or
# release gates that do must treat only exit 0 as qualified.
#
# Environment: ORAMA_SKILLS_REF (default origin/main), ORAMA_SKILLS_NO_FETCH=1,
# ORAMA_SKILLS_ALLOW_UNPINNED=1 (--check only).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SKILLS_HOME="${HOME:-}/.claude/skills"
REF="${ORAMA_SKILLS_REF:-origin/main}"
REF_EXPLICIT=0
[ -n "${ORAMA_SKILLS_REF:-}" ] && REF_EXPLICIT=1
STAMP_NAME=".canonical-source"
CHECK_MODE=0

for arg in "$@"; do
  case "$arg" in
    --check) CHECK_MODE=1 ;;
    *) echo "[install-skills] unknown argument: $arg" >&2; exit 2 ;;
  esac
done

# Documented setup skips: harmless for install mode (exit 0), but never a
# successful qualification for --check (exit 2).
SKIP_RC=0
[ "$CHECK_MODE" = "1" ] && SKIP_RC=2
if [ -z "${HOME:-}" ]; then
  echo "[install-skills] HOME unset — skipping" >&2
  exit "$SKIP_RC"
fi
if ! command -v rsync >/dev/null 2>&1; then
  echo "[install-skills] rsync not found — skipping" >&2
  exit "$SKIP_RC"
fi

# repo source dir  ->  global skill name
# Keep this list in sync with the canonical skill homes in the repo.
#
# Collision guard: scripts/check-skill-namespace-collision.sh is the single
# source of truth for this (also used by skillify's own naming intake — see
# bin/orama-system/skills/skillify/references/modular-skill-authoring.md's
# Clobber Guard section). It exists because a global name below that also
# happens to be an external suite's skill name (gstack ships ~30 of its own
# directly under $SKILLS_HOME/<name>/) would silently overwrite that file on
# sync — this happened for "skillify" on 2026-07-22 (recovered from gstack's
# own source copy; full incident record: bin/orama-system/skills/skillify/
# references/dogfood-upgrade-log.md). That's why the entry below is
# "oramasys-skillify", not "skillify". Do not hand-roll a parallel check
# here or anywhere else — extend the shared script instead.
COLLISION_CHECK="$SCRIPT_DIR/check-skill-namespace-collision.sh"

SRC_PATHS=(
  "bin/orama-system"
  "bin/orama-system/skills/oramasys-method"
  "bin/orama-system/skills/skillify"
  ".claude/skills/agent-methodology"
)

SRC_ROOT=""        # directory the sync reads from (archive tmpdir or working tree)
STAMP_LINE=""      # "<ref> <oid>", empty in working-tree fallback mode
SOURCE_LABEL=""    # human label for output
WORKDIR=""
DRIFT=0
CHECKED_SOURCES=0
ERRORS=0

cleanup() {
  if [ -n "$WORKDIR" ]; then rm -rf "$WORKDIR"; fi
}
trap cleanup EXIT
WORKDIR="$(mktemp -d)"

# Bounded fetch of the ref's branch from origin; warn (never fail) on error.
# Install mode only: --check must not touch refs or FETCH_HEAD.
refresh_ref() {
  [ "$CHECK_MODE" = "1" ] && return 0
  [ "${ORAMA_SKILLS_NO_FETCH:-0}" = "1" ] && return 0
  case "$REF" in origin/*) ;; *) return 0 ;; esac
  git -C "$REPO_ROOT" remote get-url origin >/dev/null 2>&1 || return 0
  if ! git -C "$REPO_ROOT" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 \
      fetch -q origin "${REF#origin/}" 2>/dev/null; then
    echo "[install-skills] fetch of $REF failed — using last fetched ref" >&2
  fi
  return 0
}

# Resolve SRC_ROOT/STAMP_LINE: archive of the ONE resolved OID, else a labelled
# unpinned working-tree fallback. Returns 2 when no source can be used.
prepare_source() {
  local oid path existing=()
  refresh_ref
  if oid="$(git -C "$REPO_ROOT" rev-parse --verify -q "$REF^{commit}" 2>/dev/null)"; then
    for path in "${SRC_PATHS[@]}"; do
      if git -C "$REPO_ROOT" cat-file -e "$oid:$path" 2>/dev/null; then
        existing=(${existing[@]+"${existing[@]}"} "$path")
      fi
    done
    mkdir -p "$WORKDIR/src" || return 2
    if [ "${#existing[@]}" -gt 0 ]; then
      # Explicit status check: under `if ! prepare_source`, `set -e` is off inside this
      # function, so a failed archive|tar pipeline must not fall through to return 0.
      if ! git -C "$REPO_ROOT" archive "$oid" -- "${existing[@]}" | tar -xp -C "$WORKDIR/src"; then
        echo "[install-skills] ERROR: failed to extract archive for $oid" >&2
        return 2
      fi
    fi
    SRC_ROOT="$WORKDIR/src"
    STAMP_LINE="$REF $oid"
    SOURCE_LABEL="$REF $oid"
    return 0
  fi
  if [ "$REF_EXPLICIT" = "1" ]; then
    echo "[install-skills] ERROR: requested ref '$REF' not found — refusing to substitute another source" >&2
    return 2
  fi
  if [ "$CHECK_MODE" = "1" ] && [ "${ORAMA_SKILLS_ALLOW_UNPINNED:-0}" != "1" ]; then
    echo "[install-skills] ERROR: ref '$REF' not found; an unpinned working tree is not canonical proof (set ORAMA_SKILLS_ALLOW_UNPINNED=1 to compare anyway)" >&2
    return 2
  fi
  echo "[install-skills] ref '$REF' not found — falling back to the UNPINNED working tree at $REPO_ROOT" >&2
  SRC_ROOT="$REPO_ROOT"
  STAMP_LINE=""
  SOURCE_LABEL="UNPINNED working tree"
  [ "$CHECK_MODE" = "1" ] && echo "UNPINNED: comparing against the working tree, not a canonical ref"
  return 0
}

# Tri-state comparison of one source dir against one destination dir.
#   return 0 = drift, 1 = clean, 2 = comparison error.
# rsync stdout+exit status are captured BEFORE any parsing; a non-zero exit is
# an error even with empty output. Itemize format is YXcstpoguax: Y in <>ch is a
# new/changed/type-changed entry; Y=. is attribute-only, counted when the
# checksum, size or permission (incl. exec bit) flag is set. Timestamp-only
# noise on directories/symlinks is ignored. No --delete: dest-only is not drift.
has_changes() {
  local src="$1" dst="$2" out rc=0
  [ -d "$dst" ] || return 0
  out="$(rsync -a --checksum --dry-run --itemize-changes --exclude="$STAMP_NAME" "$src/" "$dst/" 2>"$WORKDIR/rsync.err")" || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "[install-skills] ERROR: rsync comparison failed (exit $rc) for $dst: $(head -c 300 "$WORKDIR/rsync.err" | tr '\n' ' ')" >&2
    return 2
  fi
  # Spelled-out character classes (no {N}): older mawk (e.g. 1.3.4 20200120) does not
  # treat interval expressions as a match for itemize-changes lines.
  # Two itemize widths: GNU rsync prints 11 characters (YXcstpoguax), macOS openrsync
  # 9 (YXcstpogu). The flags read below (c, s, p) sit at the same offsets in both.
  if printf '%s\n' "$out" | awk '
      /^[<>ch.][fdLDS][.+?a-zA-Z0-9][.+?a-zA-Z0-9][.+?a-zA-Z0-9][.+?a-zA-Z0-9][.+?a-zA-Z0-9][.+?a-zA-Z0-9][.+?a-zA-Z0-9]([.+?a-zA-Z0-9][.+?a-zA-Z0-9])? / {
        y = substr($0, 1, 1); f = substr($0, 3, 9)
        if (y != ".") { d = 1 }
        else if (substr(f, 1, 1) != "." || substr(f, 2, 1) != "." || substr(f, 4, 1) != ".") { d = 1 }
      }
      END { exit d ? 0 : 1 }'; then
    return 0
  fi
  return 1
}

# Write the "<ref> <sha>" stamp only when it differs from what is recorded.
# An unpinned install clears any existing stamp so it cannot mislabel the new content.
write_stamp() {
  local stamp="$1/$STAMP_NAME"
  if [ -z "$STAMP_LINE" ]; then
    if [ "$CHECK_MODE" != "1" ] && [ -e "$stamp" ]; then
      rm -f -- "$stamp"
    fi
    return 0
  fi
  if [ "$(cat "$stamp" 2>/dev/null || true)" != "$STAMP_LINE" ]; then
    printf '%s\n' "$STAMP_LINE" > "$stamp"
  fi
}

# Sync (or, with --check, compare) one repo path into one global skill name.
sync_one() {
  local src="$1" name="$2" dst cmp=0 refusal
  dst="$SKILLS_HOME/$name"
  if [ ! -d "$SRC_ROOT/$src" ]; then
    echo "[install-skills] source missing, skipping: $src" >&2
    return 0
  fi
  if [ "$CHECK_MODE" = "1" ]; then
    CHECKED_SOURCES=$((CHECKED_SOURCES + 1))
    has_changes "$SRC_ROOT/$src" "$dst" || cmp=$?
    case "$cmp" in
      0) echo "DRIFT: $name"; DRIFT=1 ;;
      1) ;;
      *) ERRORS=1 ;;
    esac
    return 0
  fi
  if [ -x "$COLLISION_CHECK" ] && ! "$COLLISION_CHECK" "$name" >/dev/null 2>&1; then
    refusal="$("$COLLISION_CHECK" "$name" 2>&1 >/dev/null || true)"
    echo "[install-skills] REFUSING to sync '$name': $refusal" >&2
    ERRORS=1
    return 0
  fi
  has_changes "$SRC_ROOT/$src" "$dst" || cmp=$?
  case "$cmp" in
    0)
      mkdir -p "$dst"
      if rsync -a --checksum --exclude="$STAMP_NAME" "$SRC_ROOT/$src/" "$dst/"; then
        write_stamp "$dst"
        echo "[install-skills] synced $name <- $src"
      else
        echo "[install-skills] ERROR: rsync install failed for $name — stamp not written" >&2
        ERRORS=1
      fi
      ;;
    1)
      write_stamp "$dst"
      echo "[install-skills] unchanged $name"
      ;;
    *)
      # comparison error: no install, no stamp, no "unchanged"
      ERRORS=1
      ;;
  esac
  return 0
}

if ! prepare_source; then exit 2; fi
[ "$CHECK_MODE" = "1" ] || mkdir -p "$SKILLS_HOME"

sync_one "bin/orama-system"                       "orama-system"
sync_one "bin/orama-system/skills/oramasys-method" "oramasys-method"
sync_one "bin/orama-system/skills/skillify"        "oramasys-skillify"
sync_one ".claude/skills/agent-methodology"        "agent-methodology"

if [ "$CHECK_MODE" = "1" ]; then
  if [ "$CHECKED_SOURCES" -eq 0 ]; then
    echo "[install-skills] ERROR: no source directories available to check ($SOURCE_LABEL)" >&2
    exit 2
  fi
  if [ "$ERRORS" -ne 0 ]; then
    echo "[install-skills] check: comparison error — result is NOT clean" >&2
    exit 2
  fi
  exit "$DRIFT"
fi

if [ "$ERRORS" -ne 0 ]; then
  echo "[install-skills] finished WITH ERRORS (source: $SOURCE_LABEL) — global skills may be stale" >&2
  exit 2
fi

# Drop files that were renamed in-repo (rsync without --delete can't remove them).
# The 5-stage methodology reference was renamed ultrathink-5-stages.md ->
# oramasys-5-stages.md; clear the stale copy so global matches the repo.
# Guarded: only when the canonical source no longer ships it (origin/main may still
# carry the old name, and removing it then would make every run resync).
if [ ! -e "$SRC_ROOT/bin/orama-system/references/ultrathink-5-stages.md" ]; then
  rm -f "$SKILLS_HOME/orama-system/references/ultrathink-5-stages.md" 2>/dev/null || true
fi

echo "[install-skills] done (source: $SOURCE_LABEL; global skills current)"

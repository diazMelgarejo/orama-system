#!/usr/bin/env bash
# install-skills.sh — keep the user-global Claude skills on the canonical source.
#
# Usage: install-skills.sh [--check]
#
# Source of truth: the CANONICAL REF, not the working tree. By default that is
# origin/main (override with ORAMA_SKILLS_REF, e.g. origin/release). The checkout
# running this script is often parked on an unrelated feature branch, so copying
# its working tree made ~/.claude/skills go stale or even regress. Instead the
# script refreshes the ref with a bounded fetch of that one branch (skip with
# ORAMA_SKILLS_NO_FETCH=1; on fetch failure it warns and uses the last fetched
# ref), materializes the mapped paths with `git archive <ref>` into a temp dir,
# and syncs from there. If the ref does not exist at all (no remote, e.g. an
# exported tarball) it falls back to the working tree and says so on stderr.
#
# Copy + auto-resync model (decided 2026-06-10): the global skills under
# ~/.claude/skills are real-dir COPIES, not symlinks. This keeps them available
# even when the (volatile) orama-system checkout briefly vanishes — the last good
# copy persists. start.sh runs this every session start so the copies stay current.
#
# Additive by design: rsync WITHOUT --delete, so any global-only content (e.g. a
# locally-installed sub-skill not tracked here) is preserved.
#
# Idempotent: rsync --checksum; each skill prints "unchanged" or "synced", and a
# rerun with no upstream change touches no file. The source commit is recorded in
# $HOME/.claude/skills/<name>/.canonical-source as one line, "<ref> <sha>", written
# only when it changes (not written in working-tree fallback mode).
#
# --check: read-only. Prints "DRIFT: <name>" for each skill whose installed files
# differ from the canonical tree (the stamp file is ignored) and exits 1; exits 0
# when everything is in sync.
#
# Environment: ORAMA_SKILLS_REF (default origin/main), ORAMA_SKILLS_NO_FETCH=1.
# No-op (exit 0) if HOME or rsync is unavailable.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SKILLS_HOME="${HOME:-}/.claude/skills"
REF="${ORAMA_SKILLS_REF:-origin/main}"
STAMP_NAME=".canonical-source"
CHECK_MODE=0

for arg in "$@"; do
  case "$arg" in
    --check) CHECK_MODE=1 ;;
    *) echo "[install-skills] unknown argument: $arg" >&2; exit 2 ;;
  esac
done

if [ -z "${HOME:-}" ]; then
  echo "[install-skills] HOME unset — skipping" >&2
  exit 0
fi
if ! command -v rsync >/dev/null 2>&1; then
  echo "[install-skills] rsync not found — skipping" >&2
  exit 0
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
STAMP_LINE=""      # "<ref> <sha>", empty in working-tree fallback mode
TMPDIR_ARCHIVE=""
DRIFT=0

cleanup() {
  if [ -n "$TMPDIR_ARCHIVE" ]; then rm -rf "$TMPDIR_ARCHIVE"; fi
}
trap cleanup EXIT

# Bounded fetch of the ref's branch from origin; warn (never fail) on error.
refresh_ref() {
  [ "${ORAMA_SKILLS_NO_FETCH:-0}" = "1" ] && return 0
  case "$REF" in origin/*) ;; *) return 0 ;; esac
  git -C "$REPO_ROOT" remote get-url origin >/dev/null 2>&1 || return 0
  if ! git -C "$REPO_ROOT" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 \
      fetch -q origin "${REF#origin/}" 2>/dev/null; then
    echo "[install-skills] fetch of $REF failed — using last fetched ref" >&2
  fi
  return 0
}

# Resolve SRC_ROOT/STAMP_LINE: archive of $REF, else the working tree with a warning.
prepare_source() {
  local sha path existing=()
  refresh_ref
  if sha="$(git -C "$REPO_ROOT" rev-parse --verify -q "$REF^{commit}" 2>/dev/null)"; then
    for path in "${SRC_PATHS[@]}"; do
      if git -C "$REPO_ROOT" cat-file -e "$REF:$path" 2>/dev/null; then
        existing=(${existing[@]+"${existing[@]}"} "$path")
      fi
    done
    TMPDIR_ARCHIVE="$(mktemp -d)"
    if [ "${#existing[@]}" -gt 0 ]; then
      git -C "$REPO_ROOT" archive "$REF" -- "${existing[@]}" | tar -x -C "$TMPDIR_ARCHIVE"
    fi
    SRC_ROOT="$TMPDIR_ARCHIVE"
    STAMP_LINE="$REF $sha"
    return 0
  fi
  echo "[install-skills] ref '$REF' not found — falling back to the working tree at $REPO_ROOT" >&2
  SRC_ROOT="$REPO_ROOT"
  STAMP_LINE=""
}

# True (exit 0) when rsync would add or change any file; directory-time-only noise is ignored.
has_changes() {
  local src="$1" dst="$2" out
  [ -d "$dst" ] || return 0
  out="$(rsync -a --checksum --dry-run --itemize-changes --exclude="$STAMP_NAME" "$src/" "$dst/" | grep -E '^[<>ch*]' || true)"
  [ -n "$out" ]
}

# Write the "<ref> <sha>" stamp only when it differs from what is recorded.
write_stamp() {
  local stamp="$1/$STAMP_NAME"
  [ -n "$STAMP_LINE" ] || return 0
  if [ "$(cat "$stamp" 2>/dev/null || true)" != "$STAMP_LINE" ]; then
    printf '%s\n' "$STAMP_LINE" > "$stamp"
  fi
}

# Sync (or, with --check, compare) one repo path into one global skill name.
sync_one() {
  local src="$1" name="$2" dst
  dst="$SKILLS_HOME/$name"
  if [ ! -d "$SRC_ROOT/$src" ]; then
    echo "[install-skills] source missing, skipping: $src" >&2
    return 0
  fi
  if [ "$CHECK_MODE" = "1" ]; then
    if has_changes "$SRC_ROOT/$src" "$dst"; then
      echo "DRIFT: $name"
      DRIFT=1
    fi
    return 0
  fi
  if [ -x "$COLLISION_CHECK" ] && ! "$COLLISION_CHECK" "$name" >/dev/null 2>&1; then
    echo "[install-skills] REFUSING to sync '$name': $("$COLLISION_CHECK" "$name" 2>&1 >/dev/null)" >&2
    return 1
  fi
  if has_changes "$SRC_ROOT/$src" "$dst"; then
    mkdir -p "$dst"
    rsync -a --checksum --exclude="$STAMP_NAME" "$SRC_ROOT/$src/" "$dst/"
    write_stamp "$dst"
    echo "[install-skills] synced $name <- $src"
  else
    write_stamp "$dst"
    echo "[install-skills] unchanged $name"
  fi
}

prepare_source
[ "$CHECK_MODE" = "1" ] || mkdir -p "$SKILLS_HOME"

sync_one "bin/orama-system"                       "orama-system"
sync_one "bin/orama-system/skills/oramasys-method" "oramasys-method"
sync_one "bin/orama-system/skills/skillify"        "oramasys-skillify"
sync_one ".claude/skills/agent-methodology"        "agent-methodology"

if [ "$CHECK_MODE" = "1" ]; then
  exit "$DRIFT"
fi

# Drop files that were renamed in-repo (rsync without --delete can't remove them).
# The 5-stage methodology reference was renamed ultrathink-5-stages.md ->
# oramasys-5-stages.md; clear the stale copy so global matches the repo.
# Guarded: only when the canonical source no longer ships it (origin/main may still
# carry the old name, and removing it then would make every run resync).
if [ ! -e "$SRC_ROOT/bin/orama-system/references/ultrathink-5-stages.md" ]; then
  rm -f "$SKILLS_HOME/orama-system/references/ultrathink-5-stages.md" 2>/dev/null || true
fi

echo "[install-skills] done (source: ${STAMP_LINE:-working tree}; global skills current)"

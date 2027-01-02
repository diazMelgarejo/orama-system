#!/usr/bin/env bash
# sync-cursor-mcp.sh — Idempotent Cursor MCP stack for orama-system
#
# Merges bin/orama-system/config/cursor-mcp.stack.json into:
#   - orama-system/.cursor/mcp.json (project — auto-loaded when workspace is repo root)
#   - ~/.cursor/mcp.json (optional --also-user — adds code-review-graph only)
#
# Cursor merges user + project MCP. The project file carries the full stack
# (CRG + ai-cli-mcp). --also-user merges only code-review-graph into the global
# config so OpenClaw-parent workspaces get CRG without duplicating ai-cli-mcp.
#
# Profiles (security fix 6 — least privilege):
#   readonly (default): code-review-graph only — no ai-cli-mcp subprocess workers
#   elevated: full stack (CRG + ai-cli-mcp)
#   ORAMA_MCP_ENABLE_AI_CLI=1 forces elevated; ORAMA_MCP_PROFILE overrides default
#
# Platform: patches CRG_OPENAI_BASE_URL at sync — macOS/Linux :11434, Windows :1234
#
# Usage:
#   bash bin/orama-system/scripts/sync-cursor-mcp.sh [--profile readonly|elevated] [--also-user] [--include-gemini] [--dry-run]
#   bash bin/orama-system/scripts/sync-cursor-mcp.sh --generate [--dry-run]
#   bash bin/orama-system/scripts/sync-cursor-mcp.sh --check
#
# Source of truth: bin/orama-system/config/mcp-servers.source.json lists each server
# once, with the tracked files that include it. --generate rewrites the files that
# differ from it. --check writes nothing and exits 1 on drift (2 on a bad source).
# Both compare JSON meaning, so layout and key order are not drift.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/openclaw-env.sh
source "$SCRIPT_DIR/lib/openclaw-env.sh"

STACK_ELEVATED="$SCRIPT_DIR/../config/cursor-mcp.stack.json"
STACK_READONLY="$SCRIPT_DIR/../config/cursor-mcp.stack.readonly.json"
SOURCE_JSON="$SCRIPT_DIR/../config/mcp-servers.source.json"
SOURCE_MODE=""
SYNC_ONLY_ARG=""
MCP_PROFILE="${ORAMA_MCP_PROFILE:-readonly}"
ALSO_USER=false
INCLUDE_GEMINI=false
DRY_RUN=false
next_is_profile=false

for arg in "$@"; do
  case "$arg" in
    --profile|--also-user|--include-gemini) SYNC_ONLY_ARG="$arg" ;;
  esac
  if $next_is_profile; then
    MCP_PROFILE="$arg"
    next_is_profile=false
    continue
  fi
  case "$arg" in
    --profile)
      next_is_profile=true
      ;;
    --also-user) ALSO_USER=true ;;
    --include-gemini) INCLUDE_GEMINI=true ;;
    --dry-run) DRY_RUN=true ;;
    --check|--generate)
      if [ -n "$SOURCE_MODE" ] && [ "$SOURCE_MODE" != "${arg#--}" ]; then
        echo "Error: --check and --generate cannot be combined" >&2
        exit 2
      fi
      SOURCE_MODE="${arg#--}"
      ;;
    -h|--help)
      sed -n '2,27p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown arg: $arg (see --help)" >&2
      exit 2
      ;;
  esac
done

if $next_is_profile; then
  echo "Error: --profile requires readonly or elevated" >&2
  exit 2
fi

case "$MCP_PROFILE" in
  readonly|elevated) ;;
  *)
    echo "Error: invalid ORAMA_MCP_PROFILE / --profile: $MCP_PROFILE (use readonly or elevated)" >&2
    exit 2
    ;;
esac

if [ "${ORAMA_MCP_ENABLE_AI_CLI:-}" = "1" ]; then
  MCP_PROFILE="elevated"
fi

STACK_JSON="$STACK_READONLY"
if [ "$MCP_PROFILE" = "elevated" ]; then
  STACK_JSON="$STACK_ELEVATED"
fi

_log() { printf '[sync-cursor-mcp] %s\n' "$*"; }
_run() { $DRY_RUN && _log "[dry-run] $*" || eval "$@"; }

_require_jq() {
  command -v jq >/dev/null 2>&1 || {
    echo "Error: jq required (brew install jq)" >&2
    exit 1
  }
}

_build_stack_json() {
  local tmp="$1"
  local pybin crg_base
  pybin="$(_crg_python_bin)" || pybin=""
  crg_base="$(_crg_openai_base_url)"
  cp "$STACK_JSON" "$tmp"
  jq --arg base "$crg_base" '
    .mcpServers["code-review-graph"].env.CRG_OPENAI_BASE_URL = $base
  ' "$tmp" > "${tmp}.base" && mv "${tmp}.base" "$tmp"
  if [ -n "$pybin" ]; then
    jq --arg py "$pybin" '
      .mcpServers["code-review-graph"].env.PYTHON = $py
    ' "$tmp" > "${tmp}.py" && mv "${tmp}.py" "$tmp"
  fi
  if $INCLUDE_GEMINI; then
    jq '.mcpServers["gemini-cli"] = {
      "command": "npx",
      "args": ["-y", "gemini-mcp-tool@latest"]
    }' "$tmp" > "${tmp}.gemini" && mv "${tmp}.gemini" "$tmp"
  fi
}

# Merge stack servers into target; preserve unrelated servers already in target.
_merge_into() {
  local target="$1"
  local stack="$2"
  mkdir -p "$(dirname "$target")"
  if [ -f "$target" ]; then
    jq -s '
      .[0] as $t | .[1] as $s |
      $t * { mcpServers: (($t.mcpServers // {}) * ($s.mcpServers // {})) }
    ' "$target" "$stack"
  else
    cat "$stack"
  fi
}

_sync_file() {
  local target="$1"
  local label="$2"
  local stack_tmp
  stack_tmp="$(mktemp)"
  _build_stack_json "$stack_tmp"
  if $DRY_RUN; then
    _log "would write $label → $target"
    jq -r '.mcpServers | keys[]' "$stack_tmp" | sed 's/^/  server: /'
    rm -f "$stack_tmp"
    return 0
  fi
  _merge_into "$target" "$stack_tmp" > "${target}.sync-cursor.tmp"
  jq empty "${target}.sync-cursor.tmp"
  mv "${target}.sync-cursor.tmp" "$target"
  rm -f "$stack_tmp"
  _log "✓ $label → $target"
  jq -r '.mcpServers | keys[]' "$target" | sed 's/^/    /'
}

# What the source says one tracked file should hold. tr: jq on Windows emits CRLF.
_render_file() {
  jq --arg f "$1" '
    { mcpServers: (reduce (.servers | to_entries[]) as $s ({};
        if ($s.value.files | index($f))
        then .[$s.key] = ($s.value.definition * ($s.value.overrides[$f] // {}))
        else . end)) }
  ' "$SOURCE_JSON" | tr -d '\r'
}

# --check / --generate over the files the source lists, in this checkout.
_from_source() {
  local root rel target files want want_sorted have_sorted drift=0
  root="$(cd "$SCRIPT_DIR/../../.." && pwd)"
  [ -d "$root/bin/orama-system/config" ] || { echo "Error: --$SOURCE_MODE needs an orama-system checkout" >&2; exit 2; }
  jq -e '.files as $all | (.files | length > 0) and ([.servers[]
      | (.files - $all | length == 0)
        and ((((.overrides // {}) | keys) - .files) | length == 0)] | all)' \
    "$SOURCE_JSON" >/dev/null || { echo "Error: invalid MCP source: $SOURCE_JSON" >&2; exit 2; }
  files="$(jq -r '.files[]' "$SOURCE_JSON" | tr -d '\r')"
  while IFS= read -r rel; do
    target="$root/$rel"
    want="$(_render_file "$rel")"
    want_sorted="$(printf '%s\n' "$want" | jq -S . | tr -d '\r')"
    have_sorted=""
    if [ -f "$target" ]; then
      have_sorted="$(jq -S . "$target" 2>/dev/null | tr -d '\r')" || have_sorted=""
    fi
    [ "$have_sorted" = "$want_sorted" ] && continue
    drift=1
    if [ "$SOURCE_MODE" = "check" ]; then
      echo "drift: $rel"
    elif $DRY_RUN; then
      _log "[dry-run] would write $rel"
    else
      mkdir -p "$(dirname "$target")"
      printf '%s\n' "$want" > "${target}.sync-cursor.tmp"
      mv "${target}.sync-cursor.tmp" "$target"
      _log "✓ generated $rel"
    fi
  done <<EOF
$files
EOF
  if [ "$SOURCE_MODE" = "check" ]; then
    if [ "$drift" -ne 0 ]; then
      echo "Edit $SOURCE_JSON, then run this script with --generate." >&2
      exit 1
    fi
    _log "✓ MCP config files match the source"
  fi
}

_require_jq
if [ -n "$SOURCE_MODE" ]; then
  if [ -n "$SYNC_ONLY_ARG" ]; then
    echo "Error: $SYNC_ONLY_ARG does not apply to --$SOURCE_MODE" >&2
    exit 2
  fi
  _from_source
  exit 0
fi
[ -f "$STACK_JSON" ] || { echo "Missing stack: $STACK_JSON" >&2; exit 1; }

ORAMA_ROOT="$(orama_git_root)" || { echo "Not in orama-system repo (set ORAMA_REPO_ROOT)" >&2; exit 1; }
PROJECT_MCP="$ORAMA_ROOT/.cursor/mcp.json"

_log "Profile: $MCP_PROFILE"
_log "Stack: $STACK_JSON"
_log "CRG base URL: $(_crg_openai_base_url)"
_log "Project MCP: $PROJECT_MCP"
_sync_file "$PROJECT_MCP" "project"

if $ALSO_USER; then
  USER_MCP="${HOME}/.cursor/mcp.json"
  _log "User MCP (CRG only): $USER_MCP"
  crg_only="$(mktemp)"
  stack_tmp="$(mktemp)"
  _build_stack_json "$stack_tmp"
  jq '{ mcpServers: { "code-review-graph": .mcpServers["code-review-graph"] } }' "$stack_tmp" > "$crg_only"
  if $DRY_RUN; then
    _log "would merge code-review-graph into user → $USER_MCP"
  else
    _merge_into "$USER_MCP" "$crg_only" > "${USER_MCP}.sync-cursor.tmp"
    jq empty "${USER_MCP}.sync-cursor.tmp"
    mv "${USER_MCP}.sync-cursor.tmp" "$USER_MCP"
    _log "✓ user (CRG only) → $USER_MCP"
  fi
  rm -f "$stack_tmp" "$crg_only"
else
  _log "Tip: pass --also-user to add code-review-graph to ~/.cursor/mcp.json (OpenClaw parent workspace)."
fi

_log "Done. Restart Cursor or reload MCP servers in Settings → MCP."

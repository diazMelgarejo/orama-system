#!/usr/bin/env bash
# Probe the Cline CLI: presence, version, and configured providers.
# Sourced by bind_cline_backend.sh; also runnable standalone.

set -euo pipefail

# Print $1 escaped for the inside of a JSON string (no jq: it is optional here; Bash 3.2 safe).
json_escape() {
  local LC_ALL=C s="$1" out="" c i
  for ((i = 0; i < ${#s}; i++)); do
    c="${s:i:1}"
    case "$c" in
      '"' | '\') out="$out\\$c" ;;
      [[:cntrl:]]) printf -v c '\\u%04x' "'$c"; out="$out$c" ;;
      *) out="$out$c" ;;
    esac
  done
  printf '%s' "$out"
}

cline_bin=""
if [[ -n "${CLINE_BIN:-}" ]]; then  # as exec_cline.sh: a configured CLINE_BIN is never replaced
  if command -v "$CLINE_BIN" >/dev/null 2>&1; then
    cline_bin="$(command -v "$CLINE_BIN")"
  fi
elif command -v cline >/dev/null 2>&1; then
  cline_bin="$(command -v cline)"
elif [[ -n "${LOCALAPPDATA:-}" && -x "$LOCALAPPDATA/Cline/cline-cli.exe" ]]; then
  cline_bin="$LOCALAPPDATA/Cline/cline-cli.exe"  # Windows desktop app
fi

if [[ -z "$cline_bin" ]]; then
  echo '{"present":false}'
  exit 0
fi

version="$("$cline_bin" version 2>/dev/null || echo 'unknown')"
providers_file="$HOME/.cline/data/settings/providers.json"
last_provider=""
if [[ -f "$providers_file" ]]; then
  last_provider="$(jq -r '.lastUsedProvider // ""' "$providers_file" 2>/dev/null || echo '')"
fi

printf '{"present":true,"bin":"%s","version":"%s","lastUsedProvider":"%s"}\n' \
  "$(json_escape "$cline_bin")" "$(json_escape "$version")" "$(json_escape "$last_provider")"

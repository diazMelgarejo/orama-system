#!/usr/bin/env bash
# Sourced, not run.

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

#!/usr/bin/env bash
# Probe the Cline CLI: presence, version, and configured providers.
# Sourced by bind_cline_backend.sh; also runnable standalone.

set -euo pipefail

LIB_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../../../../scripts/lib/json_escape.sh
source "$LIB_DIR/../../../../scripts/lib/json_escape.sh"
# shellcheck source=../../../../scripts/lib/find_cline.sh
source "$LIB_DIR/../../../../scripts/lib/find_cline.sh"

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

#!/usr/bin/env bash
# Sourced, not run. Sets cline_bin to the Cline CLI to use, or "" when there is none.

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

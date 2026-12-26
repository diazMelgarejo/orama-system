#!/usr/bin/env bash
# Safe non-interactive Cline one-shot exec wrapper.
# Usage: exec_cline.sh "task prompt" [--cwd <dir>] [--thinking <level>] [--provider <id>] [--model <id>] [--timeout <s>] [--plan]

set -euo pipefail

PROMPT=""
CWD=""
THINKING="medium"
PROVIDER="cline-pass"
MODEL=""
TIMEOUT="600"
PLAN=false
EXTRA=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --cwd) CWD="${2:-}"; shift 2 ;;
    --thinking) THINKING="${2:-}"; shift 2 ;;
    --provider) PROVIDER="${2:-}"; shift 2 ;;
    --model) MODEL="${2:-}"; shift 2 ;;
    --timeout) TIMEOUT="${2:-}"; shift 2 ;;
    --plan) PLAN=true; shift ;;
    --) shift; EXTRA+=("$@"); break ;;
    -*) echo "Unknown flag: $1" >&2; exit 2 ;;
    *) PROMPT="$1"; shift ;;
  esac
done

[[ -z "$PROMPT" ]] && { echo "Usage: exec_cline.sh \"<prompt>\" [--cwd <dir>] [--thinking <level>] [--provider <id>] [--model <id>] [--timeout <s>] [--plan]" >&2; exit 2; }
cline_bin="${CLINE_BIN:-cline}"  # a configured CLINE_BIN is never replaced by another Cline
if ! command -v "$cline_bin" >/dev/null 2>&1; then
  [[ -z "${CLINE_BIN:-}" ]] || { echo "CLINE_BIN does not name an executable" >&2; exit 1; }
  cline_bin="${LOCALAPPDATA:-}/Cline/cline-cli.exe"  # Windows desktop app, never on PATH
  [[ -n "${LOCALAPPDATA:-}" && -x "$cline_bin" ]] || { echo "cline CLI not found on PATH" >&2; exit 1; }
fi

[[ -z "$MODEL" && "$PROVIDER" == "cline-pass" ]] && MODEL="cline-pass/glm-5.3-flash"
cmd=("$cline_bin" "$PROMPT" --json --auto-approve true --thinking "$THINKING" -P "$PROVIDER")
[[ -n "$MODEL" ]] && cmd+=(-m "$MODEL")
cmd+=(--timeout "$TIMEOUT" --retries 3)
[[ -n "$CWD" ]] && cmd+=(-c "$CWD")
[[ "$PLAN" == true ]] && cmd+=(--plan)
[[ ${#EXTRA[@]} -gt 0 ]] && cmd+=("${EXTRA[@]}")

exec "${cmd[@]}"

#!/usr/bin/env bash
# setup-openrouter.sh — Idempotent OpenRouter fallback setup for OpenClaw
#
# Usage: bash setup-openrouter.sh
#        bash setup-openrouter.sh --status
#
# Stores OpenRouter API key securely and wires it into the fallback chain.
# No secrets committed to git; all runtime sourced from ~/.openclaw/.env.openrouter

set -euo pipefail

log() { printf '[openrouter-setup] %s\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

# Directories
SECRETS_DIR="$HOME/.openclaw/secrets"
ENV_FILE="$HOME/.openclaw/.env.openrouter"
LEGACY_ENV_FILE="$HOME/.openclaw/openclaw-openrouter-env"
LOG_DIR="$HOME/.openclaw/logs"
OPENROUTER_ENDPOINT="https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL="${OPENROUTER_MODEL:-openai/gpt-4o}"

# Offline, only --status runs: setup sends a test request to OpenRouter.
if [ "${ORAMASYS_OFFLINE:-}" = "1" ] && [ "${1:-}" != "--status" ]; then
  echo "ORAMASYS_OFFLINE=1: OpenRouter is a cloud service; setup not run." >&2
  exit 1
fi

# Create directories
mkdir -p "$SECRETS_DIR" "$LOG_DIR"

# Migrate legacy env filename (pre-.env.openrouter docs/scripts)
if [ ! -f "$ENV_FILE" ] && [ -f "$LEGACY_ENV_FILE" ]; then
  log "Migrating legacy env file $LEGACY_ENV_FILE -> $ENV_FILE"
  mv "$LEGACY_ENV_FILE" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi

# Status check
if [ "${1:-}" = "--status" ]; then
  log "OpenRouter configuration status:"
  if [ -f "$SECRETS_DIR/openrouter-api-key" ]; then
    log "  API key: STORED"
  else
    log "  API key: NOT STORED"
  fi

  if [ -f "$ENV_FILE" ]; then
    endpoint=$(grep OPENROUTER_ENDPOINT "$ENV_FILE" 2>/dev/null | cut -d= -f2)
    log "  Endpoint: $endpoint"
  else
    log "  Environment file: NOT FOUND"
  fi

  if [ -f "$SECRETS_DIR/openrouter-api-key" ] && [ -f "$ENV_FILE" ]; then
    log "  Status: ✅ READY"
  else
    log "  Status: ⚠️  INCOMPLETE"
  fi
  exit 0
fi

# Interactive setup
log "🔐 OpenRouter Fallback Setup"
log ""

# Prompt for API key
if [ -f "$SECRETS_DIR/openrouter-api-key" ]; then
  log "Existing API key found"
  read -p "Replace it? (y/n) [n]: " -r replace
  if [ "${replace:-n}" != "y" ]; then
    log "Keeping existing key"
    API_KEY=$(cat "$SECRETS_DIR/openrouter-api-key")
  else
    read -sp "Enter your OpenRouter API key (sk-or-v1-...): " API_KEY
    echo ""
  fi
else
  read -sp "Enter your OpenRouter API key (sk-or-v1-...): " API_KEY
  echo ""
fi

if [ -z "$API_KEY" ]; then
  log "ERROR: API key is required"
  exit 1
fi

# Validate format (basic check)
if ! [[ "$API_KEY" =~ ^sk-or-v1- ]]; then
  log "WARNING: API key doesn't start with 'sk-or-v1-' (OpenRouter format)"
  log "Proceeding anyway; test will catch if invalid"
fi

# Store API key securely (mode 600 = owner read/write only)
log "Storing API key to $SECRETS_DIR/openrouter-api-key (mode 600)..."
echo "$API_KEY" > "$SECRETS_DIR/openrouter-api-key.tmp"
chmod 600 "$SECRETS_DIR/openrouter-api-key.tmp"
mv "$SECRETS_DIR/openrouter-api-key.tmp" "$SECRETS_DIR/openrouter-api-key"
log "✓ API key stored securely"

# Create environment file
log "Creating $ENV_FILE..."
cat > "$ENV_FILE.tmp" <<'ENVEOF'
# OpenRouter fallback configuration
# Source this in skills/scripts that need OpenRouter
# DO NOT commit this file or the secrets it references

export OPENROUTER_API_KEY=$(cat ~/.openclaw/secrets/openrouter-api-key 2>/dev/null)
export OPENROUTER_ENDPOINT="https://openrouter.ai/api/v1/chat/completions"
export OPENROUTER_MODEL="${OPENROUTER_MODEL:-openai/gpt-4o}"
export OPENROUTER_TIMEOUT="${OPENROUTER_TIMEOUT:-120}"
export OPENROUTER_REFERER="${OPENROUTER_REFERER:-https://github.com/diazMelgarejo/OpenClaw}"
export OPENROUTER_TITLE="${OPENROUTER_TITLE:-OpenClaw}"

# Fallback chain position: 4 of 5
# 1. ClinePass (local Claude)
# 2. LM Studio (Win GPU)
# 3. Ollama (Mac local)
# 4. glm-5.3-flash (BigModel fallback)
# 5. OpenRouter (cloud fallback — THIS)
ENVEOF
chmod 600 "$ENV_FILE.tmp"
mv "$ENV_FILE.tmp" "$ENV_FILE"
log "✓ Environment file created"

# Update shell profiles (opt-in — runtime start.sh sources ~/.openclaw/.env.openrouter)
if [ "${OPENROUTER_PERSIST_SHELL_PROFILE:-0}" = "1" ]; then
  log "Updating shell profiles to source OpenRouter env on startup..."
  for profile in ~/.zshrc ~/.bashrc; do
    if [ -f "$profile" ]; then
      if grep -qE '\.env\.openrouter|openclaw-openrouter-env' "$profile" 2>/dev/null; then
        if grep -q 'openclaw-openrouter-env' "$profile" 2>/dev/null; then
          log "  $profile: updating legacy openrouter source path"
          tmp_profile="$(mktemp)"
          sed 's|~/.openclaw/openclaw-openrouter-env|~/.openclaw/.env.openrouter|g' "$profile" > "$tmp_profile"
          mv "$tmp_profile" "$profile"
        else
          log "  $profile: already configured"
        fi
      else
        log "  $profile: adding source command"
        cat >> "$profile" <<'RCEOF'

# OpenRouter fallback (added by setup-openrouter.sh)
[ -f ~/.openclaw/.env.openrouter ] && source ~/.openclaw/.env.openrouter
RCEOF
      fi
    fi
  done
else
  log "Skipping shell profile persistence (set OPENROUTER_PERSIST_SHELL_PROFILE=1 to opt in)"
fi

# Test connectivity
# Succeeds only when stdin is a completion reply with non-blank text content.
# Git for Windows ships no jq, so Python checks the reply where jq is absent.
reply_has_text() {
  if have jq; then
    jq -e '.choices[0].message.content | select(type == "string" and test("\\S"))' >/dev/null
    return
  fi
  local candidate
  for candidate in python3 python; do
    if "$candidate" -I -c 'import json' >/dev/null 2>&1; then
      "$candidate" -I -c '
import json, sys
try:
    content = json.loads(sys.stdin.buffer.read())["choices"][0]["message"]["content"]
except (ValueError, LookupError, TypeError):
    sys.exit(1)
sys.exit(0 if isinstance(content, str) and content.strip() else 1)
'
      return
    fi
  done
  log "ERROR: jq or Python is required to check the endpoint reply."
  return 1
}

log ""
log "Testing OpenRouter connectivity..."
# The model id goes into a JSON string below, so refuse anything that could leave it.
case "$OPENROUTER_MODEL" in
  *[!A-Za-z0-9._/:-]*)
    log "ERROR: OPENROUTER_MODEL holds a character a model id cannot have"
    exit 1
    ;;
esac
if ! have curl; then
  log "ERROR: curl not found; the endpoint was not checked"
  exit 1
fi
RESPONSE=$(curl -s --connect-timeout 5 --max-time 10 -X POST \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  "$OPENROUTER_ENDPOINT" \
  -d '{"model":"'"$OPENROUTER_MODEL"'","messages":[{"role":"user","content":"ping"}],"max_tokens":10}') || RESPONSE=""

if printf '%s' "$RESPONSE" | reply_has_text; then
  log "✓ Connection test PASSED"
else
  log "⚠️  Connection test FAILED or timed out"
  log "  Response: $(printf '%s' "$RESPONSE" | head -c 200)"
  log "  Verify your API key is correct (Settings → API Keys on openrouter.ai)"
  exit 1
fi

# Log setup completion
log ""
log "✅ OpenRouter Fallback Setup Complete"
log ""
log "Summary:"
log "  • API key: $SECRETS_DIR/openrouter-api-key (mode 600, not tracked)"
log "  • Environment: $ENV_FILE (auto-sourced by shells)"
log "  • Fallback position: 5 of 5 (last resort, after Ollama/LM Studio/glm-5.3-flash)"
log "  • To use: source ~/.openclaw/.env.openrouter"
log ""
log "Health check:"
log "  bash setup-openrouter.sh --status"
log ""
log "Documentation:"
log "  See bin/orama-system/skills/openrouter-fallback/SKILL.md"

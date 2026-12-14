#!/usr/bin/env bash
# Cursor Cloud VM install — idempotent sibling-repo bootstrap + venv.
# Invoked from .cursor/environment.json "install".
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

HOME="${HOME:-/home/ubuntu}"
export HOME
export REPO_ROOT
# shellcheck source=lib-normalize-cloud-paths.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-normalize-cloud-paths.sh"
# shellcheck source=lib-mirror-sync.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib-mirror-sync.sh"
normalize_cloud_openclaw_paths
export OPENCLAW_HOME="${OPENCLAW_HOME:-$HOME/openclaw-v1}"
# Cloud boot must not fail when agent worktrees have dirty guard-sync paths.
export GUARD_SYNC_ON_DIRTY="${GUARD_SYNC_ON_DIRTY:-skip}"

log() { printf '>>> [cloud-install] %s\n' "$*"; }
warn() { printf '>>> [cloud-install] WARN: %s\n' "$*" >&2; }

export_openclaw_paths() {
  export ORAMA_SYSTEM_PATH="${ORAMA_SYSTEM_PATH:-$REPO_ROOT}"
  export PERPETUA_TOOLS_PATH="${PERPETUA_TOOLS_PATH:-$OPENCLAW_HOME/Perpetua-Tools}"
  export ALPHACLAW_INSTALL_DIR="${ALPHACLAW_INSTALL_DIR:-$OPENCLAW_HOME/AlphaClaw}"
  export ALPHACLAW_CONTRIB_BRANCHES="${ALPHACLAW_CONTRIB_BRANCHES:-${ALPHACLAW_CONTRIB_BRANCH:-cursor/sync-attribution-guards-6421}}"
}

# Astral CPython 3.13.18. Mac evidence embeds SQLite 3.53.1; this linux gnu
# build embeds 3.54.1. Image python3 3.12.3 embeds 3.45.1, under the
# private-authority floor of 3.51.3, so the venv must not use it.
PYTHON_BUNDLE="3.13.18"

venv_healthy() {
  [[ -f .venv/bin/activate ]] && [[ -x .venv/bin/python ]] && .venv/bin/python -m pip --version >/dev/null 2>&1
}

python_meets_sqlite_floor() {
  "$1" -c 'import sqlite3; raise SystemExit(0 if sqlite3.sqlite_version_info >= (3, 51, 3) else 1)'
}

uv_supports_bundle() {
  local bin="$1"
  # Older uv catalogs (0.6.14) do not list 3.13.18 and do not refresh themselves.
  "$bin" python list --managed-python "${PYTHON_BUNDLE}" 2>/dev/null | grep -Fq "${PYTHON_BUNDLE}"
}

ensure_uv() {
  UV_BIN=""
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
  elif [[ -x "${HOME}/.local/bin/uv" ]]; then
    UV_BIN="${HOME}/.local/bin/uv"
  fi
  if [[ -z "$UV_BIN" ]] || ! uv_supports_bundle "$UV_BIN"; then
    # The installer is unpinned and this script does not checksum the download.
    # Privileges: the installer writes the uv binary under $HOME/.local/bin.
    UV_INSTALL_DIR="${HOME}/.local/bin"
    mkdir -p "$UV_INSTALL_DIR"
    curl -fsSL https://astral.sh/uv/install.sh | env \
      UV_INSTALL_DIR="$UV_INSTALL_DIR" \
      UV_NO_MODIFY_PATH=1 \
      sh
    UV_BIN="${UV_INSTALL_DIR}/uv"
  fi
}

ensure_venv() {
  ensure_uv
  log "installing CPython ${PYTHON_BUNDLE}"
  "$UV_BIN" python install "${PYTHON_BUNDLE}"
  local bundle_py
  # --system skips a project .venv. --managed-python alone still returns that
  # venv when its interpreter is managed, which stops the floor check before
  # a below-floor environment can be replaced.
  bundle_py="$("$UV_BIN" python find --system --managed-python "${PYTHON_BUNDLE}")"
  if ! python_meets_sqlite_floor "$bundle_py"; then
    echo "cloud-install: CPython ${PYTHON_BUNDLE} embeds SQLite below 3.51.3" >&2
    return 1
  fi
  if [[ -d .venv ]] && ! venv_healthy; then
    log "removing broken .venv"
    rm -rf .venv
  fi
  if [[ -x .venv/bin/python ]] && ! python_meets_sqlite_floor .venv/bin/python; then
    log "removing .venv: embedded SQLite is below 3.51.3"
    rm -rf .venv
  fi
  if ! venv_healthy; then
    log "creating .venv from CPython ${PYTHON_BUNDLE}"
    "$UV_BIN" venv --python "${PYTHON_BUNDLE}" --seed .venv
  fi
  if ! python_meets_sqlite_floor .venv/bin/python; then
    echo "cloud-install: .venv python embeds SQLite below 3.51.3" >&2
    return 1
  fi
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m pip install -q --upgrade pip
  install_local_search_tools
}

# The cloud image PATH includes /usr/local/bin and not $HOME/.local/bin.
# The Code-review-graph MCP server runs `uvx` from that PATH. gbrain is the
# garrytan/gbrain release binary, not a PyPI package. No database is created
# and no embedding model is loaded.
GBRAIN_VERSION="v0.60.809.0"
GBRAIN_SHA256="3bcf86c547f955bd3b38071698702a15f4842ed1dc6e74009c3442c00bcba33c"

# Links NAME into ${PUBLISH_BIN_DIR:-/usr/local/bin}. When that directory is not
# writable, the link is created with `sudo -n` (non-interactive, never prompts).
# If that fails, the hook stops with a message naming the directory. This is the
# only privilege escalation in the install hook.
publish_on_default_path() {
  local name="$1"
  local target="$2"
  local root="${PUBLISH_BIN_DIR:-/usr/local/bin}"
  local dest="${root}/${name}"
  local current="" want=""
  want="$(readlink -f "$target")"
  if [[ -e "$dest" || -L "$dest" ]]; then
    current="$(readlink -f "$dest" 2>/dev/null || true)"
    [[ "$current" == "$want" ]] && return 0
  fi
  if [[ ! -d "$root" ]]; then
    if ! mkdir -p "$root" 2>/dev/null && ! sudo -n mkdir -p "$root" 2>/dev/null; then
      echo "cloud-install: cannot create ${root} (needs write access to parent or passwordless sudo)" >&2
      return 1
    fi
  fi
  if [[ -w "$root" ]]; then
    ln -sfn "$target" "$dest"
  elif ! sudo -n ln -sfn "$target" "$dest" 2>/dev/null; then
    echo "cloud-install: ${root} is not writable and passwordless sudo is unavailable; cannot link ${name} (needs write access to ${root} or sudo -n)" >&2
    return 1
  fi
}

gbrain_is_pinned() {
  local reported
  reported="$("$1" --version 2>/dev/null | awk 'NR==1 { print $2 }')"
  [[ "$reported" == "${GBRAIN_VERSION#v}" ]]
}

install_local_search_tools() {
  local bin_dir gbrain tmp uv_dir
  uv_dir="$(dirname "$(readlink -f "$UV_BIN")")"
  bin_dir="${HOME}/.local/bin"
  mkdir -p "$bin_dir"
  gbrain="${bin_dir}/gbrain"
  if ! [[ -x "$gbrain" ]] || ! gbrain_is_pinned "$gbrain"; then
    tmp="$(mktemp)"
    if ! curl -fsSL -o "$tmp" "https://github.com/garrytan/gbrain/releases/download/${GBRAIN_VERSION}/gbrain-linux-x64" \
      || ! echo "${GBRAIN_SHA256}  ${tmp}" | sha256sum -c - >/dev/null \
      || ! install -m 755 "$tmp" "$gbrain"; then
      rm -f "$tmp"
      echo "cloud-install: gbrain ${GBRAIN_VERSION} download, checksum or install failed" >&2
      return 1
    fi
    rm -f "$tmp"
  fi
  publish_on_default_path uv "${uv_dir}/uv"
  publish_on_default_path uvx "${uv_dir}/uvx"
  publish_on_default_path gbrain "$gbrain"
  # Match the unpinned MCP command `uvx code-review-graph serve`.
  "${uv_dir}/uvx" code-review-graph --version >/dev/null
}

clone_sibling() {
  local name="$1"
  local url="$2"
  local branch="${3:-main}"
  local dest="$OPENCLAW_HOME/$name"
  if [[ -d "$dest/.git" ]]; then
    log "$name already present at $dest; syncing origin/${branch}"
    local rc=0
    mirror_sync_checkout "$dest" "$branch" || rc=$?
    case "$rc" in
      0) return 0 ;;
      "$MIRROR_SYNC_DIRTY" | "$MIRROR_SYNC_UNIQUE" | "$MIRROR_SYNC_UNKNOWN")
        # Someone worked in a checkout that was assumed to be a pure mirror. Never
        # erase it. Boot continues on the checkout as-is unless the operator asked
        # for a hard failure (same convention as GUARD_SYNC_ON_DIRTY above).
        warn "$name at $dest was NOT synced to origin/${branch} (mirror-sync status $rc:" \
          "10=uncommitted changes, 11=unpushed commits, 12=cannot verify); left untouched"
        [[ "${CLOUD_INSTALL_ON_DIVERGED_MIRROR:-skip}" == "fail" ]] && return 1
        return 0
        ;;
      *) return "$rc" ;;
    esac
  fi
  log "cloning $name (branch $branch) -> $dest"
  mkdir -p "$OPENCLAW_HOME"
  git clone --branch "$branch" --depth 1 "$url" "$dest"
}

clone_alphaclaw_fork() {
  local url="https://github.com/diazMelgarejo/AlphaClaw"
  local dest="$OPENCLAW_HOME/AlphaClaw"
  local upstream="${ALPHACLAW_UPSTREAM_BRANCH:-main}"
  if [[ -d "$dest/.git" ]]; then
    log "AlphaClaw present; align integration + contrib branches"
    bash "$REPO_ROOT/scripts/git/alphaclaw-align-all.sh"
    return 0
  fi
  log "cloning AlphaClaw (upstream $upstream) -> $dest"
  mkdir -p "$OPENCLAW_HOME"
  git clone --branch "$upstream" --depth 1 "$url" "$dest"
  bash "$REPO_ROOT/scripts/git/alphaclaw-align-all.sh"
}

log "OPENCLAW_HOME=$OPENCLAW_HOME"
ensure_venv

clone_sibling Perpetua-Tools https://github.com/diazMelgarejo/Perpetua-Tools main
clone_alphaclaw_fork
export_openclaw_paths

if [[ -f "$OPENCLAW_HOME/Perpetua-Tools/install.sh" ]]; then
  log "Perpetua-Tools install.sh (Claude Desktop MCPB build)"
  bash "$OPENCLAW_HOME/Perpetua-Tools/install.sh" --skip-desktop || warn "MCPB build skipped"
fi

log "pip install orama-system + siblings"
pip install -q -e ".[test]"
pip install -q -e "$OPENCLAW_HOME/Perpetua-Tools"
pip install -q pytest pytest-asyncio pyyaml

if [[ -f "$OPENCLAW_HOME/AlphaClaw/package.json" ]]; then
  log "npm install AlphaClaw"
  (cd "$OPENCLAW_HOME/AlphaClaw" && npm install)
fi

if ! npm list -g openclaw >/dev/null 2>&1; then
  log "npm install -g openclaw@2026.5.6"
  npm install -g openclaw@2026.5.6
fi

export_openclaw_paths
if [[ -x scripts/cursor/cloud-attribution-bootstrap.sh ]]; then
  log "cursor cloud attribution guards (unconditional)"
  bash scripts/cursor/cloud-attribution-bootstrap.sh
elif [[ -x scripts/git/apply-attribution-guard-all-repos.sh ]]; then
  log "apply git attribution guards"
  bash scripts/git/apply-attribution-guard-all-repos.sh
fi

log "complete"

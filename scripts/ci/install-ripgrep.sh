#!/usr/bin/env bash
# Install ripgrep for CI scanners that depend on `rg`.
# ubuntu-latest (e.g. Ubuntu 26.04) may not ship a ripgrep apt package yet.
set -euo pipefail

if command -v rg >/dev/null 2>&1; then
  rg --version
  exit 0
fi

if sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y ripgrep; then
  if command -v rg >/dev/null 2>&1; then
    rg --version
    exit 0
  fi
fi

VERSION=14.1.1
case "$(uname -m)" in
  x86_64 | amd64) ARCH=x86_64-unknown-linux-gnu ;;
  aarch64 | arm64) ARCH=aarch64-unknown-linux-gnu ;;
  *)
    echo "ERROR: unsupported machine architecture for ripgrep bootstrap: $(uname -m)" >&2
    exit 1
    ;;
esac

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

archive="ripgrep-${VERSION}-${ARCH}.tar.gz"
curl -fsSL "https://github.com/BurntSushi/ripgrep/releases/download/${VERSION}/${archive}" \
  | tar xz -C "$tmpdir"
sudo install -m 755 "$tmpdir/ripgrep-${VERSION}-${ARCH}/rg" /usr/local/bin/rg
rg --version
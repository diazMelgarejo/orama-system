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
# Official release asset names (no x86_64-unknown-linux-gnu tarball for 14.1.1).
# Digests from the matching *.sha256 assets on the same release tag.
case "$(uname -m)" in
  x86_64 | amd64)
    ARCH=x86_64-unknown-linux-musl
    EXPECTED_SHA256=4cf9f2741e6c465ffdb7c26f38056a59e2a2544b51f7cc128ef28337eeae4d8e
    ;;
  aarch64 | arm64)
    ARCH=aarch64-unknown-linux-gnu
    EXPECTED_SHA256=c827481c4ff4ea10c9dc7a4022c8de5db34a5737cb74484d62eb94a95841ab2f
    ;;
  *)
    echo "ERROR: unsupported machine architecture for ripgrep bootstrap: $(uname -m)" >&2
    exit 1
    ;;
esac

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

archive="ripgrep-${VERSION}-${ARCH}.tar.gz"
archive_path="$tmpdir/$archive"
curl -fsSL -o "$archive_path" \
  "https://github.com/BurntSushi/ripgrep/releases/download/${VERSION}/${archive}"
# GNU coreutils sha256sum on Linux; macOS ships only shasum. Both print "<digest>  <file>".
if command -v sha256sum >/dev/null 2>&1; then
  actual_sha256="$(sha256sum -- "$archive_path" | awk '{ print $1 }')"
elif command -v shasum >/dev/null 2>&1; then
  actual_sha256="$(shasum -a 256 -- "$archive_path" | awk '{ print $1 }')"
else
  echo "ERROR: neither sha256sum nor shasum is available to verify ${archive}" >&2
  exit 1
fi
if [ "$actual_sha256" != "$EXPECTED_SHA256" ]; then
  echo "ERROR: ripgrep archive digest mismatch for ${archive}" >&2
  echo "  expected: ${EXPECTED_SHA256}" >&2
  echo "  actual:   ${actual_sha256}" >&2
  exit 1
fi
tar xz -C "$tmpdir" -f "$archive_path"
sudo install -m 755 "$tmpdir/ripgrep-${VERSION}-${ARCH}/rg" /usr/local/bin/rg
rg --version

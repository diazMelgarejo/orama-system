"""Regression coverage for scripts/ci/install-ripgrep.sh fallback selection."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tarfile
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "install-ripgrep.sh"
MUSL_SHA = "4cf9f2741e6c465ffdb7c26f38056a59e2a2544b51f7cc128ef28337eeae4d8e"


def test_script_pins_published_x86_64_musl_asset_and_digest() -> None:
    """The apt-failure fallback must name a real release asset and its reviewed digest."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "x86_64 | amd64) ARCH=x86_64-unknown-linux-musl" in text.replace("\n", " ") or (
        "x86_64 | amd64)" in text and "ARCH=x86_64-unknown-linux-musl" in text
    )
    assert f"EXPECTED_SHA256={MUSL_SHA}" in text
    assert "ARCH=x86_64-unknown-linux-gnu" not in text


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_apt_failure_fallback_verifies_digest_before_install(tmp_path: Path) -> None:
    """When rg and apt are unavailable, download to a file, verify SHA-256, then install."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()

    payload_root = "ripgrep-14.1.1-x86_64-unknown-linux-musl"
    (archive_dir / payload_root).mkdir()
    rg_payload = archive_dir / payload_root / "rg"
    _write_exec(rg_payload, "#!/bin/sh\necho 'ripgrep 14.1.1 (fake)'\n")
    archive_path = archive_dir / f"{payload_root}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as handle:
        handle.add(archive_dir / payload_root, arcname=payload_root)
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()

    script = tmp_path / "install-ripgrep.sh"
    script.write_text(
        SCRIPT.read_text(encoding="utf-8").replace(MUSL_SHA, digest),
        encoding="utf-8",
    )
    script.chmod(0o755)

    # Isolated PATH: no host `rg`. Absolute paths keep real utilities available.
    _write_exec(
        bin_dir / "curl",
        textwrap.dedent(
            f"""\
            #!/bin/sh
            out=""
            while [ "$#" -gt 0 ]; do
              case "$1" in
                -o) out="$2"; shift 2 ;;
                -*) shift ;;
                *) break ;;
              esac
            done
            [ -n "$out" ] || exit 1
            exec /bin/cp -- "{archive_path}" "$out"
            """
        ),
    )
    _write_exec(bin_dir / "sudo", "#!/bin/sh\nexec \"$@\"\n")
    _write_exec(bin_dir / "apt-get", "#!/bin/sh\nexit 1\n")
    _write_exec(bin_dir / "uname", "#!/bin/sh\necho x86_64\n")
    _write_exec(
        bin_dir / "install",
        textwrap.dedent(
            f"""\
            #!/bin/sh
            while [ "$#" -gt 0 ]; do
              case "$1" in
                -m|--mode|-o|--owner|-g|--group) shift 2 ;;
                -*) shift ;;
                *) break ;;
              esac
            done
            exec /bin/cp -- "$1" "{bin_dir}/rg"
            """
        ),
    )
    for name, real in (
        ("sha256sum", "/usr/bin/sha256sum"),
        ("awk", "/usr/bin/awk"),
        ("tar", "/usr/bin/tar"),
        ("gzip", "/bin/gzip"),
        ("mktemp", "/usr/bin/mktemp"),
        ("rm", "/bin/rm"),
        ("chmod", "/bin/chmod"),
    ):
        _write_exec(bin_dir / name, f"#!/bin/sh\nexec {real} \"$@\"\n")

    env = {
        **{key: value for key, value in os.environ.items() if key != "PATH"},
        "PATH": str(bin_dir),
    }
    done = subprocess.run(
        ["/bin/bash", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ripgrep 14.1.1" in done.stdout
    assert (bin_dir / "rg").is_file()

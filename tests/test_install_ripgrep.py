"""Regression coverage for scripts/ci/install-ripgrep.sh fallback selection."""
from __future__ import annotations

import hashlib
import os
import subprocess
import tarfile
import textwrap
from pathlib import Path

import pytest
from installer_testlib import BASH, assert_only_fake, host_tool, shell_path, write_exec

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


# The digest tool this host provides: GNU sha256sum on Linux, shasum on macOS.
HOST_DIGEST_TOOL = "sha256sum" if host_tool("sha256sum") else "shasum"


def _isolated_env(tmp_path: Path, bin_dir: Path) -> dict[str, str]:
    """PATH is only *bin_dir* (no host `rg`, `curl`, `apt-get` or `sudo`), with a throwaway home.

    Exported Bash functions are dropped too: one named `curl` would run instead of the stub on PATH.
    """
    skip = {"PATH", "HOME", "USERPROFILE", "BASH_ENV", "ENV"}
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in skip and not key.upper().startswith("BASH_FUNC_")}
    home = str(tmp_path / "home")
    return {**env, "PATH": str(bin_dir), "HOME": home, "USERPROFILE": home}


def test_isolated_env_drops_exported_bash_functions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A function exported by the caller's shell cannot stand in for a stubbed tool."""
    monkeypatch.setenv("BASH_FUNC_curl%%", "() { echo host; }")
    assert not [key for key in _isolated_env(tmp_path, tmp_path) if key.upper().startswith("BASH_FUNC_")]


AARCH64_SHA = "c827481c4ff4ea10c9dc7a4022c8de5db34a5737cb74484d62eb94a95841ab2f"


def _run_fallback(
    tmp_path: Path,
    *,
    machine: str = "x86_64",
    tamper: bool = False,
    download_fails: bool = False,
    empty_download: bool = False,
    pin_real_digest: bool = False,
    digest_tool: str = HOST_DIGEST_TOOL,
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """Run the script with no `rg`, failing apt and a stubbed curl; return (result, bin dir, request log).

    The script's pinned digest is rewritten to the fake archive's digest unless *pin_real_digest*, so a
    tampered archive (or the real pin) is judged by the script's own check. A `tar` shim records each call.
    Shims point at the host's own tools; *digest_tool* (sha256sum or shasum) is the only digest exposed.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()
    arch = {"x86_64": "x86_64-unknown-linux-musl", "aarch64": "aarch64-unknown-linux-gnu"}[machine]
    pinned = {"x86_64": MUSL_SHA, "aarch64": AARCH64_SHA}[machine]

    payload_root = f"ripgrep-14.1.1-{arch}"
    (archive_dir / payload_root).mkdir()
    write_exec(archive_dir / payload_root / "rg", "#!/bin/sh\necho 'ripgrep 14.1.1 (fake)'\n")
    archive_path = archive_dir / f"{payload_root}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as handle:
        handle.add(archive_dir / payload_root, arcname=payload_root)
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if tamper:
        archive_path.write_bytes(archive_path.read_bytes() + b"tampered")
    if empty_download:
        archive_path.write_bytes(b"")

    script = tmp_path / "install-ripgrep.sh"
    text = SCRIPT.read_text(encoding="utf-8")
    script.write_text(text if pin_real_digest else text.replace(pinned, digest), encoding="utf-8", newline="\n")
    script.chmod(0o755)

    requests = tmp_path / "requests.log"
    write_exec(
        bin_dir / "curl",
        textwrap.dedent(
            f"""\
            #!/bin/sh
            out=""
            while [ "$#" -gt 0 ]; do
              case "$1" in
                -o) out="$2"; shift 2 ;;
                -*) shift ;;
                *) echo "$1" >> "{shell_path(requests)}"; break ;;
              esac
            done
            {"exit 22" if download_fails else ""}
            [ -n "$out" ] || exit 1
            exec /bin/cp -- "{shell_path(archive_path)}" "$out"
            """
        ),
    )
    write_exec(bin_dir / "sudo", "#!/bin/sh\nexec \"$@\"\n")
    write_exec(bin_dir / "apt-get", "#!/bin/sh\nexit 1\n")
    write_exec(bin_dir / "uname", f"#!/bin/sh\necho {machine}\n")
    write_exec(bin_dir / "tar", f"#!/bin/sh\necho tar >> \"{shell_path(tmp_path)}/tar.log\"\nexec /usr/bin/tar \"$@\"\n")
    write_exec(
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
            exec /bin/cp -- "$1" "{shell_path(bin_dir)}/rg"
            """
        ),
    )
    for name in (digest_tool, "awk", "gzip", "mktemp", "rm", "chmod"):
        real = host_tool(name)
        assert real, f"the host has no {name}"
        write_exec(bin_dir / name, f"#!/bin/sh\nexec \"{real}\" \"$@\"\n")

    env = _isolated_env(tmp_path, bin_dir)
    # Checked before the script runs: nothing below may download, elevate or install for real.
    for tool in ("curl", "sudo", "apt-get"):
        assert_only_fake(tool, bin_dir / tool, env)
    assert_only_fake("rg", None, env)
    done = subprocess.run(
        [BASH, script.as_posix()], cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", check=False
    )
    return done, bin_dir, requests


def test_apt_failure_fallback_verifies_digest_before_install(tmp_path: Path) -> None:
    """When rg and apt are unavailable, download to a file, verify SHA-256, then install."""
    done, bin_dir, requests = _run_fallback(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ripgrep 14.1.1" in done.stdout
    assert (bin_dir / "rg").is_file()
    assert requests.read_text(encoding="utf-8").strip().endswith(
        "/14.1.1/ripgrep-14.1.1-x86_64-unknown-linux-musl.tar.gz"
    )


def test_tampered_archive_is_refused_before_extraction_and_install(tmp_path: Path) -> None:
    """Negative control: a digest mismatch exits non-zero; `tar` never runs and nothing is installed."""
    done, bin_dir, _requests = _run_fallback(tmp_path, tamper=True)
    assert done.returncode != 0
    assert "digest mismatch" in done.stderr
    assert not (tmp_path / "tar.log").exists(), "the archive was extracted before it was verified"
    assert not (bin_dir / "rg").exists()


def test_real_pinned_digest_rejects_a_stand_in_archive(tmp_path: Path) -> None:
    """The unmodified script (real pin) refuses an archive that is not the reviewed release asset."""
    done, bin_dir, _requests = _run_fallback(tmp_path, pin_real_digest=True)
    assert done.returncode != 0 and "digest mismatch" in done.stderr
    assert not (tmp_path / "tar.log").exists() and not (bin_dir / "rg").exists()


@pytest.mark.parametrize("failure", [{"download_fails": True}, {"empty_download": True}])
def test_missing_or_empty_download_refuses(tmp_path: Path, failure: dict[str, bool]) -> None:
    """A failed or empty download exits non-zero without extracting or installing."""
    done, bin_dir, _requests = _run_fallback(tmp_path, **failure)
    assert done.returncode != 0
    assert not (tmp_path / "tar.log").exists() and not (bin_dir / "rg").exists()


def test_aarch64_selects_its_own_published_asset(tmp_path: Path) -> None:
    """Per-architecture pin: aarch64 requests the gnu aarch64 asset, verified against its own digest."""
    done, bin_dir, requests = _run_fallback(tmp_path, machine="aarch64")
    assert done.returncode == 0, done.stdout + done.stderr
    assert requests.read_text(encoding="utf-8").strip().endswith("/ripgrep-14.1.1-aarch64-unknown-linux-gnu.tar.gz")
    assert (bin_dir / "rg").is_file()
    assert f"EXPECTED_SHA256={AARCH64_SHA}" in SCRIPT.read_text(encoding="utf-8")


def test_aarch64_digest_is_not_interchangeable_with_x86_64(tmp_path: Path) -> None:
    """Negative control: the x86_64 pin cannot validate the aarch64 archive (and vice versa)."""
    assert MUSL_SHA != AARCH64_SHA
    done, _bin_dir, _requests = _run_fallback(tmp_path, machine="aarch64", pin_real_digest=True)
    assert done.returncode != 0 and "digest mismatch" in done.stderr


def test_unsupported_architecture_refuses(tmp_path: Path) -> None:
    """An architecture with no reviewed asset fails closed instead of guessing a URL."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_exec(bin_dir / "sudo", "#!/bin/sh\nexec \"$@\"\n")
    write_exec(bin_dir / "apt-get", "#!/bin/sh\nexit 1\n")
    write_exec(bin_dir / "uname", "#!/bin/sh\necho riscv64\n")
    env = _isolated_env(tmp_path, bin_dir)
    for tool in ("sudo", "apt-get"):
        assert_only_fake(tool, bin_dir / tool, env)
    assert_only_fake("rg", None, env)
    done = subprocess.run(
        [BASH, SCRIPT.as_posix()], env=env, capture_output=True, text=True, encoding="utf-8", check=False
    )
    assert done.returncode != 0 and "unsupported machine architecture" in done.stderr


def test_workflow_calls_the_installer() -> None:
    """The CI job that needs `rg` runs the pinned installer rather than an inline download."""
    workflow = (SCRIPT.parents[2] / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    assert "run: bash scripts/ci/install-ripgrep.sh" in workflow
    assert "BurntSushi/ripgrep/releases" not in workflow


@pytest.mark.parametrize("tool", ["sha256sum", "shasum"])
def test_either_digest_tool_verifies_the_archive(tmp_path: Path, tool: str) -> None:
    """The digest check works with only sha256sum (Linux) or only shasum (macOS) on PATH."""
    if host_tool(tool) is None:
        pytest.skip(f"this host has no {tool}")
    done, bin_dir, _ = _run_fallback(tmp_path, digest_tool=tool)
    assert done.returncode == 0, done.stderr
    assert (bin_dir / "rg").exists()
    (tmp_path / "tampered").mkdir()
    tampered, _, _ = _run_fallback(tmp_path / "tampered", digest_tool=tool, tamper=True)
    assert tampered.returncode != 0 and "digest mismatch" in tampered.stderr


def test_no_digest_tool_refuses(tmp_path: Path) -> None:
    """With neither digest tool on PATH the script refuses instead of comparing an empty digest."""
    done, bin_dir, _ = _run_fallback(tmp_path, digest_tool="awk")
    assert done.returncode != 0 and "neither sha256sum nor shasum" in done.stderr
    assert not (bin_dir / "rg").exists()

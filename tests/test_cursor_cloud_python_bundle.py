"""Cloud install must use the Astral CPython 3.13.18 bundle.

The image interpreter embeds SQLite below the private-authority floor.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_cloud_install_pins_the_sqlite_floor_bundle() -> None:
    """Check installer source for the pinned bundle, SQLite floor, and search tools."""
    script = (ROOT / "scripts" / "cursor" / "cloud-install.sh").read_text(
        encoding="utf-8"
    )
    assert 'PYTHON_BUNDLE="3.13.18"' in script
    assert "sqlite3.sqlite_version_info >= (3, 51, 3)" in script
    assert "python3 -m venv" not in script
    assert "python3.12-venv" not in script
    assert '"$UV_BIN" venv --python "${PYTHON_BUNDLE}" --seed .venv' in script
    assert "uv_supports_bundle" in script
    assert 'python find --system --managed-python "${PYTHON_BUNDLE}"' in script
    assert "gbrain-linux-x64" in script
    assert "publish_on_default_path uvx" in script
    assert "code-review-graph --version" in script


def _functions(names: tuple[str, ...]) -> str:
    """Extract named shell function definitions from the cloud installer."""
    text = (ROOT / "scripts" / "cursor" / "cloud-install.sh").read_text(encoding="utf-8")
    chunks: list[str] = []
    for name in names:
        start = text.index(f"{name}() {{")
        end = text.index("\n}\n", start)
        chunks.append(text[start : end + 3])
    return "\n".join(chunks)


@pytest.mark.skipif(os.name != "posix", reason="POSIX shell test")
def test_publish_on_default_path_links_each_name(tmp_path: Path) -> None:
    """Check published symlinks and exact gbrain version matching."""
    bind = tmp_path / "bin"
    targets = {}
    for name in ("uv", "uvx", "gbrain"):
        target = tmp_path / name
        target.write_text(name, encoding="utf-8")
        targets[name] = target
    calls = "\n".join(
        f'publish_on_default_path {name} "{targets[name]}"' for name in targets
    )
    script = tmp_path / "harness.sh"
    script.write_text(
        "#!/bin/bash\nset -euo pipefail\n"
        'GBRAIN_VERSION="v0.60.809.0"\n'
        f'PUBLISH_BIN_DIR="{bind}"\n'
        f"{_functions(('publish_on_default_path', 'gbrain_is_pinned'))}\n"
        f"{calls}\n"
        'cat > "$1" <<\'EOF\'\n#!/bin/sh\necho "gbrain 10.60.809.0"\nEOF\n'
        'chmod +x "$1"\n'
        'if gbrain_is_pinned "$1"; then exit 3; fi\n'
        'cat > "$1" <<\'EOF\'\n#!/bin/sh\necho "gbrain 0.60.809.0"\nEOF\n'
        'gbrain_is_pinned "$1"\n',
        encoding="utf-8",
    )
    stub = tmp_path / "stub"
    result = subprocess.run(
        ["bash", str(script), str(stub)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for name, target in targets.items():
        link = bind / name
        assert link.is_symlink()
        assert link.resolve() == target.resolve()


@pytest.mark.skipif(os.name != "posix", reason="POSIX shell test")
def test_cloud_install_is_valid_bash() -> None:
    """Check that the cloud installer passes Bash syntax validation."""
    result = subprocess.run(
        ["bash", "-n", "scripts/cursor/cloud-install.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _stub(bindir: Path, name: str, body: str) -> None:
    """Write an executable POSIX shell stub in bindir."""
    bindir.mkdir(exist_ok=True)
    path = bindir / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.skipif(os.name != "posix", reason="POSIX shell test")
def test_failed_gbrain_download_removes_temp_file(tmp_path: Path) -> None:
    """Check that a failed download reports an error and removes temporary files."""
    stubs = tmp_path / "stubs"
    _stub(stubs, "curl", "exit 22")
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    home = tmp_path / "home"
    uv = tmp_path / "uv"
    uv.write_text("uv", encoding="utf-8")
    script = tmp_path / "harness.sh"
    script.write_text(
        "#!/bin/bash\nset -euo pipefail\n"
        'GBRAIN_VERSION="v0.60.809.0"\nGBRAIN_SHA256="0"\n'
        f'HOME="{home}"\nUV_BIN="{uv}"\n'
        f"{_functions(('gbrain_is_pinned', 'install_local_search_tools'))}\n"
        "install_local_search_tools\n",
        encoding="utf-8",
    )
    env = {"PATH": f"{stubs}:/usr/bin:/bin", "TMPDIR": str(tmpdir)}
    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, check=False, env=env
    )
    assert result.returncode != 0
    assert "download, checksum or install failed" in result.stderr
    assert list(tmpdir.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX shell test")
def test_unwritable_publish_dir_without_sudo_fails_with_message(tmp_path: Path) -> None:
    """Check the diagnostic when publishing fails without passwordless sudo."""
    if os.geteuid() == 0:
        pytest.skip("root can write any directory")
    stubs = tmp_path / "stubs"
    _stub(stubs, "sudo", "exit 1")
    bind = tmp_path / "bin"
    bind.mkdir()
    bind.chmod(0o555)
    target = tmp_path / "gbrain"
    target.write_text("x", encoding="utf-8")
    script = tmp_path / "harness.sh"
    script.write_text(
        "#!/bin/bash\nset -euo pipefail\n"
        f'PUBLISH_BIN_DIR="{bind}"\n'
        f"{_functions(('publish_on_default_path',))}\n"
        f'publish_on_default_path gbrain "{target}"\n',
        encoding="utf-8",
    )
    env = {"PATH": f"{stubs}:/usr/bin:/bin"}
    try:
        result = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, check=False, env=env
        )
    finally:
        bind.chmod(0o755)
    assert result.returncode != 0
    assert str(bind) in result.stderr
    assert "passwordless sudo is unavailable" in result.stderr


@pytest.mark.parametrize("sudo_access", ["none", "mkdir", "mkdir-and-ln"])
@pytest.mark.skipif(os.name != "posix", reason="POSIX shell test")
def test_missing_publish_dir_uses_sudo_fallback(tmp_path: Path, sudo_access: str) -> None:
    """Check privileged creation, ordinary and privileged linking, and refusal."""
    if sudo_access == "mkdir-and-ln" and os.geteuid() == 0:
        pytest.skip("root can write any directory")

    stubs = tmp_path / "stubs"
    bind = tmp_path / "missing"
    target = tmp_path / "target"
    trace = tmp_path / "sudo-calls"
    target.write_text("x", encoding="utf-8")
    _stub(stubs, "mkdir", "exit 1")
    _stub(
        stubs,
        "sudo",
        """set -eu
[ "$1" = -n ] || exit 2
printf '%s\n' "$*" >> "$SUDO_TRACE"
shift
command_name=$1
shift
case "$SUDO_ACCESS:$command_name" in
    mkdir:mkdir) /bin/mkdir "$@" ;;
    mkdir-and-ln:mkdir)
        /bin/mkdir "$@"
        chmod 0555 "$PUBLISH_BIN_DIR"
        ;;
    mkdir-and-ln:ln)
        chmod 0755 "$PUBLISH_BIN_DIR"
        trap 'chmod 0555 "$PUBLISH_BIN_DIR"' EXIT
        /bin/ln "$@"
        ;;
    *) exit 1 ;;
esac
""",
    )
    script = tmp_path / "harness.sh"
    script.write_text(
        "#!/bin/bash\nset -euo pipefail\n"
        f"{_functions(('publish_on_default_path',))}\n"
        'publish_on_default_path gbrain "$PUBLISH_TARGET"\n',
        encoding="utf-8",
    )
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "PUBLISH_BIN_DIR": str(bind),
        "PUBLISH_TARGET": str(target),
        "SUDO_ACCESS": sudo_access,
        "SUDO_TRACE": str(trace),
    }
    try:
        result = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, env=env, check=False
        )
    finally:
        if bind.is_dir():
            bind.chmod(0o755)

    expected_calls = [f"-n mkdir -p {bind}"]
    if sudo_access == "mkdir-and-ln":
        expected_calls.append(f"-n ln -sfn {target} {bind / 'gbrain'}")
    assert trace.read_text(encoding="utf-8").splitlines() == expected_calls
    if sudo_access == "none":
        assert result.returncode != 0
        assert f"cannot create {bind}" in result.stderr
        assert not bind.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert (bind / "gbrain").resolve(strict=True) == target

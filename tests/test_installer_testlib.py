"""Which Bash the installer and CI script tests run."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import installer_testlib
import pytest


def _host(monkeypatch: pytest.MonkeyPatch, os_name: str, bin_bash: bool) -> None:
    """Make installer_testlib see the given OS and presence of /bin/bash, without touching the real ones."""

    class FakePath(type(Path())):
        def exists(self) -> bool:
            return bin_bash if self.as_posix() == "/bin/bash" else super().exists()

    monkeypatch.setattr(installer_testlib, "Path", FakePath)
    monkeypatch.setattr(installer_testlib, "os", SimpleNamespace(name=os_name, path=os.path))


def _program(directory: Path, name: str) -> Path:
    """Create a stand-in executable that this host's PATH search can find."""
    path = directory / (f"{name}.exe" if os.name == "nt" else name)
    installer_testlib.write_exec(path, "#!/bin/sh\n")
    return path


@pytest.mark.parametrize("relative", [False, True], ids=["absolute-entry", "relative-entry"])
def test_posix_prefers_bin_bash_and_uses_the_path_only_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: bool
) -> None:
    """/bin/bash wins over a PATH bash; without it the PATH bash is returned as an absolute path."""
    bash = _program(tmp_path / "tools", "bash")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "tools" if relative else str(bash.parent))
    _host(monkeypatch, "posix", bin_bash=True)
    assert installer_testlib._find_bash() == "/bin/bash"
    _host(monkeypatch, "posix", bin_bash=False)
    found = installer_testlib._find_bash()
    assert os.path.isabs(found) and os.path.samefile(found, bash)
    bash.unlink()
    assert installer_testlib._find_bash() == "/bin/bash"


def test_windows_never_takes_bin_bash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows a C:/bin/bash is ignored: Git's usr/bin bash is used."""
    git = _program(tmp_path / "Git" / "cmd", "git")
    bash = tmp_path / "Git" / "usr" / "bin" / "bash.exe"
    installer_testlib.write_exec(bash, "#!/bin/sh\n")
    monkeypatch.setenv("PATH", str(git.parent))
    _host(monkeypatch, "nt", bin_bash=True)
    assert Path(installer_testlib._find_bash()).samefile(bash)

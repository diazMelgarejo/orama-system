"""Run installer and CI shell scripts under test on Linux, macOS and Git for Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def _find_bash() -> str:
    """Git for Windows' bash on Windows (never the WSL launcher in System32); elsewhere /bin/bash, or the
    PATH's bash where /bin/bash is absent. "/bin/bash" when nothing is found."""
    if os.name == "nt":
        git = shutil.which("git")
        for root in Path(git).resolve().parents if git else ():
            # usr/bin, not bin: the bin/ wrapper prepends Git's tool directories to PATH.
            if (root / "usr" / "bin" / "bash.exe").is_file():
                return str(root / "usr" / "bin" / "bash.exe")
    elif not Path("/bin/bash").exists():
        found = shutil.which("bash")
        if found:
            return os.path.abspath(found)
    return "/bin/bash"


BASH = _find_bash()


def shell_path(path: Path) -> str:
    """Spell a path for use inside a shell script or a bash PATH list (Git Bash: C:/x becomes /c/x)."""
    posix = path.as_posix()
    return f"/{path.drive[0].lower()}{posix[len(path.drive):]}" if path.drive else posix


def host_tool(name: str) -> str | None:
    """The shell's own path for the host utility *name*, or None if the host has none."""
    if os.name != "nt":
        # System directories first: a caller's PATH can hold a wrapper (an agent harness's `rm`
        # guard) that re-resolves its own name on PATH, finds the shim, and loops forever.
        return shutil.which(name, path=os.defpath) or shutil.which(name)
    # Git Bash's /usr/bin is the directory bash.exe lives in; Perl scripts such as shasum sit below it.
    for sub in ("", "core_perl"):
        directory = Path(BASH).parent / sub
        if (directory / name).is_file() or (directory / f"{name}.exe").is_file():
            return "/".join(part for part in ("/usr/bin", sub, name) if part)
    return None


def write_exec(path: Path, body: str) -> None:
    """Write an executable script with LF endings (bash rejects CRLF)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(path.stat().st_mode | 0o111)


def assert_only_fake(tool: str, fake: Path | None, env: dict[str, str]) -> None:
    """Ask the shell itself what *tool* resolves to under *env*: the given fake, or nothing."""
    probe = 'found=$(command -v "$1") || exit 3; [ "$found" -ef "$2" ]'
    done = subprocess.run([BASH, "-c", probe, "probe", tool, fake.as_posix() if fake else ""], env=env, check=False)
    assert done.returncode == (0 if fake else 3), f"only the fake {tool} may ever be reachable from the test PATH"

"""The pre-commit hook names the Bash 3.2 gate when python3 is missing (fail fast, clear message)."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / ".githooks" / "pre-commit"
LOCAL_GIT_VARS = subprocess.run(
    ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True
).stdout.split()


def test_missing_python3_names_the_bash32_gate(tmp_path: Path) -> None:
    """With no python3 on PATH, the hook stops at the Bash 3.2 gate with a message naming it."""
    repo = tmp_path / "repo"
    (repo / "scripts" / "git").mkdir(parents=True)
    (repo / "scripts" / "git" / "check_bash32_compat.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in LOCAL_GIT_VARS}
    git = shutil.which("git", path=env.get("PATH"))
    assert git is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    bash = "/bin/bash"
    if os.name == "nt":
        # Git's own bash (not the WSL launcher); a script stands in for the git link.
        exec_path = subprocess.run([git, "--exec-path"], capture_output=True, text=True, check=True).stdout.strip()
        bash = str(Path(exec_path).parents[2] / "usr" / "bin" / "bash.exe")
        (bin_dir / "git").write_text(f'#!/bin/sh\nexec "{Path(git).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    else:
        (bin_dir / "git").symlink_to(git)
    env.update(PATH=str(bin_dir), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    subprocess.run([git, "init", "-q", str(repo)], check=True, env=env)
    done = subprocess.run([bash, str(HOOK)], cwd=repo, capture_output=True, text=True, env=env, check=False)
    assert done.returncode == 1
    assert "python3 required for the Bash 3.2 compatibility pre-commit gate" in done.stderr
    assert "command not found" not in done.stderr

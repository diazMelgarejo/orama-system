"""install-mcp-stack.sh says which tracked file its Cursor step rewrites.

Runs a copy of the script in a throwaway tree where every tool it would call is a stub.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from installer_testlib import BASH, shell_path, write_exec

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = "bin/orama-system/scripts"


def test_the_cursor_step_warns_before_rewriting_the_tracked_file(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / SCRIPTS / "lib").mkdir(parents=True)
    for rel in (f"{SCRIPTS}/install-mcp-stack.sh", f"{SCRIPTS}/lib/openclaw-env.sh"):
        shutil.copyfile(ROOT / rel, repo / rel)
    write_exec(repo / SCRIPTS / "sync-cursor-mcp.sh", "#!/usr/bin/env bash\necho SYNC-RAN\n")
    write_exec(repo / "scripts/lib/node-global-path.sh", "")
    (repo / "scripts/ensure_ai_cli_mcp.py").write_text("", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    for tool in ("python3", "claude", "openclaw", "npm", "npx", "gemini"):
        write_exec(bin_dir / tool, "#!/usr/bin/env bash\nexit 0\n")
    (tmp_path / "home").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ORAMA_", "OPENCLAW_"))}
    env.update(HOME=shell_path(tmp_path / "home"), USERPROFILE=str(tmp_path / "home"))

    done = subprocess.run(
        [BASH, "-c", 'PATH="$1:$PATH"; exec bash "$2"', "_", shell_path(bin_dir),
         (repo / SCRIPTS / "install-mcp-stack.sh").as_posix()],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=False, stdin=subprocess.DEVNULL,
    )

    out = done.stdout + done.stderr
    assert done.returncode == 0, out
    warning = [line for line in done.stderr.splitlines() if "tracked file" in line]
    assert warning and "repo/.cursor/mcp.json" in warning[0], out
    merged = subprocess.run(
        [BASH, "-c", 'PATH="$1:$PATH"; exec bash "$2" 2>&1', "_", shell_path(bin_dir),
         (repo / SCRIPTS / "install-mcp-stack.sh").as_posix()],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        check=True, stdin=subprocess.DEVNULL,
    ).stdout
    assert merged.index("tracked file") < merged.index("SYNC-RAN")

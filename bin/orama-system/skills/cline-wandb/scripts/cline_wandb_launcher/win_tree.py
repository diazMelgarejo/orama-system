"""Windows containment of the Cline child: a kill-on-close Job Object from the repository's win_exec.

`cline` is a wrapper (`cline.cmd` starts node), so ending only the direct child leaves the program that
does the work running. Windows has no process groups; the job holds everything Cline starts.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from collections.abc import Sequence
from types import ModuleType

_NAME = "cline_wandb_win_exec"


def load() -> ModuleType:
    """Return src/utils/win_exec.py of the checkout holding this file, or refuse to go on without it."""
    loaded = sys.modules.get(_NAME)
    if loaded is not None:
        return loaded
    root = os.path.realpath(__file__)
    for _ in range(7):  # cline_wandb_launcher, scripts, cline-wandb, skills, orama-system, bin, the checkout
        root = os.path.dirname(root)
    path = os.path.join(root, "src", "utils", "win_exec.py")
    if not os.path.isfile(path):
        raise SystemExit(
            "ERROR: launcher-process-tree-unsupported: on Windows the launcher needs src/utils/win_exec.py "
            "from the orama-system checkout to end Cline's whole process tree; refusing to start Cline")
    spec = importlib.util.spec_from_file_location(_NAME, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[_NAME] = module
    spec.loader.exec_module(module)
    return module


def on_path(name: str) -> str | None:
    """Find `name` on PATH only. `shutil.which` would also search the working directory."""
    return load().find_bare_command(name)


def command(cmd: Sequence[str]) -> list[str]:
    """Return the argv that starts `cmd[0]`, an absolute path or a name looked up on PATH only.

    npm installs Cline as a `.cmd` shim, and cmd.exe would re-parse the task text. As in
    scripts/cline_autoresearcher.py, the node entry script beside the shim is started instead, so any
    text passes unchanged. A shim without that script gets only arguments cmd.exe cannot reinterpret.
    """
    win_exec = load()
    args = cmd[1:]
    found = win_exec.resolve_executable(cmd[0])
    if os.path.splitext(found)[1].lower() in (".cmd", ".bat"):
        base = os.path.dirname(found)
        entry = os.path.join(base, "node_modules", "cline", "bin", "cline")
        if os.path.isfile(entry):
            node = os.path.join(base, "node.exe")
            if not os.path.isfile(node):
                node = win_exec.resolve_executable("node")
            return win_exec.safe_argv(node, [entry, *args])
    return win_exec.safe_argv(found, args)


def start(cmd: Sequence[str], env: dict[str, str]) -> subprocess.Popen:
    """Start Cline inside its own job, with stdin closed. Without a job it never runs."""
    win_exec = load()
    try:
        return win_exec.launch_tree(command(cmd), require_job=True, env=env, stdin=subprocess.DEVNULL)
    except win_exec.WinExecError as exc:
        raise SystemExit(f"ERROR: cannot start Cline safely: {exc}") from exc


def in_job(proc: object) -> bool:
    """True while `proc` holds a job that has not been terminated yet."""
    return isinstance(getattr(proc, "_win_exec_job", None), int)


def stop(proc: subprocess.Popen, grace: float) -> None:
    """End every process in the child's job."""
    load().terminate_tree(proc, grace)

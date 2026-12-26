"""Shared helpers for the ``tests/test_repo_hygiene_*.py`` modules.

Holds the repo-root constants, the fresh-module loader for
``scripts/review/repo_hygiene.py`` and the ``find_bash`` locator, so each split
test module imports them explicitly instead of relying on autouse fixtures.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).parent.parent
HYGIENE_PATH = ROOT / "scripts" / "review" / "repo_hygiene.py"


def load_repo_hygiene() -> ModuleType:
    """Load scripts/review/repo_hygiene.py as a fresh module by file path."""
    spec = importlib.util.spec_from_file_location("repo_hygiene", HYGIENE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_bash() -> str:
    """Return a bash path from HERMES_GIT_BASH_PATH, PATH, Git Bash or /bin/bash; AssertionError if none."""
    candidates: list[str | None] = [
        os.environ.get("HERMES_GIT_BASH_PATH"),
        shutil.which("bash"),
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.extend(
            str(path)
            for path in sorted(
                Path(local_app_data).glob(
                    "GitHubDesktop/app-*/resources/app/git/usr/bin/bash.exe"
                )
            )
        )
    if os.name != "nt":
        candidates.append("/bin/bash")
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise AssertionError("bash.exe not found; set HERMES_GIT_BASH_PATH or install Git Bash")

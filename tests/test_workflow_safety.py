"""Rules for the GitHub workflows: an event value reaches a script as data, never as source."""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from repo_hygiene_testlib import ROOT, find_bash

_FILES = sorted(
    path
    for pattern in ("workflows/*.yml", "workflows/*.yaml", "actions/**/action.yml", "actions/**/action.yaml")
    for path in (ROOT / ".github").glob(pattern)
)
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)


def _steps(path: Path) -> Iterator[dict[str, Any]]:
    """Yield every step of a workflow, or of a composite action."""
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    for job in (document.get("jobs") or {"action": document.get("runs") or {}}).values():
        yield from job.get("steps") or []


def _script(workflow: str, name: str) -> str:
    """Return the shell script of one named step."""
    path = ROOT / ".github" / "workflows" / workflow
    return next(step["run"] for step in _steps(path) if step.get("name") == name)


@pytest.mark.parametrize("path", _FILES, ids=lambda path: path.name)
def test_no_expression_is_pasted_into_a_script(path: Path) -> None:
    """GitHub pastes an expression into the source before it runs; pass it through env or context."""
    for step in _steps(path):
        for script in (step.get("run"), (step.get("with") or {}).get("script")):
            assert _EXPRESSION.findall(str(script or "")) == [], step.get("name")


def _check_tag(tag: str) -> subprocess.CompletedProcess[str]:
    """Run the release step that checks the tag name."""
    return subprocess.run(
        [find_bash(), "-ec", _script("release.yml", "Check the tag name")],
        env={**os.environ, "GITHUB_REF_NAME": tag}, capture_output=True, text=True, timeout=60, check=False,
    )


@pytest.mark.parametrize("tag", ["v1.1.1.0", "v1.0.0-rc.1", "v2_beta"])
def test_release_accepts_a_plain_tag(tag: str) -> None:
    """The tag forms in use still make a release."""
    result = _check_tag(tag)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("tag", ["v1$(id)", "v1;id", "v1`id`", "v1/x", "v{1,2}", "v1,x", "v", "x1", "v1\nid"])
def test_release_refuses_a_tag_that_is_not_a_plain_file_name(tag: str) -> None:
    """The name becomes a file name and an upload pattern, so only plain characters pass."""
    assert _check_tag(tag).returncode == 1


def test_release_checks_the_tag_before_anything_else() -> None:
    """No later step may see a name that was not checked."""
    first = next(_steps(ROOT / ".github" / "workflows" / "release.yml"))
    assert first.get("name") == "Check the tag name"

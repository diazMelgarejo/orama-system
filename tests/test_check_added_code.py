"""Tests for scripts/review/check_added_code.py and the two gates that run it."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "review" / "check_added_code.py"
RAW = "raw shell expansion inside a JSON string"
# The reviewed lines, as they were: cline_probe.sh:31 and tests/test_win_exec.py:473-482.
PROBE_LINE = (
    r'echo "{\"present\":true,\"bin\":\"$cline_bin\",\"version\":\"$version\",'
    r'\"lastUsedProvider\":\"$last_provider\"}"'
)
WIN_EXEC_LINES = '''\
def test_a_required_job_that_is_unavailable_never_lets_the_child_run(monkeypatch, tmp_path, failure):
    """With ``require_job`` the suspended child is killed before its first instruction."""
    started = []
    real_popen = subprocess.Popen

    def spy(*a, **kw):
        """Popen wrapper that records every started process."""
        return real_popen(*a, **kw)
'''


def _env() -> dict[str, str]:
    """Environment with no user/system git config and no inherited repository variables."""
    probe = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True)
    local = set(probe.stdout.split())
    env = {key: value for key, value in os.environ.items() if key not in local}
    env["GIT_CONFIG_GLOBAL"] = env["GIT_CONFIG_SYSTEM"] = os.devnull
    return env


def _git(repo: Path, *args: str) -> str:
    """Run git in ``repo`` and return stripped stdout."""
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=_env())
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """An empty repository with one commit."""
    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q")
    _git(work, "config", "user.name", "t")
    _git(work, "config", "user.email", "t@example.invalid")
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    return work


def _stage(repo: Path, name: str, body: str) -> None:
    """Write ``body`` to ``name`` and stage it."""
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8", newline="\n")
    _git(repo, "add", "--", name)


def _commit(repo: Path) -> str:
    """Commit the index and return the new HEAD id."""
    _git(repo, "commit", "-qm", "c")
    return _git(repo, "rev-parse", "HEAD")


def _run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the checker CLI against ``repo``."""
    return subprocess.run(
        [sys.executable, str(CHECKER), "--repo", str(repo), *(args or ("--staged",))],
        capture_output=True, text=True, check=False, env=_env(),
    )


@pytest.mark.parametrize("source, expected", [
    ("def f(a) -> None: pass\n", ["parameter 'a'"]),
    ("def f(a: int): pass\n", ["f() has no return annotation"]),
    ("async def _f(a, /, b, *, c) -> None: pass\n", ["'a'", "'b'", "'c'"]),
    ("class C:\n    def __init__(self, x): pass\n", ["parameter 'x'"]),
    ("class C:\n    @staticmethod\n    def s(self) -> None: pass\n", ["'self'"]),
    ("def f(self) -> None: pass\n", ["'self'"]),
    ("def f(a: int) -> None:\n    def g(): pass\n", ["g() has no return annotation"]),
    ("def f(a) -> None: pass  # noqa: ANN201\n", ["'a'"]),
])
def test_missing_annotations_are_reported(repo: Path, source: str, expected: list[str]) -> None:
    """Rule 1 names each parameter or return Ruff ANN001/201/202 would report."""
    _stage(repo, "m.py", source)
    done = _run(repo)
    assert done.returncode == 1, done.stderr
    assert len(done.stderr.splitlines()) == len(expected)
    for text in expected:
        assert text in done.stderr


@pytest.mark.parametrize("source", [
    "def f(a: int, *args, **kwargs) -> None: pass\n",
    "class C:\n    def __init__(self): pass\n    def m(me) -> int: return 1\n",
    "class C:\n    if True:\n        def m(self) -> None: pass\n",
    "class C:\n    @classmethod\n    def c(cls): pass\n",
    "f = lambda x: x\n",
    "from typing import overload\n@overload\ndef o(a: int) -> int: ...\ndef o(a): return a\n",
    "def f(a):  # noqa\n    pass\n",
    "def f(a):  # noqa: ANN001, ANN201\n    pass\n",
])
def test_exempt_signatures_pass(repo: Path, source: str) -> None:
    """The cases Ruff does not report under those three codes pass."""
    _stage(repo, "m.py", source)
    done = _run(repo)
    assert done.returncode == 0, done.stderr


def test_only_touched_signatures_are_judged(repo: Path) -> None:
    """Old code and body edits pass; editing a continuation line of a signature does not."""
    body = "def old(\n    a,\n    b,\n):\n    return a\n"
    _stage(repo, "m.py", body)
    _commit(repo)
    _stage(repo, "m.py", body.replace("return a", "return b"))
    assert _run(repo).returncode == 0
    _stage(repo, "m.py", body.replace("    b,\n", "    b=1,\n"))
    done = _run(repo)
    assert done.returncode == 1
    assert "m.py:2: parameter 'a'" in done.stderr and "m.py:1: old() has no return" in done.stderr


def test_python_that_does_not_parse_is_a_finding(repo: Path) -> None:
    """A syntax error is reported with its line instead of crashing."""
    _stage(repo, "m.py", "x = 1\ndef (:\n")
    done = _run(repo)
    assert done.returncode == 1
    assert "m.py:2: does not parse" in done.stderr and "Traceback" not in done.stderr


@pytest.mark.parametrize("line", [
    PROBE_LINE,
    """printf '{"bin":"%s"}\\n' "$bin\"""",
    """printf '%s\\n' '{"cli":"'"$(command -v cline)"'"}'""",
    'x="$(printf \'{"n":%s,"m":"%s"}\' 1 "${2:-}")"',
    'printf \'{"a":"%s"}\' \\\n  "$a"',
    'echo "[\\"$x\\"]"',
])
def test_raw_expansion_in_json_is_reported(repo: Path, line: str) -> None:
    """Rule 2 flags raw values however the JSON string is quoted."""
    _stage(repo, "probe.sh", f"#!/usr/bin/env bash\n{line}\n")
    done = _run(repo)
    assert done.returncode == 1, done.stderr
    assert "probe.sh:2: " + RAW in done.stderr


@pytest.mark.parametrize("line", [
    """printf '{"bin":"%s"}\\n' "$(json_escape "$bin")\"""",
    """printf '{"bin":"%s"}\\n' "$bin_json\"""",
    """printf '{"code":%s,"n":"%d"}' "$code" "$n\"""",
    """printf '%s\\n' '{"cost":"$5"}'""",
    'echo "{\\"code\\":$?}"',
    'echo "not json: \\"$x\\""',
    'printf \'#!/bin/bash\\n[ "$a" = b ] && exec "%s"\\n\' "$git"',
    "# " + PROBE_LINE,
    """echo '{"present":false}'; log "$x\"""",
])
def test_escaped_or_non_json_output_passes(repo: Path, line: str) -> None:
    """Escaped values, literal dollars, comments and non-JSON text pass."""
    _stage(repo, "probe.sh", f"#!/usr/bin/env bash\n{line}\n")
    done = _run(repo)
    assert done.returncode == 0, done.stderr


def test_the_reviewed_signatures_are_found(repo: Path) -> None:
    """The unannotated test and its nested spy are both reported."""
    _stage(repo, "tests/test_win_exec.py", WIN_EXEC_LINES)
    done = _run(repo)
    assert done.returncode == 1
    for name in ("'monkeypatch'", "'tmp_path'", "'failure'", "spy() has no return annotation"):
        assert name in done.stderr
    assert "test_win_exec.py:6: spy()" in done.stderr


def test_the_index_is_read_not_the_working_copy(repo: Path) -> None:
    """An unstaged fix does not hide a staged fault; an unstaged fault does not block."""
    _stage(repo, "m.py", "def f(): pass\n")
    (repo / "m.py").write_text("def f() -> None: pass\n", encoding="utf-8")
    assert _run(repo).returncode == 1
    _stage(repo, "m.py", "def f() -> None: pass\n")
    (repo / "m.py").write_text("def f(): pass\n", encoding="utf-8")
    assert _run(repo).returncode == 0


def test_range_mode_ignores_what_only_the_base_branch_added(repo: Path) -> None:
    """With diverged branches only the head's own additions are judged."""
    _git(repo, "checkout", "-q", "-b", "topic")
    _stage(repo, "mine.py", "def mine(): pass\n")
    head = _commit(repo)
    _git(repo, "checkout", "-q", "-b", "trunk", "HEAD~1")
    _stage(repo, "theirs.py", "def theirs(): pass\n")
    base = _commit(repo)
    done = _run(repo, "--range", base, head)
    assert done.returncode == 1
    assert "mine.py:1" in done.stderr and "theirs.py" not in done.stderr


def test_rename_with_an_odd_name_judges_only_added_lines(repo: Path) -> None:
    """A renamed file keeps its old lines exempt and is reported under its new name."""
    _stage(repo, "old.py", "def legacy(): pass\n\n\n\n")
    _commit(repo)
    _git(repo, "mv", "old.py", "new name é.py")
    assert _run(repo).returncode == 0
    _stage(repo, "new name é.py", "def legacy(): pass\n\n\n\ndef added(): pass\n")
    done = subprocess.run(
        [sys.executable, str(CHECKER), "--repo", str(repo), "--staged"],
        capture_output=True, check=False, env=_env() | {"PYTHONIOENCODING": "utf-8"},
    )
    assert done.returncode == 1
    assert "new name é.py:5: added()" in done.stderr.decode("utf-8")
    assert b"legacy" not in done.stderr


@pytest.mark.parametrize("args", [("--range", "no-such-ref", "HEAD"), ("--bogus",)])
def test_git_and_usage_errors_exit_2(repo: Path, args: tuple[str, ...]) -> None:
    """A git failure or bad command line is not reported as a finding."""
    done = _run(repo, *args)
    assert done.returncode == 2
    assert "failed closed" in done.stderr or "usage:" in done.stderr


def test_both_gates_run_the_checker() -> None:
    """The pre-commit hook and the pull request job both call the checker."""
    hook = (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    assert 'python3 "$ROOT/scripts/review/check_added_code.py" --staged || exit 1' in hook
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'python3 scripts/review/check_added_code.py --range "$BASE_SHA" "$HEAD_SHA"' in workflow
    assert "HEAD_SHA: ${{ github.event.pull_request.head.sha }}" in workflow

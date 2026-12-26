"""check_markdown_lint.sh: the verification step, run on its own without a linter.

``markdown_lint_snapshot.py verify`` accounts for every path the linter processed against the staged
set and the linter's count line. These tests feed it fabricated records and assert each refusal.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest
from markdown_lint_testlib import SNAPSHOT


def verify(
    tmp_path: Path, staged: list[str], processed: list[str], lint_out: str,
    silent: bool = False, loaded: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run the verifier on fabricated records: ``processed`` are snapshot-relative unless absolute."""
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir(parents=True)
    work.mkdir(parents=True)
    (work / "staged.z").write_bytes(b"".join(name.encode() + b"\0" for name in staged))
    paths = [item if item.startswith("/") else f"{snap.resolve()}/{item}" for item in processed]
    (work / "linted.z").write_bytes(b"".join(path.encode() + b"\0" for path in paths))
    (work / "lint.out").write_bytes(lint_out.encode())  # the linter ends lines with "\n" everywhere
    if silent:
        (work / "no_progress").write_text("1", encoding="utf-8")
    if loaded:
        (work / "recorder.loaded").write_text("1", encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", str(SNAPSHOT), "verify", str(snap), str(work)],
        capture_output=True, text=True, timeout=120, check=False,
    )


def test_verifier_accepts_a_consistent_run_and_names_the_skipped_path(tmp_path: Path) -> None:
    """Control: counts agree, one staged path was not processed and is reported."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md"], "Linting: 1 file(s)\n")
    assert result.returncode == 0, result.stderr
    assert "1 of 2 staged Markdown file(s) not linted" in result.stderr and "b.md" in result.stderr


def test_verifier_refuses_a_duplicate_processed_path(tmp_path: Path) -> None:
    """The same staged path recorded twice is refused."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md", "a.md"], "Linting: 2 file(s)\n")
    assert result.returncode != 0 and "more than once" in result.stderr, result.stderr


def test_verifier_refuses_a_processed_path_that_was_not_staged(tmp_path: Path) -> None:
    """A path inside the snapshot that is not in the staged set (a smuggled file) is refused."""
    result = verify(tmp_path, ["a.md"], ["a.md", "extra.md"], "Linting: 2 file(s)\n")
    assert result.returncode != 0 and "were not staged" in result.stderr, result.stderr


def test_verifier_refuses_a_path_outside_the_snapshot(tmp_path: Path) -> None:
    """A path outside the snapshot directory is refused even if its basename looks staged."""
    result = verify(tmp_path, ["a.md"], ["/elsewhere/a.md"], "Linting: 1 file(s)\n")
    assert result.returncode != 0 and "outside the staged snapshot" in result.stderr, result.stderr


def test_verifier_refuses_more_processed_files_than_the_count(tmp_path: Path) -> None:
    """The linter's own count can never be smaller than what the recorder saw."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md", "b.md"], "Linting: 1 file(s)\n")
    assert result.returncode != 0 and "is inconsistent with" in result.stderr, result.stderr


@pytest.mark.parametrize(
    ("lint_out", "needle"),
    [("", "count line is missing"), ("Linting: many files\n", "count line is malformed"),
     ("Linting: 1 file(s)\nLinting: 1 file(s)\n", "count line is repeated")],
)
def test_verifier_progress_mode_needs_exactly_one_well_formed_count(
    tmp_path: Path, lint_out: str, needle: str
) -> None:
    """With progress expected, each defect in the count line has its own diagnostic."""
    result = verify(tmp_path, ["a.md"], ["a.md"], lint_out)
    assert result.returncode != 0 and needle in result.stderr, result.stderr


def test_verifier_silent_mode_decides_from_the_recorder(tmp_path: Path) -> None:
    """Silence requested: no count line is needed, but the recorder must have loaded."""
    assert verify(tmp_path / "ok", ["a.md"], ["a.md"], "", silent=True).returncode == 0
    zero = verify(tmp_path / "zero", ["a.md"], [], "", silent=True)
    assert zero.returncode == 0 and "1 of 1 staged Markdown file(s) not linted" in zero.stderr, zero.stderr
    never = verify(tmp_path / "never", ["a.md"], [], "", silent=True, loaded=False)
    assert never.returncode != 0 and "recorder never ran" in never.stderr, never.stderr


def test_verifier_silent_mode_still_detects_duplicate_unexpected_and_outside(tmp_path: Path) -> None:
    """Dropping the count line does not drop the path accounting."""
    dup = verify(tmp_path / "d", ["a.md"], ["a.md", "a.md"], "", silent=True)
    assert dup.returncode != 0 and "more than once" in dup.stderr, dup.stderr
    extra = verify(tmp_path / "e", ["a.md"], ["a.md", "z.md"], "", silent=True)
    assert extra.returncode != 0 and "were not staged" in extra.stderr, extra.stderr
    out = verify(tmp_path / "o", ["a.md"], ["/x/a.md"], "", silent=True)
    assert out.returncode != 0 and "outside the staged snapshot" in out.stderr, out.stderr


def test_verifier_silent_mode_validates_a_count_line_if_one_appears(tmp_path: Path) -> None:
    """If the linter prints progress anyway, the usual consistency rules still apply."""
    result = verify(tmp_path, ["a.md"], ["a.md"], "Linting: 9 file(s)\n", silent=True)
    assert result.returncode != 0 and "is inconsistent with" in result.stderr, result.stderr


def test_verifier_builds_the_processed_set_once(tmp_path: Path) -> None:
    """30 000 staged paths, one skipped: set-per-path rebuilding takes tens of seconds, once takes ms."""
    staged = [f"d{i % 50}/f{i}.md" for i in range(30000)]
    started = time.monotonic()
    result = verify(tmp_path, staged, staged[1:], f"Linting: {len(staged) - 1} file(s)\n")
    elapsed = time.monotonic() - started
    assert result.returncode == 0, result.stderr[-300:]
    assert elapsed < 6, f"verification took {elapsed:.1f}s for 30000 staged paths"

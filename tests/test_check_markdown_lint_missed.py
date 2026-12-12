"""check_markdown_lint.sh accounts for every staged Markdown file the linter did not process.

A skipped staged path is accepted only when a second linter run, over the same snapshot with all of
its configuration removed and inline configuration switched off, processes it: then configuration
excluded it (an ignore, disabled rules, or an inline disable). A path the linter cannot reach even
then is an eligible file it missed, and the gate refuses. Fixtures live in ``markdown_lint_testlib``.
"""
from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

from markdown_lint_testlib import BAD, SNAPSHOT, build, gate, linter

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURES = (linter,)


def _dropping(tmp_path: Path, linter: Path, name: str) -> Path:
    """A linter that runs the real one, then erases NAME from the gate's record: a simulated miss."""
    shim_dir = tmp_path / "dropping"
    shim_dir.mkdir()
    real = (linter / "markdownlint-cli2").resolve()
    shim = shim_dir / "markdownlint-cli2"
    shim.write_text(
        "#!/bin/bash\n"
        f'{shlex.quote(str(real))} "$@" || exit $?\n'
        f"{shlex.quote(sys.executable)} - \"$ORAMA_MDLINT_RECORD\" {shlex.quote(name)} <<'PY'\n"
        "import os, sys\n"
        "path, name = sys.argv[1:]\n"
        "with open(path, 'rb') as handle:\n"
        "    items = [item for item in handle.read().split(b'\\0') if item]\n"
        "kept = [item for item in items if not item.endswith(b'/' + os.fsencode(name))]\n"
        "with open(path, 'wb') as handle:\n"
        "    handle.write(b''.join(item + b'\\0' for item in kept))\n"
        "PY\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return shim_dir


def test_eligible_file_the_linter_missed_is_refused(tmp_path: Path, linter: Path) -> None:
    """A staged file no ignore or inline disable explains, yet never processed, fails the gate."""
    repo = build(tmp_path, staged={"a.md": "# A\n", "b.md": "# B\n"})
    result = gate(repo, _dropping(tmp_path, linter, "b.md"))
    assert result.returncode != 0, result.stderr
    assert "eligible staged Markdown" in result.stderr and "b.md" in result.stderr, result.stderr


def test_inline_disable_file_is_accounted_for_by_the_second_run(tmp_path: Path, linter: Path) -> None:
    """A file that switches itself off inline is processed once inline configuration is off."""
    repo = build(tmp_path, staged={"a.md": "# A\n", "b.md": "<!-- markdownlint-disable-file -->\n" + BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "b.md" in result.stderr and "not linted" in result.stderr, result.stderr


def test_disable_comment_inside_a_code_fence_does_not_excuse_a_miss(tmp_path: Path, linter: Path) -> None:
    """A disable-file comment shown inside a fenced code block is text, not configuration."""
    fenced = "# B\n\n```markdown\n<!-- markdownlint-disable-file -->\n```\n"
    repo = build(tmp_path, staged={"a.md": "# A\n", "b.md": fenced})
    result = gate(repo, _dropping(tmp_path, linter, "b.md"))
    assert result.returncode != 0, result.stderr
    assert "eligible staged Markdown" in result.stderr, result.stderr


def test_rules_disabled_by_config_are_accounted_for(tmp_path: Path, linter: Path) -> None:
    """``default: false`` switches every rule off, the recorder too; the second run still reaches the file."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":false}}\n'}
    repo = build(tmp_path, base, {"x.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_root_ignore_is_accounted_for_by_the_second_run(tmp_path: Path, linter: Path) -> None:
    """A root-configured ignore is proven by the run without ignores; its violations stay excused."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true},"ignores":["skip.md"]}\n'}
    repo = build(tmp_path, base, {"skip.md": BAD, "keep.md": "# Keep\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "skip.md" in result.stderr and "not linted" in result.stderr, result.stderr


def test_yaml_options_ignore_is_accounted_for(tmp_path: Path, linter: Path) -> None:
    """Ignores in a YAML options file are switched off for the second run as well."""
    base = {".markdownlint-cli2.yaml": "config:\n  default: true\nignores:\n  - skip.md\n"}
    repo = build(tmp_path, base, {"skip.md": BAD, "keep.md": "# Keep\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_second_run_without_recorder_is_refused(tmp_path: Path) -> None:
    """``classify`` fails closed when the second run never loaded the gate's recorder."""
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir()
    work.mkdir()
    (snap / "b.md").write_text("# B\n", encoding="utf-8")
    (work / "skipped.z").write_bytes(b"b.md\0")
    (work / "linted2.z").write_bytes(b"")
    result = subprocess.run(
        [sys.executable, "-I", str(SNAPSHOT), "classify", str(snap), str(work)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode != 0 and "never loaded" in result.stderr, result.stderr

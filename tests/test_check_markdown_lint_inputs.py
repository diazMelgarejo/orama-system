"""check_markdown_lint.sh: where the gate's inputs come from (config dependencies, package options, index).

Covers an unchanged Markdown ``extends`` target, root ``package.json`` options on linters that ignore
them, the recorder load marker, one frozen index for every read, and a relative scratch directory.
Fixtures live in ``markdown_lint_testlib``.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from markdown_lint_testlib import BAD, SNAPSHOT, build, clean_git_env, gate, linter

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter

RULES = '{"default":true}\n'


def materialize(repo: Path, staged: list[str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run ``materialize`` (no linter) in ``repo`` for the given staged Markdown paths.

    Like the wrapper, this writes the staged documents into the snapshot first.
    """
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir()
    work.mkdir()
    for name in staged:
        blob = subprocess.run(["git", "cat-file", "blob", ":" + name], cwd=repo, env=clean_git_env(),
                              capture_output=True, timeout=120, check=True).stdout
        (snap / name).parent.mkdir(parents=True, exist_ok=True)
        (snap / name).write_bytes(blob)
    (work / "staged.z").write_bytes(b"".join(name.encode() + b"\0" for name in staged))
    return subprocess.run(
        [sys.executable, "-I", str(SNAPSHOT), "materialize", str(snap), str(work)],
        cwd=repo, env=clean_git_env(), capture_output=True, text=True, timeout=120, check=False,
    )


def test_unchanged_markdown_extends_target_is_refused_not_linted(tmp_path: Path) -> None:
    """An `extends` target named *.md would enter the '**/*.md' enumeration unstaged; refuse it."""
    repo = build(
        tmp_path / "r",
        {".markdownlint-cli2.jsonc": '{"config":{"extends":"./rules.md"}}\n', "rules.md": RULES},
        {"a.md": "# A\n"},
    )
    result = materialize(repo, ["a.md"], tmp_path)
    assert result.returncode != 0, result.stderr
    assert "rules.md" in result.stderr and "Markdown" in result.stderr, result.stderr


def test_staged_markdown_extends_target_is_still_accepted(tmp_path: Path) -> None:
    """A dependency that is itself a staged document is a lint target anyway, so nothing is refused."""
    repo = build(
        tmp_path / "r",
        {".markdownlint-cli2.jsonc": '{"config":{"extends":"./rules.md"}}\n', "rules.md": RULES},
        {"rules.md": RULES + "\n"},
    )
    result = materialize(repo, ["rules.md"], tmp_path)
    assert result.returncode == 0, result.stderr


def test_override_dependencies_are_materialized_from_index(tmp_path: Path) -> None:
    """Override rule chains are copied even when the installed linter ignores overrides."""
    repo = build(
        tmp_path / "r",
        {".markdownlint-cli2.jsonc": '{"overrides":[{"config":{"extends":"./rules/a.json"}}]}',
         "rules/a.json": '{"extends":"./b.json"}', "rules/b.json": '{"MD013":true}'},
        {"a.md": "# A\n"},
        worktree={"rules/b.json": '{"MD013":false}'},
    )
    result = materialize(repo, ["a.md"], tmp_path)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "snap/rules/a.json").read_text() == '{"extends":"./b.json"}'
    assert (tmp_path / "snap/rules/b.json").read_text() == '{"MD013":true}'


def test_package_json_rule_changes_are_honored_by_every_linter(tmp_path: Path, linter: Path) -> None:
    """Root package.json options reach the linter even on releases that no longer read package.json."""
    repo = build(
        tmp_path,
        {"package.json": '{"name":"x","markdownlint-cli2":{"config":{"default":true,"MD018":false,"MD041":false}}}\n'},
        {"bad.md": BAD},
    )
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "MD018" not in result.stderr, result.stderr


def test_package_json_rule_settings_apply_a_stricter_rule(tmp_path: Path, linter: Path) -> None:
    """The package.json rule settings (not the defaults) decide: a 20-column limit fails a longer line."""
    repo = build(
        tmp_path,
        {"package.json": '{"markdownlint-cli2":{"config":{"default":true,"MD013":{"line_length":20}}}}\n'},
        {"long.md": "# Title\n\nthis line is longer than twenty characters\n"},
    )
    result = gate(repo, linter)
    assert result.returncode != 0 and "MD013" in result.stderr, result.stderr


def verify_without_marker(tmp_path: Path, lint_out: str) -> subprocess.CompletedProcess[str]:
    """Run ``verify`` for one staged, processed file but with no ``recorder.loaded`` marker."""
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir()
    work.mkdir()
    (work / "staged.z").write_bytes(b"a.md\0")
    (work / "linted.z").write_bytes(f"{snap.resolve()}/a.md".encode() + b"\0")
    (work / "lint.out").write_bytes(lint_out.encode())  # the linter ends lines with "\n" everywhere
    return subprocess.run(
        [sys.executable, "-I", str(SNAPSHOT), "verify", str(snap), str(work)],
        capture_output=True, text=True, timeout=120, check=False,
    )


def test_verifier_requires_the_recorder_marker_even_with_a_count_line(tmp_path: Path) -> None:
    """A well-formed 'Linting: 1 file(s)' proves nothing when the recorder never loaded."""
    result = verify_without_marker(tmp_path, "Linting: 1 file(s)\n")
    assert result.returncode != 0 and "recorder never ran" in result.stderr, result.stderr


def test_verifier_accepts_a_loaded_recorder_with_zero_entries(tmp_path: Path) -> None:
    """A loaded recorder that recorded nothing (everything ignored) stays acceptable."""
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir()
    work.mkdir()
    (work / "staged.z").write_bytes(b"a.md\0")
    (work / "linted.z").write_bytes(b"")
    (work / "lint.out").write_bytes(b"Linting: 0 file(s)\n")
    (work / "recorder.loaded").write_text("1", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-I", str(SNAPSHOT), "verify", str(snap), str(work)],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stderr


def restaging_git(shim_dir: Path, repo: Path) -> Path:
    """A ``git`` shim that, right after the first ``diff``, restages the root config in the LIVE index."""
    real = subprocess.run(["bash", "-c", "command -v git"], capture_output=True, text=True, check=True)
    shim_dir.mkdir(exist_ok=True)
    shim = shim_dir / "git"
    shim.write_text(
        "#!/bin/bash\n"
        f'"{real.stdout.strip()}" "$@"\nrc=$?\n'
        f'marker="{shim_dir}/done"\n'
        'if [ "$1" = diff ] && [ ! -e "$marker" ]; then\n'
        '  : >"$marker"\n'
        f'  printf \'{{"config":{{"default":false}}}}\\n\' >"{repo}/.markdownlint-cli2.jsonc"\n'
        f'  (unset GIT_INDEX_FILE; cd "{repo}" && "{real.stdout.strip()}" add .markdownlint-cli2.jsonc)\n'
        "fi\n"
        'exit "$rc"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return shim_dir


def test_blobs_and_configuration_come_from_one_index_snapshot(tmp_path: Path, linter: Path) -> None:
    """A restage between the blob read and the config read must not mix document and configuration."""
    repo = build(tmp_path, staged={"bad.md": BAD})
    shim = restaging_git(tmp_path / "shim", repo)
    result = gate(repo, linter, {"PATH": f"{shim}:{linter}:{os.environ['PATH']}"})
    assert (shim / "done").exists(), "the restage shim never fired"
    assert result.returncode != 0 and "MD018" in result.stderr, result.stderr


def test_relative_tmpdir_is_resolved_before_the_linter_changes_directory(
    tmp_path: Path, linter: Path
) -> None:
    """TMPDIR=scratch (relative to the repository root) must still find the gate config and recorder."""
    repo = build(tmp_path, staged={"ok.md": "# Ok\n"})
    (repo / "scratch").mkdir()
    result = gate(repo, linter, {"TMPDIR": "scratch"})
    assert result.returncode == 0, result.stderr
    assert "Linting: 1 file" in result.stderr, result.stderr
    assert not any((repo / "scratch").iterdir()), "the scratch directory was not cleaned up"

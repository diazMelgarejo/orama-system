"""Unit tests for scripts/git/private_literal_gate.py (fake values only)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

import pytest

GATE = Path(__file__).resolve().parents[1] / "scripts" / "git" / "private_literal_gate.py"


def _load_gate() -> ModuleType:
    """Load the gate module by path, as downstream repo hygiene does."""
    spec = importlib.util.spec_from_file_location("private_literal_gate_under_test", GATE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate = _load_gate()


def _local_env_vars() -> tuple[str, ...]:
    """Return the repository-local variables git lists (they must never leak into fixtures)."""
    fallback = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR")
    try:
        proc = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return fallback
    return tuple(proc.stdout.split()) or fallback


LOCAL_ENV_VARS = _local_env_vars()


def _git_env() -> dict[str, str]:
    """Return the environment for fixture git calls: no caller repository variables."""
    return {name: value for name, value in os.environ.items() if name not in LOCAL_ENV_VARS}


def _run_git(repo: Path, *args: str, check: bool = True, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run ``git -C repo ...`` with an isolated environment and return the text result."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=check,
        capture_output=True,
        text=True,
        input=stdin,
        env=_git_env(),
    )

WORD = "zzsample"
STEM = "zzmachinestem"
BASE_REGISTRY = f"forbidden_attribution={STEM}\nverboten_word={WORD}\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove registry, CI and repository-local git variables; point git config at temp files."""
    for name in ("OPENCLAW_VERBOTEN_LITERALS", "OPENCLAW_ROOT", "GITHUB_ACTIONS", gate.REQUIRED_ENV, *LOCAL_ENV_VARS):
        monkeypatch.delenv(name, raising=False)
    global_config = tmp_path / "empty-gitconfig"
    system_config = tmp_path / "empty-system-gitconfig"
    global_config.touch()
    system_config.touch()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system_config))


def _registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str = BASE_REGISTRY) -> Path:
    """Write a registry file under tmp_path and point OPENCLAW_VERBOTEN_LITERALS at it."""
    path = tmp_path / "registry.local"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(path))
    return path


def test_word_blocked_whole_word_case_insensitive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Blocks a verboten word as a whole word in any case, but not inside longer words."""
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"ok\nuse {WORD} here\n", reg) == [2]
    assert gate.scan_text("a.md", f"{WORD.upper()}\n", reg) == [1]
    assert gate.scan_text("a.md", f"{WORD}extra and prefix{WORD}\n", reg) == []


def test_stem_blocked_as_substring_in_any_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Blocks a forbidden attribution stem as a substring in any case."""
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"x{STEM}y\n", reg) == [1]
    assert gate.scan_text("a.md", f"{STEM.upper()}\n", reg) == [1]


def test_path_fragments_only_apply_under_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Applies path fragments to files under .agent/ only."""
    _registry(tmp_path, monkeypatch, "verboten_path_fragment=zzfrag\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text(".agent/notes.md", "see zzfrag here\n", reg) == [1]
    assert gate.scan_text("docs/notes.md", "see zzfrag here\n", reg) == []


def test_identity_keys_only_with_opt_in_and_exemptions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks owner identity keys only when the caller opts in, honouring exempt paths."""
    _registry(tmp_path, monkeypatch, "owner_name=zzowner\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "zzowner\n", reg) == []
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths=set()) == [1]
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths={"a.md"}) == []


def test_phone_matches_grouped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Matches a registered phone number written with grouped digits."""
    _registry(tmp_path, monkeypatch, "private_phone=447700900456\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "call 44 7700 900456\n", reg) == [1]


def test_value_containing_hash_loads_whole_and_comments_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps a quoted value with a hash whole and skips full-line comments."""
    _registry(tmp_path, monkeypatch, '# a comment\n  # indented comment\nverboten_word="zz#word"\n')
    reg = gate.load_registry(tmp_path)
    assert reg.get("verboten_word") == ("zz#word",)
    assert reg.key_count == 1


def test_cli_hit_report_has_path_line_and_no_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reports path and line of a hit with exit 1 and never prints the matched values."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_git_env())
    (repo / "doc.md").write_text(f"clean\nline {WORD} and {STEM}\n", encoding="utf-8")
    _run_git(repo, "add", "doc.md")
    result = subprocess.run(
        [sys.executable, str(GATE), "--staged", "--repo", str(repo)], capture_output=True, text=True, env=os.environ
    )
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert "private verboten literal in doc.md:2" in out
    assert WORD not in out and STEM not in out
    assert "configured (2 keys)" in out


def test_staged_scan_uses_index_not_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scans the staged blob, so a later clean worktree edit does not hide a staged hit."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_git_env())
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    _run_git(repo, "add", "doc.md")
    (repo / "doc.md").write_text("clean\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    assert gate.main(["--tracked", "--repo", str(repo)]) == 0


def test_staged_scan_covers_a_type_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A symlink replaced by a regular file is a type change (T), not a modification (M);
    # commit-tree still records the new file's bytes, so the gate must read them.
    """Scans the new file bytes when a symlink is replaced by a regular file (type change)."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_git_env())
    _symlink(repo, "doc.md", "elsewhere")
    subprocess.run([*git, "commit", "-q", "-m", "link"], check=True, env=_git_env())
    (repo / "doc.md").unlink()
    # With core.symlinks=false a plain ``add`` would keep the symlink mode.
    subprocess.run([*git, "rm", "-q", "--cached", "doc.md"], check=True, env=_git_env())
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    subprocess.run([*git, "add", "doc.md"], check=True, env=_git_env())
    status = subprocess.run([*git, "diff", "--cached", "--name-status"], capture_output=True, text=True, check=True, env=_git_env())
    assert status.stdout.startswith("T")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1


def test_status_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Labels the registry configured, empty, unreadable, missing or not provisioned (CI)."""
    path = _registry(tmp_path, monkeypatch)
    assert gate.registry_status(root=tmp_path) == "configured (2 keys)"
    path.write_text("# only comments\n", encoding="utf-8")
    assert gate.registry_status(root=tmp_path) == "empty"
    path.write_bytes(b"\xff\xfe\xfa bad")
    assert gate.registry_status(root=tmp_path) == "unreadable"
    path.unlink()
    assert gate.registry_status(root=tmp_path) == "missing"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert gate.registry_status(root=tmp_path) == "not provisioned (CI)"


def test_required_with_missing_registry_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Exits 1 with the incomplete-registry error when required and the registry is missing."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1
    assert "private literal registry missing or incomplete" in capsys.readouterr().err


def test_required_with_incomplete_registry_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exits 1 when required and the registry lacks the forbidden_attribution key."""
    _registry(tmp_path, monkeypatch, f"verboten_word={WORD}\n")
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_required_via_global_git_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Treats the global git config marker as opting in to the required gate."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.is_required() is False
    subprocess.run(["git", "config", "--global", gate.REQUIRED_GIT_CONFIG, "true"], check=True, env=_git_env())
    assert gate.is_required() is True
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_not_required_with_missing_registry_exits_0_with_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Exits 0 and reports status missing when the gate is not required."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 0
    assert "private-literal registry: missing" in capsys.readouterr().err


def test_inline_comment_is_stripped_and_bare_token_still_matches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Strips a whitespace-preceded inline comment and still matches the bare token."""
    _registry(tmp_path, monkeypatch, f"forbidden_attribution={STEM} # operator note\nverboten_word={WORD}\t# tab note\n")
    reg = gate.load_registry(tmp_path)
    assert reg.get("forbidden_attribution") == (STEM,)
    assert reg.get("verboten_word") == (WORD,)
    assert gate.scan_text("a.md", f"x {STEM} y\n", reg) == [1]
    assert gate.scan_text("a.md", f"use {WORD}\n", reg) == [1]


def test_unquoted_embedded_hash_is_a_content_free_syntax_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``word#note`` is ambiguous (old comment or literal hash), so it is refused, never half-stored.

    The old parser cut at any ``#`` and protected ``word``; reading it whole would silently stop
    protecting ``word``. A syntax error fails the gate in every mode until the line is fixed.
    """
    _registry(tmp_path, monkeypatch, f"forbidden_attribution={STEM}\nverboten_word={WORD}#note\n")
    reg = gate.load_registry(tmp_path)
    assert reg.errors == (f"line 2: {gate.ERR_EMBEDDED_HASH}",)
    assert reg.get("verboten_word") == ()
    message = gate.registry_problem(reg)
    assert message is not None and "line 2" in message
    assert WORD not in message and STEM not in message
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.require_usable_registry(reg) == message


def test_quoted_value_keeps_an_embedded_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The quoted form is the way to store a literal ``#``."""
    _registry(tmp_path, monkeypatch, 'verboten_word="zz#tail"\n')
    reg = gate.load_registry(tmp_path)
    assert reg.errors == ()
    assert reg.get("verboten_word") == ("zz#tail",)


def test_quoted_value_keeps_space_hash_and_escapes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps spaces, hashes and the two escapes inside a double-quoted value."""
    _registry(
        tmp_path,
        monkeypatch,
        'forbidden_attribution="zz #keep" # trailing note\nverboten_word="zz\\"q\\\\r"\n',
    )
    reg = gate.load_registry(tmp_path)
    assert reg.get("forbidden_attribution") == ("zz #keep",)
    assert reg.get("verboten_word") == ('zz"q\\r',)


def test_full_line_indented_comment_ignored_and_empty_values_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignores indented comment lines and drops empty values, leaving an empty registry."""
    _registry(tmp_path, monkeypatch, "   \t# note\nverboten_word=\nforbidden_attribution= # only a note\n")
    reg = gate.load_registry(tmp_path)
    assert reg.key_count == 0
    assert reg.state == gate.STATE_EMPTY


def test_status_counts_inline_comments_without_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Status shows the inline comment count and never the registered values."""
    _registry(
        tmp_path,
        monkeypatch,
        f'forbidden_attribution={STEM} # n1\nverboten_word={WORD} # n2\nprivate_phone="zz#1"\n# full line\n',
    )
    status = gate.registry_status(root=tmp_path)
    assert status == "configured (3 keys, 2 inline comments)"
    assert STEM not in status and WORD not in status


def test_require_usable_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Returns the problem only when the gate is required and the registry is unusable."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) is None
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) == gate.INCOMPLETE_MESSAGE
    _registry(tmp_path, monkeypatch)
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) is None


def test_path_hygiene_exemption_skips_only_fragments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exempts the path redactor source from path fragments only; other keys still apply."""
    _registry(
        tmp_path,
        monkeypatch,
        f"forbidden_attribution={STEM}\nverboten_word={WORD}\nverboten_path_fragment=zzfrag\n",
    )
    reg = gate.load_registry(tmp_path)
    exempt = ".agent/memory/path_hygiene.py"
    assert gate.PATH_FRAGMENT_EXEMPT_PATHS == frozenset({exempt})
    assert gate.scan_text(exempt, "pattern zzfrag here\n", reg) == []
    assert gate.scan_text(exempt, f"word {WORD}\n", reg) == [1]
    assert gate.scan_text(exempt, f"x {STEM}\n", reg) == [1]
    assert gate.scan_text(".agent/memory/other.py", "pattern zzfrag here\n", reg) == [1]


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        (f'verboten_word="{WORD}', "unterminated quoted value"),
        (f'verboten_word="{WORD}\\"', "unterminated quoted value"),
        (f'verboten_word="{WORD}"x', "unexpected text after closing quote"),
        (f'verboten_word="{WORD}"#note', "unexpected text after closing quote"),
        (f'verboten_word="{WORD}" more', "unexpected text after closing quote"),
    ],
)
def test_malformed_quoted_value_is_a_content_free_syntax_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, problem: str) -> None:
    """A malformed quoted value is never stored; the error names the line and class only."""
    _registry(tmp_path, monkeypatch, f"forbidden_attribution={STEM}\n{line}\n")
    reg = gate.load_registry(tmp_path)
    assert reg.errors == (f"line 2: {problem}",)
    assert reg.get("verboten_word") == ()
    message = gate.registry_problem(reg)
    assert message is not None and "line 2" in message
    assert WORD not in message and STEM not in message
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.require_usable_registry(reg) == message


def test_valid_quoted_forms_have_no_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Escapes, a trailing note, trailing whitespace and an empty quoted value are not errors."""
    _registry(
        tmp_path,
        monkeypatch,
        f'forbidden_attribution="{STEM}"   \nverboten_word="a\\"b\\\\" # note\nprivate_phone=""\n',
    )
    reg = gate.load_registry(tmp_path)
    assert reg.errors == ()
    assert reg.get("verboten_word") == ('a"b\\',)
    assert reg.get("private_phone") == ()


def test_cli_fails_closed_on_syntax_error_even_when_not_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The CLI exits 1 on a malformed registry without the opt-in, naming only line and class."""
    _registry(tmp_path, monkeypatch, f'forbidden_attribution={STEM}\nverboten_word="{WORD}\n')
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_git_env())
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "line 2: unterminated quoted value" in err
    assert WORD not in err and STEM not in err


def _staged_repo(tmp_path: Path, files: Mapping[str, str]) -> Path:
    """Create a git repo under tmp_path, stage ``files`` (path -> text) and return it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_git_env())
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        _run_git(repo, "add", "--", rel)
    return repo


IDENTITY_REGISTRY = BASE_REGISTRY + "owner_name=zzowner\n"
EXEMPT_LIST = "# exempt paths\n\n./docs/allowed.md\nnotes/ok.md\n"


def test_load_identity_exempt_list_parses_staged_and_worktree(tmp_path: Path) -> None:
    """The list parser ignores blanks and comments, and reads the index or the worktree as asked."""
    repo = _staged_repo(tmp_path, {"exempt.txt": EXEMPT_LIST})
    (repo / "exempt.txt").write_text("changed.md\n", encoding="utf-8")
    assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=True) == frozenset(
        {"docs/allowed.md", "notes/ok.md"}
    )
    assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=False) == frozenset({"changed.md"})


@pytest.mark.parametrize("staged", [True, False])
def test_load_identity_exempt_list_missing_fails_closed(tmp_path: Path, staged: bool) -> None:
    """A missing list raises RuntimeError rather than returning an empty set."""
    repo = _staged_repo(tmp_path, {"a.md": "x\n"})
    with pytest.raises(RuntimeError, match="not found"):
        gate.load_identity_exempt_list(repo, "absent.txt", staged=staged)
    with pytest.raises(RuntimeError, match="repo-relative"):
        gate.load_identity_exempt_list(repo, "../escape.txt", staged=staged)


def test_staged_identity_checked_in_index_blob_not_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The staged blob holds the identity, the worktree copy is clean: hit as path:line, no value."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\nowner zzowner here\n", "exempt.txt": EXEMPT_LIST})
    (repo / "doc.md").write_text("clean\nclean\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo)]) == 0
    capsys.readouterr()
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 1
    err = capsys.readouterr().err
    assert "private verboten literal in doc.md:2" in err
    assert "zzowner" not in err


def test_staged_identity_exempt_path_has_no_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A path named in the staged list is not checked for the identity keys."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"docs/allowed.md": "zzowner\n", "exempt.txt": EXEMPT_LIST})
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 0


def test_staged_exempt_list_is_read_from_the_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Editing the list in the worktree only does not widen the exemptions."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "other.md\n"})
    (repo / "exempt.txt").write_text("doc.md\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 1


def test_identity_exempt_list_missing_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """A missing list makes both modes exit 1 with a clear message."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    for mode in ("--staged", "--tracked"):
        assert gate.main([mode, "--repo", str(repo), "--identity-exempt-list", "absent.txt"]) == 1
        assert "identity exempt list absent.txt not found" in capsys.readouterr().err


def test_tracked_identity_uses_worktree_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With --tracked the identity keys and the list both come from the worktree."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "doc.md\n"})
    assert gate.main(["--tracked", "--repo", str(repo)]) == 0
    assert gate.main(["--tracked", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 0
    (repo / "exempt.txt").write_text("other.md\n", encoding="utf-8")
    assert gate.main(["--tracked", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 1


def test_identity_exempt_list_rejected_with_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The option is only valid with --staged or --tracked."""
    _registry(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        gate.main(["--status", "--identity-exempt-list", "x.txt"])


def _fingerprint(repo_dir: Path) -> dict[str, bytes]:
    """Snapshot HEAD, config and index bytes of a foreign repository's git directory."""
    return {name: (repo_dir / ".git" / name).read_bytes() for name in ("HEAD", "config", "index")}


def test_fixtures_ignore_callers_git_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fixture git commands never touch a repository the caller's GIT_* variables point at."""
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    subprocess.run(["git", "init", "-q", str(foreign)], check=True)
    (foreign / "keep.txt").write_text("keep\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(foreign), "add", "keep.txt"], check=True)
    before = _fingerprint(foreign)
    monkeypatch.setenv("GIT_DIR", str(foreign / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(foreign / ".git" / "index"))
    monkeypatch.setenv("GIT_WORK_TREE", str(foreign))
    (tmp_path / "work").mkdir()
    _staged_repo(tmp_path / "work", {"a.md": "x\n"})
    assert _fingerprint(foreign) == before


MALFORMED_REGISTRY = f'forbidden_attribution={STEM}\nverboten_word="{WORD}\n'


# --- exemption list input --------------------------------------------------------------


# Hides any ``orama-system`` directory above the temp folder (a developer's home may hold one),
# which would otherwise win over OPENCLAW_ROOT.
_NO_ANCESTOR_WORKSPACE = """
import pathlib, runpy, sys
is_dir = pathlib.Path.is_dir
pathlib.Path.is_dir = lambda self, *a, **k: self.name != "orama-system" and is_dir(self, *a, **k)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def _cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run the gate CLI against ``repo`` with the fixture environment."""
    return subprocess.run(
        [sys.executable, "-c", _NO_ANCESTOR_WORKSPACE, str(GATE), "--repo", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=_git_env(),
    )


def _index_entry(repo: Path, name: str, data: bytes, mode: str = "100644") -> None:
    """Add ``name`` to the index with no worktree file, so any OS can hold the name or mode."""
    oid = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=data, check=True, capture_output=True, env=_git_env(),
    ).stdout.decode("ascii").strip()
    # protectNTFS (on by default in Git for Windows) refuses such names in a new index entry.
    _run_git(repo, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", f"{mode},{oid},{name}")


def _stage_any_name(repo: Path, name: str, text: str) -> None:
    """Write and stage ``name``; index only where this filesystem cannot hold that name."""
    if not (os.sep == "\\" and "\\" in name):
        try:
            (repo / name).write_bytes(text.encode())
        except OSError:
            pass
        else:
            _run_git(repo, "add", "--", name)
            return
    _index_entry(repo, name, text.encode())


@pytest.mark.parametrize("mode", ["--staged", "--tracked"])
def test_exempt_list_explicitly_empty_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """An explicit empty argument is a safe error, not a silent skip of the owner keys."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n"})
    omitted = _cli(repo, mode)
    assert omitted.returncode == 0
    result = _cli(repo, mode, "--identity-exempt-list", "")
    assert result.returncode != 0
    assert "zzowner" not in result.stdout + result.stderr


@pytest.mark.parametrize("mode", ["--staged", "--tracked"])
def test_exempt_list_valid_but_empty_checks_all_owner_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """A real file with zero entries exempts nothing, so every path is checked."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "# nothing exempt\n"})
    result = _cli(repo, mode, "--identity-exempt-list", "exempt.txt")
    assert result.returncode == 1
    assert "private verboten literal in doc.md:1" in result.stderr


def _symlink(repo: Path, name: str, target: str) -> None:
    """Stage ``name`` as a symlink to ``target``.

    Without the privilege to create one, do what Git for Windows does with
    ``core.symlinks=false``: the index says symlink, the worktree holds a plain file.
    """
    try:
        (repo / name).symlink_to(target)
    except OSError:
        (repo / name).write_bytes(target.encode())
        _index_entry(repo, name, target.encode("utf-8"), "120000")
    else:
        _run_git(repo, "add", "--", name)


def _commit_exempt_variants(tmp_path: Path) -> Path:
    """Stage a symlink, a directory entry and a real file, each usable as an exempt-list path."""
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n", "real.txt": "x.md\n", "adir/inner.txt": "x.md\n"})
    _symlink(repo, "link.txt", "real.txt")
    _symlink(repo, "dirlink", "adir")
    return repo


@pytest.mark.parametrize("mode", ["--staged", "--tracked"])
@pytest.mark.parametrize("name", ["absent.txt", "link.txt", "adir", "dirlink/inner.txt"])
def test_exempt_list_rejects_missing_symlink_directory_and_symlinked_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, name: str
) -> None:
    """Missing, symlink, directory, and symlinked-ancestor list paths all fail closed in both modes."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _commit_exempt_variants(tmp_path)
    result = _cli(repo, mode, "--identity-exempt-list", name)
    assert result.returncode == 1
    out = result.stdout + result.stderr
    assert "identity exempt list" in out
    assert "zzowner" not in out and STEM not in out and WORD not in out


def test_exempt_list_rejects_unmerged_staged_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An index with conflict stages for the list path is not a usable list."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    blob = _run_git(repo, "hash-object", "-w", "--stdin", stdin="doc.md\n").stdout.strip()
    _run_git(repo, "update-index", "--force-remove", "--", "doc.md")
    # Bytes: text mode would end each path with a carriage return on Windows.
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--index-info"],
        input="".join(f"100644 {blob} {stage}\tconflicted.txt\n" for stage in (1, 2, 3)).encode("ascii"),
        check=True, env=_git_env(),
    )
    result = _cli(repo, "--staged", "--identity-exempt-list", "conflicted.txt")
    assert result.returncode == 1
    assert "unmerged" in result.stderr


def test_exempt_list_staged_rejects_non_regular_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A staged symlink entry is rejected by its mode, not followed."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _commit_exempt_variants(tmp_path)
    with pytest.raises(RuntimeError, match="regular file"):
        gate.load_identity_exempt_list(repo, "link.txt", staged=True)


def test_exempt_list_staged_executable_is_accepted(tmp_path: Path) -> None:
    """Mode 100755 is a regular file and is read by blob id."""
    repo = _staged_repo(tmp_path, {"exempt.txt": "x.md\n"})
    _run_git(repo, "update-index", "--chmod=+x", "--", "exempt.txt")
    assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=True) == frozenset({"x.md"})


def test_exempt_list_staged_uses_alternate_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The list is read from the index GIT_INDEX_FILE names, not the repository default."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "other.md\n"})
    alt = tmp_path / "alt-index"
    (repo / "exempt.txt").write_text("doc.md\n", encoding="utf-8")
    alt_env = {**_git_env(), "GIT_INDEX_FILE": str(alt)}
    subprocess.run(["git", "-C", str(repo), "read-tree", "HEAD"], env=alt_env, check=False)
    subprocess.run(["git", "-C", str(repo), "add", "--", "doc.md", "exempt.txt"], env=alt_env, check=True)
    default = _cli(repo, "--staged", "--identity-exempt-list", "exempt.txt")
    assert default.returncode == 1
    monkeypatch.setenv("GIT_INDEX_FILE", str(alt))
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 0


# --- full object ids -------------------------------------------------------------------

UNUSUAL_NAMES = ["-dash.md", "with space.md", "new\nline.md", "näive.md", "plain.md"]


def test_staged_blobs_read_by_full_id_with_short_abbrev_and_unusual_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """core.abbrev=4 must not shorten the ids used to read blobs; odd names survive intact."""
    repo = _staged_repo(tmp_path, {})
    _run_git(repo, "config", "core.abbrev", "4")
    for index, name in enumerate(UNUSUAL_NAMES):
        if "\n" not in name:
            _stage_any_name(repo, name, f"{STEM} {index}\n")
    for index in range(40):
        (repo / f"bulk{index}.txt").write_text(f"bulk {index}\n", encoding="utf-8")
    _run_git(repo, "add", "--", ".")
    # After ``add .``, which would stage the deletion of an entry with no worktree file.
    _stage_any_name(repo, "new\nline.md", f"{STEM} {UNUSUAL_NAMES.index('new' + chr(10) + 'line.md')}\n")
    blobs = dict(gate.staged_blobs(repo))
    assert set(UNUSUAL_NAMES) <= set(blobs)
    for index, name in enumerate(UNUSUAL_NAMES):
        assert blobs[name] == f"{STEM} {index}\n".encode()
    _registry(tmp_path, monkeypatch)
    assert gate.main(["--staged", "--repo", str(repo)]) == 1


def test_staged_blobs_pass_no_abbrev_and_check_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The raw diff is requested with --no-abbrev, and a failing cat-file raises instead of skipping."""
    repo = _staged_repo(tmp_path, {"a.md": "x\n"})
    calls: list[tuple[str, ...]] = []
    real = gate._git

    def spy(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
        """Record each git invocation and delegate."""
        calls.append(args)
        return real(root, *args)

    monkeypatch.setattr(gate, "_git", spy)
    list(gate.staged_blobs(repo))
    diff_call = next(call for call in calls if call[:2] == ("diff", "--cached"))
    assert "--no-abbrev" in diff_call

    def failing(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
        """Fail every cat-file call."""
        if args[0] == "cat-file":
            return subprocess.CompletedProcess(args, 1, b"", b"")
        return real(root, *args)

    monkeypatch.setattr(gate, "_git", failing)
    with pytest.raises(RuntimeError):
        list(gate.staged_blobs(repo))


def test_staged_blobs_reject_unexpected_raw_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An abbreviated id or an unknown mode in the raw diff fails closed."""
    repo = _staged_repo(tmp_path, {"a.md": "x\n"})
    for meta in (b":000000 100644 0000000 abc1234 A", b":000000 100755x 0000 0000 A"):
        def fake(root: Path, *args: str, _meta: bytes = meta) -> subprocess.CompletedProcess[bytes]:
            """Return one malformed raw record."""
            return subprocess.CompletedProcess(args, 0, _meta + b"\0a.md\0", b"")

        monkeypatch.setattr(gate, "_git", fake)
        with pytest.raises(RuntimeError):
            list(gate.staged_blobs(repo))


# --- safe diagnostics ------------------------------------------------------------------


def test_withheld_path_label_and_ordinary_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pathname matching the registry is withheld whole; ordinary paths keep path:line."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(
        tmp_path,
        {
            "dir/zzmachinestem-notes.md": f"{WORD}\n",
            f"x/{WORD}.md": f"{WORD}\n",
            "ok/plain.md": f"{WORD}\n",
            f"ok/{WORD}s.md": f"{WORD}\n",
        },
    )
    result = _cli(repo, "--staged")
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert "private verboten literal in <withheld-path-1>:1" in out
    assert "private verboten literal in <withheld-path-2>:1" in out
    assert "private verboten literal in ok/plain.md:1" in out
    # A longer word is not a whole-word match, so that path stays visible.
    assert f"private verboten literal in ok/{WORD}s.md:1" in out
    assert STEM not in out
    assert WORD not in out.replace(f"ok/{WORD}s.md", "")


def test_redactor_labels_are_stable_and_unique(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same withheld path always gets the same label; different ones get different labels."""
    _registry(tmp_path, monkeypatch)
    redactor = gate.PathRedactor(gate.load_registry(tmp_path))
    first = redactor.show("dir/zzmachinestem-notes.md")
    assert first == "<withheld-path-1>"
    assert redactor.show("dir/zzmachinestem-notes.md") == first
    assert redactor.show("other/ZZMACHINESTEM.txt") == "<withheld-path-2>"
    assert redactor.show("fine/path.md") == "fine/path.md"
    assert gate.format_finding("dir/zzmachinestem-notes.md", 7, redactor) == (
        "private verboten literal in <withheld-path-1>:7"
    )


def test_names_sharing_a_file_are_found_with_one_look_at_each(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Names differing only in case are not compared pair by pair; distinct files stay distinct."""
    word = "abcdefg"
    names = ["".join(c.upper() if mask >> i & 1 else c for i, c in enumerate(word)) for mask in range(2 ** len(word))]
    (tmp_path / word).write_text("x", encoding="utf-8")
    for name in names:
        if not (tmp_path / name).exists():
            os.link(tmp_path / word, tmp_path / name)
    looks: list[object] = []
    real_stat = os.stat

    def counted(path: object, *args: object, **kwargs: object) -> os.stat_result:
        looks.append(path)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(gate.os, "stat", counted)
    assert gate._shared_worktree_files(tmp_path, [*names, "missing", "MISSING", "alone"]) == set(names)
    assert len(looks) <= len(names) + 2


def test_diagnostic_scrubbing_respects_full_casefold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Branch diagnostics stay safe even when matching a token changes its Unicode length."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzStraße\n")
    redactor = gate.PathRedactor(gate.load_registry(tmp_path))
    assert redactor.scrub_message("## zzStraße") == "<withheld-literal>"
    assert redactor.scrub_message("## zzSTRASSE") == "## <withheld-literal>"
    assert redactor.scrub_message("## ordinary") == "## ordinary"


def test_redactor_escapes_control_characters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Control characters in displayed paths are escaped; output has no raw newline or ESC."""
    _registry(tmp_path, monkeypatch)
    redactor = gate.PathRedactor(gate.load_registry(tmp_path))
    shown = redactor.show("a\nb\x1bc\x7f.md")
    assert shown == "a\\nb\\x1bc\\x7f.md"
    assert redactor.show("\udcff.md") == "\\xff.md"


def test_cli_escapes_control_characters_in_finding_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A staged path with a newline is reported on one line with the newline escaped."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {})
    _stage_any_name(repo, "new\nline.md", f"{WORD}\n")
    result = _cli(repo, "--staged")
    assert result.returncode == 1
    assert "private verboten literal in new\\nline.md:1" in result.stderr


def test_read_error_messages_never_carry_a_registered_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """A failed blob read or list lookup names the path only through the redactor."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"dir/zzmachinestem-notes.md": "clean\n"})
    real = gate._git

    def failing(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
        """Fail every cat-file call."""
        if args[0] == "cat-file":
            return subprocess.CompletedProcess(args, 1, b"", b"")
        return real(root, *args)

    monkeypatch.setattr(gate, "_git", failing)
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "<withheld-path-1>" in err
    assert STEM not in err and WORD not in err
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "zzmachinestem-list.txt"]) == 1
    err = capsys.readouterr().err
    assert STEM not in err and "<withheld-path-" in err
    assert gate.main(["--tracked", "--repo", str(repo), "--identity-exempt-list", "zzmachinestem-list.txt"]) == 1
    err = capsys.readouterr().err
    assert STEM not in err and "<withheld-path-" in err


# --- literal backslash paths and content-free registry metadata errors --------------------


def test_scan_text_does_not_fold_a_literal_backslash_in_the_scanned_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A POSIX name containing a backslash is a distinct file; it never matches an exempt path."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    reg = gate.load_registry(tmp_path)
    exempt = frozenset({"docs/IDENTITY.md"})
    assert gate.scan_text("docs/IDENTITY.md", "zzowner\n", reg, exempt) == []
    assert gate.scan_text("docs\\IDENTITY.md", "zzowner\n", reg, exempt) == [1]


def test_exempt_list_entries_with_windows_separators_fold_but_scanned_paths_do_not(tmp_path: Path) -> None:
    """Documented rule: a backslash in an exempt-list ENTRY is a Windows-style separator."""
    repo = _staged_repo(tmp_path, {"exempt.txt": "docs\\IDENTITY.md\n"})
    for staged in (True, False):
        assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=staged) == frozenset({"docs/IDENTITY.md"})


def test_cli_scans_a_literal_backslash_filename_but_exempts_the_real_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end: docs/IDENTITY.md is exempt; the distinct file `docs\\IDENTITY.md` is reported."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"docs/IDENTITY.md": "zzowner\n", "exempt.txt": "docs/IDENTITY.md\n"})
    _stage_any_name(repo, "docs\\IDENTITY.md", "zzowner\n")
    for mode in ("--staged", "--tracked"):
        proc = _cli(repo, mode, "--identity-exempt-list", "exempt.txt")
        assert proc.returncode == 1, mode
        assert "IDENTITY.md" in proc.stderr and "zzowner" not in proc.stderr
        assert proc.stderr.count(":1") == 1, proc.stderr  # exactly one finding
    solo = tmp_path / "solo"
    solo.mkdir()
    only_real = _staged_repo(solo, {"docs/IDENTITY.md": "zzowner\n", "exempt.txt": "docs/IDENTITY.md\n"})
    assert _cli(only_real, "--staged", "--identity-exempt-list", "exempt.txt").returncode == 0


# --- tracked content the worktree cannot give ------------------------------------------


@pytest.mark.parametrize("name", ["a>b.md", 'say "x".md', "trailing.md.", "nul.md", "\u65e5.md"])
def test_tracked_reads_the_index_when_the_worktree_has_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A tracked name with no file of its own is scanned from the index, never skipped."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {"trailing.md": "clean\n"})
    _index_entry(repo, name, f"{WORD}\n".encode())
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert "private verboten literal in " in result.stderr and "Traceback" not in result.stderr


def test_tracked_scans_both_names_that_differ_only_in_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Where two tracked names share one worktree file, each is read from the index."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {"Doc.md": "clean\n"})
    _index_entry(repo, "doc.md", f"{WORD}\n".encode())
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert "private verboten literal in doc.md:1" in result.stderr


def _shared_pair(tmp_path: Path, upper: str, lower: str, worktree: str) -> Path:
    """Track Doc.md and doc.md with those index blobs, both opening one file holding ``worktree``."""
    repo = _staged_repo(tmp_path, {})
    (repo / "Doc.md").write_bytes(upper.encode())
    _run_git(repo, "add", "--", "Doc.md")
    _index_entry(repo, "doc.md", lower.encode())
    if not (repo / "doc.md").exists():  # a volume that keeps case needs a second link
        os.link(repo / "Doc.md", repo / "doc.md")
    (repo / "Doc.md").write_bytes(worktree.encode())
    assert gate._shared_worktree_files(repo, ["Doc.md", "doc.md"]) == {"Doc.md", "doc.md"}
    return repo


def test_tracked_scans_the_worktree_file_two_names_share(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A literal that is only in the modified shared file is found under both names."""
    _registry(tmp_path, monkeypatch)
    repo = _shared_pair(tmp_path, "clean\n", "also clean\n", f"clean\n{WORD}\n")
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert "private verboten literal in Doc.md:2" in result.stderr
    assert "private verboten literal in doc.md:2" in result.stderr


@pytest.mark.parametrize("holder", ["Doc.md", "doc.md"])
def test_tracked_scans_each_index_blob_of_a_shared_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, holder: str
) -> None:
    """A literal that is only in one name's index blob is found under that name alone."""
    _registry(tmp_path, monkeypatch)
    blobs = {"Doc.md": "clean\n", "doc.md": "clean\n", holder: f"{WORD}\n"}
    repo = _shared_pair(tmp_path, blobs["Doc.md"], blobs["doc.md"], "modified\n")
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert f"private verboten literal in {holder}:1" in result.stderr
    assert result.stderr.count("private verboten literal in") == 1, result.stderr


def test_tracked_reports_each_shared_line_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A line hit in both the shared file and an index blob is one finding per name."""
    _registry(tmp_path, monkeypatch)
    repo = _shared_pair(tmp_path, f"{WORD}\nupper\n", f"{WORD}\nlower\n", f"{WORD}\nmodified\n")
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert result.stderr.count("private verboten literal in Doc.md:1") == 1, result.stderr
    assert result.stderr.count("private verboten literal in doc.md:1") == 1, result.stderr


def test_tracked_skips_a_shared_blob_equal_to_the_file(tmp_path: Path) -> None:
    """Equal bytes are yielded once per name, not again from the index."""
    repo = _shared_pair(tmp_path, "same\n", "same\n", "same\n")
    assert sorted(gate.tracked_blobs(repo)) == [("Doc.md", b"same\n"), ("doc.md", b"same\n")]


def test_tracked_rejects_an_exempt_list_the_index_records_as_a_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``core.symlinks=false`` checks a symlink out as a plain file; it is still no list."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    (repo / "link.txt").write_bytes(b"doc.md")
    _index_entry(repo, "link.txt", b"doc.md", "120000")
    with pytest.raises(RuntimeError, match="symlink"):
        gate.load_identity_exempt_list(repo, "link.txt", staged=False)


@pytest.mark.parametrize("mode", ["--staged", "--tracked"])
@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"])
def test_wide_text_with_a_byte_order_mark_is_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str, mode: str
) -> None:
    """Text as Windows PowerShell 5.1 writes it is not mistaken for a binary file."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {})
    (repo / "wide.txt").write_bytes(f"\ufeffclean\r\n{WORD}\r\n".encode(encoding))
    _run_git(repo, "add", "--", "wide.txt")
    result = _cli(repo, mode)
    assert result.returncode == 1, result.stderr
    assert "private verboten literal in wide.txt:2" in result.stderr


# --- symbolic links ---------------------------------------------------------------------


@pytest.mark.parametrize("target", [f"../{WORD}/file.md", "doc.md"])
def test_tracked_scans_the_text_of_a_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    """The target text is what the repository publishes; the file behind the link is not read."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    _symlink(repo, "link.md", target)
    result = _cli(repo, "--tracked")
    assert result.returncode == (WORD in target), result.stderr
    assert ("private verboten literal in link.md:1" in result.stderr) is (WORD in target)


def test_tracked_yields_the_index_text_where_the_worktree_holds_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same rule on a system that cannot create a link: the path is made to look like one."""
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    _index_entry(repo, "link.md", b"doc.md", "120000")
    (repo / "link.md").write_bytes(b"content behind the link\n")
    monkeypatch.setattr(gate.os.path, "islink", lambda path: Path(path).name == "link.md")
    assert dict(gate.tracked_blobs(repo))["link.md"] == b"doc.md"


@pytest.mark.parametrize(("indexed", "worktree"), [(WORD, "clean"), ("clean", WORD)])
def test_tracked_scans_both_texts_of_a_link_checked_out_as_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, indexed: str, worktree: str
) -> None:
    """Git for Windows checks a link out as a plain file; an edit there hides nothing in the index."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    _index_entry(repo, "link.md", indexed.encode(), "120000")
    (repo / "link.md").write_bytes(worktree.encode())
    result = _cli(repo, "--tracked")
    assert result.returncode == 1, result.stderr
    assert result.stderr.count("private verboten literal in link.md:1") == 1


@pytest.mark.parametrize("mode", ["--staged", "--tracked"])
def test_a_link_target_is_never_taken_for_a_binary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Git stores any bytes as a target, also a NUL that no system can check out."""
    _registry(tmp_path, monkeypatch)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    _index_entry(repo, "link.md", f"\0/{WORD}/x".encode(), "120000")
    result = _cli(repo, mode)
    assert result.returncode == 1, result.stderr

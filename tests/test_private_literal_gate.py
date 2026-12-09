"""Unit tests for scripts/git/private_literal_gate.py (fake values only)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "scripts" / "git" / "private_literal_gate.py"
spec = importlib.util.spec_from_file_location("private_literal_gate_under_test", GATE)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gate
spec.loader.exec_module(gate)

WORD = "zzsample"
STEM = "zzmachinestem"
BASE_REGISTRY = f"forbidden_attribution={STEM}\nverboten_word={WORD}\n"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """Remove registry and CI env vars and point global git config at an empty file."""
    for name in ("OPENCLAW_VERBOTEN_LITERALS", "OPENCLAW_ROOT", "GITHUB_ACTIONS", gate.REQUIRED_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty-gitconfig"))


def _registry(tmp_path, monkeypatch, text=BASE_REGISTRY):
    """Write a registry file under tmp_path and point OPENCLAW_VERBOTEN_LITERALS at it."""
    path = tmp_path / "registry.local"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(path))
    return path


def test_word_blocked_whole_word_case_insensitive(tmp_path, monkeypatch):
    """Blocks a verboten word as a whole word in any case, but not inside longer words."""
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"ok\nuse {WORD} here\n", reg) == [2]
    assert gate.scan_text("a.md", f"{WORD.upper()}\n", reg) == [1]
    assert gate.scan_text("a.md", f"{WORD}extra and prefix{WORD}\n", reg) == []


def test_stem_blocked_as_substring_in_any_case(tmp_path, monkeypatch):
    """Blocks a forbidden attribution stem as a substring in any case."""
    _registry(tmp_path, monkeypatch)
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", f"x{STEM}y\n", reg) == [1]
    assert gate.scan_text("a.md", f"{STEM.upper()}\n", reg) == [1]


def test_path_fragments_only_apply_under_agent(tmp_path, monkeypatch):
    """Applies path fragments to files under .agent/ only."""
    _registry(tmp_path, monkeypatch, "verboten_path_fragment=zzfrag\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text(".agent/notes.md", "see zzfrag here\n", reg) == [1]
    assert gate.scan_text("docs/notes.md", "see zzfrag here\n", reg) == []


def test_identity_keys_only_with_opt_in_and_exemptions(tmp_path, monkeypatch):
    """Checks owner identity keys only when the caller opts in, honouring exempt paths."""
    _registry(tmp_path, monkeypatch, "owner_name=zzowner\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "zzowner\n", reg) == []
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths=set()) == [1]
    assert gate.scan_text("a.md", "zzowner\n", reg, identity_exempt_paths={"a.md"}) == []


def test_phone_matches_grouped(tmp_path, monkeypatch):
    """Matches a registered phone number written with grouped digits."""
    _registry(tmp_path, monkeypatch, "private_phone=447700900456\n")
    reg = gate.load_registry(tmp_path)
    assert gate.scan_text("a.md", "call 44 7700 900456\n", reg) == [1]


def test_value_containing_hash_loads_whole_and_comments_skipped(tmp_path, monkeypatch):
    """Keeps a value with an unspaced hash whole and skips full-line comments."""
    _registry(tmp_path, monkeypatch, "# a comment\n  # indented comment\nverboten_word=zz#word\n")
    reg = gate.load_registry(tmp_path)
    assert reg.get("verboten_word") == ("zz#word",)
    assert reg.key_count == 1


def test_cli_hit_report_has_path_line_and_no_values(tmp_path, monkeypatch):
    """Reports path and line of a hit with exit 1 and never prints the matched values."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").write_text(f"clean\nline {WORD} and {STEM}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "doc.md"], check=True)
    result = subprocess.run(
        [sys.executable, str(GATE), "--staged", "--repo", str(repo)], capture_output=True, text=True, env=os.environ
    )
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert "private verboten literal in doc.md:2" in out
    assert WORD not in out and STEM not in out
    assert "configured (2 keys)" in out


def test_staged_scan_uses_index_not_worktree(tmp_path, monkeypatch):
    """Scans the staged blob, so a later clean worktree edit does not hide a staged hit."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "doc.md"], check=True)
    (repo / "doc.md").write_text("clean\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    assert gate.main(["--tracked", "--repo", str(repo)]) == 0


def test_staged_scan_covers_a_type_change(tmp_path, monkeypatch):
    # A symlink replaced by a regular file is a type change (T), not a modification (M);
    # commit-tree still records the new file's bytes, so the gate must read them.
    """Scans the new file bytes when a symlink is replaced by a regular file (type change)."""
    _registry(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "doc.md").symlink_to("elsewhere")
    subprocess.run([*git, "add", "doc.md"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "link"], check=True)
    (repo / "doc.md").unlink()
    (repo / "doc.md").write_text(f"{STEM}\n", encoding="utf-8")
    subprocess.run([*git, "add", "doc.md"], check=True)
    status = subprocess.run([*git, "diff", "--cached", "--name-status"], capture_output=True, text=True, check=True)
    assert status.stdout.startswith("T")
    assert gate.main(["--staged", "--repo", str(repo)]) == 1


def test_status_labels(tmp_path, monkeypatch):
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


def test_required_with_missing_registry_exits_1(tmp_path, monkeypatch, capsys):
    """Exits 1 with the incomplete-registry error when required and the registry is missing."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1
    assert "private literal registry missing or incomplete" in capsys.readouterr().err


def test_required_with_incomplete_registry_exits_1(tmp_path, monkeypatch):
    """Exits 1 when required and the registry lacks the forbidden_attribution key."""
    _registry(tmp_path, monkeypatch, f"verboten_word={WORD}\n")
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_required_via_global_git_config(tmp_path, monkeypatch):
    """Treats the global git config marker as opting in to the required gate."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.is_required() is False
    subprocess.run(["git", "config", "--global", gate.REQUIRED_GIT_CONFIG, "true"], check=True)
    assert gate.is_required() is True
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_not_required_with_missing_registry_exits_0_with_status(tmp_path, monkeypatch, capsys):
    """Exits 0 and reports status missing when the gate is not required."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 0
    assert "private-literal registry: missing" in capsys.readouterr().err


def test_inline_comment_is_stripped_and_bare_token_still_matches(tmp_path, monkeypatch):
    """Strips a whitespace-preceded inline comment and still matches the bare token."""
    _registry(tmp_path, monkeypatch, f"forbidden_attribution={STEM} # operator note\nverboten_word={WORD}\t# tab note\n")
    reg = gate.load_registry(tmp_path)
    assert reg.get("forbidden_attribution") == (STEM,)
    assert reg.get("verboten_word") == (WORD,)
    assert gate.scan_text("a.md", f"x {STEM} y\n", reg) == [1]
    assert gate.scan_text("a.md", f"use {WORD}\n", reg) == [1]


def test_embedded_hash_without_whitespace_is_kept_whole(tmp_path, monkeypatch):
    """Keeps a value whose hash has no whitespace before it whole."""
    _registry(tmp_path, monkeypatch, "verboten_word=zz#tail\n")
    assert gate.load_registry(tmp_path).get("verboten_word") == ("zz#tail",)


def test_quoted_value_keeps_space_hash_and_escapes(tmp_path, monkeypatch):
    """Keeps spaces, hashes and the two escapes inside a double-quoted value."""
    _registry(
        tmp_path,
        monkeypatch,
        'forbidden_attribution="zz #keep" # trailing note\nverboten_word="zz\\"q\\\\r"\n',
    )
    reg = gate.load_registry(tmp_path)
    assert reg.get("forbidden_attribution") == ("zz #keep",)
    assert reg.get("verboten_word") == ('zz"q\\r',)


def test_full_line_indented_comment_ignored_and_empty_values_dropped(tmp_path, monkeypatch):
    """Ignores indented comment lines and drops empty values, leaving an empty registry."""
    _registry(tmp_path, monkeypatch, "   \t# note\nverboten_word=\nforbidden_attribution= # only a note\n")
    reg = gate.load_registry(tmp_path)
    assert reg.key_count == 0
    assert reg.state == gate.STATE_EMPTY


def test_status_counts_inline_comments_without_values(tmp_path, monkeypatch):
    """Status shows the inline comment count and never the registered values."""
    _registry(
        tmp_path,
        monkeypatch,
        f"forbidden_attribution={STEM} # n1\nverboten_word={WORD} # n2\nprivate_phone=zz#1\n# full line\n",
    )
    status = gate.registry_status(root=tmp_path)
    assert status == "configured (3 keys, 2 inline comments)"
    assert STEM not in status and WORD not in status


def test_require_usable_registry(tmp_path, monkeypatch):
    """Returns the problem only when the gate is required and the registry is unusable."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) is None
    monkeypatch.setenv(gate.REQUIRED_ENV, "1")
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) == gate.INCOMPLETE_MESSAGE
    _registry(tmp_path, monkeypatch)
    assert gate.require_usable_registry(gate.load_registry(tmp_path)) is None


def test_path_hygiene_exemption_skips_only_fragments(tmp_path, monkeypatch):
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
def test_malformed_quoted_value_is_a_content_free_syntax_error(tmp_path, monkeypatch, line, problem):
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


def test_valid_quoted_forms_have_no_errors(tmp_path, monkeypatch):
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


def test_cli_fails_closed_on_syntax_error_even_when_not_required(tmp_path, monkeypatch, capsys):
    """The CLI exits 1 on a malformed registry without the opt-in, naming only line and class."""
    _registry(tmp_path, monkeypatch, f'forbidden_attribution={STEM}\nverboten_word="{WORD}\n')
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert gate.main(["--staged", "--repo", str(repo)]) == 1
    err = capsys.readouterr().err
    assert "line 2: unterminated quoted value" in err
    assert WORD not in err and STEM not in err


def _staged_repo(tmp_path, files):
    """Create a git repo under tmp_path, stage ``files`` (path -> text) and return it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", rel], check=True)
    return repo


IDENTITY_REGISTRY = BASE_REGISTRY + "owner_name=zzowner\n"
EXEMPT_LIST = "# exempt paths\n\n./docs/allowed.md\nnotes/ok.md\n"


def test_load_identity_exempt_list_parses_staged_and_worktree(tmp_path):
    """The list parser ignores blanks and comments, and reads the index or the worktree as asked."""
    repo = _staged_repo(tmp_path, {"exempt.txt": EXEMPT_LIST})
    (repo / "exempt.txt").write_text("changed.md\n", encoding="utf-8")
    assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=True) == frozenset(
        {"docs/allowed.md", "notes/ok.md"}
    )
    assert gate.load_identity_exempt_list(repo, "exempt.txt", staged=False) == frozenset({"changed.md"})


@pytest.mark.parametrize("staged", [True, False])
def test_load_identity_exempt_list_missing_fails_closed(tmp_path, staged):
    """A missing list raises RuntimeError rather than returning an empty set."""
    repo = _staged_repo(tmp_path, {"a.md": "x\n"})
    with pytest.raises(RuntimeError, match="not found"):
        gate.load_identity_exempt_list(repo, "absent.txt", staged=staged)
    with pytest.raises(RuntimeError, match="repo-relative"):
        gate.load_identity_exempt_list(repo, "../escape.txt", staged=staged)


def test_staged_identity_checked_in_index_blob_not_worktree(tmp_path, monkeypatch, capsys):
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


def test_staged_identity_exempt_path_has_no_hit(tmp_path, monkeypatch):
    """A path named in the staged list is not checked for the identity keys."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"docs/allowed.md": "zzowner\n", "exempt.txt": EXEMPT_LIST})
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 0


def test_staged_exempt_list_is_read_from_the_index(tmp_path, monkeypatch):
    """Editing the list in the worktree only does not widen the exemptions."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "other.md\n"})
    (repo / "exempt.txt").write_text("doc.md\n", encoding="utf-8")
    assert gate.main(["--staged", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 1


def test_identity_exempt_list_missing_is_a_clear_error(tmp_path, monkeypatch, capsys):
    """A missing list makes both modes exit 1 with a clear message."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "clean\n"})
    for mode in ("--staged", "--tracked"):
        assert gate.main([mode, "--repo", str(repo), "--identity-exempt-list", "absent.txt"]) == 1
        assert "identity exempt list absent.txt not found" in capsys.readouterr().err


def test_tracked_identity_uses_worktree_list(tmp_path, monkeypatch):
    """With --tracked the identity keys and the list both come from the worktree."""
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    repo = _staged_repo(tmp_path, {"doc.md": "zzowner\n", "exempt.txt": "doc.md\n"})
    assert gate.main(["--tracked", "--repo", str(repo)]) == 0
    assert gate.main(["--tracked", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 0
    (repo / "exempt.txt").write_text("other.md\n", encoding="utf-8")
    assert gate.main(["--tracked", "--repo", str(repo), "--identity-exempt-list", "exempt.txt"]) == 1


def test_identity_exempt_list_rejected_with_status(tmp_path, monkeypatch):
    """The option is only valid with --staged or --tracked."""
    _registry(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        gate.main(["--status", "--identity-exempt-list", "x.txt"])

"""Tests for the shared Git pathname contract in scripts/review/repo_hygiene.py.

Contract: status is read as ``--porcelain=v1 -z`` bytes, patch headers are decoded from Git's
quoted spelling only outside hunks, and exemptions plus the run's single redactor see the complete
decoded path. Fixtures use only the synthetic markers ``zzsample`` and ``zzmachinestem``.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).parent.parent
HYGIENE_PATH = ROOT / "scripts" / "review" / "repo_hygiene.py"
# Assembled at run time so the tracked-address gate sees no literal in this file.
_LOOPBACK = ".".join(("127", "0", "0", "1"))
_ADDR_LINE = f"host {_LOOPBACK}\n"


def _load() -> ModuleType:
    """Load scripts/review/repo_hygiene.py as a fresh module by file path."""
    spec = importlib.util.spec_from_file_location("repo_hygiene_paths_under_test", HYGIENE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def hygiene() -> ModuleType:
    """A fresh repo_hygiene module."""
    return _load()


@pytest.fixture
def git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Isolate Git config (quotePath on, fixed identity) and return the child environment."""
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = t\n\temail = t@example.invalid\n[core]\n\tquotePath = true\n",
        encoding="utf-8",
    )
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    for name in ("OPENCLAW_ROOT", "OPENCLAW_VERBOTEN_LITERALS", "GITHUB_ACTIONS", "OPENCLAW_PRIVATE_LITERALS_REQUIRED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return dict(os.environ)


def _registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """Point the private-literal registry at ``text``."""
    registry = tmp_path / "registry.local"
    registry.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))


def _git(repo: Path, *args: str) -> None:
    """Run ``git -C repo args`` and fail loudly."""
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.DEVNULL)


def _repo(tmp_path: Path) -> Path:
    """Create an empty repository under ``tmp_path``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    return repo


def _write(repo: Path, name: str, text: str = "x\n") -> None:
    """Write ``text`` to ``name`` under ``repo``, creating parents."""
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _index_only(repo: Path, name: str, text: str = "x\n") -> None:
    """Add ``name`` to the index with no worktree file, so any OS can hold names like ``a -> b``."""
    oid = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=text.encode("utf-8"),
        check=True,
        stdout=subprocess.PIPE,
    ).stdout.decode("ascii").strip()
    # protectNTFS (on by default in Git for Windows) refuses ``>`` in a new index entry.
    _git(repo, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", f"100644,{oid},{name}")


def _commit_all(repo: Path) -> None:
    """Stage and commit everything (test repos only)."""
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")


def _status_text(hygiene: ModuleType, repo: Path) -> str:
    """Return the status summary lines joined."""
    return "\n".join(hygiene.report_status(repo))


# --- C-style unquoting ---------------------------------------------------------------------


def test_unquote_git_path_decodes_escapes_and_octal(hygiene: ModuleType) -> None:
    """Quoted spellings decode to the original bytes; unquoted text passes through."""
    assert hygiene.decode_git_path(r'"caf\303\251"') == "café"
    assert hygiene.decode_git_path(r'"a\tb\nc\\d\"e"') == 'a\tb\nc\\d"e'
    assert hygiene.decode_git_path(r'"\a\b\v\f\r"') == "\a\b\v\f\r"
    assert hygiene.decode_git_path("plain name.txt") == "plain name.txt"
    assert hygiene.decode_git_path(r'"\377"') == b"\xff".decode("utf-8", "surrogateescape")


def test_non_utf8_names_decode_without_relying_on_the_filesystem_handler(
    hygiene: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows' ``os.fsdecode`` rejects non-UTF-8 bytes; the path contract must not depend on it."""
    monkeypatch.setattr(os, "fsdecode", lambda raw: raw.decode("utf-8", "surrogatepass"))
    name = b"a\xff".decode("utf-8", "surrogateescape")

    assert hygiene.decode_git_path(r'"a\377"') == name
    assert hygiene.parse_status_z(b"R  a\xff\0a\xff\0") == [hygiene.StatusRecord("R ", name, name)]
    listed = subprocess.CompletedProcess([], 0, stdout=b"a\xff\0", stderr=b"")
    assert hygiene._nul_paths(listed, "git ls-files") == [name]


def test_unopenable_non_utf8_name_is_reported_not_skipped(
    hygiene: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the filesystem cannot express the byte, the name is an error, escaped for printing."""
    monkeypatch.setattr(hygiene.sys, "getfilesystemencodeerrors", lambda: "surrogatepass")
    name = b"a\xff".decode("utf-8", "surrogateescape")

    errors = hygiene.check_unscannable_names(["plain", name])

    assert len(errors) == 1
    assert errors[0].endswith(r"a\xff")


@pytest.mark.parametrize("bad", ['"unterminated', r'"bad\q"', r'"\40"', '"x"y"', r'"tail\\'])
def test_unquote_git_path_rejects_malformed(hygiene: ModuleType, bad: str) -> None:
    """A malformed quoted spelling raises instead of guessing (fail closed)."""
    with pytest.raises(ValueError):
        hygiene.decode_git_path(bad)


# --- status (-z) ---------------------------------------------------------------------------


def test_parse_status_z_consumes_rename_fields_in_git_order(hygiene: ModuleType) -> None:
    """``R``/``C`` records carry a second NUL field; other records do not."""
    data = b"## main\0R  new name\0old -> name\0?? a -> b.txt\0 M plain\0C  copy\0src\0"
    records = hygiene.parse_status_z(data)
    assert [(r.xy, r.path, r.orig) for r in records] == [
        ("##", "main", None),
        ("R ", "new name", "old -> name"),
        ("??", "a -> b.txt", None),
        (" M", "plain", None),
        ("C ", "copy", "src"),
    ]


@pytest.mark.parametrize("bad", [b"R  only-new\0", b"X\0", b"?? \0", b"?? no-terminator"])
def test_parse_status_z_rejects_malformed(hygiene: ModuleType, bad: bytes) -> None:
    """A truncated or malformed record raises (fail closed)."""
    with pytest.raises(ValueError):
        hygiene.parse_status_z(bad)


@pytest.mark.parametrize("sensitive", ["old", "new"])
def test_status_rename_withholds_either_endpoint(
    hygiene: ModuleType,
    git_env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sensitive: str,
) -> None:
    """A sensitive old name or a sensitive new name is withheld; the other stays visible."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    repo = _repo(tmp_path)
    old, new = ("zzsample-old.txt", "plain-new.txt") if sensitive == "old" else (
        "plain-old.txt",
        "zzsample-new.txt",
    )
    _write(repo, old)
    _commit_all(repo)
    _git(repo, "mv", old, new)

    out = _status_text(hygiene, repo)

    assert "zzsample" not in out
    assert "<withheld-path-1>" in out
    assert "plain-" in out
    assert " -> " in out


def test_status_ordinary_arrow_in_filename_is_not_split(
    hygiene: ModuleType,
    git_env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registered value containing ``->`` is withheld whole; a plain arrow name stays intact."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample -> tail\n")
    repo = _repo(tmp_path)
    _index_only(repo, "zzsample -> tail.txt")
    _index_only(repo, "left -> right.txt")

    out = _status_text(hygiene, repo)

    assert "zzsample" not in out
    assert "tail" not in out
    assert "<withheld-path-1>" in out
    assert "AD left -> right.txt" in out


def test_status_quoted_unicode_is_decoded_before_matching(
    hygiene: ModuleType,
    git_env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With core.quotePath=true a registered non-ASCII name is withheld, not shown as octal."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsamplé\n")
    repo = _repo(tmp_path)
    _write(repo, "zzsamplé.txt")
    _write(repo, "café.txt")

    out = _status_text(hygiene, repo)

    assert "zzsampl" not in out
    assert "<withheld-path-1>" in out
    assert "?? café.txt" in out


def test_status_failure_is_not_clean(
    hygiene: ModuleType, git_env: dict[str, str], tmp_path: Path
) -> None:
    """report_status raises on a git failure instead of returning a clean-looking line."""
    with pytest.raises(RuntimeError):
        hygiene.report_status(tmp_path / "not-a-repo")


# --- patch headers -------------------------------------------------------------------------


def test_diff_header_parser_decodes_quoted_paths_and_dev_null(hygiene: ModuleType) -> None:
    """``+++`` headers decode quoting, drop prefixes after decoding and honour /dev/null."""
    diff = (
        'diff --git "a/caf\\303\\251 -> x.md" "b/caf\\303\\251 -> x.md"\n'
        "--- /dev/null\n"
        '+++ "b/caf\\303\\251 -> x.md"\t\n'
        "@@ -0,0 +1,2 @@\n"
        "+one\n"
        "+two\n"
        "diff --git a/gone.md b/gone.md\n"
        "--- a/gone.md\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-bye\n"
    )
    assert list(hygiene._iter_staged_added_lines(diff)) == [
        ("café -> x.md", 1, "one"),
        ("café -> x.md", 2, "two"),
    ]


def test_diff_header_lookalikes_inside_a_hunk_are_content(hygiene: ModuleType) -> None:
    """Hunk lines starting ``+++``/``---`` are content and never replace the file path."""
    diff = (
        "diff --git a/real.md b/real.md\n"
        "--- a/real.md\n"
        "+++ b/real.md\n"
        "@@ -1,2 +1,2 @@\n"
        "--- removed\n"
        "+++ b/other.md\n"
        "+tail\n"
    )
    assert list(hygiene._iter_staged_added_lines(diff)) == [
        ("real.md", 1, "++ b/other.md"),
        ("real.md", 2, "tail"),
    ]


def test_diff_header_malformed_quote_raises(hygiene: ModuleType) -> None:
    """A malformed quoted header is an error, not a silently skipped file."""
    diff = 'diff --git a/x b/x\n--- a/x\n+++ "b/bad\\q"\n@@ -0,0 +1 @@\n+x\n'
    with pytest.raises(ValueError):
        list(hygiene._iter_staged_added_lines(diff))


def test_staged_scan_hunk_line_beginning_plus_plus_plus_is_scanned(
    hygiene: ModuleType, git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An added line whose text starts ``++`` is scanned as content, attributed to its file."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    repo = _repo(tmp_path)
    _write(repo, "dir/plain.md", f"ok\n++ {_LOOPBACK}\n")
    _git(repo, "add", "-A")

    errors = hygiene.scan_staged_prohibited_address_literals(repo)

    assert any("dir/plain.md:2" in error for error in errors), errors


def test_staged_scan_keeps_real_path_line_and_honours_unicode_exemption(
    hygiene: ModuleType, git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Visible paths keep ``path:line`` (decoded); an exempt decoded path is skipped."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    repo = _repo(tmp_path)
    _write(repo, "dir/plain é.md", _ADDR_LINE)
    _write(repo, "dir/exempt é.md", _ADDR_LINE)
    _git(repo, "add", "-A")
    monkeypatch.setattr(
        hygiene, "_PROHIBITED_ADDRESS_SCAN_EXCEPTIONS", frozenset({"dir/exempt é.md"})
    )

    errors = hygiene.scan_staged_prohibited_address_literals(repo)

    joined = "\n".join(errors)
    assert "dir/plain é.md:1" in joined
    assert "exempt" not in joined


def test_staged_scan_withholds_quoted_unicode_registered_path(
    hygiene: ModuleType, git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered non-ASCII staged name is withheld, never printed as its octal spelling."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsamplé\n")
    repo = _repo(tmp_path)
    _write(repo, "zzsamplé.md", _ADDR_LINE)
    _git(repo, "add", "-A")

    errors = hygiene.scan_staged_prohibited_address_literals(repo)

    joined = "\n".join(errors)
    assert errors
    assert "zzsampl" not in joined
    assert "<withheld-path-1>" in joined


# --- enumeration ---------------------------------------------------------------------------


def test_enumeration_returns_decoded_names(
    hygiene: ModuleType, git_env: dict[str, str], tmp_path: Path
) -> None:
    """tracked_files and staged_tracked_files return real names under core.quotePath=true."""
    repo = _repo(tmp_path)
    _write(repo, "café → x.txt")
    _git(repo, "add", "-A")
    assert hygiene.tracked_files(repo) == ["café → x.txt"]
    assert hygiene.staged_tracked_files(repo) == ["café → x.txt"]


# --- real entry point ----------------------------------------------------------------------


def _run_cli(repo: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the real script on ``repo`` capturing both streams."""
    return subprocess.run(
        [sys.executable, str(HYGIENE_PATH), str(repo)],
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def test_cli_never_prints_marker_filename_on_either_stream(
    git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Marker-bearing names (plain, arrow, Unicode, rename) are absent from stdout and stderr."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzmachinestem\n")
    repo = _repo(tmp_path)
    _write(repo, "zzmachinestem-old.md", "seed\n")
    _commit_all(repo)
    _git(repo, "mv", "zzmachinestem-old.md", "renamed.md")
    _write(repo, "zzmachinestem é.md", _ADDR_LINE)
    _write(repo, "dir/plain.md", _ADDR_LINE)
    _git(repo, "add", "-A")
    _git(repo, "mv", "renamed.md", "zzmachinestem-final.md")
    # After ``add -A``, which would stage the deletion of an entry with no worktree file.
    _index_only(repo, "left -> zzmachinestem.md", _ADDR_LINE)

    result = _run_cli(repo, dict(os.environ))

    assert result.returncode != 0
    for stream in (result.stdout, result.stderr):
        assert "zzmachinestem" not in stream
        assert "\\303\\251" not in stream
    assert "<withheld-path-" in result.stdout + result.stderr
    assert "dir/plain.md:1" in result.stderr


def test_cli_outside_a_repository_is_not_clean(
    git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed ``git ls-files`` enumeration exits non-zero and never prints OK."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    plain = tmp_path / "plain"
    plain.mkdir()

    result = _run_cli(plain, {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)})

    assert result.returncode != 0
    assert "OK: repo hygiene" not in result.stdout


def test_cli_status_failure_is_not_clean(
    git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If only ``git status`` fails, the run still ends non-zero rather than clean."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    repo = _repo(tmp_path)
    _write(repo, "dir/plain.md", "ok\n")
    _git(repo, "add", "-A")
    # Only ``git status`` reads this setting, so every other git call still works.
    _git(repo, "config", "status.showUntrackedFiles", "zzbogus")

    result = _run_cli(repo, dict(os.environ))

    assert result.returncode != 0
    assert "OK: repo hygiene" not in result.stdout
    assert "git status failed" in result.stderr


def test_cli_survives_names_the_output_encoding_or_filesystem_cannot_hold(
    git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-UTF-8 and non-cp1252 names are printed escaped, never a traceback."""
    _registry(tmp_path, monkeypatch, "forbidden_attribution=zzsample\n")
    repo = _repo(tmp_path)
    _write(repo, "doc.md", "ok\n")
    _git(repo, "add", "-A")
    oid = subprocess.check_output(["git", "-C", str(repo), "rev-parse", ":doc.md"]).strip()
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--index-info"],
        input=b"100644 " + oid + b"\tzz\xff.md\n100644 " + oid + b"\t\xe6\x97\xa5.md\n",
        check=True,
    )

    result = _run_cli(repo, {**os.environ, "PYTHONIOENCODING": "cp1252"})

    assert "Traceback" not in result.stderr
    assert r"zz\xff.md" in result.stdout
    assert r"\u65e5.md" in result.stdout
    # The throwaway repo fails other checks (no submodule), so only this finding is asserted.
    cannot_scan = sys.getfilesystemencodeerrors() != "surrogateescape"
    assert ("content cannot be scanned" in result.stderr) == cannot_scan


# --- invalid OPENCLAW_ROOT and the single registry snapshot --------------------------------

BAD_WORKSPACE = "~zzsamplenouser/w"  # a ``~user`` that cannot exist: expanduser() raises RuntimeError


# Hides any ``orama-system`` directory above the temp folder (a developer's home may hold one),
# which would otherwise win over OPENCLAW_ROOT.
_NO_ANCESTOR_WORKSPACE = """
import pathlib, runpy, sys
is_dir = pathlib.Path.is_dir
pathlib.Path.is_dir = lambda self, *a, **k: self.name != "orama-system" and is_dir(self, *a, **k)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def _run_cli_without_ancestor_workspace(
    repo: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """``_run_cli`` for tests about OPENCLAW_ROOT, which only counts with no ancestor workspace."""
    return subprocess.run(
        [sys.executable, "-c", _NO_ANCESTOR_WORKSPACE, str(HYGIENE_PATH), str(repo)],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _seeded_repo(tmp_path: Path) -> Path:
    """A throwaway repo holding one tracked file."""
    repo = _repo(tmp_path)
    _write(repo, "doc.md", "ok\n")
    _git(repo, "add", "-A")
    return repo


def test_cli_invalid_workspace_reports_once_without_traceback(
    git_env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bad OPENCLAW_ROOT exits 1 with the decision message once; the identity audit adds no crash."""
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    monkeypatch.setenv("CURSOR_AGENT", "1")  # forces the identity audit, which reads the registry
    repo = _seeded_repo(tmp_path)

    result = _run_cli_without_ancestor_workspace(repo, dict(os.environ))

    message = "private literal registry location cannot be resolved (invalid workspace setting)"
    assert result.returncode == 1
    assert (result.stdout + result.stderr).count(message) == 1
    for stream in (result.stdout, result.stderr):
        assert "Traceback" not in stream and "zzsamplenouser" not in stream


def test_hygiene_drops_the_dead_workspace_wrapper(hygiene: ModuleType) -> None:
    """``openclaw_workspace_root`` had no caller; the gate module is the single implementation."""
    assert not hasattr(hygiene, "openclaw_workspace_root")


def test_standalone_private_literal_values_swallows_workspace_setting_error(
    hygiene: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The invalid-workspace decision is reported by ``registry_decision``; the lookup returns nothing."""
    gate = hygiene.private_literal_gate

    def failing(key: str, root: Path | None = None) -> list[str]:
        """Stand in for a gate lookup that cannot locate the registry."""
        raise gate.WorkspaceSettingError(gate.WORKSPACE_MESSAGE)

    monkeypatch.setattr(gate, "private_literal_values", failing)
    assert hygiene.private_literal_values(tmp_path, "owner_name") == []


def test_main_loads_the_registry_once_and_the_identity_audit_uses_the_snapshot(
    git_env: dict[str, str], hygiene: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One ``load_registry`` per run; the identity callback reads that snapshot (whitespace collapsed)."""
    gate = hygiene.private_literal_gate
    _registry(tmp_path, monkeypatch, "owner_gmail = t@example.invalid\nowner_name=zz sample\n")
    monkeypatch.setenv("CURSOR_AGENT", "1")
    repo = _seeded_repo(tmp_path)
    calls: list[object] = []
    real = gate.load_registry

    def counting(root: Path | None = None) -> object:
        """Count and delegate."""
        calls.append(root)
        return real(root)

    monkeypatch.setattr(gate, "load_registry", counting)
    monkeypatch.setattr(sys, "argv", ["repo_hygiene.py", str(repo)])
    hygiene.main()
    captured = capsys.readouterr()

    assert len(calls) == 1
    assert "git identity mismatch" not in captured.out + captured.err
    registry = real(repo)
    fn = hygiene.registry_literal_values_fn(registry)
    assert fn(repo, "owner_name") == ["zzsample"]
    assert fn(repo, "absent_key") == []

"""The target text of a tracked symbolic link is checked like the content of a file."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from repo_hygiene_testlib import load_repo_hygiene

_WORD = "zzsample"


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: dict[str, bytes]) -> Path:
    """Track each link in the index only, as a dangling link looks to a check that opens paths."""
    registry = tmp_path / "registry.local"
    registry.write_text(f"verboten_word={_WORD}\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=30)
    for name, target in links.items():
        blob = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=target, capture_output=True, check=True, timeout=30,
        ).stdout.decode().strip()
        subprocess.run(
            ["git", "-C", str(repo), "update-index", "--add", "--cacheinfo", f"120000,{blob},{name}"],
            check=True, timeout=30,
        )
    return repo


def test_a_private_word_in_a_link_is_reported_without_its_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finding names the link and its line, never the word."""
    repo = _repo(tmp_path, monkeypatch, {"sub/link.md": f"../{_WORD}/x.md".encode(), "ok.md": b"sub/x.md"})
    errors = load_repo_hygiene().scan_link_targets(repo)
    assert errors == ["private verboten literal in tracked file: sub/link.md:1"]


def test_a_personal_path_in_a_link_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An absolute link into a home folder shows who made it, and works for nobody else."""
    repo = _repo(tmp_path, monkeypatch, {"link.md": b"/".join([b"", b"home", b"zzperson", b"x.md"])})
    errors = load_repo_hygiene().scan_link_targets(repo)
    assert len(errors) == 1 and "personal absolute path in tracked file: link.md:1" in errors[0]


@pytest.mark.parametrize("odd", [b"\xff", b"\0"])
def test_bytes_that_are_not_text_do_not_hide_a_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, odd: bytes
) -> None:
    """The file checks skip binary content; a link is always text."""
    repo = _repo(tmp_path, monkeypatch, {"link.md": odd + f"/{_WORD}/x.md".encode()})
    assert len(load_repo_hygiene().scan_link_targets(repo)) == 1


def test_an_unreadable_link_fails_the_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A link that cannot be read is an error, never a pass."""
    repo = _repo(tmp_path, monkeypatch, {})
    subprocess.run(
        ["git", "-C", str(repo), "update-index", "--add", "--info-only", "--cacheinfo", f"120000,{'1' * 40},gone.md"],
        check=True, timeout=30,
    )
    errors = load_repo_hygiene().scan_link_targets(repo)
    assert len(errors) == 1 and "cannot be scanned" in errors[0] and "gone.md" in errors[0]


def test_the_command_runs_the_link_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The check is part of the gate that CI runs."""
    repo = _repo(tmp_path, monkeypatch, {"link.md": f"{_WORD}/x.md".encode()})
    monkeypatch.setattr("sys.argv", ["repo_hygiene.py", str(repo)])
    assert load_repo_hygiene().main() == 1
    assert capsys.readouterr().err.count("private verboten literal in tracked file: link.md:1") == 1

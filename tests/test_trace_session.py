"""D18 trace annotation CLI (bin/orama-system/scripts/trace_session.py)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "bin" / "orama-system" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import trace_session

REL = Path("docs/distill-fable-5/traces")


def _git_init(root: Path, ignore: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
    (root / ".gitignore").write_text(ignore, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git_init(root, f"{REL.as_posix()}/\n")
    monkeypatch.setattr(trace_session, "_REPO_ROOT", root)
    return root


def _records(repo: Path, slug: str = "s1") -> list[dict]:
    raw = (repo / REL / f"{slug}.jsonl").read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    return [json.loads(line) for line in raw.decode("utf-8").splitlines()]


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    rc = trace_session.main(list(argv))
    out = capsys.readouterr()
    return rc, out.out.strip(), out.err


def test_root_generation_lesson_end_records(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, root_id, _ = _run(capsys, "start", "--session", "s1", "--model", "m-x", "--tag", "a")
    assert rc == 0 and uuid.UUID(root_id)
    assert _run(capsys, "generation", "--session", "s1", "--parent", root_id,
                "--label", "plan ὅ", "--model", "m-x")[0] == 0
    rc, _, err = _run(capsys, "lesson", "--session", "s1", "--parent", root_id,
                      "--label", "cat", "--body", "private body", "--lesson-id", "L-1")
    assert rc == 0 and "private body" not in err
    assert _run(capsys, "end", "--session", "s1", "--parent", root_id)[0] == 0

    start, gen, lesson, end = _records(repo)
    assert start["trace_id"] == root_id and start["root"] is True
    assert start["session_id"] == "s1" and start["tags"] == ["a"]
    assert start["model"] == "m-x" and start["ts_start"] and "ts_end" not in start
    assert gen["parent_id"] == root_id and gen["span"] == "generation"
    assert gen["label"] == "plan ὅ" and gen["ts_start"] and gen["ts_end"]
    assert lesson["span"] == "lesson" and lesson["lesson_id"] == "L-1"
    assert lesson["body"] == "private body" and lesson["session_id"] == "s1"
    assert len({r["trace_id"] for r in (start, gen, lesson)}) == 3
    assert end == {"trace_id": root_id, "session_id": "s1", "root": True, "ts_end": end["ts_end"]}


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_trace_file_is_private(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _run(capsys, "start", "--session", "s1")
    assert (repo / REL / "s1.jsonl").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("slug", ["../x", "a/b", "a\\b", "..", ".hidden", "", "s1\n", "nul", "a" * 200])
def test_bad_slug_writes_nothing(repo: Path, capsys: pytest.CaptureFixture[str], slug: str) -> None:
    rc, out, err = _run(capsys, "start", "--session", slug)
    assert rc != 0 and not out and "WARNING" in err
    assert not list(repo.rglob("*.jsonl"))


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix", reason="POSIX symlinks")
@pytest.mark.parametrize("what", ["file", "dir"])
def test_symlink_escape_is_refused(repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], what: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    if what == "dir":
        (repo / REL.parent).mkdir(parents=True)
        (repo / REL).symlink_to(outside, target_is_directory=True)
    else:
        (repo / REL).mkdir(parents=True)
        (repo / REL / "s1.jsonl").symlink_to(outside / "t.jsonl")
    rc, _, err = _run(capsys, "start", "--session", "s1")
    assert rc != 0 and "WARNING" in err
    assert not list(outside.iterdir())


def test_not_ignored_folder_writes_nothing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".gitignore").write_text("*.jsonl\n", encoding="utf-8")
    rc, _, err = _run(capsys, "start", "--session", "s1")
    assert rc != 0 and "WARNING" in err and "ignore" in err
    assert not (repo / REL).exists()


@pytest.mark.parametrize("flag", ["--tokens-in", "--tokens_out", "--cost-usd", "--commit-trace"])
def test_cli_refuses_cost_fields_and_commit_flag(repo: Path, capsys: pytest.CaptureFixture[str], flag: str) -> None:
    rc, _, err = _run(capsys, "start", "--session", "s1", flag, "987654")
    assert rc != 0 and "WARNING" in err and "987654" not in err
    assert not (repo / REL).exists()


def test_argument_errors_never_echo_bodies(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, err = _run(capsys, "lesson", "--session", "s1", "--body", "hidden", "words-here")
    assert rc != 0 and "WARNING" in err
    assert "words-here" not in out + err and "hidden" not in out + err


def test_function_never_raises(repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert trace_session.record_trace("start", "s1", cost_usd=1.0) is None
    assert trace_session.record_trace("generation", "s1", parent="not-a-uuid", label="x") is None
    assert trace_session.record_trace() is None
    assert not (repo / REL).exists()

    def boom(*a: object, **k: object) -> None:
        raise OSError(28, "no space")

    monkeypatch.setattr(os, "open", boom)
    assert trace_session.record_trace("start", "s1") is None
    assert capsys.readouterr().err.count("WARNING") == 4


def test_text_is_redacted_and_capped(repo: Path) -> None:
    root_id = trace_session.record_trace("start", "s1")
    secret = "ghp_" + "A" * 30
    assert trace_session.record_trace(
        "lesson", "s1", parent=root_id, label="c", body=f"key {secret} " + "z" * 9000)
    body = _records(repo)[-1]["body"]
    assert secret not in body and "[REDACTED]" in body and len(body) <= 4000

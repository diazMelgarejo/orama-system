#!/usr/bin/env python3
"""
trace_session.py — local trace-tree annotations for a session (D18).

Appends JSONL to docs/distill-fable-5/traces/<session-slug>.jsonl. See
docs/v2/35-langfuse-trace-tree-pattern.md. Standard library only, no network.

    ID=$(trace_session.py start --session my-task --model <id> --tag <tag>)
    trace_session.py generation --session my-task --parent "$ID" --label <step>
    trace_session.py lesson --session my-task --parent "$ID" --label <category> \\
        --body <text> --lesson-id <capture_lesson ref>
    trace_session.py end --session my-task --parent "$ID"

Records (the file is append-only, one JSON object per line):
  root start  {"trace_id", "session_id", "root": true, "ts_start", "model"?, "tags"}
  generation  {"trace_id", "parent_id", "span": "generation", "label",
               "ts_start", "ts_end", "model"?}
  lesson      {"trace_id", "parent_id", "span": "lesson", "session_id",
               "ts_start", "label", "body", "lesson_id"?}
  root end    {"trace_id": <root id>, "session_id", "root": true, "ts_end"}
Every span has its own uuid; "parent_id" is the root's trace_id. A root is not
rewritten when it ends: readers merge the two root records by "trace_id".

Token and cost fields belong to the L2 router and are refused. Text is passed
through redact_log_text (pattern based, so NOT a guarantee that no secret
remains) and then capped: 4000 characters for a body, 200 for other fields.

Best effort: a failure prints "WARNING: ..." to stderr. record_trace() then
returns None and never raises; the CLI exits non-zero. Nothing is written
unless git ignores the traces folder.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

_SCRIPT_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT = _SCRIPT_ROOT
_TRACES = "docs/distill-fable-5/traces"
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_DEVICE_NAMES = re.compile(r"con|prn|aux|nul|com\d|lpt\d", re.IGNORECASE)
_COST_ARG = re.compile(r"--(tokens?|cost)([-_=]|$)")
_BODY_CAP = 4000
_FIELD_CAP = 200


def _warn(message: str) -> None:
    print(f"WARNING: trace_session: {message}", file=sys.stderr)


def redact(text: str) -> str:
    """Apply the repo's log redaction helper (loaded by path, stdlib only)."""
    spec = importlib.util.spec_from_file_location(
        "_trace_redaction", _SCRIPT_ROOT / "src" / "utils" / "mcp_path_boundary.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.redact_log_text(text)


def _clean(value: object, cap: int = _FIELD_CAP) -> str:
    return redact(str(value))[:cap]


def _timestamp(value: str | None) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


def _git_ignores(root: Path, relative: str) -> bool:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", "--", relative],
        env=env, capture_output=True, timeout=30, check=False,
    ).returncode == 0


def _append(root: Path, slug: str, record: dict) -> None:
    root = root.resolve()
    folder = root / _TRACES
    if folder.resolve() != folder:
        raise ValueError("traces folder resolves through a symlink")
    relative = f"{_TRACES}/{slug}.jsonl"
    if not (_git_ignores(root, f"{_TRACES}/") and _git_ignores(root, relative)):
        raise ValueError(f"{_TRACES}/ is not ignored by git; nothing written")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / relative
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("trace file is not a regular file")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    data = line.encode("utf-8", errors="replace")
    fd = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("trace file is not a regular file")
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)


def _build(action: str | None, session: str | None, parent: str | None,
           label: str | None, body: str | None, lesson_id: str | None,
           model: str | None, tags: list[str] | None,
           ts_start: str | None, ts_end: str | None) -> dict:
    if not (isinstance(session, str) and _SLUG.fullmatch(session)
            and not _DEVICE_NAMES.fullmatch(session)):
        raise ValueError("invalid session slug (use letters, digits, '-' or '_')")
    if action == "start":
        record = {"trace_id": str(uuid.uuid4()), "session_id": session, "root": True,
                  "ts_start": _timestamp(ts_start)}
        if model:
            record["model"] = _clean(model)
        record["tags"] = [_clean(tag) for tag in tags or []]
        return record
    if action not in ("generation", "lesson", "end"):
        raise ValueError("unknown action")
    parent_id = str(uuid.UUID(parent or ""))
    if action == "end":
        return {"trace_id": parent_id, "session_id": session, "root": True,
                "ts_end": _timestamp(ts_end)}
    if not label:
        raise ValueError("a span needs a label")
    record = {"trace_id": str(uuid.uuid4()), "parent_id": parent_id, "span": action}
    if action == "generation":
        record.update(label=_clean(label), ts_start=_timestamp(ts_start),
                      ts_end=_timestamp(ts_end))
        if model:
            record["model"] = _clean(model)
        return record
    if not body:
        raise ValueError("a lesson span needs a body")
    record.update(session_id=session, ts_start=_timestamp(ts_start),
                  label=_clean(label), body=_clean(body, _BODY_CAP))
    if lesson_id:
        record["lesson_id"] = _clean(lesson_id)
    return record


def record_trace(action: str | None = None, session: str | None = None, *,
                 parent: str | None = None, label: str | None = None,
                 body: str | None = None, lesson_id: str | None = None,
                 model: str | None = None, tags: list[str] | None = None,
                 ts_start: str | None = None, ts_end: str | None = None,
                 repo_root: Path | None = None, **refused: object) -> str | None:
    """Append one record. Returns its trace_id, or None after a warning."""
    try:
        if refused:
            raise ValueError(
                "unsupported field(s), token and cost data are not accepted: "
                + ", ".join(sorted(refused))
            )
        record = _build(action, session, parent, label, body, lesson_id, model,
                        tags, ts_start, ts_end)
        _append(Path(repo_root or _REPO_ROOT), session, record)
        return record["trace_id"]
    except OSError as exc:
        _warn(f"{type(exc).__name__}: {exc.strerror or 'operating system error'}")
    except ValueError as exc:
        _warn(str(exc) if type(exc) is ValueError else "invalid id, time or text")
    except Exception as exc:  # noqa: BLE001 - best effort, never raise
        _warn(type(exc).__name__)
    return None


class _QuietParser(argparse.ArgumentParser):
    """argparse echoes offending values, which may be body text. Do not."""

    def error(self, message: str) -> None:
        _warn("invalid arguments (see --help); values are not shown")
        raise SystemExit(2)


def _parser() -> argparse.ArgumentParser:
    ap = _QuietParser(
        description="Append local trace-tree records (D18).", allow_abbrev=False)
    sub = ap.add_subparsers(dest="action", required=True)
    for action in ("start", "generation", "lesson", "end"):
        cmd = sub.add_parser(action, allow_abbrev=False)
        cmd.add_argument("--session", required=True, help="Session slug")
        if action != "start":
            cmd.add_argument("--parent", required=True, help="Root trace_id")
        if action in ("generation", "lesson"):
            cmd.add_argument("--label", required=True)
        if action in ("start", "generation"):
            cmd.add_argument("--model")
        if action == "start":
            cmd.add_argument("--tag", action="append", dest="tags")
        if action != "end":
            cmd.add_argument("--ts-start", help="ISO 8601 (default: now)")
        if action in ("generation", "end"):
            cmd.add_argument("--ts-end", help="ISO 8601 (default: now)")
        if action == "lesson":
            cmd.add_argument("--body", required=True)
            cmd.add_argument("--lesson-id")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if any(_COST_ARG.match(arg) for arg in argv):
            _warn("token and cost fields are not accepted; nothing written")
            return 2
        args = vars(_parser().parse_args(argv))
    except SystemExit as exc:
        return int(exc.code or 0)
    trace_id = record_trace(args.pop("action"), args.pop("session"), **args)
    if trace_id is None:
        return 1
    print(trace_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())

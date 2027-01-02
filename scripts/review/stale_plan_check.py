"""Warn when a plan changed since the PR base cites a repository path that does not exist.

A warning, never a failure. Only backticked or linked paths under an existing top-level folder are
checked; ``(new)`` beside a path marks it as planned. Findings name the plan and line, never the
file's text.
"""
from __future__ import annotations

import os
import posixpath
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from private_literal_gate import PathRedactor

_PLAN_DIRS = ("docs/plans/", "docs/next/")
_SPAN = re.compile(r"`([^`\n]+)`|\]\(<?([^)<>\s]+)>?(?:\s+\"[^\"]*\")?\)")
_NEW_AFTER = re.compile(r"^\s*\(new\)", re.IGNORECASE)
_NEW_BEFORE = re.compile(r"\(new\)\s*\[?$", re.IGNORECASE)
_SUFFIX = re.compile(r"(?:::.*|[#?].*|(?::\d+(?:-\d+)?)+)$")
_UNCHECKABLE = re.compile(r"[\s*?<>{}\[\]$%|\\…]|\.\.\.|://|^(?:mailto:|~|/)")


def _is_plan(rel: str) -> bool:
    if not rel.endswith(".md"):
        return False
    return rel.startswith(_PLAN_DIRS) or (rel.startswith("docs/") and "plan" in posixpath.basename(rel).lower())


def _candidate(root: Path, doc: str, raw: str, linked: bool) -> str | None:
    """Return the normalized repo path ``raw`` cites, or None when it is not checkable."""
    ref = _SUFFIX.sub("", raw.strip())
    if not ref or "/" not in ref or _UNCHECKABLE.search(ref):
        return None
    top = ref.split("/", 1)[0]
    # A link target is relative to its document unless it starts at a top-level folder.
    if linked and (top in (".", "..") or not (root / top).is_dir()):
        ref = posixpath.join(posixpath.dirname(doc), ref)
    ref = posixpath.normpath(ref)
    top, _, rest = ref.partition("/")
    if not rest or top in (".", "..") or not (root / top).is_dir():
        return None
    return ref


def _missing_lines(root: Path, doc: str, text: str) -> list[int]:
    missing: dict[str, int] = {}
    planned: set[str] = set()
    fenced = False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        for match in _SPAN.finditer(line):
            linked = match.group(1) is None
            ref = _candidate(root, doc, match.group(2) if linked else match.group(1), linked)
            if ref is None:
                continue
            if _NEW_AFTER.match(line[match.end():]) or _NEW_BEFORE.search(line[: match.start()]):
                planned.add(ref)
            elif not os.path.exists(root / ref):
                missing.setdefault(ref, number)
    return sorted({number for ref, number in missing.items() if ref not in planned})


def check_stale_plans(root: Path, base: str | None, head: str | None, *, redactor: PathRedactor) -> tuple[list[str], str | None]:
    """Return ``(warnings, skip_note)`` for plans added or changed between ``base`` and ``head``."""
    if not base or not head or base.startswith("-") or head.startswith("-"):
        return [], "stale-plan check skipped: no PR base ref"
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", "-z", "--diff-filter=ACMR",
         f"{base}...{head}", "--", "docs"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        return [], "stale-plan check skipped: cannot diff against the PR base"
    warnings: list[str] = []
    for raw in proc.stdout.split(b"\0"):
        rel = raw.decode("utf-8", "surrogateescape")
        path = root / rel
        if not _is_plan(rel) or path.is_symlink() or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        warnings.extend(
            f"stale plan reference (missing path; mark planned files '(new)'): {redactor.show(rel)}:{number}"
            for number in _missing_lines(root, rel, text)
        )
    return warnings, None

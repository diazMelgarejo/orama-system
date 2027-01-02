"""Stale-plan warnings: plans changed since the PR base must not cite missing repo paths."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "review"))
import stale_plan_check  # noqa: E402
from repo_hygiene_testlib import load_repo_hygiene  # noqa: E402

PLAN = "docs/plans/x.md"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=none", *args],
        check=True, capture_output=True,
    )


def _repo(tmp_path: Path, plan_text: str, rel: str = PLAN) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "real.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "tag", "base")
    plan = tmp_path / rel
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(plan_text, encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "plan")
    return tmp_path


def _run(repo: Path, base: str | None = "base") -> tuple[list[str], str | None]:
    redactor = load_repo_hygiene()._redactor_for(None, repo)
    return stale_plan_check.check_stale_plans(repo, base, "HEAD" if base else None, redactor=redactor)


def test_missing_path_warns_without_quoting_the_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "secretword `scripts/gone.py` here\n")
    warnings, note = _run(repo)
    assert note is None
    assert len(warnings) == 1
    assert f"{PLAN}:1" in warnings[0]
    assert "secretword" not in warnings[0] and "gone.py" not in warnings[0]


def test_marked_existing_and_ignored_references_pass(tmp_path: Path) -> None:
    text = "\n".join([
        "`scripts/gone.py` (new)",
        "(new) `scripts/other.py`",
        "see `scripts/gone.py` again, `scripts/real.py:3`, `scripts/real.py#L2`, `scripts/real.py::test_x`",
        "[link](../../scripts/real.py) [root](scripts/real.py#anchor) [url](https://example.invalid/scripts/a.py)",
        "`scripts/*.py` `scripts/<name>.py` `scripts/$X.py` `scripts/{a}.py` `other-repo/scripts/a.py`",
        "`../sibling/scripts/a.py` `scripts/...` `scripts/a b.py` `plainword`",
        "```", "`scripts/in-fence.py`", "```",
    ])
    assert _run(_repo(tmp_path, text))[0] == []


def test_missing_link_warns(tmp_path: Path) -> None:
    warnings, _ = _run(_repo(tmp_path, "a\n[gone](../../scripts/gone.py)\n"))
    assert len(warnings) == 1 and f"{PLAN}:2" in warnings[0]


def test_only_changed_plans_are_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "`scripts/gone.py`\n", rel="docs/notes.md")
    assert _run(repo)[0] == []


def test_no_base_does_nothing_and_says_so(tmp_path: Path) -> None:
    warnings, note = _run(_repo(tmp_path, "`scripts/gone.py`\n"), base=None)
    assert warnings == [] and "skipped" in note


def test_bad_base_is_skipped_not_fatal(tmp_path: Path) -> None:
    warnings, note = _run(_repo(tmp_path, "`scripts/gone.py`\n"), base="no-such-ref")
    assert warnings == [] and "skipped" in note

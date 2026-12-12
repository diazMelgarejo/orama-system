"""The oramasys-method eval fixtures support what each eval expects a correct answer to say."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "bin/orama-system/skills/oramasys-method"


def _eval(eval_id: int) -> dict:
    """Return one eval entry from evals.json by id."""
    data = json.loads((SKILL / "eval/evals.json").read_text(encoding="utf-8"))
    entries = data["evals"] if isinstance(data, dict) else data
    return next(entry for entry in entries if entry.get("id") == eval_id)


def test_eval_5_has_a_demonstrably_stale_input() -> None:
    """Eval 5 expects stale inputs to be flagged, so one fixture must contradict the live source."""
    expected = _eval(5)["expected_output"]
    plan_a = (SKILL / "eval/fixtures/plan-a.md").read_text(encoding="utf-8")
    source = (SKILL / "eval/fixtures/alert_sender.py").read_text(encoding="utf-8")
    assert "flags stale inputs" in expected
    assert "already logs each delivered ID" in plan_a
    assert "log" not in source.lower()  # the live source has no delivery log, so plan-a's claim is stale
    assert "plan-a.md" in expected and "stale" in expected

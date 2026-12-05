"""Residuals for vendored OpenClaw defaults: secret-shape scan + CLI report safety."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "config/vendored/openclaw-defaults/openclaw_defaults.py"
DATA = ROOT / "config/vendored/openclaw-defaults/openclaw-defaults.json"


def _load_module():
    spec = importlib.util.spec_from_file_location("openclaw_defaults_under_test", MODULE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_task_text_is_not_a_long_sk_secret() -> None:
    mod = _load_module()
    # Build the fixture at runtime so the source file never contains a literal sk- token.
    sample = "sk-" + ("a" * 20)
    assert mod.SECRET_VALUE.search("task-documentationstandardization") is None
    assert mod.SECRET_VALUE.search(sample) is not None
    assert mod.SECRET_VALUE.search("prefix " + sample) is not None


def test_validation_cli_output_is_count_only() -> None:
    mod = _load_module()
    data = mod.load(DATA)
    bad = copy.deepcopy(data)
    seat = next(iter(bad["seats"]))
    sample = "sk-" + ("c" * 32)
    bad["seats"][seat]["description"] = "uses " + sample
    # Also force a structural problem so both counters appear.
    bad["seats"][seat]["tools_deny"] = []
    problems = mod.validate(bad)
    text = mod._format_validation_cli_output(bad, problems)
    assert "sk-" not in text
    assert "secret-looking value" not in text
    assert "credential-field invariant violation" in text
    assert "structural invariant violation" in text


def test_gemini_main_flash_pins_medium_thinking() -> None:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    alias = data["model_aliases"]["gemini-main/gemini-3.8-flash"]
    assert alias["params"]["thinking"] == "medium"
    assert data["model_aliases"]["google/gemini-3.8-flash"]["params"]["thinking"] == "medium"

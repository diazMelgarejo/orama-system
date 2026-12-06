"""Vendored OpenClaw defaults: secret scan boundaries and CLI validation redaction."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

VENDORED = Path(__file__).resolve().parents[1] / "config" / "vendored" / "openclaw-defaults"


@pytest.fixture(scope="module")
def defaults_mod():
    path = VENDORED / "openclaw_defaults.py"
    spec = importlib.util.spec_from_file_location("openclaw_defaults_under_test", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_task_prefixed_text_is_not_a_secret(defaults_mod) -> None:
    # Build the fixture at runtime so the source file never contains a literal sk- token.
    sample = "sk-" + ("a" * 20)
    assert defaults_mod.SECRET_VALUE.search("task-documentationstandardization") is None
    assert defaults_mod.SECRET_VALUE.search(sample) is not None


def test_gemini_main_flash_pins_medium_thinking(defaults_mod) -> None:
    data = defaults_mod.load(VENDORED / "openclaw-defaults.json")
    alias = data["model_aliases"]["gemini-main/gemini-3.8-flash"]
    assert alias["params"]["thinking"] == "medium"
    assert defaults_mod.validate(data) == []


def test_render_refusal_never_echoes_secret_rows(defaults_mod, tmp_path, capsys) -> None:
    data = defaults_mod.load(VENDORED / "openclaw-defaults.json")
    bad = copy.deepcopy(data)
    seat = next(iter(bad["seats"]))
    sample = "sk-" + ("b" * 32)
    bad["seats"][seat]["description"] = "uses " + sample
    problems = defaults_mod.validate(bad)
    assert any(row.startswith("secret-looking value at ") for row in problems)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert defaults_mod.main(["--data", str(path), "--render-patch"]) == 2
    assert capsys.readouterr() == ("", "refusing: the defaults are invalid\n")

"""The sub-skill list in the master SKILL.md states when each sub-skill loads.

No code loads skills from the list; it records intent, so these tests pin its shape only.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "bin/orama-system/SKILL.md"
WRAPPERS = ROOT / "bin/orama-system/skills/skillify/scripts/install_thin_skill_wrappers.py"
ALWAYS = {"afrp/SKILL.md", "cidf/SKILL.md", "gstack-gbrain/SKILL.md"}


def _frontmatter() -> dict:
    """Parse the leading YAML block of the master skill."""
    return yaml.safe_load(SKILL.read_text(encoding="utf-8").split("\n---", 1)[0])


def _sub_skills() -> list[dict]:
    return _frontmatter()["sub_skills"]


def test_nineteen_entries_with_unique_paths() -> None:
    paths = [entry["path"] for entry in _sub_skills()]
    assert len(paths) == 19
    assert len(set(paths)) == 19


def test_exactly_three_entries_always_load_and_the_rest_on_trigger() -> None:
    entries = _sub_skills()
    assert {e["path"] for e in entries if e["load"] == "always"} == ALWAYS
    assert {e["load"] for e in entries if e["path"] not in ALWAYS} == {"trigger"}


def test_every_path_exists() -> None:
    missing = [e["path"] for e in _sub_skills() if not (SKILL.parent / e["path"]).is_file()]
    assert missing == []


def test_every_entry_keeps_a_trigger() -> None:
    assert all(entry.get("trigger") for entry in _sub_skills())


def test_merged_gstack_entry_keeps_both_trigger_lists() -> None:
    (gstack,) = [e for e in _sub_skills() if e["path"] == "gstack-gbrain/SKILL.md"]
    for term in ("/browse", "/qa", "/ship", "gbrain", "benchmark",
                 "fix gbrain", "createVersion failed", "gbrain source pin"):
        assert term in gstack["trigger"]


def test_skillify_reader_still_reads_the_file() -> None:
    spec = importlib.util.spec_from_file_location("thin_wrappers_sub_skills", WRAPPERS)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    text = SKILL.read_text(encoding="utf-8")
    keys = module._frontmatter_keys(text)
    assert "sub_skills" in keys
    assert "load" not in keys and "path" not in keys
    assert module.frontmatter_value(text, "name") == "orama-system"

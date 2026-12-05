"""start.sh decides whether to warn by finding one phrase in the Perpetua-Tools gate's status output.

The phrase is a contract between two repositories: this fails when the gate stops saying it.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]


def _gate_source() -> str:
    for name in ("PERPETUATOOLSROOT", "PERPETUA_TOOLS_ROOT"):
        root = os.environ.get(name)
        if root:
            path = Path(root) / "src" / "perpetua_tools" / "local_model_gate.py"
            if path.is_file():
                return path.read_text(encoding="utf-8")
    pytest.skip("no Perpetua-Tools checkout with the gate is configured")


def test_the_gate_still_says_what_start_sh_looks_for() -> None:
    start = (ROOT / "start.sh").read_text(encoding="utf-8")
    body = re.search(r"^_ollama_check_limits\(\) \{.*?^\}", start, re.M | re.S).group()
    phrase = re.search(r'grep -q "([^"]+)"', body).group(1)

    said = [line for line in _gate_source().splitlines() if phrase in line]

    assert said, f"the gate no longer reports {phrase!r}; start.sh would stop warning"

"""Release checks for the two HTTP routes and the cross-repo version. No model is called."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import orama_system.api_server as api_server
from orama_system._version import __version__


@pytest.mark.parametrize("route", ["/oramasys", "/ultrathink"])
def test_route_reaches_the_handler(monkeypatch: pytest.MonkeyPatch, route: str) -> None:
    async def fake_call_with_fallback(
        prompt: str, model: str, max_tokens: int, temperature: float
    ) -> tuple[str, str]:
        return "routed", "http://redacted"

    monkeypatch.setattr(api_server, "_call_with_fallback", fake_call_with_fallback)

    with TestClient(api_server.app) as client:
        response = client.post(route, json={"task_description": "release routing check"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "success"
    assert body["result"] == "routed"


def test_version_matches_perpetua_tools() -> None:
    """Runs only where the release job (or a developer) names a Perpetua-Tools checkout."""
    root = os.environ.get("ORAMA_RELEASE_PT_ROOT", "").strip()
    if not root:
        pytest.skip("ORAMA_RELEASE_PT_ROOT is not set")
    text = (Path(root) / "pyproject.toml").read_text(encoding="utf-8")
    found = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    assert found, "Perpetua-Tools pyproject.toml has no static version"
    assert found.group(1) == __version__

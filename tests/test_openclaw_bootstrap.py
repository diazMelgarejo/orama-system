from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import openclaw_bootstrap as bootstrap


def test_apply_runtime_payload_writes_pt_resolved_config(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap.Path, "home", lambda: tmp_path)
    payload = {
        "gateway": {
            "gateway_ready": True,
            "gateway_url": "http://127.0.0.1:18789",
            "openclaw_config": {
                "gateway": {"port": 18789},
                "agents": {"defaults": {"workspace": "x"}},
            },
        },
        "role_routing": {"topology": "manager-local_researcher-remote"},
    }

    result = bootstrap.apply_runtime_payload(payload, force=False, write=True)

    written = json.loads((tmp_path / ".openclaw" / "openclaw.json").read_text(encoding="utf-8"))
    assert written["gateway"]["port"] == 18789
    assert result["gateway_ready"] is True
    assert result["topology"] == "manager-local_researcher-remote"


@pytest.mark.parametrize("gateway_found", [True, False])
@pytest.mark.parametrize("write", [True, False])
def test_a_requested_config_write_that_fails_is_reported(monkeypatch, tmp_path, gateway_found, write):
    config_dir = tmp_path / ".openclaw"
    config_dir.mkdir()
    (config_dir / "openclaw.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(bootstrap.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(bootstrap, "_write_openclaw_config", lambda *a, **k: False)
    monkeypatch.setattr(bootstrap, "_ensure_agent_workspaces", lambda *a: None)
    monkeypatch.setattr(bootstrap, "_ensure_autoresearch", lambda: None)

    async def _probe(*_a, **_k):
        return "http://gateway.test" if gateway_found else None

    monkeypatch.setattr(bootstrap, "_find_any_gateway", _probe)
    monkeypatch.setattr(bootstrap.shutil, "which", lambda name: "/usr/bin/" + name)
    started = []

    def _no_process(*args, **_kwargs):
        started.append(args)
        raise RuntimeError("no process may start in this test")

    monkeypatch.setattr(bootstrap.subprocess, "Popen", _no_process)
    monkeypatch.setattr(bootstrap.subprocess, "run", _no_process)
    # Bypass password-file creation so a missing ~/.alphaclaw cannot mask startup behaviour.
    monkeypatch.setenv("SETUP_PASSWORD", "fixture-only-password")
    monkeypatch.setenv("ORAMA_INSECURE_DEV", "1")  # so only the failed write can stop a start

    result = asyncio.run(bootstrap._bootstrap_inline(force=True, write=write))

    if write:
        assert started == []
        assert result is False
    elif gateway_found:
        assert started == []
        assert result is True, "reusing a running gateway without a write still succeeds"
    else:
        assert len(started) == 1, "without a gateway or a write, startup should still be attempted"
        assert result is False, "the mocked Popen failure is the reason startup does not succeed"

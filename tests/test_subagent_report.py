"""Off-by-default subagent reports to PT: fixed fields, trusted address, never raises."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from orama_system import subagent_report

_FIELDS = {
    "call_id", "parent_id", "agent_type", "model", "tier", "est_input_tokens",
    "est_output_tokens", "est_cost_usd", "status",
}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ORAMASYS_PT_PIPELINE_BASE_URL", "PT_PIPELINE_BASE_URL", "ORAMA_SUBAGENT_PARENT_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ORAMA_SUBAGENT_REPORTING", "1")
    monkeypatch.setenv("PT_CONTROL_PLANE_TOKEN", "pt-test-token")


def _send(handler: Callable[[httpx.Request], httpx.Response], **overrides: object) -> bool:
    values = {"call_id": "c1", "agent_type": "codex", "model": "provider-default", "tier": 4,
              "escalation_reason": "explicit agent dispatch", "status": "succeeded"}
    values.update(overrides)
    return asyncio.run(subagent_report.report_subagent_call(transport=httpx.MockTransport(handler), **values))


def _collect(requests: list) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={})
    return handler


def test_posts_only_contract_fields() -> None:
    seen: list = []
    assert _send(_collect(seen)) is True
    assert seen[0].url.path == "/v1/subagents/calls"
    assert seen[0].headers["authorization"].startswith("Bearer ")
    body = json.loads(seen[0].content)
    assert set(body) == _FIELDS | {"escalation_reason"}
    assert body["parent_id"].startswith("orama-")


def test_low_tier_omits_reason_and_parent_comes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORAMA_SUBAGENT_PARENT_ID", "parent-7")
    seen: list = []
    assert _send(_collect(seen), tier=1, escalation_reason=None) is True
    body = json.loads(seen[0].content)
    assert set(body) == _FIELDS | {"escalation_reason"} and body["escalation_reason"] is None
    assert body["parent_id"] == "parent-7"


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_off_by_default_sends_nothing(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    if flag is None:
        monkeypatch.delenv("ORAMA_SUBAGENT_REPORTING")
    else:
        monkeypatch.setenv("ORAMA_SUBAGENT_REPORTING", flag)
    seen: list = []
    assert _send(_collect(seen)) is False
    assert seen == []


@pytest.mark.parametrize("base", [f"http://{'.'.join(['10', '0', '0', '5'])}:8000", "https://example.com", "not a url://"])
def test_untrusted_or_cleartext_address_is_not_contacted(monkeypatch: pytest.MonkeyPatch, base: str) -> None:
    monkeypatch.setenv("PT_PIPELINE_BASE_URL", base)
    seen: list = []
    assert _send(_collect(seen)) is False
    assert seen == []


@pytest.mark.parametrize("overrides", [
    {"tier": 7}, {"tier": 3, "escalation_reason": None}, {"status": "done"},
    {"model": "/abs/path/model.gguf"}, {"model": "C:\\models\\m"}, {"agent_type": "a b\nc"},
    {"est_input_tokens": -1}, {"est_input_tokens": 10**12 + 1}, {"est_cost_usd": 1e10},
    {"tier": True, "escalation_reason": None}, {"tier": 1}, {"agent_type": "a/b"}, {"call_id": "a" * 129},
    {"parent_id": " padded "}, {"model": "a//b"}, {"model": "a/../b"}, {"escalation_reason": "x" * 257},
])
def test_invalid_values_are_not_sent(overrides: dict) -> None:
    seen: list = []
    assert _send(_collect(seen), **overrides) is False
    assert seen == []


def test_model_punctuation_allowed_by_pt_is_sent() -> None:
    seen: list = []
    assert _send(_collect(seen), model="vendor/model@v1+x[1m]") is True


@pytest.mark.parametrize("code", [401, 404, 409, 413, 422, 503])
def test_refusals_are_harmless(code: int) -> None:
    assert _send(lambda _r: httpx.Response(code)) is False


def test_failures_never_raise() -> None:
    def boom(_request: httpx.Request) -> httpx.Response:
        raise RuntimeError("down")

    assert _send(boom) is False
    assert _send(lambda _r: httpx.Response(404)) is False


def _load_spawn() -> object:
    path = Path(__file__).resolve().parents[1] / "scripts" / "spawn_agents.py"
    spec = importlib.util.spec_from_file_location("spawn_report_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("flag", ["1", "0"])
def test_spawn_reports_one_call_without_prompt_or_output(monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    module = _load_spawn()
    monkeypatch.setenv("ORAMA_SUBAGENT_REPORTING", flag)
    sent: list = []

    async def fake_report(**kwargs: object) -> bool:
        sent.append(kwargs)
        return True

    async def effect(task: str) -> dict:
        return {"ok": False, "output": "private output"}

    monkeypatch.setattr(subagent_report, "report_subagent_call", fake_report)
    monkeypatch.setattr(module, "_dispatch_codex", effect)
    result = asyncio.run(module._dispatch_reported("codex", "private prompt", None))
    assert result["output"] == "private output"
    if flag == "0":
        assert sent == []
        return
    assert len(sent) == 1
    assert sent[0]["status"] == "failed" and sent[0]["agent_type"] == "codex"
    assert "private" not in json.dumps(sent)


def test_spawn_does_not_report_umbrella_dispatches(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_spawn()
    sent: list = []

    async def fake_report(**kwargs: object) -> bool:
        sent.append(kwargs)
        return True

    async def race(task: str) -> dict:
        return {"ok": True, "output": "x"}

    monkeypatch.setattr(subagent_report, "report_subagent_call", fake_report)
    monkeypatch.setattr(module, "_dispatch_race", race)
    asyncio.run(module._dispatch_reported("race", "t", None))
    assert sent == []

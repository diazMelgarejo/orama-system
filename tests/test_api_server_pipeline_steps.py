"""``pipeline_steps`` and ``requested_tokens`` appear only after a PT pipeline run."""
from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from orama_system import api_server
from orama_system.pt_pipeline_client import PTPipelineClient, PTPipelineResult

pytestmark = pytest.mark.integration

_REFS = {
    "pipeline_trace_id": "approved-trace",
    "pipeline_idempotency_key": "4ee06db8-8424-4a82-9654-d24c9597ac2e",
}
_TODAY_KEYS = [
    "status", "result", "model_used", "execution_time_ms", "reasoning_depth",
    "metadata", "session_id", "nodes_visited", "retry_count",
]


def _post(monkeypatch: pytest.MonkeyPatch, result: PTPipelineResult | None, refs: bool) -> tuple[Any, list]:
    calls: list = []

    class FakeClient:
        async def run(self, **kwargs: Any) -> PTPipelineResult:
            calls.append(kwargs)
            return result

    async def fake_call(*_args: Any) -> tuple[str, str]:
        return "stateless", "http://localhost:1234"

    monkeypatch.setattr(api_server, "PTPipelineClient", FakeClient)
    monkeypatch.setattr(api_server, "_call_with_fallback", fake_call)
    body = {"task_description": "plan it", "task_type": "planning", **(_REFS if refs else {})}
    with TestClient(api_server.app) as client:
        response = client.post("/oramasys", json=body)
    assert response.status_code == 200
    return response, calls


def test_without_approval_no_call_and_no_new_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    response, calls = _post(monkeypatch, None, refs=False)
    assert calls == []
    assert list(response.json()) == _TODAY_KEYS
    assert b'"session_id":null' in response.content


def test_with_approval_returns_steps_and_one_total(monkeypatch: pytest.MonkeyPatch) -> None:
    result = PTPipelineResult(
        output="done",
        models_used={"classify": "fast-ready", "generate": "strong-ready"},
        requested_tokens=4256,
    )
    response, calls = _post(monkeypatch, result, refs=True)
    body = response.json()
    assert len(calls) == 1
    assert body["pipeline_steps"] == [
        {"name": "classify", "model": "fast-ready"},
        {"name": "generate", "model": "strong-ready"},
    ]
    assert body["requested_tokens"] == 4256


def test_replay_has_no_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    result = PTPipelineResult(output="", models_used={}, replay=True, requested_tokens=0)
    response, _ = _post(monkeypatch, result, refs=True)
    assert list(response.json()) == _TODAY_KEYS


@pytest.mark.asyncio
@pytest.mark.parametrize(("sent", "expected"), [(4256, 4256), (None, None), ("7", None), (-1, None), (True, None)])
async def test_client_reads_requested_tokens(sent: Any, expected: int | None) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        body = {"output": "final", "models_used": {"generate": "m"}, "requested_tokens": sent}
        return httpx.Response(200, json=body)

    result = await PTPipelineClient(transport=httpx.MockTransport(handler)).run(
        task_type="analysis", prompt="p", trace_id="approved-trace",
        idempotency_key=_REFS["pipeline_idempotency_key"],
    )
    assert result.requested_tokens == expected


def test_published_schema_still_lists_the_reply_fields() -> None:
    schema = api_server.app.openapi()["components"]["schemas"]["OramasysResponse"]
    assert {"status", "result", "pipeline_steps", "requested_tokens"} <= set(schema["properties"])

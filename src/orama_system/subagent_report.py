"""Off-by-default report of one subagent call to Perpetua-Tools (PT).

With ``ORAMA_SUBAGENT_REPORTING=1`` one JSON record goes to PT's ``/v1/subagents/calls``. It carries
names, counts and a status only: never a prompt, an output or a path. A report never raises into the
caller. PT owns the contract (``orchestrator.contracts.SubagentCall``); it is used when importable.
"""
from __future__ import annotations

import logging
import os
import re
import uuid

import httpx

from orama_system.pt_pipeline_client import resolve_pt_base_url
from utils.control_plane_auth import auth_headers

REPORTING_FLAG = "ORAMA_SUBAGENT_REPORTING"
PARENT_ID_ENV = "ORAMA_SUBAGENT_PARENT_ID"
_STATUSES = frozenset({"started", "succeeded", "failed"})
# The same limits as PT's SubagentCall. A value that does not fit drops the report, never edits it.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
_MODEL = re.compile(r"(?![A-Za-z]:/)(?!.*(?:\.\.|//))[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]*")
_TIMEOUT = httpx.Timeout(2.0)
_PROCESS_PARENT_ID = f"orama-{uuid.uuid4()}"
_log = logging.getLogger(__name__)


def reporting_enabled() -> bool:
    """True only for the exact opt-in value."""
    return os.getenv(REPORTING_FLAG, "").strip() == "1"


def _fits(value: object, pattern: re.Pattern[str], limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and pattern.fullmatch(value) is not None


def _payload(**record: object) -> dict | None:
    """Return the contract record, or None when a value does not fit the contract."""
    tier, cost, reason = record["tier"], record["est_cost_usd"], record["escalation_reason"]
    if not (
        _fits(record["call_id"], _ID, 128)
        and _fits(record["parent_id"], _ID, 128)
        and _fits(record["agent_type"], _ID, 64)
        and _fits(record["model"], _MODEL, 128)
        and type(tier) is int and 0 <= tier <= 6
        and all(type(n) is int and 0 <= n <= 10**12 for n in (record["est_input_tokens"], record["est_output_tokens"]))
        and type(cost) in (int, float) and 0 <= cost <= 1e9
        and record["status"] in _STATUSES
    ):
        return None
    if tier >= 3:
        if not (isinstance(reason, str) and reason.strip() and len(reason) <= 256 and reason.isprintable()):
            return None
    elif reason is not None:
        return None
    try:
        from orchestrator.contracts import SubagentCall  # type: ignore[import]
    except Exception:  # PT absent or older: PT still validates what it receives.
        return record
    try:
        SubagentCall(**record)
    except Exception:
        return None
    return record


async def report_subagent_call(
    *,
    call_id: str,
    agent_type: str,
    model: str,
    tier: int,
    status: str,
    parent_id: str | None = None,
    escalation_reason: str | None = None,
    est_input_tokens: int = 0,
    est_output_tokens: int = 0,
    est_cost_usd: float = 0.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    """Send one record; return True only when PT accepted it."""
    if not reporting_enabled():
        return False
    try:
        record = _payload(
            call_id=call_id,
            parent_id=parent_id or os.getenv(PARENT_ID_ENV) or _PROCESS_PARENT_ID,
            agent_type=agent_type,
            model=model,
            tier=tier,
            escalation_reason=escalation_reason,
            est_input_tokens=est_input_tokens,
            est_output_tokens=est_output_tokens,
            est_cost_usd=est_cost_usd,
            status=status,
        )
        if record is None:
            _log.warning("subagent report skipped: record does not fit the contract")
            return False
        async with httpx.AsyncClient(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False, trust_env=False
        ) as client:
            response = await client.post(
                f"{resolve_pt_base_url()}/v1/subagents/calls", headers=auth_headers(), json=record
            )
            response.raise_for_status()
    except Exception as exc:  # a report must never fail the work
        _log.warning("subagent report not delivered (%s)", type(exc).__name__)
        return False
    return True

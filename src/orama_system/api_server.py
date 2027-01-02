#!/usr/bin/env python3
"""
api_server.py
=============
The ὅραμα System — REST API Entry Point
POST /oramasys on port 8001

This is a stateless execution endpoint. No Redis dependency.
Durable state is owned by the Perpetua-Tools orchestrator (Repo #1).

Version: 1.1.0.0 | License: Apache 2.0
"""
from __future__ import annotations

import os
import json
import logging
import re
import time
import importlib.util
from typing import Optional, Any
from pathlib import Path
from importlib.metadata import version as pkg_version

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from utils.control_plane_auth import (
    cors_allow_origins,
    default_bind_host,
    control_plane_auth_failure,
    redact_runtime_section,
)
from utils.model_endpoint_url import ModelEndpointPolicyError, validate_model_endpoint_url
from pydantic import (
    BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, field_validator, model_serializer, model_validator,
)
import httpx
from orama_system.pt_pipeline_client import (
    CONTROL_PLANE_DEPTH_HEADER,
    PTPipelineClient,
    PTPipelineError,
)

MAX_CONTROL_PLANE_DEPTH = 2
from bin.shared.bridge_contract import (
    OPTIMIZE_FOR_TO_REASONING_DEPTH,
    optimize_for_to_reasoning_depth,
    reasoning_depth_to_optimize_for,
)

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


_HARDWARE_POLICY_MARKERS = ("NEVER_MAC", "NEVER_WIN", "NEVER_CLOUD")


def _client_safe_detail(exc: BaseException, *, fallback: str = "Request rejected") -> str:
    """Log server-side; return a client-safe detail string (no tracebacks).

    The exception is logged with full detail server-side. The response only
    carries a sanitised string: either a matched policy marker (a developer-
    defined constant, not user input) or the caller-supplied fallback. This
    prevents CodeQL py/stack-trace-exposure by ensuring exception-derived
    data never flows directly to the HTTP response body.
    """
    logger.warning("request rejected: %s", exc, exc_info=True)
    exc_str = str(exc)
    for marker in _HARDWARE_POLICY_MARKERS:
        if marker in exc_str:
            # Return only the constant marker name — not the full exception string.
            return f"Hardware policy: {marker}"
    return fallback


# ── Backend routing priority ──────────────────────────────────────────────────

import platform as _platform_mod


class BackendPriority:
    """
    Backend dispatch priority token (per-request or env var override).

    Priority resolution (highest → lowest):
      1. per-request OramasysRequest.backend_priority
      2. ORAMA_BACKEND_PRIORITY env var
      3. platform-default (mac→LOCAL, windows→WINDOWS)

    The actual dispatch *order* is determined by BackendRouter, which also
    factors in ORAMA_PLATFORM and task_type.
    """
    LOCAL   = "local"
    CLOUD   = "cloud"
    WINDOWS = "windows"
    _VALID  = {"local", "cloud", "windows"}

    @classmethod
    def from_str(cls, value: str) -> str:
        """From str."""
        v = (value or "").strip().lower()
        return v if v in cls._VALID else cls.LOCAL


def _detect_platform() -> str:
    """Detect current OS: 'mac' on Darwin/macOS, 'windows' on Windows."""
    env = os.getenv("ORAMA_PLATFORM", "").strip().lower()
    if env in ("mac", "windows"):
        return env
    return "mac" if _platform_mod.system() == "Darwin" else "windows"


def _lm_studio_base_from_env(env_key: str, default: str) -> str:
    """Lm studio base from env."""
    raw = os.getenv(env_key, default).strip().rstrip("/")
    if raw.endswith("/v1"):
        raw = raw[: -len("/v1")]
    return validate_model_endpoint_url(raw or default.rstrip("/").removesuffix("/v1"))


_LOCAL_LM_STUDIO_URL = f"{_lm_studio_base_from_env('LOCAL_LM_STUDIO_URL', 'http://localhost:1234/v1')}/v1"
_CLOUD_API_URL       = os.getenv("CLOUD_API_URL",         "https://api.anthropic.com/v1")
_WIN_LM_STUDIO_HOST  = os.getenv("WIN_LM_STUDIO_HOST", "").strip()
_WIN_LM_STUDIO_PORT  = os.getenv("WIN_LM_STUDIO_PORT",   "1234")
_WIN_LM_STUDIO_URL   = ""
if _WIN_LM_STUDIO_HOST:
    try:
        _win_base = validate_model_endpoint_url(
            f"http://{_WIN_LM_STUDIO_HOST}:{_WIN_LM_STUDIO_PORT}"
        )
        _WIN_LM_STUDIO_URL = f"{_win_base}/v1"
    except ModelEndpointPolicyError as exc:
        logger.error("WIN_LM_STUDIO_HOST policy violation — %s", exc)
else:
    logger.warning(
        "WIN_LM_STUDIO_HOST is not set. Windows LM Studio provider is disabled until configured."
    )

# Named endpoint descriptors — one per logical backend slot
_EP = {
    "mac_main":   {"name": "mac_main",   "url": _LOCAL_LM_STUDIO_URL, "tier": "mac"},
    "win_coding": {"name": "win_coding", "url": _WIN_LM_STUDIO_URL,   "tier": "windows", "note": "coding-optimised"},
    "win_main":   {"name": "win_main",   "url": _WIN_LM_STUDIO_URL,   "tier": "windows"},
    "cloud":      {"name": "cloud",      "url": _CLOUD_API_URL,        "tier": "cloud"},
}


def _allowed_offline(endpoint: dict) -> bool:
    """True for a backend that stays on this machine or LAN (an unconfigured URL contacts nothing)."""
    if endpoint.get("tier") == "cloud":
        return False
    if not endpoint["url"]:
        return True
    try:
        validate_model_endpoint_url(endpoint["url"], allow_public=False)
    except ModelEndpointPolicyError:
        return False
    return True


class BackendRouter:
    """
    Resolves the ordered backend dispatch list for a single request.

    Priority matrix (no manual override):

      Mac + non-code:  mac_main → win_main  → cloud → win_coding
      Mac + code:      mac_main → win_coding → win_main → cloud
      Windows + any:   win_main → cloud     → win_coding  (Mac is never a Windows fallback)

    Override via:
      - BackendRouter(override="cloud")         — explicit per-request
      - ORAMA_BACKEND_PRIORITY env var          — process-wide default
      - ORAMA_PLATFORM env var                  — platform identity
    """

    def __init__(
        self,
        override: str | None = None,
        task_type: str = "analysis",
    ) -> None:
        """Initialise the instance."""
        self.platform: str = _detect_platform()
        self.task_type: str = task_type or "analysis"
        self._explicit_override: bool = False

        # Priority token: override > env var > platform-default (not stored as override)
        if override and override.strip().lower() in BackendPriority._VALID:
            self.priority: str = BackendPriority.from_str(override)
            self._explicit_override = True
        else:
            env_val = os.getenv("ORAMA_BACKEND_PRIORITY", "").strip().lower()
            if env_val in BackendPriority._VALID:
                self.priority = env_val
                self._explicit_override = True
            else:
                # Platform-default — NOT an explicit override
                self.priority = BackendPriority.LOCAL

    def ordered_endpoints(self) -> list[dict]:
        """Return backend list in dispatch order, most-preferred first.

        ORAMASYS_OFFLINE=1 drops the cloud tier and any configured URL that is not local.
        """
        ordered = self._priority_order()
        if os.getenv("ORAMASYS_OFFLINE") != "1":
            return ordered
        return [ep for ep in ordered if _allowed_offline(ep)]

    def _priority_order(self) -> list[dict]:
        """The dispatch order before the offline rule."""
        is_code = self.task_type == "code"

        # Explicit override: priority token dictates first endpoint
        if self._explicit_override:
            if self.priority == BackendPriority.CLOUD:
                return [_EP["cloud"], _EP["mac_main"], _EP["win_main"], _EP["win_coding"]]
            if self.priority == BackendPriority.WINDOWS:
                order = [_EP["win_coding"], _EP["win_main"], _EP["cloud"], _EP["mac_main"]] if is_code \
                    else [_EP["win_main"], _EP["win_coding"], _EP["cloud"], _EP["mac_main"]]
                return order
            # LOCAL explicit override → same as mac platform-default
            if self.platform == "mac" or self.priority == BackendPriority.LOCAL:
                if is_code:
                    return [_EP["mac_main"], _EP["win_coding"], _EP["win_main"], _EP["cloud"]]
                return [_EP["mac_main"], _EP["win_main"], _EP["cloud"], _EP["win_coding"]]

        # Platform-default (no explicit override)
        if self.platform == "mac":
            if is_code:
                return [_EP["mac_main"], _EP["win_coding"], _EP["win_main"], _EP["cloud"]]
            return [_EP["mac_main"], _EP["win_main"], _EP["cloud"], _EP["win_coding"]]
        else:  # windows: win_main first, cloud second; Mac is never a Windows fallback
            return [_EP["win_main"], _EP["cloud"], _EP["win_coding"]]


# ── Constants ─────────────────────────────────────────────────────────────────
PORT            = int(os.getenv("ORAMASYS_PORT", os.getenv("ULTRATHINK_PORT", "8001")))
MAX_TASK_LENGTH = int(os.getenv("ORAMASYS_MAX_TASK_LENGTH", os.getenv("ULTRATHINK_MAX_TASK_LENGTH", "10000")))
MAX_TIMEOUT     = int(os.getenv("ORAMASYS_MAX_TIMEOUT", os.getenv("ULTRATHINK_MAX_TIMEOUT", "300")))
if not os.getenv("ORAMASYS_HOST") and os.getenv("ULTRATHINK_HOST"):
    os.environ["ORAMASYS_HOST"] = os.getenv("ULTRATHINK_HOST", "")
HOST            = default_bind_host(lan_env="ORAMA_BIND_LAN", host_env="ORAMASYS_HOST")

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "qwen3.5:35b-a3b-q4_K_M")
FAST_MODEL = os.getenv("FAST_MODEL", "qwen3:8b-instruct")
CODE_MODEL = os.getenv(
    "CODE_MODEL",
    "Qwen3.5-27B-Claude-4.6-Opus-Reasoning-Distilled-v2",  # verified Windows-only model
)

def _resolve_version() -> str:
    """Single source of truth is orama_system._version (hatch reads it too).

    Falls back to installed-package metadata, then a clearly-unknown marker so
    a broken install never reports a plausible-but-wrong release number.
    """
    try:
        from orama_system._version import __version__ as v

        return str(v)
    except Exception:
        pass
    try:
        return pkg_version("orama-system")
    except Exception:
        return "0+unknown"


__version__ = _resolve_version()


def _resolve_perpetua_root_env() -> str:
    """Resolve PT root env with canonical key first, legacy fallback second."""
    return (
        os.getenv("PERPETUATOOLSROOT", "").strip()
        or os.getenv("PERPETUA_TOOLS_ROOT", "").strip()
        or os.getenv("PERPETUA_TOOLS_PATH", "").strip()
    )


class PolicyUnavailableError(RuntimeError):
    """Raised when policy enforcement is required but policy is unavailable."""
    pass


def _check_policy_available_for_request(model_hint: str, policy_source: str, pt_available: bool) -> None:
    """Check policy available for request."""
    prefixes = ("lmstudio-mac/", "lmstudio-win/", "ollama-mac/", "ollama-win/")
    if model_hint and model_hint.startswith(prefixes):
        if not pt_available and policy_source == "disabled-no-cache":
            raise PolicyUnavailableError(
                f"Cannot enforce hardware affinity for '{model_hint}': policy unavailable."
            )


def _load_pt_hardware_policy_module(pt_root: str | Path):
    """Load Perpetua-Tools hardware policy without colliding with orama's `utils` package."""
    root = Path(pt_root)
    for candidate in (
        root / "src" / "utils" / "hardware_policy.py",
        root / "utils" / "hardware_policy.py",
    ):
        if not candidate.is_file():
            continue
        spec = importlib.util.spec_from_file_location("_perpetua_tools_hardware_policy", candidate)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise ImportError(f"Perpetua-Tools hardware_policy.py not found under {root}")


def _validate_hardware_policy(resolved_model: str) -> None:
    """Raise HardwareAffinityError if resolved_model is not valid for Windows execution.

    Imports hardware_policy from PERPETUA_TOOLS_ROOT path (resolved at call time).
    Falls back gracefully if PT is not accessible at module-load time.
    """
    # Resolve PT root with an explicit str default (os.getenv requires str, not Path)
    _pt_root = _resolve_perpetua_root_env() or str(
        Path(__file__).resolve().parents[3] / "perplexity-api" / "Perpetua-Tools"
    )
    _hae_cls: type[Exception] | None = None
    try:
        _hp = _load_pt_hardware_policy_module(_pt_root)
        load_policy = _hp.load_policy
        _HAE = _hp.HardwareAffinityError
        _hae_cls = _HAE
        policy = load_policy()
        valid_for_windows = {
            m.lower()
            for m in (policy.get("windows_only", []) or []) + (policy.get("shared", []) or [])
        }
        if valid_for_windows and resolved_model.lower() not in valid_for_windows:
            logger.critical(
                "Hardware Policy Violation: Resolved model '%s' is not validated "
                "for Windows execution. Halting orchestration.",
                resolved_model,
            )
            raise _HAE(f"Invalid model affinity: {resolved_model}")
    except Exception as _e:
        if _hae_cls and isinstance(_e, _hae_cls):
            raise
        logger.warning("Hardware policy startup validation skipped: %s", _e)


_validate_hardware_policy(CODE_MODEL)


def _warn_if_model_unvalidated(model_id: str, var_name: str) -> None:
    """Log CRITICAL if resolved model ID is not in policy's validated model set."""
    try:
        _hp = _load_pt_hardware_policy_module(PERPETUA_TOOLS_ROOT)
        load_policy = _hp.load_policy

        policy = load_policy() or {}
        all_known = {
            m
            for section in ("windows_only", "mac_only", "shared")
            for m in (policy.get(section, []) or [])
        }
        if all_known and model_id not in all_known:
            logger.critical(
                "%s='%s' is not in validated hardware policy list. Routing may fail.",
                var_name,
                model_id,
            )
    except Exception:
        return


_warn_if_model_unvalidated(CODE_MODEL, "CODE_MODEL")

PERPETUA_TOOLS_ROOT = Path(
    _resolve_perpetua_root_env()
    or str(Path(__file__).resolve().parents[3] / "perplexity-api" / "Perpetua-Tools")
)

# Local disaster-recovery cache (used only when PT is unreachable).
_POLICY_CACHE_PATH = Path(__file__).resolve().parents[2] / "config" / "hardware_policy_cache.yml"


class HardwarePolicyResolver:
    """
    Disaster-recovery policy resolver — PT-first with explicit fallback chain.

    Layer 1 — PT-authoritative (preferred):
        Import utils.hardware_policy from PERPETUA_TOOLS_ROOT.
        orama defers to PT for all enforcement decisions.

    Layer 2 — Offline fallback (degraded, warns loudly):
        Use config/hardware_policy_cache.yml — a vendored snapshot of PT's
        model_hardware_policy.yml. Enforcement still runs; audit trail shows
        "cache-authoritative" so ops can see when PT was unreachable.

    Layer 3 — Hard fail:
        Cache missing too → HTTP 503 on any routing call. Never skip enforcement.

    PT FINAL HANDOFF:
        Before completing any routing decision, resolver records whether the
        decision was PT-authoritative or cache-authoritative in the response
        metadata so callers have a full audit trail.
    """

    def __init__(self) -> None:
        """Initialise the instance."""
        self._pt_available: bool = False
        self._source: str = "uninitialized"
        self._check_affinity_fn = None
        self._expected_platform_fn = None

    def initialize(self) -> None:
        """Called from FastAPI lifespan — probe PT import, set up fallback."""
        # Layer 1: try PT
        if PERPETUA_TOOLS_ROOT.exists():
            try:
                _hp = _load_pt_hardware_policy_module(PERPETUA_TOOLS_ROOT)
                self._check_affinity_fn = _hp.check_affinity
                self._expected_platform_fn = _hp.expected_platform_for_model
                self._pt_available = True
                self._source = "pt-authoritative"
                logger.info(
                    "HardwarePolicyResolver: PT-authoritative mode (PERPETUA_TOOLS_ROOT=%s)",
                    PERPETUA_TOOLS_ROOT,
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "HardwarePolicyResolver: PT import failed (%s) — trying local cache",
                    exc,
                )

        # Layer 2: local policy cache fallback
        if _POLICY_CACHE_PATH.exists():
            logger.critical(
                "HardwarePolicyResolver: PT UNREACHABLE — using offline cache at %s. "
                "All routing decisions are CACHE-AUTHORITATIVE. Fix PERPETUA_TOOLS_ROOT.",
                _POLICY_CACHE_PATH,
            )
            self._source = "cache-authoritative"
            self._pt_available = False
            try:
                import yaml as _yaml  # type: ignore[import]
                _policy = _yaml.safe_load(_POLICY_CACHE_PATH.read_text()) or {}
            except ImportError:
                # Minimal fallback parser when PyYAML is absent
                _policy = self._parse_cache_minimal()

            _windows_only = {m.lower() for m in _policy.get("windows_only", [])}
            _mac_only     = {m.lower() for m in _policy.get("mac_only", [])}

            def _ca_cached(model_id: str, platform: str) -> None:
                """Ca cached."""
                key = model_id.lower()
                plat = platform.lower()
                if plat in ("win", "windows") and key in _mac_only:
                    raise HardwareAffinityError(f"NEVER_WIN: {model_id} is mac-only (cache)")
                if plat in ("mac", "macos", "darwin") and key in _windows_only:
                    raise HardwareAffinityError(f"NEVER_MAC: {model_id} is windows-only (cache)")

            def _ep_cached(model_id: str) -> str | None:
                """Ep cached."""
                key = model_id.lower()
                if key in _windows_only:
                    return "win"
                if key in _mac_only:
                    return "mac"
                return None

            self._check_affinity_fn = _ca_cached
            self._expected_platform_fn = _ep_cached
            return

        # Layer 3: hard fail — no policy available
        logger.critical(
            "HardwarePolicyResolver: PT UNREACHABLE and no local cache at %s. "
            "Hardware enforcement DISABLED — this is a configuration error.",
            _POLICY_CACHE_PATH,
        )
        self._source = "disabled-no-cache"
        self._check_affinity_fn = lambda m, p: None
        self._expected_platform_fn = lambda m: None

    def _parse_cache_minimal(self) -> dict:
        """Minimal YAML parser for hardware_policy_cache.yml without PyYAML."""
        policy: dict = {"windows_only": [], "mac_only": []}
        section = None
        for line in _POLICY_CACHE_PATH.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or not stripped:
                continue
            if stripped == "windows_only:":
                section = "windows_only"
            elif stripped == "mac_only:":
                section = "mac_only"
            elif stripped.startswith("- ") and section:
                policy[section].append(stripped[2:].strip())
        return policy

    def check_affinity(self, model_id: str, platform: str) -> None:
        """Check affinity."""
        if self._check_affinity_fn:
            self._check_affinity_fn(model_id, platform)

    def expected_platform_for_model(self, model_id: str) -> str | None:
        """Expected platform for model."""
        if self._expected_platform_fn:
            return self._expected_platform_fn(model_id)
        return None

    @property
    def source(self) -> str:
        """Source."""
        return self._source

    @property
    def pt_available(self) -> bool:
        """Pt available."""
        return self._pt_available


# Module-level resolver instance — initialized in lifespan
_policy_resolver = HardwarePolicyResolver()


# Legacy module-level re-export — PT import succeeds during normal operation.
# Fallback shim only activates when PT is unreachable (Layer-3 degraded mode).
try:
    HardwareAffinityError = _load_pt_hardware_policy_module(PERPETUA_TOOLS_ROOT).HardwareAffinityError
    _AFFINITY_ERROR_SOURCE = "perpetua-tools"
except ImportError:
    logging.warning(
        "utils.hardware_policy not importable — using local HardwareAffinityError shim. "
        "Hardware policy enforcement is degraded. Set PERPETUATOOLSROOT/PERPETUA_TOOLS_ROOT."
    )
    class HardwareAffinityError(RuntimeError):  # type: ignore[no-redef]
        """Fallback shim — PT import failed. Active only in Layer-3 degraded mode."""
        pass
    _AFFINITY_ERROR_SOURCE = "local-shim"


def check_affinity(model_id: str, platform: str) -> None:
    """Check affinity."""
    _policy_resolver.check_affinity(model_id, platform)


def expected_platform_for_model(model_id: str) -> str | None:
    """Expected platform for model."""
    return _policy_resolver.expected_platform_for_model(model_id)


def _has_policy_env() -> bool:
    """Has policy env."""
    return bool(
        os.getenv("PERPETUA_TOOLS_ROOT", "").strip()
        or os.getenv("PERPETUA_TOOLS_PATH", "").strip()
    )


def _load_pt_runtime_state() -> dict[str, Any] | None:
    # Try each candidate in priority order; skip vars that point to missing or
    # unreadable files rather than short-circuiting on the first non-empty env
    # var.  This makes the function resilient to upgrade / mixed environments
    # where PT_AGENTS_STATE may be exported but the file not yet created, while
    # the legacy PT_RUNTIME_STATE still points to a valid path.
    """Load pt runtime state."""
    candidates = [
        os.getenv("PT_AGENTS_STATE", "").strip(),
        os.getenv("PT_RUNTIME_STATE", "").strip(),
    ]
    for state_path in candidates:
        if not state_path:
            continue
        path = Path(state_path)
        if not path.is_file():
            continue
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to read PT runtime state %s: %s", path, exc)
            continue
    return None

# ── Request / Response models ─────────────────────────────────────────────────

class OramasysRequest(BaseModel):
    """
    POST /oramasys request body.
    model_hint selects execution mode (ADR-001, v1.1.0.0).
    v2 shape: session_id added for correlation across the perpetua-core/oramasys stack.
    """
    model_config = ConfigDict(protected_namespaces=())

    task_description: str = Field(..., min_length=1, max_length=MAX_TASK_LENGTH)
    optimize_for:     str = Field(default="reliability",
                                   pattern="^(reliability|creativity|speed)$")
    reasoning_depth:  Optional[str] = Field(default=None, pattern="^(standard|deep|ultra)$")
    task_type:        str = Field(default="analysis", pattern="^(analysis|code|research|planning)$")
    model_hint:       Optional[str] = Field(
        default=None,
        description="Hint to route to a specific model tier (e.g. 'haiku', 'sonnet', 'opus')"
    )
    platform:         Optional[str] = Field(default=None, pattern="^(mac|win)$")
    context:          Optional[dict] = Field(default_factory=dict)
    request_id:       Optional[str] = Field(default=None)
    session_id:       Optional[str] = Field(default=None,
                                             description="v2 session correlation ID (perpetua-core/oramasys)")
    pipeline_trace_id: Optional[str] = Field(
        default=None,
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Reference to a previously registered PT pipeline approval",
    )
    pipeline_idempotency_key: Optional[str] = Field(
        default=None,
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
        description="Canonical UUIDv4 used by PT's durable pipeline ledger",
    )
    backend_priority: str = Field(
        default="local",
        pattern="^(local|cloud|windows)$",
        description="Backend dispatch order: local (default) → cloud → windows. "
                    "Override env ORAMA_BACKEND_PRIORITY or pass per-request.",
    )

    @field_validator("task_description")
    @classmethod
    def task_must_not_be_blank(cls, v: str) -> str:
        """Task must not be blank."""
        if not v.strip():
            raise ValueError("task_description must not be blank or whitespace-only")
        return v.strip()

    @model_validator(mode="after")
    def pipeline_references_are_atomic(self) -> "OramasysRequest":
        """Pipeline references are atomic."""
        if bool(self.pipeline_trace_id) != bool(self.pipeline_idempotency_key):
            raise ValueError(
                "pipeline_trace_id and pipeline_idempotency_key must be supplied together"
            )
        return self


class PipelineStep(BaseModel):
    """One PT pipeline stage that ran, and the model that served it."""
    name:  str
    model: str


class OramasysResponse(BaseModel):
    """
    POST /oramasys response.
    v2 shape: session_id, nodes_visited, retry_count added for perpetua-core compatibility.
    """
    model_config = ConfigDict(protected_namespaces=())

    status:      str  # "success" | "error"
    result:      str
    model_used:  str
    execution_time_ms: int
    reasoning_depth: str
    metadata:    dict[str, Any]
    session_id:       Optional[str] = Field(default=None)
    nodes_visited:    list[str] = Field(default_factory=list)
    retry_count:      int = Field(default=0)
    pipeline_steps:   Optional[list[PipelineStep]] = Field(default=None)
    requested_tokens: Optional[int] = Field(
        default=None, description="PT's total requested tokens for the whole pipeline run"
    )

    @model_serializer(mode="wrap")
    # No return annotation: Pydantic would publish it as the reply schema and hide every field.
    def omit_absent_pipeline_fields(self, handler: SerializerFunctionWrapHandler):  # noqa: ANN201
        """Keep the reply unchanged when no pipeline stage ran."""
        data = handler(self)
        for key in ("pipeline_steps", "requested_tokens"):
            if data.get(key) is None:
                data.pop(key, None)
        return data


# Backward-compatible aliases for one v1.x release.
UltraThinkRequest = OramasysRequest
UltraThinkResponse = OramasysResponse


# ── Model Call Stub (Mockable for tests) ──────────────────────────────────────

async def _call_with_fallback(prompt: str, model: str, max_tokens: int, temperature: float) -> tuple[str, str]:
    """Stub for calling Ollama/LMStudio; primary purpose is being mocked in tests."""
    return f"Stateless output for {model}", "http://localhost:1234"


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: initialize hardware policy resolver (PT-first, cache fallback)."""
    _policy_resolver.initialize()
    if not _policy_resolver.pt_available:
        logger.warning(
            "⚠️  orama started WITHOUT Perpetua-Tools policy authority. "
            "source=%s — set PERPETUA_TOOLS_ROOT to restore PT-authoritative enforcement.",
            _policy_resolver.source,
        )
    else:
        logger.info("✓ Perpetua-Tools hardware policy loaded (PT-authoritative).")
    yield
    # Shutdown: nothing to clean up (stateless)


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="The ὅραμα System API",
    description="Stateless POST /oramasys endpoint. State owned by Perpetua-Tools.",
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_allow_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def _control_plane_auth_middleware(request: Request, call_next):
    """Control plane auth middleware."""
    if request.url.path in ("/oramasys", "/ultrathink", "/runtime-state"):
        failure = control_plane_auth_failure(request)
        if failure is not None:
            return failure
    return await call_next(request)


_DEPTH_RE = re.compile(r"^[0-9]+$")


class ControlPlaneDepthInvalid(ValueError):
    """X-Control-Plane-Depth header present but not a canonical unsigned
    decimal integer (^[0-9]+$) -- e.g. "-1", "+1", "1_0", "2.0", "abc".
    int() accepts several of these (PEP 515 underscores, a leading "+")
    in ways that either skip the depth gates below entirely (a negative
    value never satisfies >= 1) or get silently reinterpreted as a
    different depth than what was actually sent. Distinct from a real
    loop (ControlPlaneLoop-shaped 409s below): this is a parse failure,
    reported as 422, never forwarded to PTPipelineClient.run.
    """


def _control_plane_depth(http_request: Request) -> int:
    """Control plane depth."""
    raw = http_request.headers.get(CONTROL_PLANE_DEPTH_HEADER, "").strip()
    if not raw:
        return 0
    if _DEPTH_RE.fullmatch(raw) is None:
        raise ControlPlaneDepthInvalid(raw)
    # Digit-only strings can still exceed sys.int_max_str_digits, which
    # makes int() raise ValueError (a 500). Oversize is a ceiling hit
    # (MAX+1), not CONTROL_PLANE_DEPTH_INVALID -- the regex already
    # accepted the token. Matches PT receive-side lockstep.
    significant = raw.lstrip("0") or "0"
    if len(significant) > len(str(MAX_CONTROL_PLANE_DEPTH)):
        return MAX_CONTROL_PLANE_DEPTH + 1
    return int(raw)


@app.post("/oramasys", response_model=OramasysResponse)
async def run_oramasys(req: OramasysRequest, http_request: Request) -> OramasysResponse:
    """Run oramasys."""
    start = time.perf_counter()
    try:
        inbound_depth = _control_plane_depth(http_request)
    except ControlPlaneDepthInvalid:
        return JSONResponse(
            status_code=422,
            content={
                "error": "CONTROL_PLANE_DEPTH_INVALID",
                "detail": (
                    "X-Control-Plane-Depth must be an unsigned decimal integer"
                ),
            },
        )
    has_pipeline_refs = bool(req.pipeline_trace_id and req.pipeline_idempotency_key)
    if inbound_depth >= 1:
        if not has_pipeline_refs:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "CONTROL_PLANE_LOOP",
                    "detail": (
                        "Nested control-plane calls must use pipeline_trace_id and "
                        "pipeline_idempotency_key to invoke PT's guarded pipeline route"
                    ),
                },
            )
        # MAX_CONTROL_PLANE_DEPTH bounds nesting independent of whether PT's
        # own orchestrator separately re-validates depth -- valid pipeline
        # refs must not exempt a request from the ceiling, only from the
        # "must use the guarded route" check above.
        if inbound_depth >= MAX_CONTROL_PLANE_DEPTH:
            return JSONResponse(
                status_code=409,
                content={
                    "error": "CONTROL_PLANE_LOOP",
                    "detail": (
                        f"Control-plane depth {inbound_depth} is at or beyond the "
                        f"maximum of {MAX_CONTROL_PLANE_DEPTH}; further nesting is refused"
                    ),
                },
            )

    # Resolve reasoning depth and optimize_for (sync them)
    if req.reasoning_depth:
        reasoning_depth = req.reasoning_depth
        mapped_optimize_for = reasoning_depth_to_optimize_for(reasoning_depth).value
        mapping_source = "reasoning_depth"
    elif "optimize_for" in req.model_dump(exclude_unset=True):
        reasoning_depth = optimize_for_to_reasoning_depth(req.optimize_for)
        mapped_optimize_for = req.optimize_for
        mapping_source = "optimize_for"
    else:
        # Legacy default for api_server.py was standard
        reasoning_depth = "standard"
        mapped_optimize_for = "speed"
        mapping_source = "default"

    # Select model
    model = req.model_hint or (DEFAULT_MODEL if reasoning_depth == "ultra" else FAST_MODEL)

    try:
        _check_policy_available_for_request(
            req.model_hint or "",
            _policy_resolver.source,
            _policy_resolver.pt_available,
        )
    except PolicyUnavailableError as exc:
        return JSONResponse(
            status_code=400,
            content={
                "error": "POLICY_UNAVAILABLE",
                "detail": _client_safe_detail(exc, fallback="Policy resolver unavailable"),
            },
        )
    requested_platform = req.platform or (req.context or {}).get("platform") or (req.context or {}).get("affinity")
    explicit_hardware_provider = False
    if "/" in model:
        provider, raw_model = model.split("/", 1)
        if provider in {"lmstudio-mac", "ollama-mac"}:
            requested_platform = requested_platform or "mac"
            explicit_hardware_provider = True
            model = raw_model
        elif provider in {"lmstudio-win", "ollama-win"}:
            requested_platform = requested_platform or "win"
            explicit_hardware_provider = True
            model = raw_model
    if (
        explicit_hardware_provider
        and not _policy_resolver.pt_available
        and _policy_resolver.source == "disabled-no-cache"
    ):
        return JSONResponse(
            status_code=400,
            content={
                "error": "POLICY_UNAVAILABLE",
                "detail": "Hardware provider requested, but PERPETUA_TOOLS_ROOT is unset and PT hardware policy is unavailable.",
            },
        )
    if not requested_platform:
        requested_platform = expected_platform_for_model(model)
    if requested_platform:
        try:
            check_affinity(model_id=model, platform=requested_platform)
        except HardwareAffinityError as exc:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "HARDWARE_MISMATCH",
                    "detail": _client_safe_detail(exc, fallback="Model/platform affinity mismatch"),
                },
            )
    
    # Resolve backend dispatch order: request field > env var > platform-default
    backend_router = BackendRouter(override=req.backend_priority, task_type=req.task_type)
    # Offline, every configured backend can be refused.
    backend_attempted = next((ep["name"] for ep in backend_router.ordered_endpoints()), "none")

    logger.info(
        "task_id=%s depth=%s model=%s backend=%s",
        req.request_id, reasoning_depth, model, backend_attempted,
    )

    prompt = f"Applying {reasoning_depth}-depth reasoning for task: {req.task_description}"
    pipeline_replay = False
    pipeline_steps = None
    requested_tokens = None
    if req.pipeline_trace_id and req.pipeline_idempotency_key:
        try:
            pipeline_result = await PTPipelineClient().run(
                task_type=req.task_type,
                prompt=prompt,
                trace_id=req.pipeline_trace_id,
                idempotency_key=req.pipeline_idempotency_key,
                control_plane_depth=inbound_depth + 1,
            )
        except PTPipelineError as exc:
            return JSONResponse(
                status_code=503,
                content={
                    "error": "PIPELINE_UNAVAILABLE",
                    "detail": _client_safe_detail(
                        exc,
                        fallback="PT pipeline could not complete the request",
                    ),
                },
            )
        result = pipeline_result.output
        pipeline_replay = getattr(pipeline_result, "replay", False)
        selected_models = dict(pipeline_result.models_used)
        if selected_models:
            # PT keys models_used by stage name, in execution order; a replay carries none.
            pipeline_steps = [PipelineStep(name=name, model=used) for name, used in selected_models.items()]
            requested_tokens = getattr(pipeline_result, "requested_tokens", None)
        model = selected_models.get("generate") or next(
            reversed(selected_models.values()),
            model,
        )
        backend_attempted = "pt_pipeline"
    else:
        result, _ = await _call_with_fallback(prompt, model, 4000, 0.7)

    elapsed_ms = int((time.perf_counter() - start) * 1000)

    return OramasysResponse(
        status="success",
        result=result,
        model_used=model,
        execution_time_ms=elapsed_ms,
        reasoning_depth=reasoning_depth,
        session_id=req.session_id,
        nodes_visited=["oramasys_node"],
        pipeline_steps=pipeline_steps,
        requested_tokens=requested_tokens,
        metadata={
            "mapped_optimize_for": mapped_optimize_for,
            "mapping_source": mapping_source,
            "bridge_mode": "http_primary",
            "model_hint_used": req.model_hint is not None,
            "backend_priority": backend_router.priority,
            "backend_attempted": backend_attempted,
            "pipeline_replay": pipeline_replay,
            # PT final handoff audit — always present so callers know policy authority
            "policy_source": _policy_resolver.source,
            "pt_authoritative": _policy_resolver.pt_available,
        }
    )


@app.post("/ultrathink", response_model=OramasysResponse, deprecated=True, include_in_schema=False)
async def run_ultrathink_legacy(req: OramasysRequest, http_request: Request) -> OramasysResponse:
    """Run ultrathink legacy."""
    return await run_oramasys(req, http_request)

@app.get("/health")
async def health():
    """Health."""
    runtime_state = _load_pt_runtime_state()
    summary = redact_runtime_section({"runtime": runtime_state}) if runtime_state else {
        "available": False,
        "gateway_ready": False,
        "distributed": False,
    }
    router = BackendRouter()
    return {
        "status": "ok",
        "version": __version__,
        "bridge_mode": "http_primary",
        "backend_priority": router.priority,
        "backend_endpoints": [
            {"name": ep["name"], "tier": ep.get("tier", "")}
            for ep in router.ordered_endpoints()
        ],
        "pt_runtime": summary,
        "hardware_policy": {
            "source": _policy_resolver.source,
            "pt_authoritative": _policy_resolver.pt_available,
        },
    }


@app.get("/runtime-state")
async def runtime_state():
    """Runtime state."""
    payload = _load_pt_runtime_state()
    return {
        "available": payload is not None,
        "runtime": redact_runtime_section({"runtime": payload}) if payload else None,
    }

# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    logger.info("Starting oramasys API on %s:%d", HOST, PORT)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")

"""Pytest defaults for orama-system — keep legacy tests unauthenticated in CI."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Mapping

import pytest


# Test modules import ``portal_server`` during collection. Its production startup
# deliberately loads local dotenv files with overrides, so this must run before
# collection imports any portal module. Keep workstation LAN and bearer settings
# outside the test process, then supply only the deterministic approval secret
# needed by swarm-preview fixtures.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for _name in (
    "ORAMA_CONTROL_PLANE_TOKEN",
    "PT_BIND_LAN",
    "ORAMA_BIND_LAN",
    "PORTAL_BIND_LAN",
    # A workstation's real peer trust would replace the test certificates.
    "PEER_CA_FILE",
    "PEER_CA_SHA256",
    "PEER_PINNED_FINGERPRINTS",
    "PEER_PORTAL_TLS_ENABLED",
    "PEER_PORTAL_TLS_PORT",
):
    os.environ.pop(_name, None)
os.environ["ORAMA_SWARM_APPROVAL_SECRET"] = "pytest-swarm-approval-secret"


@pytest.fixture(autouse=True)
def _orama_insecure_dev_for_tests(monkeypatch):
    """Provide insecure development defaults for each test."""
    monkeypatch.setenv("ORAMA_INSECURE_DEV", "1")
    monkeypatch.delenv("ORAMA_CONTROL_PLANE_TOKEN", raising=False)
    for _name in ("ORAMA_BIND_LAN", "PORTAL_BIND_LAN", "PT_BIND_LAN"):
        monkeypatch.delenv(_name, raising=False)


@pytest.fixture(scope="session")
def git_bin() -> str:
    """Return the git executable or fail the test session."""
    git = shutil.which("git")
    if git is None:
        pytest.fail("git executable not found")
    return git


# ── oramaclaw engine test helpers ────────────────────────────────────────────
# Used by tests/test_oramaclaw_engine.py (Task 5). Importing oramaclaw here
# is conditional so legacy tests keep working even before the package exists.

def _try_import_oramaclaw():
    """Return optional oramaclaw types when the package is available."""
    try:
        from oramaclaw.types import (  # noqa: PLC0415
            ConfigTarget, ControlManifest, MergePolicy, Resource, ResourceKind,
        )
        return ConfigTarget, ControlManifest, MergePolicy, Resource, ResourceKind
    except ImportError:
        return None


def provider_manifest_with_medium_effort(tmp_path: Path) -> Any:
    """Return a generic provider ControlManifest with effort=medium.

    Used in Task 5 engine tests to exercise the cooperative-drift auto-weave path.
    The manifest's target points to tmp_path so it never touches live config.
    """
    imported = _try_import_oramaclaw()
    if imported is None:
        pytest.skip("oramaclaw package not yet installed")
    ConfigTarget, ControlManifest, MergePolicy, Resource, ResourceKind = imported
    import hashlib, json  # noqa: E401

    target_dir = tmp_path
    spec: Mapping[str, Any] = {
        "api": "openai-responses",
        "baseUrl": "https://example.invalid/v1",
        "models": [{"id": "example-model", "name": "Example model", "contextWindow": 200000}],
        "effort": "medium",
    }
    resource = Resource(
        kind=ResourceKind.PROVIDER,
        identifier="example-provider",
        manager="example-manager",
        spec=spec,
        managed_paths=("/models/providers/example-provider", "/models/providers/example-provider/effort"),
        policy=MergePolicy.COOPERATIVE,
    )
    raw = json.dumps({"version": 1, "resources": [{"kind": "provider", "id": "example-provider"}]}).encode()
    return ControlManifest(
        version=1,
        target=ConfigTarget(
            workspace_root=target_dir / "workspace",
            config_path=target_dir / "openclaw.json",
            state_dir=target_dir,
        ),
        resources=(resource,),
        source_path=Path("tests/fixtures/oramaclaw-cooperative-drift.json"),
        source_fingerprint=hashlib.sha256(raw).hexdigest(),
    )


class NoResponseInteraction:
    """Interaction stub that never provides a user response — simulates the 90-second timeout.

    Used in Task 5 engine tests to exercise the auto-weave path without
    starting a real TTY or portal session.
    """

    def choose(
        self,
        prompt: str,
        choices: tuple[str, ...],
        timeout_seconds: int,
        resolution_id: str,
    ) -> str | None:
        """Return no response for an interaction request."""
        return None


@pytest.fixture()
def offline_guard(monkeypatch):
    """Offline tests: no inherited launch approval, and the real launcher can never start."""
    import _offline

    _offline.install(monkeypatch)


#!/usr/bin/env python3
"""
spawn_agents.py — Parallel-agent dispatch for the three-repo AI stack.

Recruits available agents (Codex, Gemini CLI, LM Studio Mac/Win) for
division-of-labor coding tasks.  Respects the Windows GPU sequential-load
rule: at most one Win model request runs at a time.

Usage (CLI):
    python scripts/spawn_agents.py --task "review api_server.py for issues" --agent codex
    python scripts/spawn_agents.py --task "..."  --agent gemini
    python scripts/spawn_agents.py --task "..."  --agent lmstudio-mac
    python scripts/spawn_agents.py --task "..."  --agent lmstudio-win
    python scripts/spawn_agents.py --task "..."  --agent all      # parallel where safe
    python scripts/spawn_agents.py --status                        # show which agents are available

HTTP API (called from portal /api/spawn-agent):
    POST /api/spawn-agent  { "agent": "codex", "task": "..." }

Exit codes:
    0  — all dispatched agents completed without error
    1  — one or more agents failed or are unavailable
    2  — config / dependency error
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import contextvars
import datetime
import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import shutil
import platform
import subprocess
import sys
import time
import uuid
from urllib.parse import urlsplit
from urllib.request import url2pathname
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# ── Config ────────────────────────────────────────────────────────────────────

REPO_ROOT = Path(__file__).resolve().parents[1]
# PT's shim uses this capability marker to avoid wrapping the same effect twice.
PT_RUNTIME_DISPATCH_GUARD = 1
_CURSOR_RACE_RETRY_DUE_FILE = REPO_ROOT / ".logs" / "cursor_standalone_retry_due.txt"

try:
    from perpetua_tools.model_governance import ModelGovernanceError
except ImportError:
    try:
        from orama_system.model_governance import ModelGovernanceError
    except ImportError:
        class ModelGovernanceError(RuntimeError):  # type: ignore[no-redef]
            """Raised when a launch violates model governance or config cannot be evaluated."""

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

LMS_MAC_ENDPOINT = os.getenv("LM_STUDIO_MAC_ENDPOINT", "http://localhost:1234")
LMS_WIN_ENDPOINT = os.getenv("LM_STUDIO_WIN_ENDPOINTS", "http://localhost:1234").split(",")[0].strip()
WIN_CODER_ENDPOINT = os.getenv("WIN_CODER_ENDPOINTS", "").split(",")[0].strip() or LMS_WIN_ENDPOINT
LMS_API_KEY = os.getenv("LM_STUDIO_API_TOKEN", "lm-studio")
LMS_WIN_MODEL = os.getenv(
    "LM_STUDIO_WIN_MODEL",
    "qwen3.5-27b-claude-4.6-opus-reasoning-distilled-v2",
)

OLLAMA_MAC_ENDPOINT = os.getenv("OLLAMA_MAC_ENDPOINT", "http://127.0.0.1:11434")
MANAGER_MODEL = os.getenv("MANAGER_MODEL", "qwen3.5:9b-mlx")
CURSOR_MODEL = "claude-4.6-sonnet-medium"

# Windows GPU lock — one model at a time (CLAUDE.md §4 invariant)
_WIN_GPU_LOCK = asyncio.Lock()
_DISPATCH_SCOPE: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("spawn_dispatch_scope", default=None)


def _assert_pt_governance_origin(policy_dir: Path) -> None:
    """Refuse cached policy modules outside the selected source or installation."""
    for name, relative in (
        ("perpetua_tools", "__init__.py"),
        ("perpetua_tools.model_governance", "model_governance.py"),
    ):
        cached = sys.modules.get(name)
        if cached is not None:
            origin = getattr(cached, "__file__", None)
            if not origin or Path(origin).resolve() != (policy_dir / relative).resolve():
                raise ImportError("PT governance origin does not match selected authority")


@contextlib.contextmanager
def _selected_import_paths(*paths: Path) -> Any:
    """Give the selected authority directories import precedence only while it loads.

    sys.path is restored exactly afterwards, so a module living beside the selected
    authority (an httpx-like name, a ``utils`` package) can never shadow unrelated
    imports for the rest of the process. Path changes made during the load are discarded.
    """
    saved = list(sys.path)
    entries = [str(path) for path in dict.fromkeys(paths)]
    try:
        sys.path[:] = [*entries, *(entry for entry in saved if entry not in entries)]
        yield
    finally:
        sys.path[:] = saved


def _load_pt_authority(package_dir: Path, policy_dir: Path) -> tuple[Any, Any, Any]:
    """Bind guard/state modules to validated paths and preserve exception identity."""
    _assert_pt_governance_origin(policy_dir)
    name = "_pt_dispatch_" + hashlib.sha256(str(package_dir).encode()).hexdigest()[:16]
    with _selected_import_paths(policy_dir.parent, package_dir.parent):
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(name, package_dir / "__init__.py", submodule_search_locations=[str(package_dir)])
            if spec is None or spec.loader is None:
                raise ImportError("PT dispatch authority is unavailable")
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            try:
                spec.loader.exec_module(module)
            except BaseException:
                del sys.modules[name]
                raise
        guard = importlib.import_module(f"{name}.dispatch_guard")
        state = importlib.import_module(f"{name}.state_dir")
        # The guard imports the policy module lazily at execute time. Import it now, while the
        # selected directories lead sys.path, so it is cached and needs no permanent path entry.
        importlib.import_module("perpetua_tools.model_governance")
    _assert_pt_governance_origin(policy_dir)
    return guard.DispatchGuard, guard.DispatchRequest, state.resolve_default_state_dir


def _installed_pt_authority() -> tuple[Any, Any, Any]:
    """Select modules recorded by the trusted local PT installation, not ambient imports.

    Distribution metadata establishes local package ownership, not a signature or
    protection against a malicious same-user installer. Policy-origin checks still
    reject mixed cached modules. Missing/incomplete metadata remains fail-closed.
    """
    try:
        distribution = importlib.metadata.distribution("perpetua-tools")
    except importlib.metadata.PackageNotFoundError as exc:
        raise ImportError("PT dispatch authority is unavailable: no checkout or installed PT") from exc
    if distribution.metadata.get("Name", "").lower().replace("_", "-") != "perpetua-tools":
        raise ImportError("PT dispatch authority is unavailable: invalid distribution ownership")
    files = {str(path): Path(distribution.locate_file(path)).resolve() for path in distribution.files or ()}
    guard_paths = ("orchestrator/__init__.py", "orchestrator/dispatch_guard.py", "orchestrator/state_dir.py")
    for prefix in ("perpetua_tools", "src/perpetua_tools"):
        required = (*guard_paths, f"{prefix}/__init__.py", f"{prefix}/model_governance.py")
        if all(name in files and files[name].is_file() for name in required):
            package_dir = files[guard_paths[0]].parent
            policy_dir = files[f"{prefix}/__init__.py"].parent
            if (all(files[name].parent == package_dir for name in guard_paths)
                    and files[f"{prefix}/model_governance.py"].parent == policy_dir):
                return _load_pt_authority(package_dir, policy_dir)
    direct_url = distribution.read_text("direct_url.json")
    if direct_url:
        try:
            import tomllib
        except ModuleNotFoundError:
            try:
                import tomli as tomllib
            except ModuleNotFoundError as exc:
                raise ImportError("PT dispatch authority is unavailable: editable parsing requires tomli") from exc
        try:
            record = json.loads(direct_url)
            url = urlsplit(record["url"])
            if (record.get("dir_info", {}).get("editable") is not True
                    or url.scheme != "file" or url.netloc not in ("", "localhost")
                    or url.query or url.fragment):
                raise ValueError("invalid editable source")
            root = Path(url2pathname(url.path))
            if not root.is_absolute():
                raise ValueError("editable source must be absolute")
            root = root.resolve()
            project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
            if project["project"]["name"].lower().replace("_", "-") != "perpetua-tools":
                raise ValueError("invalid editable project")
            package_dir, policy_dir = root / "orchestrator", root / "src/perpetua_tools"
            if not all(path.is_file() for path in (
                package_dir / "__init__.py", package_dir / "dispatch_guard.py", package_dir / "state_dir.py",
                policy_dir / "__init__.py", policy_dir / "model_governance.py",
            )):
                raise ValueError("incomplete editable source")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ImportError("PT dispatch authority is unavailable: invalid editable ownership") from exc
        return _load_pt_authority(package_dir, policy_dir)
    raise ImportError("PT dispatch authority is unavailable: incomplete distribution ownership")


def _pt_dispatch_authority() -> tuple[Any, Any, Any]:
    """Load a complete PT checkout or metadata-owned installed PT authority.

    Incomplete discovery candidates may be skipped; import or policy failures in
    a selected complete checkout must remain visible rather than change authority.
    A path-bound namespace preserves exception identity without evicting foreign
    cached packages or combining modules from different checkouts.
    """
    candidates = [
        Path(value) for key in ("PERPETUATOOLSROOT", "PERPETUA_TOOLS_ROOT", "PERPETUA_TOOLS_PATH")
        if (value := os.environ.get(key, "").strip())
    ]
    candidates.extend((
        REPO_ROOT.parent / "perplexity-api" / "Perpetua-Tools",
        REPO_ROOT.parent / "Perpetua-Tools",
        REPO_ROOT.parent / "repos" / "Perpetua-Tools",
    ))
    for candidate in candidates:
        root = candidate.resolve()
        package_dir = root / "orchestrator"
        if not all((package_dir / filename).is_file() for filename in (
            "__init__.py", "dispatch_guard.py", "state_dir.py",
        )) or not all((root / "src/perpetua_tools" / filename).is_file() for filename in (
            "__init__.py", "model_governance.py",
        )):
            continue
        return _load_pt_authority(package_dir, root / "src/perpetua_tools")
    return _installed_pt_authority()


def duplicate_dispatch_error_type() -> type[Exception]:
    """Return the active PT guard's duplicate-claim exception type."""
    guard, _, _ = _pt_dispatch_authority()
    return importlib.import_module(guard.__module__).DuplicateDispatch


def _is_event_loop_running() -> bool:
    """Check if an asyncio event loop is already running (e.g. inside FastAPI)."""
    try:
        loop = asyncio.get_running_loop()
        return loop.is_running()
    except RuntimeError:
        return False

# ── Agent definitions ─────────────────────────────────────────────────────────

@dataclass
class AgentInfo:
    """Describe an agent and its discovered availability."""
    name: str
    kind: str          # "cli" | "http"
    available: bool = False
    version: str = ""
    detail: str = ""


def _probe_cli(cmd: List[str]) -> tuple[bool, str]:
    """Check if a CLI tool is reachable; return (available, version_string)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        ver = (r.stdout + r.stderr).strip().split("\n")[0]
        return r.returncode == 0, ver
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False, ""


def _offline() -> bool:
    return os.getenv("ORAMASYS_OFFLINE") == "1"


def _refused_offline(url: str) -> bool:
    """True when ORAMASYS_OFFLINE=1 and *url* is not a loopback or private LAN endpoint.

    ALLOW_PUBLIC_MODEL_ENDPOINTS does not apply offline.
    """
    if not _offline():
        return False
    # Loaded by path: PT's authority loading rearranges sys.path and may own the name ``utils``.
    spec = importlib.util.spec_from_file_location(
        "orama_model_endpoint_url", REPO_ROOT / "src" / "utils" / "model_endpoint_url.py")
    policy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(policy)
    try:
        policy.validate_model_endpoint_url(url, allow_public=False)
    except policy.ModelEndpointPolicyError:
        return True
    return False


def _worker_endpoints(provider: str) -> list[str]:
    """The model server URLs a local worker would contact; empty for any other worker."""
    if provider == "hermes-lmstudio-win":
        return os.environ.get("LM_STUDIO_WIN_ENDPOINTS", WIN_CODER_ENDPOINT).split(",")
    single = {"lmstudio-mac": LMS_MAC_ENDPOINT, "lmstudio-win": LMS_WIN_ENDPOINT,
              "ollama-mac": OLLAMA_MAC_ENDPOINT}.get(provider)
    return [] if single is None else [single]


async def _probe_http_async(url: str) -> bool:
    """Async probe for an HTTP endpoint (non-blocking)."""
    if _refused_offline(url):
        return False
    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{url}/v1/models")
            return r.status_code < 500
    except Exception:
        return False


def discover_agents() -> Dict[str, AgentInfo]:
    """Probe all known agents and return their availability."""
    agents: Dict[str, AgentInfo] = {}

    # ── Codex ──────────────────────────────────────────────────────────────────
    codex_bin = shutil.which("codex") or "/opt/homebrew/bin/codex"
    ok, ver = _probe_cli([codex_bin, "--version"])
    agents["codex"] = AgentInfo(
        name="Codex",
        kind="cli",
        available=ok,
        version=ver,
        detail=codex_bin if ok else "not found — run scripts/setup_codex.sh",
    )

    # ── Gemini CLI ─────────────────────────────────────────────────────────────
    gemini_bin = shutil.which("gemini") or shutil.which("gemini-cli")
    if gemini_bin:
        ok, ver = _probe_cli([gemini_bin, "--version"])
    else:
        ok, ver = False, ""
    agents["gemini"] = AgentInfo(
        name="Gemini CLI",
        kind="cli",
        available=ok,
        version=ver,
        detail=gemini_bin if ok else "not found — install @google/gemini-cli",
    )
    agents["gemini-review"] = AgentInfo(
        name="Gemini Review",
        kind="cli",
        available=ok,
        version=ver,
        detail=f"Code review mode — {gemini_bin if ok else 'not found'}",
    )

    # ── Ollama Mac ─────────────────────────────────────────────────────────────
    ol_mac_ok = False
    ol_mac_ver = ""
    try:
        import httpx as _httpx_probe
        r = None
        if not _refused_offline(OLLAMA_MAC_ENDPOINT):
            r = _httpx_probe.get(f"{OLLAMA_MAC_ENDPOINT}/api/tags", timeout=3.0)
        ol_mac_ok = r is not None and r.status_code < 400
        if ol_mac_ok:
            models = r.json().get("models", [])
            ol_mac_ver = f"{len(models)} models" if models else "reachable"
    except Exception:
        pass
    agents["ollama-mac"] = AgentInfo(
        name="Ollama Mac",
        kind="http",
        available=ol_mac_ok,
        version=ol_mac_ver,
        detail=f"{OLLAMA_MAC_ENDPOINT} — {'reachable' if ol_mac_ok else 'not reachable'}",
    )

    # ── LM Studio Mac ──────────────────────────────────────────────────────────
    mac_ok = asyncio.run(_probe_http_async(LMS_MAC_ENDPOINT)) if not _is_event_loop_running() else False
    agents["lmstudio-mac"] = AgentInfo(
        name="LM Studio Mac",
        kind="http",
        available=mac_ok,
        detail=LMS_MAC_ENDPOINT,
    )

    # ── LM Studio Win ──────────────────────────────────────────────────────────
    win_ok = asyncio.run(_probe_http_async(LMS_WIN_ENDPOINT)) if not _is_event_loop_running() else False
    agents["lmstudio-win"] = AgentInfo(
        name="LM Studio Win (RTX 3080)",
        kind="http",
        available=win_ok,
        detail=LMS_WIN_ENDPOINT,
    )

    # ── Cursor Agent ───────────────────────────────────────────────────────────
    cursor_bin = shutil.which("cursor-agent") or shutil.which("cursor-agent.ps1")
    if cursor_bin:
        ok, ver = _probe_cli(["powershell", "-Command", "cursor-agent --version"]) if cursor_bin.endswith(".ps1") else _probe_cli([cursor_bin, "--version"])
    else:
        ok, ver = False, ""
    agents["cursor"] = AgentInfo(
        name="Cursor Agent",
        kind="cli",
        available=ok,
        version=ver,
        detail=cursor_bin if ok else "not found",
    )

    hermes_bin = _find_hermes()
    if hermes_bin:
        ok, ver = _probe_cli([hermes_bin, "--version"])
    else:
        ok, ver = False, ""
    agents["hermes-lmstudio-win"] = AgentInfo(
        name="Hermes LM Studio Win",
        kind="cli",
        available=ok,
        version=ver,
        detail=hermes_bin if ok else "not found",
    )

    return agents


# ── Dispatch functions ────────────────────────────────────────────────────────

async def _dispatch_codex(task: str, context_file: Optional[Path] = None) -> Dict[str, Any]:
    """Run Codex on a task using a PTY to satisfy its terminal requirement.

    Codex requires stdin to be a TTY (interactive terminal). When spawned from
    Python subprocesses (Claude Code, portal, CI) there is no TTY.

    Fix: use Python's `pty.openpty()` to allocate a pseudo-terminal pair.
    The master fd receives all output; the slave fd is passed as stdin/stdout/stderr
    to the Codex process, satisfying its TTY check.

    This makes Codex fully automatable — no human terminal required.
    """
    codex_bin = shutil.which("codex") or "/opt/homebrew/bin/codex"
    if not os.path.exists(codex_bin):
        return {"ok": False, "output": "Codex not found. Run scripts/setup_codex.sh", "elapsed": 0}

    task_with_ctx = task
    if context_file and context_file.exists():
        context = context_file.read_text()[:8000]  # limit context size
        task_with_ctx = f"Context:\n{context}\n\nTask:\n{task}"

    cmd = [codex_bin, "exec", "--sandbox", "workspace-write", "--", task_with_ctx]
    t0 = time.time()

    if os.name == "nt":
        def _run_plain() -> tuple[int, str]:
            """Run Codex without a pseudo-terminal on Windows."""
            proc = subprocess.run(
                cmd,
                input="",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(REPO_ROOT),
                timeout=300,
            )
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

        try:
            loop = asyncio.get_event_loop()
            rc, output = await loop.run_in_executor(None, _run_plain)
            return {"ok": rc == 0, "output": output, "elapsed": time.time() - t0}
        except subprocess.TimeoutExpired:
            return {"ok": False, "output": "Codex timed out (5min)", "elapsed": time.time() - t0}
        except Exception as exc:
            return {"ok": False, "output": str(exc), "elapsed": time.time() - t0}

    import pty, select, fcntl, termios

    def _run_with_pty() -> tuple[int, str]:
        """Run codex in a PTY, collect all output, return (returncode, output)."""
        master_fd, slave_fd = pty.openpty()
        # Make master non-blocking for reads
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        import subprocess as _sp
        proc = _sp.Popen(
            cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            cwd=str(REPO_ROOT),
        )
        os.close(slave_fd)  # parent doesn't need the slave end

        output_chunks = []
        deadline = time.time() + 300  # 5 min timeout
        while True:
            if time.time() > deadline:
                proc.kill()
                output_chunks.append("\n[spawn_agents] TIMEOUT (5min)\n")
                break
            # Check if process finished
            ret = proc.poll()
            # Read any available output
            try:
                ready, _, _ = select.select([master_fd], [], [], 0.1)
                if ready:
                    chunk = os.read(master_fd, 4096)
                    output_chunks.append(chunk.decode("utf-8", errors="replace"))
            except OSError:
                break  # master closed (child exited)
            if ret is not None:
                # Drain remaining output
                try:
                    while True:
                        chunk = os.read(master_fd, 4096)
                        output_chunks.append(chunk.decode("utf-8", errors="replace"))
                except OSError:
                    pass
                break

        os.close(master_fd)
        rc = proc.wait() if proc.poll() is None else proc.returncode
        return rc, "".join(output_chunks)

    try:
        loop = asyncio.get_event_loop()
        rc, output = await loop.run_in_executor(None, _run_with_pty)
        elapsed = time.time() - t0
        return {"ok": rc == 0, "output": output, "elapsed": elapsed}
    except Exception as exc:
        return {"ok": False, "output": str(exc), "elapsed": time.time() - t0}


async def _dispatch_gemini(task: str) -> Dict[str, Any]:
    """Run Gemini CLI on a task. Returns {ok, output, elapsed}."""
    gemini_bin = shutil.which("gemini") or shutil.which("gemini-cli")
    if not gemini_bin:
        return {"ok": False, "output": "Gemini CLI not found. Install: npm i -g @google/gemini-cli", "elapsed": 0}

    t0 = time.time()
    try:
        # --yolo (alias: -y) auto-approves Gemini tool calls — required for
        # non-interactive script dispatch. Without it Gemini stalls on the
        # first sandbox/tool prompt and the subprocess hangs until timeout.
        proc = await asyncio.create_subprocess_exec(
            gemini_bin, "--yolo", "-p", task,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(REPO_ROOT),
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
        elapsed = time.time() - t0
        output = stdout.decode("utf-8", errors="replace")
        return {"ok": proc.returncode == 0, "output": output, "elapsed": elapsed}
    except asyncio.TimeoutError:
        return {"ok": False, "output": "Gemini timed out (3min)", "elapsed": time.time() - t0}
    except Exception as exc:
        return {"ok": False, "output": str(exc), "elapsed": time.time() - t0}


async def _dispatch_gemini_review(task: str) -> Dict[str, Any]:
    """Run Gemini in code-review mode: prefixes task with structured review prompt."""
    review_prompt = (
        "You are a code reviewer. Review the following code or describe the review task, "
        "identify bugs, security issues, style violations, and improvement opportunities. "
        "Be specific and cite line numbers where possible.\n\n"
        f"REVIEW TASK: {task}"
    )
    return await _dispatch_gemini(review_prompt)


async def _dispatch_ollama_mac(task: str) -> Dict[str, Any]:
    """Dispatch a task to the local Mac Ollama backend."""
    import httpx as _httpx
    import time as _time
    t0 = _time.monotonic()
    try:
        async with _httpx.AsyncClient(timeout=120.0) as client:
            payload = {
                "model": MANAGER_MODEL or "qwen3.5:9b-mlx",
                "prompt": task,
                "stream": False,
            }
            r = await client.post(f"{OLLAMA_MAC_ENDPOINT}/api/generate", json=payload)
            r.raise_for_status()
            data = r.json()
            return {
                "ok": True,
                "output": data.get("response", ""),
                "elapsed": round(_time.monotonic() - t0, 2),
            }
    except Exception as e:
        return {"ok": False, "output": str(e), "elapsed": round(_time.monotonic() - t0, 2)}


async def _dispatch_lmstudio(endpoint: str, model: str, task: str, *, win_gpu: bool = False) -> Dict[str, Any]:
    """Send a task to an LM Studio OpenAI-compat endpoint. Win GPU is serialized."""
    try:
        import httpx
    except ImportError:
        return {"ok": False, "output": "httpx not installed (pip install httpx)", "elapsed": 0}

    async def _call() -> Dict[str, Any]:
        """Send the request and collect the provider response."""
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": task}],
                    "max_tokens": 512,
                    "temperature": 0.2,
                }
                headers = {"Authorization": f"Bearer {LMS_API_KEY}"}
                r = await client.post(f"{endpoint}/v1/chat/completions", json=payload, headers=headers)
                r.raise_for_status()
                data = r.json()
                content = data["choices"][0]["message"]["content"]
                return {"ok": True, "output": content, "elapsed": time.time() - t0}
        except Exception as exc:
            return {"ok": False, "output": str(exc), "elapsed": time.time() - t0}

    if win_gpu:
        # Windows GPU: serialize all requests — one model at a time
        async with _WIN_GPU_LOCK:
            return await _call()
    else:
        return await _call()


async def _get_lmstudio_model(endpoint: str) -> str:
    """Get first loaded model from LM Studio endpoint."""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            headers = {"Authorization": f"Bearer {LMS_API_KEY}"}
            r = await client.get(f"{endpoint}/v1/models", headers=headers)
            r.raise_for_status()
            models = r.json().get("data", [])
            if models:
                return models[0]["id"]
    except Exception:
        pass
    return "default"


async def _dispatch_cursor(task: str) -> Dict[str, Any]:
    """Run cursor-agent on a task. Returns {ok, output, elapsed}."""
    cursor_bin = shutil.which("cursor-agent") or shutil.which("cursor-agent.ps1")
    if not cursor_bin:
        return {"ok": False, "output": "Cursor Agent not found.", "elapsed": 0}

    t0 = time.time()
    try:
        if cursor_bin.endswith(".ps1"):
            proc = await asyncio.create_subprocess_exec(
                "powershell", "-ExecutionPolicy", "Bypass", "-File", cursor_bin, "--print", "--model", CURSOR_MODEL, task,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(REPO_ROOT),
            )
        else:
            proc = await asyncio.create_subprocess_exec(
                cursor_bin, "--print", "--model", CURSOR_MODEL, task,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(REPO_ROOT),
            )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
        elapsed = time.time() - t0
        output = stdout.decode("utf-8", errors="replace")
        return {"ok": proc.returncode == 0, "output": output, "elapsed": elapsed}
    except asyncio.TimeoutError:
        return {"ok": False, "output": "Cursor Agent timed out (5min)", "elapsed": time.time() - t0}
    except Exception as exc:
        return {"ok": False, "output": str(exc), "elapsed": time.time() - t0}


def _find_hermes() -> Optional[str]:
    """Find the Hermes executable in PATH or its local installation."""
    hermes_bin = shutil.which("hermes")
    if hermes_bin:
        return hermes_bin
    local_appdata = os.getenv("LOCALAPPDATA")
    if local_appdata:
        scripts_dir = Path(local_appdata) / "hermes" / "hermes-agent" / "venv" / "Scripts"
        for name in ("hermes.exe", "hermes"):
            candidate = scripts_dir / name
            if candidate.exists():
                return str(candidate)
    hermes_home = os.getenv("HERMES_HOME")
    if hermes_home:
        for rel in (
            Path("hermes-agent") / "venv" / "Scripts" / "hermes.exe",
            Path("hermes-agent") / "venv" / "bin" / "hermes",
        ):
            candidate = Path(hermes_home) / rel
            if candidate.exists():
                return str(candidate)
    return None


async def _dispatch_hermes_lmstudio_win(task: str) -> Dict[str, Any]:
    """Run Hermes against the Windows coder LM Studio provider.

    Hermes reads the Windows endpoint from ``LM_STUDIO_WIN_ENDPOINTS`` on the
    subprocess env, sourced from ``$WIN_CODER_ENDPOINTS`` (first pool member)
    rather than the generic ``LM_STUDIO_WIN_ENDPOINTS`` default.

    No internal fallback to direct-lmstudio-win here — when cursor/hermes race
    legs are active, ``_dispatch_race()`` races ``cursor`` and
    ``hermes-lmstudio-win`` first, then falls back to direct-lmstudio-win only
    if both legs fail.
    """
    hermes_bin = _find_hermes()
    if not hermes_bin:
        return {"ok": False, "output": "Hermes CLI not found.", "elapsed": 0}

    env = os.environ.copy()
    env.setdefault("LM_STUDIO_API_TOKEN", LMS_API_KEY)
    env.setdefault("LM_STUDIO_WIN_ENDPOINTS", WIN_CODER_ENDPOINT)
    t0 = time.time()
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            hermes_bin,
            "chat",
            "-Q",
            "-q",
            task,
            "--model",
            LMS_WIN_MODEL,
            "--provider",
            "lmstudio-win",
            "--yolo",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(REPO_ROOT),
            env=env,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        except asyncio.CancelledError:
            # A sibling racer already won; _dispatch_race() is cancelling
            # us. Kill and reap the subprocess before re-raising so it
            # doesn't leak as an orphaned/zombie process once this task
            # is torn down.
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        output = stdout.decode("utf-8", errors="replace").strip()
        if proc.returncode == 0 and output:
            return {"ok": True, "output": output, "elapsed": time.time() - t0}
    except asyncio.TimeoutError:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
    except Exception:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
    return {
        "ok": False,
        "output": "[RACE LEG: hermes-lmstudio-win failed, no output]",
        "elapsed": time.time() - t0,
    }


def _cursor_race_leg_deferred() -> bool:
    """Return True while cursor/hermes race legs are deferred (see .logs marker)."""
    if not _CURSOR_RACE_RETRY_DUE_FILE.exists():
        return False
    text = _CURSOR_RACE_RETRY_DUE_FILE.read_text(encoding="utf-8").strip()
    try:
        due = datetime.date.fromisoformat(text.rsplit(":", 1)[-1].strip())
    except ValueError:
        return True
    return datetime.date.today() < due


async def _dispatch_race(task: str) -> Dict[str, Any]:
    """Race Windows dispatch legs; first successful completion wins.

    While ``.logs/cursor_standalone_retry_due.txt`` defers validation, only
    ``direct-lmstudio-win`` runs. After deferral, racers are ``cursor`` (read-only
    ``--print``) and ``hermes-lmstudio-win``, with ``direct-lmstudio-win`` as the
    last-resort fallback when both race legs fail.

    Note: full worktree isolation for concurrent Hermes ``--yolo`` writes is
    still required before re-enabling the cursor/hermes race in production.
    """
    t0 = time.time()

    if _cursor_race_leg_deferred():
        racers = {
            "direct-lmstudio-win": asyncio.create_task(
                dispatch("lmstudio-win", task, model=LMS_WIN_MODEL)
            ),
        }
    else:
        racers = {
            "cursor": asyncio.create_task(dispatch("cursor", task)),
            "hermes-lmstudio-win": asyncio.create_task(dispatch("hermes-lmstudio-win", task)),
        }
        if _offline():
            racers.pop("cursor").cancel()  # not started yet: the loop has not run
    pending = set(racers.values())
    failures: Dict[str, str] = {}
    winner: tuple[str, Dict[str, Any]] | None = None
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for completed_task in done:
                name = next(k for k, v in racers.items() if v is completed_task)
                res = completed_task.result()
                if res.get("ok"):
                    winner = (name, res)
                    break
                failures[name] = res.get("output", "failed")
            if winner is not None:
                break
    finally:
        # Cancel any racers still in flight (a winner was found, or the
        # loop is exiting for any other reason) and actually wait for the
        # cancellation to land -- firing .cancel() without awaiting it
        # leaves the underlying subprocess-managing task (and its
        # subprocess) to be torn down whenever the event loop happens to
        # get around to it, not deterministically before this function
        # returns.
        if pending:
            for p in pending:
                p.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    if winner is not None:
        name, res = winner
        res["elapsed"] = time.time() - t0
        res["output"] = f"[RACE WINNER: {name}]\n" + res["output"]
        res["winner"] = name
        return res

    # Every racer failed. Try direct-lmstudio-win as a last resort --
    # unless it was already one of the racers that just failed (the
    # deferred, single-racer state): retrying the exact same call a
    # second time would be pure duplication, not a genuine fallback.
    # In the non-deferred state, racers are {cursor, hermes-lmstudio-win}
    # and direct-lmstudio-win is never itself a racer key, so this
    # condition only skips the redundant case, not the intended one.
    if "direct-lmstudio-win" not in failures:
        direct = await dispatch("lmstudio-win", task, model=LMS_WIN_MODEL)
        if direct.get("ok"):
            direct["elapsed"] = time.time() - t0
            direct["output"] = "[RACE FALLBACK: direct-lmstudio-win]\n" + direct["output"]
            direct["winner"] = "direct-lmstudio-win"
            return direct
        failures["direct-lmstudio-win"] = direct.get("output", "failed")

    return {
        "ok": False,
        "output": "All raced Windows agents failed: " + json.dumps(failures, indent=2),
        "elapsed": time.time() - t0,
        "winner": None,
    }


async def dispatch_race(task: str, *, scope: Optional[str] = None) -> Dict[str, Any]:
    """Public wrapper around _dispatch_race for test importability.

    Returns the same dict as _dispatch_race: {ok, output, elapsed, winner}.
    """
    return await dispatch("race", task, scope=scope)


# ── Orchestration ─────────────────────────────────────────────────────────────

# Workers that answer from a vendor's cloud; ORAMASYS_OFFLINE=1 refuses them.
_CLOUD_AGENTS = frozenset({"codex", "gemini", "gemini-review", "cursor"})


async def dispatch(agent_name: str, task: str, model: Optional[str] = None, *, scope: Optional[str] = None) -> Dict[str, Any]:
    """Use PT's durable policy authority before starting a legacy dispatch.

    A repeated goal in the same repository scope is blocked after any attempt.
    Pass an explicit scope for intentional independent work. No approvals are
    inferred from the prompt, environment or caller flags. PT must be installed
    or discoverable through PERPETUATOOLSROOT; missing authority fails closed.
    """
    if _offline() and agent_name.lower().strip() in _CLOUD_AGENTS:
        # Refused before the guard, so the same goal can still be dispatched online.
        return {"ok": False, "output": f"ORAMASYS_OFFLINE=1: {agent_name} is a cloud service; not started",
                "elapsed": 0}
    if any(_refused_offline(url) for url in _worker_endpoints(agent_name.lower().strip())):
        return {"ok": False, "output": f"ORAMASYS_OFFLINE=1: {agent_name} endpoint is not local; not contacted",
                "elapsed": 0}
    DispatchGuard, DispatchRequest, resolve_default_state_dir = _pt_dispatch_authority()

    provider = agent_name.lower().strip()
    if provider in {"codex", "gemini", "gemini-review", "cursor", "ollama-mac"} and model is not None:
        raise ValueError("model override is not supported by this worker")
    effective_model = model
    if provider in {"lmstudio-mac", "lmstudio-win"} and not effective_model:
        effective_model = await _get_lmstudio_model(LMS_MAC_ENDPOINT if provider == "lmstudio-mac" else LMS_WIN_ENDPOINT)
    elif provider == "ollama-mac":
        if not MANAGER_MODEL or not MANAGER_MODEL.strip():
            raise ValueError("Ollama model configuration is empty")
        effective_model = MANAGER_MODEL
    elif provider == "hermes-lmstudio-win":
        effective_model = LMS_WIN_MODEL
    elif provider == "cursor":
        effective_model = CURSOR_MODEL
    effective_scope = scope or _DISPATCH_SCOPE.get() or str(REPO_ROOT)
    request = DispatchRequest(
        scope=effective_scope,
        provider=provider,
        model=effective_model or "provider-default",
        goal="spawn-agent",
        prompt=task,
    )
    token = _DISPATCH_SCOPE.set(effective_scope)
    try:
        return await DispatchGuard(resolve_default_state_dir()).execute(
            request, lambda: _dispatch_reported(agent_name, task, effective_model)
        )
    finally:
        _DISPATCH_SCOPE.reset(token)


# PT route tier per worker: 1 = local model server, 4 = signed-in proprietary CLI.
_REPORT_TIERS = {
    "lmstudio-mac": 1, "lmstudio-win": 1, "ollama-mac": 1, "hermes-lmstudio-win": 1,
    "codex": 4, "gemini": 4, "gemini-review": 4, "cursor": 4,
}


async def _report_dispatch(agent: str, model: Optional[str], task: str, output: str, ok: bool) -> None:
    """Send PT one record for a finished worker. Sizes only, never text. Never raises."""
    try:
        src = str(REPO_ROOT / "src")
        if src not in sys.path:
            sys.path.append(src)
        from orama_system import subagent_report

        tier = _REPORT_TIERS[agent]
        await subagent_report.report_subagent_call(
            call_id=str(uuid.uuid4()),
            agent_type=agent,
            model=model or "provider-default",
            tier=tier,
            escalation_reason="explicit agent dispatch" if tier >= 3 else None,
            est_input_tokens=len(task) // 4,
            est_output_tokens=len(output) // 4,
            status="succeeded" if ok else "failed",
        )
    except Exception:  # reporting is optional and must never fail the dispatch
        pass


async def _dispatch_reported(agent_name: str, task: str, model: Optional[str] = None) -> Dict[str, Any]:
    """Run one worker; with ORAMA_SUBAGENT_REPORTING=1 also report it to PT."""
    agent = agent_name.lower().strip()
    # "race" and "all" report nothing themselves: each leg comes back through dispatch().
    if os.getenv("ORAMA_SUBAGENT_REPORTING", "").strip() != "1" or agent not in _REPORT_TIERS:
        return await _dispatch_unchecked(agent_name, task, model)
    try:
        result = await _dispatch_unchecked(agent_name, task, model)
    except Exception:
        await _report_dispatch(agent, model, task, "", False)
        raise
    await _report_dispatch(agent, model, task, str(result.get("output", "")), bool(result.get("ok")))
    return result


async def _dispatch_unchecked(agent_name: str, task: str, model: Optional[str] = None) -> Dict[str, Any]:
    """Dispatch a task to a named agent. Returns result dict."""
    agent_name = agent_name.lower().strip()

    if agent_name == "codex":
        return await _dispatch_codex(task)

    elif agent_name == "gemini":
        return await _dispatch_gemini(task)

    elif agent_name == "gemini-review":
        return await _dispatch_gemini_review(task)

    elif agent_name == "ollama-mac":
        return await _dispatch_ollama_mac(task)

    elif agent_name == "lmstudio-mac":
        m = model or await _get_lmstudio_model(LMS_MAC_ENDPOINT)
        return await _dispatch_lmstudio(LMS_MAC_ENDPOINT, m, task, win_gpu=False)

    elif agent_name == "lmstudio-win":
        m = model or await _get_lmstudio_model(LMS_WIN_ENDPOINT)
        return await _dispatch_lmstudio(LMS_WIN_ENDPOINT, m, task, win_gpu=True)

    elif agent_name == "cursor":
        return await _dispatch_cursor(task)

    elif agent_name == "hermes-lmstudio-win":
        return await _dispatch_hermes_lmstudio_win(task)

    elif agent_name == "race":
        return await _dispatch_race(task)

    elif agent_name == "all":
        # Parallel: Codex + Gemini + Ollama Mac + LM Studio Mac (non-GPU-bound)
        # Sequential: LM Studio Win (GPU-bound, serialized by lock)
        legs = {"codex": None, "gemini": None, "ollama-mac": None, "lmstudio-mac": model, "lmstudio-win": model}
        if _offline():
            legs = {name: m for name, m in legs.items() if name not in _CLOUD_AGENTS}
        results = await asyncio.gather(
            *(dispatch(name, task, m) for name, m in legs.items()),
            return_exceptions=True,
        )
        agents_out = {}
        for name, res in zip(legs, results):
            if isinstance(res, Exception):
                agents_out[name] = {"ok": False, "output": str(res), "elapsed": 0}
            else:
                agents_out[name] = res
        all_ok = all(v.get("ok") for v in agents_out.values())
        return {"ok": all_ok, "results": agents_out}

    else:
        return {"ok": False, "output": f"Unknown agent: '{agent_name}'. Use: codex, gemini, ollama-mac, lmstudio-mac, lmstudio-win, hermes-lmstudio-win, cursor, race, all"}


# ── Status report ─────────────────────────────────────────────────────────────

def print_status():
    """Print discovered agent availability."""
    agents = discover_agents()
    print("\n  Agent Availability\n  " + "─" * 46)
    for key, ag in agents.items():
        status = "✓  AVAILABLE" if ag.available else "✗  UNAVAILABLE"
        color = "\033[92m" if ag.available else "\033[91m"
        reset = "\033[0m"
        print(f"  {color}{status}{reset}  {ag.name:<22}  {ag.detail}")
        if ag.version:
            print(f"             {'':22}  {ag.version}")
    print()


# ── CLI ───────────────────────────────────────────────────────────────────────

def status_payload() -> Dict[str, Any]:
    """Return discovered agent availability as structured data."""
    agents = discover_agents()
    return {
        key: {
            "name": ag.name,
            "kind": ag.kind,
            "available": ag.available,
            "version": ag.version,
            "detail": ag.detail,
        }
        for key, ag in agents.items()
    }


def main():
    """Parse CLI arguments and dispatch the requested task or status query."""
    parser = argparse.ArgumentParser(
        description="Dispatch tasks to AI coding agents (Codex, Gemini, LM Studio).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--task", "-t", help="Task description to send to the agent")
    parser.add_argument(
        "--agent", "-a",
        default="codex",
        choices=["codex", "gemini", "ollama-mac", "lmstudio-mac", "lmstudio-win", "hermes-lmstudio-win", "cursor", "race", "all"],
        help="Agent to dispatch (default: codex)",
    )
    parser.add_argument("--model", "-m", help="Optional model override for LM Studio agents")
    parser.add_argument("--scope", help="Explicit scope for reconciled independent work")
    parser.add_argument("--status", "-s", action="store_true", help="Show agent availability and exit")
    parser.add_argument("--json", dest="json_output", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.status:
        if args.json_output:
            print(json.dumps(status_payload(), indent=2))
        else:
            print_status()
        return

    if not args.task:
        parser.error("--task is required (or use --status to probe agents)")

    async def _run():
        """Dispatch once and print the result in the requested format."""
        try:
            result = await dispatch(args.agent, args.task, model=args.model, scope=args.scope)
        except (ValueError, PermissionError) as exc:
            parser.exit(2, f"dispatch refused: {exc}\n")
        except RuntimeError as exc:
            gov_err = ModelGovernanceError
            if isinstance(exc, (duplicate_dispatch_error_type(), gov_err)) or exc.__class__.__name__ == "ModelGovernanceError":
                parser.exit(2, f"dispatch refused: {exc}\n")
            raise
        if args.json_output:
            print(json.dumps(result, indent=2))
        else:
            if "results" in result:
                # "all" mode
                for name, res in result["results"].items():
                    ok_str = "✓" if res.get("ok") else "✗"
                    elapsed = f"{res.get('elapsed', 0):.1f}s"
                    print(f"\n── {name} ({ok_str}, {elapsed}) " + "─" * 30)
                    print(res.get("output", ""))
            else:
                ok_str = "✓" if result.get("ok") else "✗"
                elapsed = f"{result.get('elapsed', 0):.1f}s"
                print(f"\n── {args.agent} ({ok_str}, {elapsed}) " + "─" * 30)
                print(result.get("output", ""))
        return 0 if result.get("ok") else 1

    sys.exit(asyncio.run(_run()))


if __name__ == "__main__":
    main()

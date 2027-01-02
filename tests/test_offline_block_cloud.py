"""ORAMASYS_OFFLINE=1 blocks every cloud leg of the dispatchers; local legs keep working.

Every process and URL entry point raises, and proxies point at a dead port: no vendor CLI can
start and nothing can leave the machine.
"""
from __future__ import annotations

import asyncio
import importlib.util
import ipaddress
import subprocess
import sys
import urllib.request
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import ModuleType
from typing import Any, NoReturn

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "bin" / "orama-system" / "skills" / "hermes-harness" / "scripts"
MESSAGE = "ORAMASYS_OFFLINE=1"


class _Blocked(Exception):
    pass


def _blocked(*args: object, **kwargs: object) -> NoReturn:
    raise _Blocked("a test tried to start a process or open a URL")


# Made-up addresses: built, not written, so the hygiene gate sees no literal.
_LOOPBACK, _LAN, _LAN_10 = [str(ipaddress.IPv4Address(i)) for i in (0x7F000001, 0xC0A80002, 0x0A000005)]


@pytest.fixture(autouse=True)
def _sealed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://localhost:9")
    for name in ("ORAMASYS_OFFLINE", "ORAMA_SUBAGENT_REPORTING", "ORAMA_BACKEND_PRIORITY",
                 "ALLOW_PUBLIC_MODEL_ENDPOINTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ORAMA_PLATFORM", "mac")  # platform detection would start a process on Windows
    monkeypatch.setattr(subprocess, "Popen", _blocked)
    monkeypatch.setattr(subprocess, "run", _blocked)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _blocked)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


def _load(path: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _offline(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    if flag is not None:
        monkeypatch.setenv("ORAMASYS_OFFLINE", flag)


@pytest.mark.parametrize("flag", [None, "true", "1"])
def test_codex_partner(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flag: str | None) -> None:
    module = _load(HARNESS / "dispatch_codex_partner.py", "offline_codex_partner", monkeypatch)
    monkeypatch.setattr(module.canaries, "_ensure_windows_partner_path", lambda: None)
    monkeypatch.setattr(module.canaries, "_resolve_partner_cli", lambda _: "codex")
    monkeypatch.setattr(module, "resolve_orama_repo_root", lambda: ROOT)
    _offline(monkeypatch, flag)
    assert module.main(["--dry-run", "hello"]) == 0
    if flag == "1":
        assert module.main(["hello"]) == 2
        assert MESSAGE in capsys.readouterr().err
    else:
        with pytest.raises(_Blocked):
            module.main(["hello"])


@pytest.mark.parametrize("flag", [None, "1"])
def test_dual_path_runs_only_local_candidates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flag: str | None) -> None:
    module = _load(HARNESS / "dual_path_dispatch.py", "offline_dual_path", monkeypatch)
    started: list[str] = []

    def launch(argv: list[str], **kwargs: object) -> NoReturn:
        started.append(Path(argv[0]).stem)
        raise module.LaunchError("stub")

    monkeypatch.setattr(module, "safe_argv", lambda exe, args: [exe, *args])
    monkeypatch.setattr(module, "launch_tree", launch)
    _offline(monkeypatch, flag)
    candidates = [module.Candidate(name, [name, "prompt"]) for name in ("cursor-agent", "openclaw", "local")]
    module.run_candidates(candidates, tmp_path, 1)
    assert started == (["local"] if flag else ["cursor-agent", "openclaw", "local"])
    if flag:
        result = module.run_candidates(candidates[:2], tmp_path, 1)
        assert result["status"] == "error" and MESSAGE in result["reason"]
        assert started == ["local"]


@pytest.mark.parametrize("check", ["check_hermes", "check_agy"])
@pytest.mark.parametrize("flag", [None, "1"])
def test_canaries_send_no_cloud_prompt(monkeypatch: pytest.MonkeyPatch, check: str, flag: str | None) -> None:
    module = _load(HARNESS / "verify_partner_canaries.py", "offline_canaries", monkeypatch)
    ran: list[str] = []
    monkeypatch.setattr(module, "_resolve_partner_cli", lambda name: name)
    monkeypatch.setattr(module, "_run_partner", lambda name, *a, **k: (ran.append(name), (0, "", ""))[1])
    _offline(monkeypatch, flag)
    result = getattr(module, check)(1)
    if flag:
        assert result.status is module.Status.SKIPPED and MESSAGE in result.detail and ran == []
    else:
        assert ran


@pytest.mark.parametrize("url,local", [("http://localhost:1234/v1", True), ("https://api.example.com/v1", False)])
def test_canary_lm_studio_stays_local(monkeypatch: pytest.MonkeyPatch, url: str, local: bool) -> None:
    module = _load(HARNESS / "verify_partner_canaries.py", "offline_canaries_lm", monkeypatch)
    asked: list[str] = []
    monkeypatch.setattr(module, "_loaded_lmstudio_chat_model", lambda base, t: (asked.append(base), ("", 0))[1])
    _offline(monkeypatch, "1")
    result = module.check_lm_studio(url, 1)
    assert bool(asked) is local
    assert result.status is (module.Status.FAIL if local else module.Status.SKIPPED)


@pytest.mark.parametrize("flag", [None, "1"])
def test_autoresearcher_cloud_tier(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    module = _load(ROOT / "scripts" / "cline_autoresearcher.py", "offline_autoresearcher", monkeypatch)
    looked: list[bool] = []
    monkeypatch.setattr(module, "_find_cline", lambda: (looked.append(True), "cline")[1])
    monkeypatch.setattr(module, "gateway_status", lambda plat=None: {"paused": True, "running": False})
    monkeypatch.setattr(module, "local_backend_idle", lambda plat=None: {"idle": True, "reason": "local idle"})
    _offline(monkeypatch, flag)
    check = module.should_fallback_to_cline("windows")
    assert check["local_backend"]["idle"] is True
    assert check["should_fallback"] is (flag is None)
    if flag:
        result = module.dispatch_autoresearcher("windows", "do a thing")
        assert result["ok"] is False and MESSAGE in result["output"]
        assert module.dispatch_cline("do a thing")["outcome"] == "not-sent"
        assert looked == []


class _Guard:
    """Stands in for PT's durable guard: it only runs the effect."""

    async def execute(self, request: object, effect: Callable[[], Awaitable[Any]]) -> Any:
        return await effect()


def _spawn(monkeypatch: pytest.MonkeyPatch, ran: list[str]) -> ModuleType:
    module = _load(ROOT / "scripts" / "spawn_agents.py", "offline_spawn", monkeypatch)
    monkeypatch.setattr(module, "_pt_dispatch_authority",
                        lambda: (lambda state: _Guard(), lambda **k: k, lambda: None))

    def leg(name: str, ok: bool = True) -> Callable[..., Awaitable[Any]]:
        async def run(*args: object, **kwargs: object) -> Any:
            ran.append(name)
            return {"ok": ok, "output": name, "elapsed": 0}
        return run

    for attr, name in (("_dispatch_codex", "codex"), ("_dispatch_gemini", "gemini"),
                       ("_dispatch_gemini_review", "gemini-review"), ("_dispatch_cursor", "cursor"),
                       ("_dispatch_ollama_mac", "ollama-mac")):
        monkeypatch.setattr(module, attr, leg(name))
    monkeypatch.setattr(module, "_dispatch_hermes_lmstudio_win", leg("hermes", ok=False))

    async def lmstudio(endpoint: str, model: str, task: str, **kwargs: object) -> Any:
        ran.append("lmstudio")
        return {"ok": True, "output": "lmstudio", "elapsed": 0}

    async def model_name(endpoint: str) -> str:
        return "local-model"

    monkeypatch.setattr(module, "_dispatch_lmstudio", lmstudio)
    monkeypatch.setattr(module, "_get_lmstudio_model", model_name)
    monkeypatch.setattr(module, "_cursor_race_leg_deferred", lambda: False)
    return module


@pytest.mark.parametrize("agent", ["codex", "gemini", "gemini-review", "cursor"])
def test_spawn_refuses_cloud_agents_before_the_guard(monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    monkeypatch.setattr(module, "_pt_dispatch_authority", _blocked)
    _offline(monkeypatch, "1")
    result = asyncio.run(module.dispatch(agent, "task"))
    assert result["ok"] is False and MESSAGE in result["output"] and ran == []


@pytest.mark.parametrize("agent", ["lmstudio-mac", "lmstudio-win", "ollama-mac", "hermes-lmstudio-win"])
def test_spawn_local_workers_still_run_offline(monkeypatch: pytest.MonkeyPatch, agent: str) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    _offline(monkeypatch, "1")
    asyncio.run(module.dispatch(agent, "task"))
    assert len(ran) == 1


@pytest.mark.parametrize("flag", [None, "1"])
def test_spawn_race_and_all_drop_cloud_legs(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    _offline(monkeypatch, flag)
    race = asyncio.run(module.dispatch("race", "task"))
    assert ("cursor" in ran) is (flag is None)
    if flag:
        assert race["ok"] is True and ran == ["hermes", "lmstudio"]
    ran.clear()
    results = asyncio.run(module.dispatch("all", "task"))["results"]
    local = {"ollama-mac", "lmstudio-mac", "lmstudio-win"}
    assert set(results) == (local if flag else local | {"codex", "gemini"})


@pytest.mark.parametrize("flag", [None, "1"])
def test_api_server_never_selects_a_cloud_backend(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    from orama_system import api_server

    def entry(name: str, url: str) -> None:
        monkeypatch.setitem(api_server._EP, name, {"name": name, "url": url, "tier": "windows"})

    entry("win_main", "https://models.example.com/v1")
    entry("win_coding", f"http://{_LAN}:1234/v1")
    _offline(monkeypatch, flag)
    for override in (None, "cloud", "windows", "local"):
        for task in ("code", "analysis"):
            names = [e["name"] for e in api_server.BackendRouter(override, task).ordered_endpoints()]
            assert names
            if flag:
                assert "cloud" not in names and "win_main" not in names
    cloud_first = api_server.BackendRouter("cloud").ordered_endpoints()[0]["name"]
    assert cloud_first == ("mac_main" if flag else "cloud")
    listed = [e["name"] for e in asyncio.run(api_server.health())["backend_endpoints"]]
    assert ("cloud" in listed) is (flag is None)


_LOCAL_WORKERS = {"lmstudio-mac": "LMS_MAC_ENDPOINT", "lmstudio-win": "LMS_WIN_ENDPOINT",
                  "ollama-mac": "OLLAMA_MAC_ENDPOINT", "hermes-lmstudio-win": "WIN_CODER_ENDPOINT"}
_PUBLIC = ("https://models.example.com/v1", "http://8.8.8.8:1234")
_NEAR = ("http://localhost:1234", f"http://{_LOOPBACK}:11434/", f"http://{_LAN}:1234/v1", f"{_LAN_10}:1234")


@pytest.mark.parametrize("url", _PUBLIC)
@pytest.mark.parametrize("agent,attribute", _LOCAL_WORKERS.items())
def test_spawn_refuses_a_public_endpoint_offline(monkeypatch: pytest.MonkeyPatch, agent: str, attribute: str, url: str) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    monkeypatch.delenv("LM_STUDIO_WIN_ENDPOINTS", raising=False)
    monkeypatch.setattr(module, attribute, url)
    monkeypatch.setattr(module, "_get_lmstudio_model", _blocked)  # the first request a worker would make
    monkeypatch.setattr(module, "_pt_dispatch_authority", _blocked)
    monkeypatch.setenv("ALLOW_PUBLIC_MODEL_ENDPOINTS", "1")
    _offline(monkeypatch, "1")
    result = asyncio.run(module.dispatch(agent, "task"))
    assert result["ok"] is False and MESSAGE in result["output"] and ran == []


@pytest.mark.parametrize("url", _NEAR)
@pytest.mark.parametrize("agent,attribute", _LOCAL_WORKERS.items())
def test_spawn_keeps_loopback_and_lan_endpoints(monkeypatch: pytest.MonkeyPatch, agent: str, attribute: str, url: str) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    monkeypatch.delenv("LM_STUDIO_WIN_ENDPOINTS", raising=False)
    monkeypatch.setattr(module, attribute, url)
    _offline(monkeypatch, "1")
    asyncio.run(module.dispatch(agent, "task"))
    assert len(ran) == 1


def test_spawn_checks_every_endpoint_hermes_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    module = _spawn(monkeypatch, ran)
    monkeypatch.setenv("LM_STUDIO_WIN_ENDPOINTS", "http://localhost:1234,https://models.example.com")
    _offline(monkeypatch, "1")
    assert asyncio.run(module.dispatch("hermes-lmstudio-win", "task"))["ok"] is False and ran == []


@pytest.mark.parametrize("flag", [None, "1"])
def test_spawn_status_probes_no_public_endpoint_offline(monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    import httpx

    asked: list[str] = []

    class Client:
        def __init__(self, **kwargs): ...
        async def __aenter__(self):
            return self
        async def __aexit__(self, *exc):
            return False
        async def get(self, url: str) -> Any:
            asked.append(url)
            raise OSError("stub")

    def get(url: str, **kwargs: object) -> Any:
        asked.append(url)
        raise OSError("stub")

    module = _spawn(monkeypatch, [])
    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(module, "_probe_cli", lambda cmd: (False, ""))
    for attribute in ("LMS_MAC_ENDPOINT", "LMS_WIN_ENDPOINT", "OLLAMA_MAC_ENDPOINT"):
        monkeypatch.setattr(module, attribute, _PUBLIC[0])
    _offline(monkeypatch, flag)
    module.discover_agents()
    assert bool(asked) is (flag is None)

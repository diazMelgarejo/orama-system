#!/usr/bin/env python3
"""Tests for the glm52-fallback skill hardening in this PR.

Covers:
- bin/orama-system/skills/glm52-fallback/setup-glm52.sh
    (fail-fast, non-interactive API-key requirement; profile-file guard;
     no source-line duplication; never printing the credential value)
- bin/orama-system/skills/glm52-fallback/SKILL.md
    (new frontmatter fields, canonical-folder statement, updated
     Setup/Verification/Security sections)
- docs/security/glm52-clean-replay-record.md (new file)

Run: pytest tests/test_glm52_fallback_skill.py -v
"""
from __future__ import annotations

import os
import json
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).parent.parent
SKILL_DIR = ROOT / "bin" / "orama-system" / "skills" / "glm52-fallback"
SETUP_SCRIPT = SKILL_DIR / "setup-glm52.sh"
SKILL_MD = SKILL_DIR / "SKILL.md"
REPLAY_RECORD = ROOT / "docs" / "security" / "glm52-clean-replay-record.md"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _write_forwarder(script: Path, target: str) -> None:
    """Forward to *target* with a script, which needs no symlink privilege."""
    script.write_text(
        f'#!/bin/sh\nexec "{Path(target).as_posix()}" "$@"\n', encoding="utf-8", newline="\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def _make_fake_bin(tmp_path: Path, curl_sentinel: Path, curl_body: str | None = None) -> Path:
    """Create a fake curl, and forward jq where installed, without network access.

    The fake curl records its full argv (including headers) to
    *curl_sentinel* -- purely for test assertions -- then exits 1 to
    simulate an unreachable endpoint, exercising the script's graceful
    "unreachable" fallback path deterministically and without network I/O.

    When *curl_body* is given the fake curl instead prints it and exits 0 (a 2xx
    reply). When available, jq is real so health tests exercise its selector and semantics;
    without it the script falls back to Python.
    """
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir(exist_ok=True)
    curl = fakebin / "curl"
    if curl_body is None:
        curl_tail = "exit 1\n"
    else:
        body_file = tmp_path / "curl_body.json"
        body_file.write_text(curl_body, encoding="utf-8")
        curl_tail = f'cat "{body_file}"\nexit 0\n'
    # LF only: a CR after "exit 0" makes the Windows shell fail the fake.
    curl.write_text(
        "#!/bin/sh\n"
        f'printf \'%s\\n\' "$*" >> "{curl_sentinel}"\n'
        + curl_tail,
        encoding="utf-8",
        newline="\n",
    )
    jq_path = shutil.which("jq")
    if jq_path is not None:
        _write_forwarder(fakebin / "jq", jq_path)
    curl.chmod(curl.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return fakebin


_HEALTHY_BODY = '{"choices":[{"message":{"content":"ok"}}]}'


def _run_without_jq(tmp_path: Path, fakebin: Path, python: str | None) -> subprocess.CompletedProcess:
    """Run setup with a PATH that holds only the tools it needs, and no jq."""
    bash = shutil.which("bash")
    assert bash is not None
    for tool in ("cat", "chmod", "mkdir"):
        found = shutil.which(tool)
        assert found is not None, tool
        _write_forwarder(fakebin / tool, found)
    for name in ("python3", "python"):
        if python is None:  # shadow any interpreter the shell could still reach
            (fakebin / name).write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
            (fakebin / name).chmod(0o755)
        else:
            _write_forwarder(fakebin / name, python)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        key: value for key, value in os.environ.items()
        if key not in ("GLM52_PERSIST_SHELL_PROFILE", "OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY")
    }
    env.update(HOME=str(home), USERPROFILE=str(home), PATH=str(fakebin), GLM52_API_KEY="test-key")
    return subprocess.run(
        [bash, str(SETUP_SCRIPT)], capture_output=True, text=True, encoding="utf-8",
        env=env, stdin=subprocess.DEVNULL, timeout=30, check=False,
    )


def _run_setup(
    tmp_path: Path,
    env: dict,
    make_profiles: bool = False,
    home: Path | None = None,
    curl_body: str | None = None,
    curl_fails: bool = False,
) -> subprocess.CompletedProcess:
    """Run the setup script with an isolated home and a stubbed network call."""
    if home is None:
        home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if make_profiles:
        if not (home / ".zshrc").exists():
            (home / ".zshrc").write_text("# existing zshrc\n", encoding="utf-8")
        if not (home / ".bashrc").exists():
            (home / ".bashrc").write_text("# existing bashrc\n", encoding="utf-8")

    curl_sentinel = tmp_path / "curl_calls.txt"
    if curl_fails:
        probed_body = None
    elif curl_body is None:
        probed_body = _HEALTHY_BODY
    else:
        probed_body = curl_body
    fakebin = _make_fake_bin(tmp_path, curl_sentinel, probed_body)

    full_env = os.environ.copy()
    full_env.pop("GLM52_API_KEY", None)
    full_env.pop("OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY", None)
    full_env.pop("GLM52_PERSIST_SHELL_PROFILE", None)
    full_env.update(env)
    full_env["HOME"] = str(home)
    full_env["USERPROFILE"] = str(home)  # what native Windows children call home
    full_env["PATH"] = f"{fakebin}{os.pathsep}{full_env.get('PATH', '')}"

    result = subprocess.run(
        ["bash", str(SETUP_SCRIPT)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=full_env,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )
    result.curl_sentinel = curl_sentinel  # type: ignore[attr-defined]
    result.home = home  # type: ignore[attr-defined]
    return result


# ===========================================================================
# Shell syntax validity
# ===========================================================================

class TestSetupScriptSyntax:
    """Static checks that setup-glm52.sh parses as bash and enables strict mode."""
    def test_script_is_valid_bash(self):
        """``bash -n`` accepts setup-glm52.sh with no syntax errors."""
        result = subprocess.run(
            ["bash", "-n", str(SETUP_SCRIPT)],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"setup-glm52.sh has bash syntax errors:\n{result.stderr}"
        )

    def test_script_uses_strict_mode(self):
        """The script enables ``set -euo pipefail`` so failures abort it."""
        text = SETUP_SCRIPT.read_text(encoding="utf-8")
        assert "set -euo pipefail" in text


# ===========================================================================
# Fail-fast, non-interactive API-key requirement
# ===========================================================================

class TestApiKeyRequirement:
    """The script refuses to run without a non-empty API key and never waits for interactive input."""
    def test_missing_api_key_exits_nonzero(self, tmp_path):
        """With no key in the environment the script exits with status 1."""
        result = _run_setup(tmp_path, env={})
        assert result.returncode == 1

    def test_missing_api_key_error_message_is_clear(self, tmp_path):
        """The failure message tells the operator that GLM52_API_KEY must be set."""
        result = _run_setup(tmp_path, env={})
        assert "GLM52_API_KEY must be set" in result.stderr

    def test_missing_api_key_shows_example_usage(self, tmp_path):
        """The failure message includes an ``export GLM52_API_KEY=`` example."""
        result = _run_setup(tmp_path, env={})
        assert "export GLM52_API_KEY=" in result.stderr

    def test_missing_api_key_does_not_hang_waiting_for_input(self, tmp_path):
        """Regression: the old script used an interactive `read`. The new
        script must never block on stdin -- verified via a hard timeout and
        /dev/null stdin (see _run_setup)."""
        result = _run_setup(tmp_path, env={})
        assert result.returncode == 1  # returned promptly; no timeout raised

    def test_empty_glm52_api_key_is_treated_as_unset(self, tmp_path):
        """An empty GLM52_API_KEY counts as unset: exit 1 with the must-be-set message."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": ""})
        assert result.returncode == 1
        assert "GLM52_API_KEY must be set" in result.stderr

    def test_empty_bigmodel_apikey_fallback_does_not_satisfy_requirement(self, tmp_path):
        """An empty fallback BigModel key variable does not satisfy the requirement either, so the script exits 1."""
        result = _run_setup(
            tmp_path,
            env={"OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY": ""},
        )
        assert result.returncode == 1

    def test_valid_glm52_api_key_succeeds(self, tmp_path):
        """A non-empty GLM52_API_KEY lets setup finish with exit 0."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "test-key-abc123"})
        assert result.returncode == 0, result.stdout + result.stderr

    def test_no_longer_prompts_interactively(self, tmp_path):
        """Regression: the script must not contain the old interactive read."""
        text = SETUP_SCRIPT.read_text(encoding="utf-8")
        assert "read -r GLM52_KEY_INPUT" not in text
        assert "GLM52_KEY_INPUT" not in text
        assert "Enter your BigModel GLM-5.2 API key" not in text
        assert "Enter your BigModel glm-5.3-flash API key" not in text


# ===========================================================================
# OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY fallback and precedence
# ===========================================================================

class TestApiKeySourcePrecedence:
    """Where the key comes from: GLM52_API_KEY first, the OpenClaw BigModel variable only as a fallback."""
    def test_bigmodel_apikey_used_when_glm52_api_key_unset(self, tmp_path):
        """With GLM52_API_KEY unset, the fallback BigModel variable is stored as the secret."""
        result = _run_setup(
            tmp_path,
            env={"OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY": "fallback-key-xyz"},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        secrets_file = result.home / ".openclaw" / "secrets" / "glm52-api-key"
        assert secrets_file.read_text(encoding="utf-8") == "fallback-key-xyz"

    def test_glm52_api_key_takes_precedence_over_bigmodel_apikey(self, tmp_path):
        """When both variables are set, GLM52_API_KEY wins and its value is the one stored."""
        result = _run_setup(
            tmp_path,
            env={
                "GLM52_API_KEY": "primary-key",
                "OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY": "secondary-key",
            },
        )
        assert result.returncode == 0, result.stdout + result.stderr
        secrets_file = result.home / ".openclaw" / "secrets" / "glm52-api-key"
        assert secrets_file.read_text(encoding="utf-8") == "primary-key"


# ===========================================================================
# Secure storage: secrets file and env file
# ===========================================================================

class TestSecureStorage:
    """Setup creates the secrets and logs directories and writes the key and env file correctly."""
    def test_secrets_dir_and_logs_dir_created(self, tmp_path):
        """The secrets and logs directories exist under the OpenClaw home after setup."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        assert (result.home / ".openclaw" / "secrets").is_dir()
        assert (result.home / ".openclaw" / "logs").is_dir()

    def test_secrets_file_contains_exact_key_value(self, tmp_path):
        """The secrets file contains the key exactly, with no added newline or text."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "my-secret-value"})
        assert result.returncode == 0, result.stdout + result.stderr
        secrets_file = result.home / ".openclaw" / "secrets" / "glm52-api-key"
        assert secrets_file.read_text(encoding="utf-8") == "my-secret-value"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows")
    def test_secrets_file_has_mode_600(self, tmp_path):
        """Secrets file has mode 600."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        secrets_file = result.home / ".openclaw" / "secrets" / "glm52-api-key"
        mode = stat.S_IMODE(secrets_file.stat().st_mode)
        assert mode == 0o600, f"expected mode 0o600, got {oct(mode)}"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits are not enforced on Windows")
    def test_env_file_has_mode_600(self, tmp_path):
        """Env file has mode 600."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        env_file = result.home / ".openclaw" / ".env.glm52"
        mode = stat.S_IMODE(env_file.stat().st_mode)
        assert mode == 0o600, f"expected mode 0o600, got {oct(mode)}"

    def test_env_file_contains_expected_endpoint(self, tmp_path):
        """The generated env file exports the BigModel chat completions endpoint."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        env_file = result.home / ".openclaw" / ".env.glm52"
        content = env_file.read_text(encoding="utf-8")
        assert (
            'export GLM52_ENDPOINT="https://open.bigmodel.cn/api/paas/v4/chat/completions"'
            in content
        )

    def test_env_file_reads_key_from_secrets_file_not_hardcoded(self, tmp_path):
        """The env file reads the key from the secrets file at load time instead of embedding it, so the key value never appears in it."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "unique-marker-9f8e7d"})
        assert result.returncode == 0, result.stdout + result.stderr
        env_file = result.home / ".openclaw" / ".env.glm52"
        content = env_file.read_text(encoding="utf-8")
        assert "cat " in content and "secrets/glm52-api-key" in content
        assert "unique-marker-9f8e7d" not in content


# ===========================================================================
# Shell profile handling: only append to profiles that already exist
# ===========================================================================

class TestShellProfileHandling:
    """Shell profiles are touched only when they already exist, and only when persistence is opted in."""
    def test_does_not_create_zshrc_if_absent(self, tmp_path):
        """Without existing profiles the script does not create ~/.zshrc."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, make_profiles=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert not (result.home / ".zshrc").exists()

    def test_does_not_create_bashrc_if_absent(self, tmp_path):
        """Without existing profiles the script does not create ~/.bashrc."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, make_profiles=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert not (result.home / ".bashrc").exists()

    def test_appends_source_line_to_existing_zshrc(self, tmp_path):
        """With persistence opted in, the source line for the env file is appended to an existing ~/.zshrc."""
        result = _run_setup(
            tmp_path,
            env={"GLM52_API_KEY": "k", "GLM52_PERSIST_SHELL_PROFILE": "1"},
            make_profiles=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        content = (result.home / ".zshrc").read_text(encoding="utf-8")
        assert "source ~/.openclaw/.env.glm52 2>/dev/null || true" in content

    def test_appends_source_line_to_existing_bashrc(self, tmp_path):
        """With persistence opted in, the source line for the env file is appended to an existing ~/.bashrc."""
        result = _run_setup(
            tmp_path,
            env={"GLM52_API_KEY": "k", "GLM52_PERSIST_SHELL_PROFILE": "1"},
            make_profiles=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        content = (result.home / ".bashrc").read_text(encoding="utf-8")
        assert "source ~/.openclaw/.env.glm52 2>/dev/null || true" in content

    def test_preserves_existing_profile_content(self, tmp_path):
        """A run against an existing profile leaves the profile's original content intact."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, make_profiles=True)
        assert result.returncode == 0, result.stdout + result.stderr
        content = (result.home / ".zshrc").read_text(encoding="utf-8")
        assert "# existing zshrc" in content

    def test_does_not_duplicate_source_line_on_rerun(self, tmp_path):
        """Running setup twice with persistence on leaves exactly one source line in the profile (idempotent)."""
        home = tmp_path / "home"
        env = {"GLM52_API_KEY": "k", "GLM52_PERSIST_SHELL_PROFILE": "1"}
        result1 = _run_setup(tmp_path, env=env, make_profiles=True, home=home)
        assert result1.returncode == 0, result1.stdout + result1.stderr
        result2 = _run_setup(tmp_path, env=env, make_profiles=True, home=home)
        assert result2.returncode == 0, result2.stdout + result2.stderr
        content = (home / ".zshrc").read_text(encoding="utf-8")
        assert content.count("source ~/.openclaw/.env.glm52 2>/dev/null || true") == 1

    def test_added_message_printed_when_profile_exists(self, tmp_path):
        """When a profile exists and persistence is on, the script prints that it added the source line to the .zshrc and .bashrc files."""
        result = _run_setup(
            tmp_path,
            env={"GLM52_API_KEY": "k", "GLM52_PERSIST_SHELL_PROFILE": "1"},
            make_profiles=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Added glm-5.3-flash fallback source line to" in result.stdout
        assert ".zshrc" in result.stdout
        assert ".bashrc" in result.stdout

    def test_default_skips_persistence_and_prints_opt_in_hint(self, tmp_path):
        """Regression: shell-profile persistence is opt-in (GLM52_PERSIST_SHELL_PROFILE=1).
        Without it, the default run must not touch .zshrc/.bashrc at all.
        """
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, make_profiles=True)
        assert result.returncode == 0, result.stdout + result.stderr
        content = (result.home / ".zshrc").read_text(encoding="utf-8")
        assert "source ~/.openclaw/.env.glm52" not in content
        assert "Skipping shell profile persistence" in result.stdout
        assert "GLM52_PERSIST_SHELL_PROFILE=1" in result.stdout

    def test_no_added_message_when_profile_absent(self, tmp_path):
        """No 'added' message is printed when no profile exists."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, make_profiles=False)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Added glm-5.3-flash fallback source line to" not in result.stdout

    def test_no_added_message_on_second_run_already_sourced(self, tmp_path):
        """A second run, where the profile already sources the env file, does not repeat the 'added' message."""
        home = tmp_path / "home"
        env = {"GLM52_API_KEY": "k", "GLM52_PERSIST_SHELL_PROFILE": "1"}
        first = _run_setup(tmp_path, env=env, make_profiles=True, home=home)
        assert "Added glm-5.3-flash fallback source line to" in first.stdout
        result2 = _run_setup(tmp_path, env=env, make_profiles=True, home=home)
        assert result2.returncode == 0, result2.stdout + result2.stderr
        assert "Added glm-5.3-flash fallback source line to" not in result2.stdout


# ===========================================================================
# Credential secrecy: the key must never appear in the script's own output
# ===========================================================================

class TestCredentialNeverPrinted:
    """The API key value must never appear in the script's stdout or stderr, whichever variable supplied it."""
    SECRET = "sk-super-secret-do-not-print-987654321"

    def test_secret_not_in_stdout(self, tmp_path):
        """The key is absent from stdout on a successful run."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": self.SECRET})
        assert result.returncode == 0, result.stdout + result.stderr
        assert self.SECRET not in result.stdout

    def test_secret_not_in_stderr(self, tmp_path):
        """The key is absent from stderr on a successful run."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": self.SECRET})
        assert result.returncode == 0, result.stdout + result.stderr
        assert self.SECRET not in result.stderr

    def test_secret_not_printed_via_bigmodel_fallback_env_var(self, tmp_path):
        """A key supplied through the fallback BigModel variable is likewise never printed."""
        # The secret reaches GLM52_API_KEY via the fallback env var; it must
        # still never be echoed to stdout/stderr.
        result = _run_setup(
            tmp_path,
            env={"OPENCLAW_MODELS_PROVIDERS_BIGMODEL_APIKEY": self.SECRET},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert self.SECRET not in result.stdout
        assert self.SECRET not in result.stderr

    def test_curl_request_actually_carries_the_key(self, tmp_path):
        """Sanity check that the key IS sent to the API (via the Authorization
        header captured by the fake curl sentinel) even though it is never
        printed by the script itself -- i.e. secrecy is not achieved by
        accidentally failing to use the key at all."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": self.SECRET})
        assert result.returncode == 0, result.stdout + result.stderr
        sentinel_text = result.curl_sentinel.read_text(encoding="utf-8")
        assert self.SECRET in sentinel_text
        assert "open.bigmodel.cn" in sentinel_text


# ===========================================================================
# Overall script behavior / completion messages
# ===========================================================================

class TestSetupCompletion:
    """Completion output: the script reports success and tells the operator how to activate the env file."""
    def test_probe_request_allows_reasoning_and_requests_short_answer(self, tmp_path):
        """The bounded health request leaves room for reasoning and a visible answer."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "test-key"})
        request = result.curl_sentinel.read_text(encoding="utf-8")
        payload = json.loads(request.split(" -d ", 1)[1])
        assert payload["model"] == "glm-5.3-flash"
        assert payload["max_tokens"] == 512
        assert payload["reasoning_effort"] == "high"  # BigModel defaults to max when omitted; never max
        assert payload["messages"] == [{"role": "user", "content": "Reply with only OK."}]

    def test_prints_setup_complete_message(self, tmp_path):
        """A successful run prints the 'Setup complete.' message."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Setup complete." in result.stdout

    def test_prints_activation_hint(self, tmp_path):
        """A successful run prints the 'source ~/.openclaw/.env.glm52' activation hint."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"})
        assert result.returncode == 0, result.stdout + result.stderr
        assert "source ~/.openclaw/.env.glm52" in result.stdout
        activate = result.home / ".openclaw" / "glm52-activate.sh"
        assert activate.is_file()
        assert "source \"$HOME/.openclaw/.env.glm52\"" in activate.read_text(encoding="utf-8")

    def test_stored_key_is_loaded_when_process_env_is_unset(self, tmp_path):
        """A fresh shell with no GLM52_API_KEY reuses the previously stored key."""
        first = _run_setup(tmp_path, env={"GLM52_API_KEY": "stored-key"})
        assert first.returncode == 0, first.stdout + first.stderr
        second = _run_setup(tmp_path, env={}, home=first.home)
        assert second.returncode == 0, second.stdout + second.stderr
        secret = (first.home / ".openclaw" / "secrets" / "glm52-api-key").read_text(encoding="utf-8")
        assert secret == "stored-key"

    def test_unreachable_endpoint_fails_after_writing_files(self, tmp_path):
        """A failed endpoint check is a failed setup, and the files are still written."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, curl_fails=True)
        assert result.returncode != 0
        assert "unreachable" in result.stdout
        assert "Setup complete." not in result.stdout
        assert (result.home / ".openclaw" / ".env.glm52").is_file()
        assert (result.home / ".openclaw" / "glm52-activate.sh").is_file()

    def test_null_completion_is_reported_unreachable_not_healthy(self, tmp_path: Path) -> None:
        """A 2xx reply whose completion is null fails the health check."""
        body = '{"choices":[{"message":{"content":null}}]}'
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, curl_body=body)
        assert result.returncode != 0
        assert "unreachable" in result.stdout
        assert "healthy" not in result.stdout

    @pytest.mark.parametrize("body", [
        '{"choices":[]}',
        '{"choices":[{"message":{"content":""}}]}',
        '{"choices":[{"message":{"content":" \\t\\n"}}]}',
        '{"choices":[{"message":{"content":42}}]}',
        '{"choices":[{"message":{"content":true}}]}',
        '{"choices":[{"message":{"content":{}}}]}',
    ])
    def test_unusable_completion_is_reported_unreachable(self, tmp_path, body):
        """Missing, blank and non-string completions cannot report a healthy provider."""
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, curl_body=body)
        assert result.returncode != 0
        assert "unreachable" in result.stdout
        assert "healthy" not in result.stdout

    def test_real_completion_is_reported_healthy(self, tmp_path):
        """A 2xx reply carrying a completion still prints the healthy line."""
        body = '{"choices":[{"message":{"content":"ok"}}]}'
        result = _run_setup(tmp_path, env={"GLM52_API_KEY": "k"}, curl_body=body)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "glm-5.3-flash healthy" in result.stdout
        assert "unreachable" not in result.stdout

    @pytest.mark.parametrize("content,healthy", [
        ('"ok"', True),
        ('"\\u597d"', True),
        ('" "', False),
        ("null", False),
        ("42", False),
    ])
    def test_reply_is_checked_with_python_when_jq_is_absent(self, tmp_path: Path, content: str, healthy: bool) -> None:
        """Without jq (Git for Windows has none) Python applies the same reply rule."""
        body = '{"choices":[{"message":{"content":' + content + "}}]}"
        fakebin = _make_fake_bin(tmp_path, tmp_path / "curl_calls.txt", body)
        (fakebin / "jq").unlink(missing_ok=True)
        result = _run_without_jq(tmp_path, fakebin, python=sys.executable)
        assert (result.returncode == 0) is healthy, result.stdout + result.stderr
        assert ("glm-5.3-flash healthy" in result.stdout) is healthy

    def test_missing_jq_and_python_is_reported_and_sends_nothing(self, tmp_path: Path) -> None:
        """With no way to check a reply, say so instead of blaming the endpoint."""
        sentinel = tmp_path / "curl_calls.txt"
        fakebin = _make_fake_bin(tmp_path, sentinel, _HEALTHY_BODY)
        (fakebin / "jq").unlink(missing_ok=True)
        result = _run_without_jq(tmp_path, fakebin, python=None)
        assert result.returncode != 0
        assert "jq or Python is required" in result.stderr
        assert "unreachable" not in result.stdout
        assert not sentinel.exists()


# ===========================================================================
# SKILL.md content
# ===========================================================================

class TestSkillMdFrontmatter:
    """Frontmatter fields of the skill's SKILL.md."""
    @property
    def _text(self) -> str:
        """Return the full text of SKILL.md."""
        return SKILL_MD.read_text(encoding="utf-8")

    def test_skill_md_exists(self):
        """SKILL.md exists at the canonical skill path."""
        assert SKILL_MD.exists()

    def test_frontmatter_has_when_to_use(self):
        """The frontmatter declares when_to_use."""
        assert "when_to_use:" in self._text

    def test_frontmatter_disable_model_invocation_is_true(self):
        """The frontmatter sets disable-model-invocation to true, so the skill is invoked explicitly only."""
        assert "disable-model-invocation: true" in self._text

    def test_frontmatter_effort_is_medium(self):
        """The frontmatter sets effort to medium."""
        assert "effort: medium" in self._text

    def test_frontmatter_paths_points_at_canonical_dir(self):
        """The frontmatter's paths entry points at the canonical glm52-fallback directory glob."""
        assert 'paths:' in self._text
        assert '"bin/orama-system/skills/glm52-fallback/**"' in self._text

    def test_frontmatter_retains_name_and_trigger(self):
        """The frontmatter keeps the skill name glm52-fallback and the 'bash setup-glm52.sh' trigger."""
        text = self._text
        assert "name: glm52-fallback" in text
        assert 'trigger: "bash setup-glm52.sh"' in text


class TestSkillMdContent:
    """Body content of SKILL.md: canonical folder, setup, verification and security guidance."""
    @property
    def _text(self) -> str:
        """Return the full text of SKILL.md."""
        return SKILL_MD.read_text(encoding="utf-8")

    def test_canonical_folder_statement_present(self):
        """SKILL.md names the canonical folder bin/orama-system/skills/glm52-fallback/."""
        text = self._text
        assert "Canonical folder" in text
        assert "bin/orama-system/skills/glm52-fallback/" in text

    def test_setup_automated_exports_key_before_invocation(self):
        """Regression: docs must validate/export the key BEFORE invoking the
        script (matches the fail-fast, non-interactive contract)."""
        text = self._text
        guard_idx = text.find(': "${GLM52_API_KEY:?Set GLM52_API_KEY')
        export_idx = text.find('export GLM52_API_KEY="${GLM52_API_KEY:?}"')
        run_idx = text.find("bash bin/orama-system/skills/glm52-fallback/setup-glm52.sh")
        assert guard_idx != -1
        assert export_idx != -1
        assert run_idx != -1
        assert guard_idx < run_idx
        assert export_idx < run_idx

    def test_setup_steps_describe_fail_fast_behavior(self):
        """The setup steps say the script fails fast and is suitable for unattended or CI use."""
        text = self._text
        assert "fails fast" in text
        assert "unattended" in text or "CI" in text

    def test_security_note_prohibits_printing_credential(self):
        """The security note states that the credential value must not be printed."""
        text = self._text
        assert "must not" in text
        assert "print" in text.lower()
        assert "credential value" in text

    def test_verification_section_present(self):
        """SKILL.md has a Verification section."""
        text = self._text
        assert "## Verification" in text

    def test_verification_section_does_not_print_key_value(self):
        """The Verification section tells the reader not to print the credential value."""
        text = self._text
        v_idx = text.find("## Verification")
        next_idx = text.find("\n## Security", v_idx)
        verification_section = text[v_idx:next_idx]
        assert "Do not print the credential value" in verification_section

    def test_security_section_present(self):
        """SKILL.md has a Security section."""
        assert "## Security" in self._text

    def test_security_section_mentions_runtime_values_local_only(self):
        """The Security section says runtime values live under ~/.openclaw/ and never in tracked files."""
        text = self._text
        s_idx = text.find("## Security")
        security_section = text[s_idx:]
        assert "~/.openclaw/" in security_section
        assert "never in tracked files" in security_section

    def test_referenced_setup_script_path_exists(self):
        """The doc references the script by repo-relative path; that path
        must actually exist on disk."""
        text = self._text
        assert SETUP_SCRIPT.exists()
        assert "bin/orama-system/skills/glm52-fallback/setup-glm52.sh" in text

    def test_no_real_looking_hardcoded_api_key(self):
        """Guard against accidentally hardcoding a real-looking API key
        literal in the doc (placeholders like <BigModel.API.key> are fine)."""
        text = self._text
        # Look for long base64/hex-ish runs that are not inside angle-bracket
        # placeholders or template variables.
        suspicious = re.findall(r'"[A-Za-z0-9_\-]{32,}"', text)
        assert suspicious == [], f"suspicious hardcoded-looking value(s): {suspicious}"


# ===========================================================================
# docs/security/glm52-clean-replay-record.md
# ===========================================================================

class TestReplayRecordDoc:
    """Content checks for docs/security/glm52-clean-replay-record.md: scope, backup policy, inventory, decisions and out-of-scope items."""
    @property
    def _text(self) -> str:
        """Return the full text of the replay record."""
        return REPLAY_RECORD.read_text(encoding="utf-8")

    def test_file_exists(self):
        """The replay record file exists."""
        assert REPLAY_RECORD.exists()

    def test_has_title(self):
        """The record carries the 'GLM52 Clean Remediation Replay Record' title."""
        assert "# GLM52 Clean Remediation Replay Record" in self._text

    def test_has_date(self):
        """The record states a date in YYYY-MM-DD form."""
        assert re.search(r"Date: \d{4}-\d{2}-\d{2}", self._text)

    def test_has_scope_section(self):
        """The record has a Scope section."""
        assert "## Scope" in self._text

    def test_has_backup_policy_section(self):
        """The record has a Backup policy section."""
        assert "## Backup policy" in self._text

    def test_backup_policy_prohibits_credential_backups(self):
        """The Backup policy section prohibits credential-bearing backup copies."""
        text = self._text
        b_idx = text.find("## Backup policy")
        next_idx = text.find("\n## ", b_idx + 1)
        backup_section = text[b_idx:next_idx]
        assert "credential-bearing backup copies" in backup_section

    def test_has_pre_replacement_inventory_table(self):
        """The record has a Pre-replacement inventory section."""
        assert "## Pre-replacement inventory" in self._text

    def test_inventory_table_lists_canonical_path_as_present(self):
        """The inventory table marks the canonical SKILL.md and setup-glm52.sh paths as present."""
        text = self._text
        assert "`bin/orama-system/skills/glm52-fallback/SKILL.md` | present" in text
        assert "`bin/orama-system/skills/glm52-fallback/setup-glm52.sh` | present" in text

    def test_inventory_table_lists_stale_paths_as_absent(self):
        """The inventory table marks the two stale legacy SKILL.md paths as absent."""
        text = self._text
        assert "`skills/glm52-fallback/SKILL.md` | absent" in text
        assert (
            "`bin/orama-system/skills/cline-openclaw-agent/glm52-fallback/SKILL.md` | absent"
            in text
        )

    def test_has_replay_decisions_section(self):
        """The record has a Replay decisions section."""
        assert "## Replay decisions" in self._text

    def test_replay_decisions_name_the_canonical_folder(self):
        """The Replay decisions section names one consolidated canonical folder, bin/orama-system/skills/glm52-fallback/."""
        text = self._text
        d_idx = text.find("## Replay decisions")
        next_idx = text.find("\n## ", d_idx + 1)
        decisions_section = text[d_idx:next_idx]
        assert "one consolidated canonical folder" in decisions_section
        assert "bin/orama-system/skills/glm52-fallback/" in decisions_section

    def test_replay_decisions_forbid_printing_credentials(self):
        """The record forbids printing, quoting or storing runtime credential values."""
        text = self._text
        assert "Do not print, quote, or store runtime credential values" in text

    def test_replay_decisions_name_runtime_contract_env_var(self):
        """The record names $GLM52_API_KEY as the runtime contract variable."""
        text = self._text
        assert "`$GLM52_API_KEY`" in text

    def test_has_out_of_scope_section(self):
        """The record has an Out of scope section."""
        assert "## Out of scope" in self._text

    def test_out_of_scope_excludes_history_rewrite_and_key_rotation(self):
        """The Out of scope section excludes Git history rewrite and provider key rotation."""
        text = self._text
        o_idx = text.find("## Out of scope")
        out_section = text[o_idx:]
        assert "Git history rewrite" in out_section
        assert "Provider key rotation" in out_section

    def test_no_actual_secret_values_present(self):
        """This is a record ABOUT credential hygiene; it must not itself leak
        a credential-shaped value."""
        text = self._text
        # Common secret-key shapes: sk-..., long base64/hex tokens standing
        # alone (not inside backticks describing blob SHAs, which are
        # expected metadata, not credentials).
        assert "GLM52_API_KEY=" not in text  # no literal assignment, only the $VAR name
        assert not re.search(r"sk-[A-Za-z0-9]{20,}", text)

    def test_canonical_path_referenced_matches_real_skill_dir(self):
        """Cross-check the doc's canonical path claim against the actual
        repository layout introduced/kept by this PR."""
        assert SKILL_DIR.is_dir()
        assert SKILL_MD.exists()
        assert SETUP_SCRIPT.exists()

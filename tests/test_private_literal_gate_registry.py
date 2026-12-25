"""Registry loading and decision tests for scripts/git/private_literal_gate.py (fake values only).

Split out of ``test_private_literal_gate.py`` to keep that module under the size limit. The
fixtures are imported from it, so the autouse environment isolation (no registry, CI or
repository-local git variables, empty git config) applies here unchanged.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from test_private_literal_gate import (  # noqa: F401  (``_clean_env`` is the shared autouse fixture)
    BASE_REGISTRY,
    MALFORMED_REGISTRY,
    STEM,
    WORD,
    _clean_env,
    _cli,
    _registry,
    _staged_repo,
    gate,
)

# --- registry discovery failures (invalid workspace setting vs genuinely absent registry) ----

BAD_WORKSPACE = "~zzsamplenouser/workspace"  # a ``~user`` that cannot exist: expanduser() raises


@pytest.fixture(autouse=True)
def _no_ancestor_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide any ``orama-system`` directory above the temp folder (``_cli`` does the same)."""
    is_dir = Path.is_dir
    monkeypatch.setattr(
        Path, "is_dir", lambda path, *a, **k: path.name != "orama-system" and is_dir(path, *a, **k)
    )


def _discovery_failure(error: Exception) -> Callable[..., Path]:
    """Return a stand-in for ``openclaw_workspace_root`` that raises ``error`` (path in its text)."""

    def failing(root: Path) -> Path:
        """Raise the injected discovery error."""
        raise error

    return failing


def test_nonexistent_tilde_user_workspace_is_classified_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """OPENCLAW_ROOT naming a missing ``~user`` is an invalid setting, never a traceback or "absent"."""
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    reg = gate.load_registry(tmp_path)
    assert reg.state == gate.STATE_INVALID_WORKSPACE
    assert reg.state not in (gate.STATE_MISSING, gate.STATE_UNREADABLE)
    for required in (False, True):
        ok, message = gate.registry_decision(reg, required=required)
        assert (ok, message) == (False, gate.WORKSPACE_MESSAGE)
    assert "zzsamplenouser" not in gate.registry_status(reg) and str(tmp_path) not in gate.WORKSPACE_MESSAGE


def test_guessed_home_of_an_unknown_user_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows expands an unknown ``~user`` to a sibling path instead of failing; refuse it."""
    guessed = tmp_path / "no-such-profile"

    def guess(path: Path) -> Path:
        """Expand ``~name`` the way Windows does: no lookup, no error."""
        parts = path.parts
        return guessed.joinpath(*parts[1:]) if parts and parts[0].startswith("~") else path

    monkeypatch.setattr(Path, "expanduser", guess)
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    with pytest.raises(gate.WorkspaceSettingError):
        gate.openclaw_workspace_root(tmp_path)
    guessed.mkdir()  # a home that exists is a real user, whatever the workspace below it holds
    assert gate.openclaw_workspace_root(tmp_path)


def test_absent_registry_and_invalid_workspace_are_distinguished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real workspace with no registry stays optional; an unresolvable one fails in both modes."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("OPENCLAW_ROOT", str(workspace))
    absent = gate.load_registry(tmp_path)
    assert absent.state == gate.STATE_MISSING
    assert gate.registry_decision(absent, required=False)[0] is True
    assert gate.registry_decision(absent, required=True) == (False, gate.INCOMPLETE_MESSAGE)
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    invalid = gate.load_registry(tmp_path)
    assert invalid.state != absent.state
    assert gate.registry_decision(invalid, required=False)[1] != gate.registry_decision(absent, required=False)[1]
    assert gate.registry_decision(invalid, required=False)[0] is False


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("Could not determine home directory for /secret/zzsample"),
        PermissionError(13, "Permission denied", "/secret/zzsample"),
        OSError(5, "I/O error", "/secret/zzsample"),
        ValueError("embedded null byte /secret/zzsample"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_discovery_errors_classify_without_leaking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, capsys: pytest.CaptureFixture[str]) -> None:
    """RuntimeError, OSError and ValueError from discovery or path resolution are one content-free class."""
    monkeypatch.setattr(gate, "openclaw_workspace_root", _discovery_failure(error))
    reg = gate.load_registry(tmp_path)
    assert reg.state == gate.STATE_INVALID_WORKSPACE
    repo = _staged_repo(tmp_path, {"a.txt": "clean\n"})
    for mode in ("--status", "--staged", "--tracked"):
        assert gate.main([mode, "--repo", str(repo)]) == 1, mode
        captured = capsys.readouterr()
        for stream in (captured.out, captured.err):
            assert "Traceback" not in stream and "zzsample" not in stream and "/secret" not in stream
        assert gate.WORKSPACE_MESSAGE in captured.err


@pytest.mark.parametrize("mode", ["--status", "--staged", "--tracked"])
def test_cli_invalid_workspace_setting_is_content_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    """The real CLI exits 1 with a one-line diagnostic: no traceback, no value, no path."""
    repo = _staged_repo(tmp_path, {"a.txt": "clean\n"})
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    proc = _cli(repo, mode)
    assert proc.returncode == 1, proc.stderr
    for stream in (proc.stdout, proc.stderr):
        assert "Traceback" not in stream
        assert "zzsamplenouser" not in stream and str(tmp_path) not in stream
    assert gate.WORKSPACE_MESSAGE in proc.stderr


def _assert_content_free(exc: BaseException) -> None:
    """The error carries only the fixed message and no chained exception holding the setting."""
    assert str(exc) == gate.WORKSPACE_MESSAGE
    assert "zzsamplenouser" not in repr(exc.args)
    assert exc.__cause__ is None and exc.__context__ is None


def test_workspace_root_raises_content_free_setting_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bad OPENCLAW_ROOT raises ``WorkspaceSettingError`` with the fixed message and nothing chained."""
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    assert issubclass(gate.WorkspaceSettingError, ValueError)
    for call in (gate.openclaw_workspace_root, gate.registry_path):
        with pytest.raises(gate.WorkspaceSettingError) as info:
            call(tmp_path)
        _assert_content_free(info.value)


def test_private_literal_values_with_bad_workspace_is_content_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``private_literal_values`` yields nothing or a content-free error, never a raw RuntimeError."""
    monkeypatch.setenv("OPENCLAW_ROOT", BAD_WORKSPACE)
    try:
        values = gate.private_literal_values("owner_name", tmp_path)
    except gate.WorkspaceSettingError as exc:
        _assert_content_free(exc)
    else:
        assert values == []


@pytest.mark.parametrize("error", [RuntimeError("x /secret/zzsample"), OSError(5, "io", "/secret/zzsample"), ValueError("/secret/zzsample")], ids=lambda e: type(e).__name__)
def test_probe_failures_are_wrapped_without_chaining(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Failures from ``expanduser`` or the registry probe are all one chain-free setting error."""
    monkeypatch.setenv("OPENCLAW_ROOT", str(tmp_path / "ws"))

    def boom(self: Path) -> Path:
        """Raise the injected error from ``expanduser``."""
        raise error

    monkeypatch.setattr(Path, "expanduser", boom)
    with pytest.raises(gate.WorkspaceSettingError) as info:
        gate.openclaw_workspace_root(tmp_path)
    _assert_content_free(info.value)
    assert "zzsample" not in str(info.value)


@pytest.mark.parametrize("mode", ["--status", "--staged", "--tracked"])
def test_cli_valid_workspace_without_registry_stays_optional(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    """Control: the same CLI with a resolvable workspace and no registry still exits 0."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repo = _staged_repo(tmp_path, {"a.txt": "clean\n"})
    monkeypatch.setenv("OPENCLAW_ROOT", str(workspace))
    proc = _cli(repo, mode)
    assert proc.returncode == 0, proc.stderr
    assert "Traceback" not in proc.stderr



# --- one registry decision -------------------------------------------------------------


def test_decision_optional_malformed_registry_fails_redacted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A supplied registry with a syntax error fails even when the gate is not required."""
    _registry(tmp_path, monkeypatch, MALFORMED_REGISTRY)
    reg = gate.load_registry(tmp_path)
    ok, message = gate.registry_decision(reg, required=False)
    assert ok is False
    assert "line 2: unterminated quoted value" in message
    assert WORD not in message and STEM not in message
    assert gate.require_usable_registry(reg) == message


def test_decision_malformed_registry_fails_in_ci_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A provisioned but malformed registry fails under CI, which only excuses an absent one."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _registry(tmp_path, monkeypatch, MALFORMED_REGISTRY)
    ok, _message = gate.registry_decision(gate.load_registry(tmp_path), required=False)
    assert ok is False
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_decision_optional_absent_and_empty_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An optional registry that is absent, empty, or unprovisioned (CI) keeps its exit-0 contract."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    assert gate.registry_decision(gate.load_registry(tmp_path), required=False)[0] is True
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    ok, message = gate.registry_decision(gate.load_registry(tmp_path), required=False)
    assert ok is True and "not provisioned" in message
    _registry(tmp_path, monkeypatch, "# nothing\n")
    assert gate.registry_decision(gate.load_registry(tmp_path), required=False)[0] is True


@pytest.mark.parametrize("text", [None, "# nothing\n", f"verboten_word={WORD}\n"])
def test_decision_required_fails_when_absent_empty_or_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None
) -> None:
    """A required registry must be present, non-empty and complete."""
    if text is None:
        monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent"))
    else:
        _registry(tmp_path, monkeypatch, text)
    ok, message = gate.registry_decision(gate.load_registry(tmp_path), required=True)
    assert (ok, message) == (False, gate.INCOMPLETE_MESSAGE)


def test_decision_required_complete_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A complete registry passes in required mode."""
    _registry(tmp_path, monkeypatch)
    assert gate.registry_decision(gate.load_registry(tmp_path), required=True)[0] is True


def test_decision_explicit_unreadable_registry_fails_optional(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicitly supplied registry that is invalidly encoded fails, and is never called absent."""
    path = _registry(tmp_path, monkeypatch)
    path.write_bytes(b"\xff\xfe\xfa bad")
    ok, message = gate.registry_decision(gate.load_registry(tmp_path), required=False)
    assert ok is False
    assert "absent" not in message and "missing" not in message
    assert "unreadable" in message
    assert gate.main(["--status", "--repo", str(tmp_path)]) == 1


def test_decision_explicit_directory_registry_fails_optional(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicitly supplied registry path that is a directory is unreadable, not absent."""
    directory = tmp_path / "registry-dir"
    directory.mkdir()
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(directory))
    assert gate.load_registry(tmp_path).state == gate.STATE_UNREADABLE
    assert gate.registry_decision(gate.load_registry(tmp_path), required=False)[0] is False


def _registry_state_cases(tmp_path: Path) -> dict[str, tuple[Path, str]]:
    """Return name -> (registry path, expected state) for the metadata cases."""
    directory = tmp_path / "a-dir"
    directory.mkdir()
    bad = tmp_path / "bad-encoding.local"
    bad.write_bytes(b"\xff\xfe\xfa bad")
    return {
        "missing": (tmp_path / "absent.local", gate.STATE_MISSING),
        "too-long": (tmp_path / ("x" * 300) / "registry.local", gate.STATE_UNREADABLE),
        "too-long-leaf": (tmp_path / ("y" * 300), gate.STATE_UNREADABLE),
        "directory": (directory, gate.STATE_UNREADABLE),
        "bad-encoding": (bad, gate.STATE_UNREADABLE),
    }


@pytest.mark.parametrize("case", ["missing", "too-long", "too-long-leaf", "directory", "bad-encoding"])
def test_load_registry_classifies_metadata_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    """Metadata errors classify as unreadable; only a genuinely absent file is missing; none raise."""
    path, expected = _registry_state_cases(tmp_path)[case]
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(path))
    assert gate.load_registry(tmp_path).state == expected


@pytest.mark.parametrize("case", ["missing", "too-long", "too-long-leaf", "directory", "bad-encoding"])
@pytest.mark.parametrize("mode", ["--status", "--staged", "--tracked"])
def test_cli_registry_metadata_errors_are_content_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, mode: str) -> None:
    """No traceback, no registry path, on stdout or stderr, through every CLI mode."""
    path, _ = _registry_state_cases(tmp_path)[case]
    repo = _staged_repo(tmp_path, {"a.txt": "clean\n"})
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(path))
    proc = _cli(repo, mode)
    for stream in (proc.stdout, proc.stderr):
        assert "Traceback" not in stream
        assert str(path) not in stream and path.name not in stream
        assert "xxxxxxxx" not in stream and "yyyyyyyy" not in stream
    if case == "missing":
        assert proc.returncode == 0
    else:
        assert proc.returncode == 1 and "unreadable" in proc.stderr


def test_load_registry_read_failure_is_unreadable_and_path_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """A permission-style failure (injected: the sandbox runs as root) is unreadable, never raised."""
    path = _registry(tmp_path, monkeypatch)
    real_open = os.open

    def denied(target: str | os.PathLike[str], *args: object, **kwargs: object) -> int:
        """Fail ``os.open`` for the registry path only, as a permission error would."""
        if str(target) == str(path):
            raise PermissionError(13, "Permission denied", str(target))
        return real_open(target, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", denied)
    assert gate.load_registry(tmp_path).state == gate.STATE_UNREADABLE
    repo = _staged_repo(tmp_path, {"a.txt": "clean\n"})
    for mode in ("--status", "--staged", "--tracked"):
        assert gate.main([mode, "--repo", str(repo)]) == 1
        captured = capsys.readouterr()
        for stream in (captured.out, captured.err):
            assert str(path) not in stream and "Traceback" not in stream


def test_load_registry_non_regular_file_is_unreadable_without_blocking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A FIFO registry keeps the non-regular-path policy (unreadable) and never blocks on open."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("this OS has no FIFOs")
    fifo = tmp_path / "registry.fifo"
    os.mkfifo(fifo)
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(fifo))
    assert gate.load_registry(tmp_path).state == gate.STATE_UNREADABLE


def test_registry_beyond_the_windows_path_limit_is_never_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registry that exists at a very long path loads or is unreadable, never "missing"."""
    deep = tmp_path.joinpath(*["d" * 60] * 5)
    long_form = "\\\\?\\" + str(deep) if os.name == "nt" else str(deep)
    os.makedirs(long_form)
    with open(os.path.join(long_form, "registry.local"), "w", encoding="utf-8") as handle:
        handle.write(BASE_REGISTRY)
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(deep / "registry.local"))
    # Unreadable unless long paths are enabled on this machine.
    assert gate.load_registry(tmp_path).state in (gate.STATE_CONFIGURED, gate.STATE_UNREADABLE)

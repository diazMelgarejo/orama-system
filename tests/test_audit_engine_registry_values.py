"""Registry value grammar of ``audit_engine.private_literal_values`` (parity with the gate parser)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

GIT_DIR = Path(__file__).resolve().parent.parent / "scripts" / "git"
sys.path.insert(0, str(GIT_DIR))
import audit_engine  # noqa: E402
import private_literal_gate  # noqa: E402

KEY = "owner_gmail"


def _engine_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> list[str]:
    """Write ``body`` as the registry and return the engine's values for ``KEY``."""
    monkeypatch.delenv("OPENCLAW_ROOT", raising=False)
    registry = tmp_path / "registry.local"
    registry.write_text(body, encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    return audit_engine.private_literal_values(tmp_path, KEY)


def test_inline_comment_after_whitespace_is_stripped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``value # note`` stores ``value`` only."""
    body = f"{KEY}=owner@example.invalid # note\n"
    assert _engine_values(tmp_path, monkeypatch, body) == ["owner@example.invalid"]


def test_tab_delimited_inline_comment_is_stripped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A tab before ``#`` also delimits a comment."""
    body = f"{KEY}=owner@example.invalid\t# note\n"
    assert _engine_values(tmp_path, monkeypatch, body) == ["owner@example.invalid"]


def test_unquoted_embedded_hash_is_never_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``a#b`` unquoted is a registry syntax error for the gate, so the engine stores nothing for it."""
    assert _engine_values(tmp_path, monkeypatch, f"{KEY}=a#b\n{KEY}=ok\n") == ["ok"]


def test_quoted_embedded_hash_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A quoted value keeps its ``#``."""
    assert _engine_values(tmp_path, monkeypatch, f'{KEY}="a#b"\n') == ["a#b"]


def test_quoted_value_keeps_hash_and_ignores_trailing_comment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A quoted value is literal (escapes ``\\"`` and ``\\\\``); a trailing ``# note`` is dropped."""
    body = f'{KEY}="a #b" # note\n{KEY}="q\\"x\\\\y"\n'
    assert _engine_values(tmp_path, monkeypatch, body) == ["a #b", 'q"x\\y']


def test_malformed_quoted_value_is_never_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unterminated quote or text after the closing quote contributes no value."""
    body = f'{KEY}="abc\n{KEY}="abc"x\n{KEY}=ok\n'
    assert _engine_values(tmp_path, monkeypatch, body) == ["ok"]


def test_empty_quoted_value_is_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``key=""`` is ignored like ``key=``."""
    assert _engine_values(tmp_path, monkeypatch, f'{KEY}=""\n{KEY}=\n') == []


@pytest.mark.parametrize(
    "line",
    [
        "owner@example.invalid # note",
        "a#b",
        "a#b # note",
        '"a#b"',
        '"a #b" # note',
        '"q\\"x\\\\y"',
        '"abc',
        '"abc"x',
        '""',
    ],
)
def test_engine_matches_gate_parser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str) -> None:
    """The engine and the private-literal gate agree on every grammar case."""
    body = f"{KEY}={line}\n"
    gate_values = list(private_literal_gate.parse_registry(body).get(KEY, ()))
    assert _engine_values(tmp_path, monkeypatch, body) == gate_values

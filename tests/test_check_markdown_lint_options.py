"""markdown_lint_config: option validation (fix, gitignore) and the YAML ``key: # comment`` shape.

These tests call the configuration reader directly (no linter, no network): the gate refuses an option
the partial index snapshot cannot honor, and parses a comment right after ``key:`` correctly.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/git"))

import markdown_lint_config as cfg  # noqa: E402


def refusal(capsys: pytest.CaptureFixture[str], text: str, path: str, kind: str = "cli2") -> str:
    """Read ``text`` expecting a refusal; returns the message the gate printed on stderr."""
    with pytest.raises(SystemExit) as raised:
        cfg.read_config(text, path, kind)
    assert raised.value.code == 1
    return capsys.readouterr().err


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".markdownlint-cli2.jsonc", '{"fix":true}'),
        (".markdownlint-cli2.jsonc", '{"fix":1}'),
        (".markdownlint-cli2.yaml", "fix: true\n"),
        ("package.json", '{"markdownlint-cli2":{"fix":true}}'),
    ],
)
def test_enabled_fix_is_refused_with_an_actionable_message(
    capsys: pytest.CaptureFixture[str], path: str, text: str
) -> None:
    """`fix: true` would rewrite snapshot copies that are thrown away; tell authors to fix and stage."""
    message = refusal(capsys, text, path, "pkg" if path == "package.json" else "cli2")
    assert "fix" in message and "stage" in message, message


@pytest.mark.parametrize("text", ['{"fix":false}', '{"fix":0}', '{"config":{"default":true}}'])
def test_disabled_fix_stays_valid(text: str) -> None:
    """`fix: false` (or absent) is accepted unchanged."""
    options, refs = cfg.read_config(text, ".markdownlint-cli2.jsonc", "cli2")
    assert options is not None and refs == []


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".markdownlint-cli2.jsonc", '{"gitignore":true}'),
        (".markdownlint-cli2.jsonc", '{"gitignore":".gitignore"}'),
        (".markdownlint-cli2.jsonc", '{"gitignore":"docs/.mdignore"}'),
        (".markdownlint-cli2.yaml", "gitignore: true\n"),
        (".markdownlint-cli2.yaml", "gitignore: .ignore-md\n"),
        ("package.json", '{"markdownlint-cli2":{"gitignore":true}}'),
    ],
)
def test_enabled_gitignore_is_refused_with_an_actionable_message(
    capsys: pytest.CaptureFixture[str], path: str, text: str
) -> None:
    """The snapshot has no ignore files, so an enabled gitignore (flag or file name) cannot be honored."""
    message = refusal(capsys, text, path, "pkg" if path == "package.json" else "cli2")
    assert "gitignore" in message and "ignores" in message, message


@pytest.mark.parametrize("text", ['{"gitignore":false}', '{"gitignore":null}'])
def test_disabled_gitignore_stays_valid(text: str) -> None:
    """A gitignore option that is off needs nothing from the snapshot."""
    options, _ = cfg.read_config(text, ".markdownlint-cli2.jsonc", "cli2")
    assert options is not None


def test_yaml_comment_directly_after_a_key_colon_opens_a_block_mapping() -> None:
    """`config: # rules` then an indented mapping parses as the mapping, not the string '# rules'."""
    text = "config: # rules\n  default: true\n  MD013: false\n"
    assert cfg.parse_yaml(text, "x.yaml") == {"config": {"default": True, "MD013": False}}


def test_yaml_comment_after_a_key_colon_with_a_sequence_value() -> None:
    """The same shape works for a sequence value and for a bare `key:#`-less comment line."""
    assert cfg.parse_yaml("ignores: # skip\n  - a.md\n", "x.yaml") == {"ignores": ["a.md"]}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("config: { default: true }\n", {"config": {"default": True}}),
        ("config:   { default: true }   # tail\n", {"config": {"default": True}}),
        ("a: 1 # note\n", {"a": 1}),
        ("a:\n  b: x\n", {"a": {"b": "x"}}),
    ],
)
def test_yaml_ordinary_values_keep_working(text: str, expected: object) -> None:
    """Inline flow mappings, trailing comments and plain block mappings are unchanged."""
    assert cfg.parse_yaml(text, "x.yaml") == expected

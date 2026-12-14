"""check_markdown_lint.sh: how staged configuration is interpreted (module loading, YAML shapes).

The gate reads every staged markdownlint configuration with ONE parser and decides, before the linter
runs, whether the configuration may be handed to it. Fixtures here are inert: a module-loading key
points at a file that merely exports an empty value, and every refusal is asserted to happen before
``Linting:`` could be printed. Fixtures live in ``markdown_lint_testlib``; progress, path routing and
the verification step are covered in ``test_check_markdown_lint_progress.py`` and
``test_check_markdown_lint_verifier.py``.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from markdown_lint_testlib import BAD, build, gate, linted_count, linter

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter

INERT = {"x.cjs": "module.exports = [];\n"}


def refused_before_linting(result: subprocess.CompletedProcess[str], needle: str) -> None:
    """The gate said ``needle`` and never reached the linter."""
    assert result.returncode != 0, result.stderr
    assert needle in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, "the linter must not have run: " + result.stderr


# --- Module-loading options: any spelling, any value, any supported format --------------------------

MODULE_CONFIGS = [
    # JSONC: empty and null values still replace the gate's recorder in the linter's option merge.
    (".markdownlint-cli2.jsonc", '{"customRules":[],"config":{"default":true}}\n', "customRules"),
    (".markdownlint-cli2.jsonc", '{"customRules":null}\n', "customRules"),
    (".markdownlint-cli2.jsonc", '{"outputFormatters":[]}\n', "outputFormatters"),
    (".markdownlint-cli2.jsonc", '{"markdownItPlugins":[["./x.cjs"]]}\n', "markdownItPlugins"),
    # Escaped spelling of the key: the JSON decoder, not a regex, decides what the key is.
    (".markdownlint-cli2.jsonc", '{"cust\\u006fmRules":["./x.cjs"]}\n', "customRules"),
    (".markdownlint-cli2.jsonc", '// note\n{"customRules":["./x.cjs",],}\n', "customRules"),
    # YAML: plain, quoted, escaped and flow spellings.
    (".markdownlint-cli2.yaml", "customRules:\n  - ./x.cjs\n", "customRules"),
    (".markdownlint-cli2.yaml", '"customRules":\n  - ./x.cjs\n', "customRules"),
    (".markdownlint-cli2.yaml", "'markdownItPlugins': [[./x.cjs]]\n", "markdownItPlugins"),
    (".markdownlint-cli2.yaml", '"custom\\x52ules": []\n', "customRules"),
    (".markdownlint-cli2.yaml", "outputFormatters: ~\n", "outputFormatters"),
    (".markdownlint-cli2.yaml", "customRules: [./x.cjs]\n", "customRules"),
    # package.json key
    ("package.json", '{"markdownlint-cli2":{"customRules":[]}}\n', "customRules"),
    ("package.json", '{"markdownlint-cli2":{"outputFormatters":[["./x.cjs"]]}}\n', "outputFormatters"),
    ("package.json", '{"\\u006darkdownlint-cli2":{"markdownItPlugins":[]}}\n', "markdownItPlugins"),
]


@pytest.mark.parametrize(("name", "text", "key"), MODULE_CONFIGS)
def test_module_loading_keys_are_refused_in_every_spelling(
    tmp_path: Path, linter: Path, name: str, text: str, key: str
) -> None:
    """A module-loading option is refused before the CLI runs, whatever its value or spelling."""
    repo = build(tmp_path, {name: text, **INERT}, {"a.md": "# A\n"})
    refused_before_linting(gate(repo, linter), key)


def test_module_loading_key_in_a_nested_directory_config_is_refused(tmp_path: Path, linter: Path) -> None:
    """The nested directory's own options file is read with the same parser."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint-cli2.yaml": '"outputFormatters": []\n'}
    repo = build(tmp_path, base, {"sub/a.md": "# A\n"})
    refused_before_linting(gate(repo, linter), "outputFormatters")


def test_module_key_inside_the_config_object_is_just_a_rule_name(tmp_path: Path, linter: Path) -> None:
    """Only top-level option keys load modules; the same word inside ``config`` is not refused."""
    cfg = '{"config":{"default":true,"customRules":false}}\n'
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": cfg}, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert "module loading" not in result.stderr, result.stderr


# --- YAML: one deliberately limited parser that refuses what it does not understand -----------------

BASE_YAML = {".markdownlint-cli2.yaml": 'config:\n  "extends": ./rules.yaml\n', "rules.yaml": "default: false\n"}


def test_quoted_yaml_extends_key_is_discovered(tmp_path: Path, linter: Path) -> None:
    """``"extends"`` quoted is the same property as ``extends``; its staged dependency must be used."""
    repo = build(tmp_path, BASE_YAML, {"a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_single_quoted_yaml_extends_key_is_discovered(tmp_path: Path, linter: Path) -> None:
    """The single-quoted spelling takes the same path."""
    base = {".markdownlint-cli2.yaml": "config:\n  'extends': './rules.yaml'\n", "rules.yaml": "default: false\n"}
    result = gate(build(tmp_path, base, {"a.md": BAD}), linter)
    assert result.returncode == 0, result.stderr


def test_quoted_extends_dependency_staged_strict_beats_lax_worktree(tmp_path: Path, linter: Path) -> None:
    """The dependency is read from the index: strict staged rules refuse even if the worktree is lax."""
    repo = build(tmp_path, {**BASE_YAML, "rules.yaml": "default: false\n"},
                 {"rules.yaml": "default: true\n", "a.md": BAD}, worktree={"rules.yaml": "default: false\n"})
    result = gate(repo, linter)
    assert result.returncode != 0 and "MD018" in result.stderr, result.stderr


def test_nested_relative_yaml_extends_chain(tmp_path: Path, linter: Path) -> None:
    """Each hop is resolved relative to the file that names it, whatever quoting that file uses."""
    base = {".markdownlint-cli2.yaml": "config:\n  extends: ./cfg/a.yaml\n",
            "cfg/a.yaml": '"extends": ./shared/b.yaml\n',
            "cfg/shared/b.yaml": "'extends': '../c.yaml'  # up one\n",
            "cfg/c.yaml": "default: false\n"}
    result = gate(build(tmp_path, base, {"a.md": BAD}), linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_quoted_extends_in_markdownlint_yaml_dependency(tmp_path: Path, linter: Path) -> None:
    """A ``.markdownlint.yaml`` with a quoted top-level ``extends`` is followed like the others."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint.yaml": '"extends": ../shared/rules.yaml\n',
            "shared/rules.yaml": "default: false\n"}
    result = gate(build(tmp_path, base, {"sub/a.md": BAD}), linter)
    assert result.returncode == 0, result.stderr


def test_supported_yaml_subset_matches_the_linter(tmp_path: Path, linter: Path) -> None:
    """Document marker, comments, flow lists and maps, quoted values: ignores and rules apply."""
    text = ("---\n# options\nconfig: {default: true, MD013: {line_length: 100}}\n"
            "ignores: [\"**/SKILL.md\", 'drafts/**']  # skipped\n")
    repo = build(tmp_path, {".markdownlint-cli2.yaml": text},
                 {"a/SKILL.md": BAD, "drafts/x.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_json_flow_document_in_a_yaml_options_file(tmp_path: Path, linter: Path) -> None:
    """A one-line flow mapping (JSON written as YAML) is understood, so its ignores still apply."""
    text = '{"config": {"default": true}, "ignores": ["**/SKILL.md"]}\n'
    repo = build(tmp_path, {".markdownlint-cli2.yaml": text}, {"a/SKILL.md": BAD, "ok.md": "# Ok\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


UNSUPPORTED_YAML = [
    ("anchor", "base: &base\n  default: true\nconfig:\n  default: true\n"),
    ("alias", "config: *base\n"),
    ("tag", "config: !!map\n  default: true\n"),
    ("multi-document", "config:\n  default: true\n---\nignores: [a.md]\n"),
    ("block-scalar", "config:\n  default: |\n    true\n"),
    ("multi-line-scalar", "ignores:\n  - a very long\n    wrapped scalar\n"),
    ("multi-line-flow", "ignores: [\n  a.md,\n  b.md\n]\n"),
    ("complex-key", "? config\n: {default: true}\n"),
    ("merge-key", "config:\n  <<: {default: true}\n"),
    ("tab-indent", "config:\n\tdefault: true\n"),
    ("directive", "%YAML 1.2\n---\nconfig: {default: true}\n"),
]


@pytest.mark.parametrize(("case", "text"), UNSUPPORTED_YAML, ids=[c for c, _ in UNSUPPORTED_YAML])
def test_unsupported_yaml_forms_are_refused_not_guessed(
    tmp_path: Path, linter: Path, case: str, text: str
) -> None:
    """Anything the limited parser cannot interpret is refused by name before the CLI runs."""
    repo = build(tmp_path, {".markdownlint-cli2.yaml": text}, {"a.md": "# A\n"})
    refused_before_linting(gate(repo, linter), "unsupported YAML")


def test_duplicate_yaml_keys_are_refused(tmp_path: Path, linter: Path) -> None:
    """js-yaml rejects a repeated mapping key, so the gate must not pick one silently."""
    repo = build(tmp_path, {".markdownlint-cli2.yaml": "ignores: [a.md]\nignores: [b.md]\n"}, {"a.md": "# A\n"})
    refused_before_linting(gate(repo, linter), "duplicate key")


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (".markdownlint-cli2.jsonc", '["config"]\n'),
        (".markdownlint-cli2.jsonc", '{"config":"default"}\n'),
        (".markdownlint-cli2.yaml", "- config\n"),
        (".markdownlint-cli2.jsonc", '{"config":{"extends":["./a.json"]}}\n'),
        ("package.json", '{"markdownlint-cli2":"default"}\n'),
    ],
)
def test_unrecognized_configuration_shapes_are_refused(tmp_path: Path, linter: Path, name: str, text: str) -> None:
    """A configuration whose top-level shape is not an options object is refused, never passed on."""
    repo = build(tmp_path, {name: text}, {"a.md": "# A\n"})
    refused_before_linting(gate(repo, linter), "must be")

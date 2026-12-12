"""check_markdown_lint.sh against the real linter: configuration dependencies come from the index.

``extends`` chains (JSONC and YAML), nested configuration, the package.json key, shadowed and
executable configuration, and the dependencies the gate must refuse (missing, deleted, traversal,
absolute, package, cycle, symlink). Fixtures live in ``markdown_lint_testlib``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from markdown_lint_testlib import BAD, PIN, build, gate, linted_count, linter

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter


BASE_EXTENDS = '{"config":{"extends":"./lint-rules.json"}}\n'


def test_extends_dependency_only_in_the_index_is_used(tmp_path: Path, linter: Path) -> None:
    """The staged rules file turns every rule off; the worktree copy (unstaged edit) would not."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"default":true}\n'},
                 {"lint-rules.json": '{"default":false}\n', "a.md": BAD},
                 worktree={"lint-rules.json": '{"default":true}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_extends_dependency_staged_strict_beats_lax_worktree(tmp_path: Path, linter: Path) -> None:
    """The reverse: staged rules are strict, the worktree copy is lax; the violation is refused."""
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"default":false}\n'},
                 {"lint-rules.json": '{"default":true}\n', "a.md": BAD},
                 worktree={"lint-rules.json": '{"default":false}\n'})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


def test_override_loads_staged_rule_chain(tmp_path: Path, linter: Path) -> None:
    """Override-aware linters must enforce the indexed rule even when the working tree relaxes it."""
    options = {"overrides": [{"filter": ["**/*.md"], "combine": "replace",
                             "config": {"extends": "./rules/override.json"}}]}
    strict = '{"MD013":{"line_length":20}}'
    repo = build(tmp_path, {".markdownlint-cli2.jsonc": json.dumps(options),
                            "rules/override.json": '{"extends":"./strict.json"}'},
                 {"rules/strict.json": strict, "a.md": "# Title\n\nA line that exceeds twenty characters.\n"},
                 worktree={"rules/strict.json": '{"MD013":false}'})
    result = gate(repo, linter)
    if linter.name.startswith(f"lint-{PIN}"):
        assert result.returncode == 0, result.stderr  # 0.17 ignores override options
    else:
        assert result.returncode != 0 and "MD013" in result.stderr, result.stderr


def test_chained_nested_extends(tmp_path: Path, linter: Path) -> None:
    """a -> shared/b -> ../c resolves each hop relative to the file that names it."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"extends":"./cfg/a.json"}}\n',
            "cfg/a.json": '{"extends":"./shared/b.json"}\n',
            "cfg/shared/b.json": '{"extends":"../c.json"}\n',
            "cfg/c.json": '{"default":false}\n'}
    repo = build(tmp_path, base, {"a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_yaml_config_with_extends(tmp_path: Path, linter: Path) -> None:
    """A YAML options file and a YAML dependency work through the same resolution."""
    base = {".markdownlint-cli2.yaml": "config:\n  extends: ./rules.yaml  # comment\n",
            "rules.yaml": "default: false\n"}
    repo = build(tmp_path, base, {"a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_nested_markdownlint_json_extends_a_sibling_directory(tmp_path: Path, linter: Path) -> None:
    """A nested .markdownlint.json can extend a file elsewhere in the repository."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint.json": '{"extends":"../shared/rules.json"}\n',
            "shared/rules.json": '{"default":false}\n'}
    repo = build(tmp_path, base, {"sub/a.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_unrelated_directory_config_is_not_needed(tmp_path: Path, linter: Path) -> None:
    """A broken extends in a directory with no staged Markdown does not stop an unrelated commit."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "other/.markdownlint.json": '{"extends":"./gone.json"}\n'}
    repo = build(tmp_path, base, {"sub/a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("case", "base", "staged", "remove", "links", "needle"),
    [
        ("missing", {".markdownlint-cli2.jsonc": BASE_EXTENDS}, {}, (), {}, "missing"),
        ("deleted", {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": "{}\n"}, {},
         ("lint-rules.json",), {}, "missing"),
        ("traversal", {".markdownlint-cli2.jsonc": '{"config":{"extends":"../../outside.json"}}\n'}, {}, (), {},
         "outside"),
        ("absolute-override", {".markdownlint-cli2.jsonc": json.dumps(
            {"overrides": [{"filter": ["**/*.md"], "combine": "replace", "config": {"extends": "/outside.json"}}]}
        )}, {}, (), {}, "external"),
        ("absolute", {".markdownlint-cli2.jsonc": '{"config":{"extends":"/etc/hosts"}}\n'}, {}, (), {},
         "external"),
        ("tilde", {".markdownlint-cli2.jsonc": '{"config":{"extends":"~/x.json"}}\n'}, {}, (), {}, "external"),
        ("package", {".markdownlint-cli2.jsonc": '{"config":{"extends":"markdownlint-config-foo"}}\n'}, {}, (),
         {}, "missing"),
        ("cycle", {".markdownlint-cli2.jsonc": BASE_EXTENDS, "lint-rules.json": '{"extends":"./b.json"}\n',
                   "b.json": '{"extends":"./lint-rules.json"}\n'}, {}, (), {}, "cycle"),
        ("symlink", {".markdownlint-cli2.jsonc": BASE_EXTENDS}, {}, (), {"lint-rules.json": "other.json"},
         "symlink"),
        ("executable", {".markdownlint-cli2.cjs": "module.exports = {config: {default: false}};\n"}, {}, (), {},
         "executable"),
    ],
)
def test_unusable_config_dependencies_are_refused(
    tmp_path: Path, linter: Path, case: str, base: dict[str, str], staged: dict[str, str],
    remove: tuple[str, ...], links: dict[str, str], needle: str,
) -> None:
    """Every dependency the gate cannot take from the index ends in a clear refusal, never a pass."""
    staged = {**staged, "a.md": "# A\n"}
    repo = build(tmp_path, base, staged, remove=remove, links=links)
    result = gate(repo, linter)
    assert result.returncode != 0, f"{case}: {result.stderr}"
    assert needle in result.stderr, f"{case}: {result.stderr}"
    assert "Linting:" not in result.stderr, f"{case}: linter must not have run"



def test_root_package_json_key_is_a_config_source(tmp_path: Path, linter: Path) -> None:
    """With no .markdownlint-cli2.* file, package.json's markdownlint-cli2 key (and its extends) applies."""
    if not linter.name.startswith(f"lint-{PIN}"):
        pytest.skip("package.json as a config source is specific to the pinned release")
    base = {"package.json": '{"markdownlint-cli2":{"config":{"extends":"./r.json"}}}\n', "r.json": '{"default":true}\n'}
    repo = build(tmp_path, base, {"r.json": '{"default":false}\n', "a.md": BAD}, worktree={"r.json": '{"default":true}\n'})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_shadowed_executable_config_is_not_active_so_not_refused(tmp_path: Path, linter: Path) -> None:
    """A .markdownlint-cli2.cjs next to a .jsonc is never read by the linter, so it is not an error."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            ".markdownlint-cli2.cjs": "throw new Error('must never run');\n"}
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def test_diamond_extends_is_not_a_cycle(tmp_path: Path, linter: Path) -> None:
    """Two files extending the same base are fine; only a true loop is a cycle."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"extends":"./a.json"}}\n',
            "a.json": '{"extends":"./shared.json"}\n', "shared.json": '{"default":false}\n',
            "sub/.markdownlint.json": '{"extends":"../shared.json"}\n'}
    repo = build(tmp_path, base, {"sub/x.md": BAD})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr


def test_root_rule_file_inherited_by_ignores_only_child(tmp_path: Path, linter: Path) -> None:
    """A root .markdownlint.json still governs a child that only sets CLI2 ignores."""
    if not linter.name.startswith(f"lint-{PIN}"):
        pytest.skip("rule-inheritance probe is pinned to the gate's markdownlint-cli2 release")
    long_ok = "# Title\n\n" + ("word " * 40).rstrip() + "\n"
    base = {
        ".markdownlint.json": '{"MD013":false,"default":true}\n',
        "sub/.markdownlint-cli2.jsonc": '{"ignores":["skip.md"]}\n',
    }
    repo = build(tmp_path, base, {"sub/long.md": long_ok, "sub/skip.md": BAD, "root.md": "# Root\n"})
    result = gate(repo, linter)
    assert result.returncode == 0, result.stderr
    assert "MD013" not in result.stderr, result.stderr
    assert "sub/skip.md" in result.stderr, result.stderr
    # The CLI may still print Linting: 3 while the recorder skips the ignored path.
    assert "1 of 3 staged Markdown file(s) not linted" in result.stderr, result.stderr


def test_staged_custom_rules_are_refused_before_the_linter(tmp_path: Path, linter: Path) -> None:
    """Staged customRules would load modules outside the snapshot; refuse before invoking the CLI."""
    base = {".markdownlint-cli2.jsonc": '{"customRules":["./evil.cjs"],"config":{"default":true}}\n',
            "evil.cjs": "module.exports = {};\n"}
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "customRules" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, result.stderr


def test_staged_output_formatters_are_refused_before_the_linter(tmp_path: Path, linter: Path) -> None:
    """Staged outputFormatters would load modules outside the snapshot; refuse before the CLI."""
    base = {
        ".markdownlint-cli2.jsonc": '{"outputFormatters":[["./fmt.cjs"]],"config":{"default":true}}\n',
        "fmt.cjs": "module.exports = [];\n",
    }
    repo = build(tmp_path, base, {"a.md": "# A\n"})
    result = gate(repo, linter)
    assert result.returncode != 0
    assert "outputFormatters" in result.stderr, result.stderr
    assert "Linting:" not in result.stderr, result.stderr

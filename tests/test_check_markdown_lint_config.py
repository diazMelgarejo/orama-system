"""check_markdown_lint.sh: how staged configuration is interpreted, progress, paths and verification.

Companion to ``test_check_markdown_lint_real.py`` (same real, pinned linter fixtures). The gate reads
every staged markdownlint configuration with ONE parser and decides, before the linter runs, whether
the configuration may be handed to it. Fixtures here are inert: a module-loading key points at a file
that merely exports an empty value, and every refusal is asserted to happen before ``Linting:`` could
be printed. The verification step (processed-path accounting) is also exercised directly, without a
linter, by extracting it from the script.
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_check_markdown_lint_real import (
    BAD,
    GATE,
    build,
    gate,
    linted_count,
    linter,
)

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter

SILENT = '{"noProgress":true,"config":{"default":true}}\n'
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


# --- Progress: staged noProgress must not turn clean results into refusals --------------------------

def silent_repo(tmp_path: Path, staged: dict[str, str], options: str = SILENT) -> Path:
    """A repository whose root options set ``noProgress`` (the linter prints no ``Linting:`` line)."""
    return build(tmp_path, {".markdownlint-cli2.jsonc": options}, staged)


def test_no_progress_does_not_refuse_a_clean_document(tmp_path: Path, linter: Path) -> None:
    """The linter exits 0 and prints no count; the recorder and the exit code carry the decision."""
    result = gate(silent_repo(tmp_path, {"a.md": "# A\n"}), linter)
    assert result.returncode == 0, result.stderr
    assert "Linting:" not in result.stderr  # silence was honoured, not overridden


def test_no_progress_all_ignored_is_a_pass_that_names_the_skipped_file(tmp_path: Path, linter: Path) -> None:
    """Zero processed files is fine when the config ignored them; the gate still says so."""
    options = '{"noProgress":true,"config":{"default":true},"ignores":["**/SKILL.md"]}\n'
    result = gate(silent_repo(tmp_path, {"a/SKILL.md": BAD}, options), linter)
    assert result.returncode == 0, result.stderr
    assert "a/SKILL.md" in result.stderr and "not linted" in result.stderr, result.stderr


def test_no_progress_mixed_ignored_and_eligible(tmp_path: Path, linter: Path) -> None:
    """The eligible file is linted, the ignored one is named as skipped."""
    options = '{"noProgress":true,"config":{"default":true},"ignores":["**/SKILL.md"]}\n'
    result = gate(silent_repo(tmp_path, {"ok.md": "# Ok\n", "a/SKILL.md": BAD}, options), linter)
    assert result.returncode == 0, result.stderr
    assert "1 of 2 staged Markdown file(s) not linted" in result.stderr, result.stderr


def test_no_progress_real_violation_is_still_refused(tmp_path: Path, linter: Path) -> None:
    """Silence never excuses a violation: the linter's own exit code refuses it."""
    result = gate(silent_repo(tmp_path, {"bad.md": BAD}), linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr and "violates the CI lint rules" in result.stderr, result.stderr


INLINE = "<!-- markdownlint-disable MD018 MD041 -->\n#NoSpace\n"


@pytest.mark.parametrize("silent", [False, True], ids=["progress", "no-progress"])
def test_inline_disabled_rules_pass_and_the_file_still_counts_as_linted(
    tmp_path: Path, linter: Path, silent: bool
) -> None:
    """Disabling rules inline leaves the file processed; only its violations are excused."""
    options = SILENT if silent else '{"config":{"default":true}}\n'
    result = gate(silent_repo(tmp_path, {"a.md": INLINE}, options), linter)
    assert result.returncode == 0, result.stderr
    assert "not linted" not in result.stderr, result.stderr


def test_inline_disable_file_is_reported_as_not_linted_without_progress(tmp_path: Path, linter: Path) -> None:
    """``disable-file`` switches the recorder off too, so the file is named as not linted."""
    result = gate(silent_repo(tmp_path, {"a.md": "<!-- markdownlint-disable-file -->\n" + BAD}), linter)
    assert result.returncode == 0, result.stderr
    assert "a.md" in result.stderr and "not linted" in result.stderr, result.stderr


@pytest.mark.parametrize(
    ("value", "silent"),
    [("0", False), ('""', False), ("null", False), ("false", False),
     ("1", True), ('"false"', True), ("[]", True), ("true", True)],
)
def test_no_progress_value_is_judged_like_the_linter_judges_it(
    tmp_path: Path, linter: Path, value: str, silent: bool
) -> None:
    """JavaScript truthiness decides whether progress is printed; the gate must agree either way."""
    options = f'{{"noProgress":{value},"config":{{"default":true}}}}\n'
    result = gate(silent_repo(tmp_path, {"a.md": "# A\n"}, options), linter)
    assert result.returncode == 0, result.stderr
    assert (linted_count(result) == 0) is silent, result.stderr


def test_no_progress_in_yaml_and_package_json(tmp_path: Path, linter: Path) -> None:
    """The same decision is made from a YAML options file and from the package.json key."""
    yaml_repo = build(tmp_path / "y", {".markdownlint-cli2.yaml": "noProgress: true\nconfig:\n  default: true\n"},
                      {"a.md": "# A\n"})
    assert gate(yaml_repo, linter).returncode == 0
    if linter.name.startswith("lint-0.17"):  # package.json as a config source is specific to the pin
        pkg = build(tmp_path / "p", {"package.json": '{"markdownlint-cli2":{"noProgress":true}}\n'},
                    {"a.md": "# A\n"})
        assert gate(pkg, linter).returncode == 0


def test_nested_no_progress_does_not_silence_the_root(tmp_path: Path, linter: Path) -> None:
    """Only the root options decide progress; a nested ``noProgress`` changes nothing, count still checked."""
    base = {".markdownlint-cli2.jsonc": '{"config":{"default":true}}\n',
            "sub/.markdownlint-cli2.jsonc": '{"noProgress":true}\n'}
    result = gate(build(tmp_path, base, {"sub/a.md": "# A\n"}), linter)
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr


def silent_linter(tmp_path: Path, body: str) -> Path:
    """A fake ``markdownlint-cli2`` that runs ``body`` (a bash fragment) and nothing else."""
    shim_dir = tmp_path / "fake"
    shim_dir.mkdir(exist_ok=True)
    shim = shim_dir / "markdownlint-cli2"
    shim.write_text("#!/bin/bash\n" + body + "\n", encoding="utf-8")
    shim.chmod(0o755)
    return shim_dir


def test_no_progress_with_a_linter_that_never_ran_is_refused(tmp_path: Path, linter: Path) -> None:
    """No count line, exit 0 and no sign that the recorder loaded: silence proves nothing, so refuse."""
    result = gate(silent_repo(tmp_path / "r", {"a.md": "# A\n"}), silent_linter(tmp_path, "exit 0"))
    assert result.returncode != 0, result.stderr
    assert "recorder never ran" in result.stderr, result.stderr


def test_no_progress_with_a_failing_linter_is_refused_by_exit_code(tmp_path: Path, linter: Path) -> None:
    """A non-zero exit is a lint failure whether or not progress was printed."""
    result = gate(silent_repo(tmp_path / "r", {"a.md": "# A\n"}), silent_linter(tmp_path, "exit 1"))
    assert result.returncode != 0
    assert "violates the CI lint rules" in result.stderr, result.stderr


def test_progress_expected_but_missing_is_still_refused_with_its_own_message(tmp_path: Path, linter: Path) -> None:
    """Without noProgress a silent linter is a lying linter; the message says the count line is missing."""
    result = gate(build(tmp_path / "r", None, {"a.md": "# A\n"}), silent_linter(tmp_path, "exit 0"))
    assert result.returncode != 0, result.stderr
    assert "count line is missing" in result.stderr, result.stderr


# --- Static-route paths: leading colon, dash and the line separators --------------------------------

SEPARATORS = {"LF": "\n", "CR": "\r", "LS": "\u2028", "PS": "\u2029"}


@pytest.fixture()
def spy(tmp_path: Path, linter: Path) -> object:
    """A linter that runs the real one and keeps the gate's argv and the recorder's identities."""
    shim_dir = tmp_path / "spy"
    shim_dir.mkdir()
    real = (linter / "markdownlint-cli2").resolve()
    shim = shim_dir / "markdownlint-cli2"
    shim.write_text(
        '#!/bin/bash\nprintf \'%s\\0\' "$@" >"$SPY_DIR/argv"\n'
        f'"{real}" "$@"\nrc=$?\ncp -- "$ORAMA_MDLINT_RECORD" "$SPY_DIR/record"\nexit $rc\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    keep = tmp_path / "keep"
    keep.mkdir()

    def run(repo: Path) -> tuple[subprocess.CompletedProcess[str], list[str], list[str]]:
        result = gate(repo, shim_dir, {"SPY_DIR": str(keep)})
        argv = (keep / "argv").read_bytes().decode("utf-8", "surrogateescape").split("\0")[:-1] \
            if (keep / "argv").exists() else []
        record = (keep / "record").read_bytes().decode("utf-8", "surrogateescape").split("\0")[:-1] \
            if (keep / "record").exists() else []
        return result, argv, record
    return run


@pytest.mark.parametrize("sep", SEPARATORS, ids=list(SEPARATORS))
@pytest.mark.parametrize("lead", [":", "-", "!", "#", "@", "+"], ids=["colon", "dash", "bang", "hash", "at", "plus"])
def test_static_route_keeps_a_leading_special_character(
    tmp_path: Path, linter: Path, spy: object, lead: str, sep: str
) -> None:
    """A walker-blind name that starts with a selector character is handed over as ``./name`` and linted."""
    name = f"{lead}n{SEPARATORS[sep]}x.md"
    repo = build(tmp_path, None, {name: "# T\n"})
    result, argv, record = spy(repo)  # type: ignore[operator]
    assert result.returncode == 0, result.stderr
    assert linted_count(result) == 1, result.stderr
    assert "not linted" not in result.stderr, result.stderr
    statics = argv[argv.index("**/*.md") + 1:]
    assert len(statics) == 1 and statics[0].startswith("./" + lead), statics
    snap = {Path(path).name for path in record}
    assert snap == {name}, record  # the recorder saw exactly the staged identity, not a stripped twin


@pytest.mark.parametrize("name", [":c\n.md", ":ls\u2028.md", ":d\n/bad.md"])
def test_leading_colon_violation_is_reported_not_skipped(tmp_path: Path, linter: Path, name: str) -> None:
    """The colon-led static path is really linted: its violation is reported."""
    result = gate(build(tmp_path, None, {name: BAD}), linter)
    assert result.returncode != 0
    assert "MD018" in result.stderr, result.stderr


def test_plain_colon_name_is_enumerated_without_a_static_argument(tmp_path: Path, linter: Path, spy: object) -> None:
    """A colon-led name with no separator needs no static route: only ``**/*.md`` is passed."""
    result, argv, record = spy(build(tmp_path, None, {":plain.md": "# T\n"}))  # type: ignore[operator]
    assert result.returncode == 0, result.stderr
    assert argv[argv.index("**/*.md"):] == ["**/*.md"], argv
    assert [Path(path).name for path in record] == [":plain.md"], record


# --- The verification step, run on its own ----------------------------------------------------------

def verifier_source() -> str:
    """The embedded Python of the gate's final step (the second ``python3 -I -`` block)."""
    blocks = re.findall(r"<<'PY' \|\| exit 1\n(.*?)\nPY\n", GATE.read_text(encoding="utf-8"), re.DOTALL)
    assert len(blocks) == 2, "the gate is expected to embed exactly two Python programs"
    return blocks[1]


def verify(
    tmp_path: Path, staged: list[str], processed: list[str], lint_out: str,
    silent: bool = False, loaded: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run the verifier on fabricated records: ``processed`` are snapshot-relative unless absolute."""
    snap, work = tmp_path / "snap", tmp_path / "work"
    snap.mkdir(parents=True)
    work.mkdir(parents=True)
    (work / "staged.z").write_bytes(b"".join(name.encode() + b"\0" for name in staged))
    paths = [item if item.startswith("/") else f"{snap.resolve()}/{item}" for item in processed]
    (work / "linted.z").write_bytes(b"".join(path.encode() + b"\0" for path in paths))
    (work / "lint.out").write_text(lint_out, encoding="utf-8")
    if silent:
        (work / "no_progress").write_text("1", encoding="utf-8")
    if loaded:
        (work / "recorder.loaded").write_text("1", encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", "-", str(snap), str(work)], input=verifier_source(),
        capture_output=True, text=True, timeout=120, check=False,
    )


def test_verifier_accepts_a_consistent_run_and_names_the_skipped_path(tmp_path: Path) -> None:
    """Control: counts agree, one staged path was not processed and is reported."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md"], "Linting: 1 file(s)\n")
    assert result.returncode == 0, result.stderr
    assert "1 of 2 staged Markdown file(s) not linted" in result.stderr and "b.md" in result.stderr


def test_verifier_refuses_a_duplicate_processed_path(tmp_path: Path) -> None:
    """The same staged path recorded twice is refused."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md", "a.md"], "Linting: 2 file(s)\n")
    assert result.returncode != 0 and "more than once" in result.stderr, result.stderr


def test_verifier_refuses_a_processed_path_that_was_not_staged(tmp_path: Path) -> None:
    """A path inside the snapshot that is not in the staged set (a smuggled file) is refused."""
    result = verify(tmp_path, ["a.md"], ["a.md", "extra.md"], "Linting: 2 file(s)\n")
    assert result.returncode != 0 and "were not staged" in result.stderr, result.stderr


def test_verifier_refuses_a_path_outside_the_snapshot(tmp_path: Path) -> None:
    """A path outside the snapshot directory is refused even if its basename looks staged."""
    result = verify(tmp_path, ["a.md"], ["/elsewhere/a.md"], "Linting: 1 file(s)\n")
    assert result.returncode != 0 and "outside the staged snapshot" in result.stderr, result.stderr


def test_verifier_refuses_more_processed_files_than_the_count(tmp_path: Path) -> None:
    """The linter's own count can never be smaller than what the recorder saw."""
    result = verify(tmp_path, ["a.md", "b.md"], ["a.md", "b.md"], "Linting: 1 file(s)\n")
    assert result.returncode != 0 and "is inconsistent with" in result.stderr, result.stderr


@pytest.mark.parametrize(
    ("lint_out", "needle"),
    [("", "count line is missing"), ("Linting: many files\n", "count line is malformed"),
     ("Linting: 1 file(s)\nLinting: 1 file(s)\n", "count line is repeated")],
)
def test_verifier_progress_mode_needs_exactly_one_well_formed_count(
    tmp_path: Path, lint_out: str, needle: str
) -> None:
    """With progress expected, each defect in the count line has its own diagnostic."""
    result = verify(tmp_path, ["a.md"], ["a.md"], lint_out)
    assert result.returncode != 0 and needle in result.stderr, result.stderr


def test_verifier_silent_mode_decides_from_the_recorder(tmp_path: Path) -> None:
    """Silence requested: no count line is needed, but the recorder must have loaded."""
    assert verify(tmp_path / "ok", ["a.md"], ["a.md"], "", silent=True).returncode == 0
    zero = verify(tmp_path / "zero", ["a.md"], [], "", silent=True)
    assert zero.returncode == 0 and "1 of 1 staged Markdown file(s) not linted" in zero.stderr, zero.stderr
    never = verify(tmp_path / "never", ["a.md"], [], "", silent=True, loaded=False)
    assert never.returncode != 0 and "recorder never ran" in never.stderr, never.stderr


def test_verifier_silent_mode_still_detects_duplicate_unexpected_and_outside(tmp_path: Path) -> None:
    """Dropping the count line does not drop the path accounting."""
    dup = verify(tmp_path / "d", ["a.md"], ["a.md", "a.md"], "", silent=True)
    assert dup.returncode != 0 and "more than once" in dup.stderr, dup.stderr
    extra = verify(tmp_path / "e", ["a.md"], ["a.md", "z.md"], "", silent=True)
    assert extra.returncode != 0 and "were not staged" in extra.stderr, extra.stderr
    out = verify(tmp_path / "o", ["a.md"], ["/x/a.md"], "", silent=True)
    assert out.returncode != 0 and "outside the staged snapshot" in out.stderr, out.stderr


def test_verifier_silent_mode_validates_a_count_line_if_one_appears(tmp_path: Path) -> None:
    """If the linter prints progress anyway, the usual consistency rules still apply."""
    result = verify(tmp_path, ["a.md"], ["a.md"], "Linting: 9 file(s)\n", silent=True)
    assert result.returncode != 0 and "is inconsistent with" in result.stderr, result.stderr


def test_verifier_builds_the_processed_set_once(tmp_path: Path) -> None:
    """30 000 staged paths, one skipped: set-per-path rebuilding takes tens of seconds, once takes ms."""
    staged = [f"d{i % 50}/f{i}.md" for i in range(30000)]
    started = time.monotonic()
    result = verify(tmp_path, staged, staged[1:], f"Linting: {len(staged) - 1} file(s)\n")
    elapsed = time.monotonic() - started
    assert result.returncode == 0, result.stderr[-300:]
    assert elapsed < 6, f"verification took {elapsed:.1f}s for 30000 staged paths"

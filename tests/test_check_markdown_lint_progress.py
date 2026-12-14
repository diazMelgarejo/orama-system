"""check_markdown_lint.sh: progress handling and static-route paths against the real linter.

A staged ``noProgress`` option must not turn clean results into refusals (the recorder and the exit
code decide instead), and walker-blind names (line separators) are handed over as escaped static
globs, including a leading special character. Fixtures live in ``markdown_lint_testlib``.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from markdown_lint_testlib import BAD, build, gate, linted_count, linter

# The real-linter fixture is imported so pytest finds it here; referencing it keeps it "used".
REAL_LINTER_FIXTURE = linter

SILENT = '{"noProgress":true,"config":{"default":true}}\n'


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
    loaded_then_silent = 'printf 1 >"$ORAMA_MDLINT_LOADED"; exit 0'  # the recorder loaded, no count line
    result = gate(build(tmp_path / "r", None, {"a.md": "# A\n"}), silent_linter(tmp_path, loaded_then_silent))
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
        """Run the gate in REPO through the spy shim; return the result, the linter argv and the recorded paths."""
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

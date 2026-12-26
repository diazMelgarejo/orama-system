"""Reachability of the edit-then-test rules, pinned to real Bash behaviour.

Two kinds of test share one table of commands:

* hook decisions: `evaluate()` must report exactly the expected subset of the two rule ids
  `edit-then-test-unchained` (U: a failed edit can still reach the test) and
  `edit-then-test-unproven` (P: a successful edit reaches the test with no content check that
  ran on that path);
* Bash ground truth: a reviewed translation of each command runs in `/bin/bash` with fixed
  stand-ins (edit -> `false` or `true`, test -> a function that touches `reached`), so the
  expected ids are tied to what the shell actually does, not to the hook.

Every command is a literal written in this file; nothing is taken from review text.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from installer_testlib import BASH
from shell_gotchas_testlib import _ids, run_bash_control

U = "edit-then-test-unchained"
P = "edit-then-test-unproven"
E = "git apply missing.patch"
SED = "sed -i 's/old/new/' f.py"
PY_BODY = "\nopen('marker','w').close()\nEOF\npytest -q"
NONE: frozenset[str] = frozenset()
UP = frozenset({U, P})
PO = frozenset({P})

# Bash modes: "both" runs the failed-edit and the no-op-edit translation; "fail" only the first;
# "comment" asserts the shell reaches the test because nothing was attempted.
# (id, command, expected {U,P} subset, bash mode or None for hook-only)
ROWS: list[tuple[str, str, frozenset[str], str | None]] = [
    ("skipped-edit", f"false && {E}; pytest -q", NONE, "comment"),
    ("skipped-edit-continued", f"false &&\n {E}; pytest -q", NONE, "comment"),
    ("skipped-group-blank-lines", f"false &&\n\n\n {{ {E}; }}; pytest -q", NONE, "comment"),
    ("skipped-group-comments", f"true ||\n# comment\n\n# again\n {{ {E}; }}; pytest -q", NONE, "comment"),
    ("taken-edit-continued", f"true &&\n {E}; pytest -q", UP, "both"),
    ("taken-edit", f"true && {E}; pytest -q", UP, "both"),
    ("failed-group-or-edit", f"{{ false; }} || {E}; pytest -q", UP, "both"),
    ("true-or-skipped-edit", f"true || {E}; pytest -q", NONE, "comment"),
    ("failed-handler-outer-and", f"{E} || {{ false && exit 1; }} && exit 1; pytest -q", frozenset({U}), "both"),
    # finding 1: braces group that only echoes does not stop the shell
    ("brace-echo", f"{E} || {{ echo exit; }}; pytest -q", UP, "both"),
    ("brace-echo-quoted", f"{E} || {{ echo \"exit\"; }}; pytest -q", UP, "both"),
    ("brace-exit1", f"{E} || {{ exit 1; }}; pytest -q", PO, "both"),
    ("brace-echo-exit1", f"{E} || {{ echo x; exit 1; }}; pytest -q", PO, "both"),
    ("brace-echo-or-exit", f"{E} || {{ echo x || exit 1; }}; pytest -q", UP, "both"),
    ("or-exit0", f"{E} || exit 0; pytest -q", PO, "both"),
    ("or-exit1", f"{E} || exit 1; pytest -q", PO, "both"),
    ("or-echo", f"{E} || echo failed; pytest -q", UP, "both"),
    ("semicolon-exit0-unreachable", f"{E}; exit 0; pytest -q", NONE, "both"),
    ("func-return0", f"f() {{ {E} || return 0; pytest -q; }}; f", PO, "both"),
    # finding 3: a python heredoc whose header has an operator-looking argument is still an edit
    ("heredoc-squote-pipe", "python3 - 'a|b' <<'EOF'" + PY_BODY, UP, "both"),
    ("heredoc-dquote-pipe", "python3 - \"a|b\" <<'EOF'" + PY_BODY, UP, "both"),
    ("heredoc-escaped-pipe", "python3 - a\\|b <<'EOF'" + PY_BODY, UP, "both"),
    ("heredoc-squote-semicolon", "python3 - 'a;b' <<'EOF'" + PY_BODY, UP, "both"),
    ("heredoc-squote-andand", "python3 - 'a&&b' <<'EOF'" + PY_BODY, UP, "both"),
    ("heredoc-arg-after-marker", "python3 - <<'EOF' 'a|b'" + PY_BODY, UP, "both"),
    ("heredoc-cat-not-edit", "cat 'a|b' <<'EOF'" + PY_BODY, NONE, None),
    # finding 4: `false && set -e` does not enable errexit
    ("skipped-set-e", f"false && set -e; {E}; pytest -q", UP, "both"),
    ("taken-set-e", f"true && set -e; {E}; pytest -q", PO, "both"),
    ("skipped-set-plus-e", f"set -e; false && set +e; {E}; pytest -q", PO, "both"),
    ("taken-set-plus-e", f"set -e; true && set +e; {E}; pytest -q", UP, "both"),
    # finding 5: `#` starts a comment only at a word start
    ("comment-line", f"# ; {E}\npytest -q", NONE, "comment"),
    ("hash-inside-word", f"echo a#b; {E}; pytest -q", UP, "both"),
    ("hash-inside-quotes", f"echo \"# x\"; {E}; pytest -q", UP, "both"),
    ("hash-escaped", f"echo \\# x; {E}; pytest -q", UP, "both"),
    ("hash-count-param", f"echo $#; {E}; pytest -q", UP, "both"),
    # finding 6: pipefail state at the edit decides whether `| cat` hides the failure
    ("pipe-no-pipefail", f"{E} | cat && pytest -q", UP, "both"),
    ("pipe-pipefail-set", f"set -o pipefail; {E} | cat && pytest -q", PO, "both"),
    ("pipe-pipefail-unset", f"set +o pipefail; {E} | cat && pytest -q", UP, "both"),
    ("pipe-pipefail-set-then-unset", f"set -o pipefail; set +o pipefail; {E} | cat && pytest -q", UP, "both"),
    ("pipe-pipefail-skipped", f"false && set -o pipefail; {E} | cat && pytest -q", UP, "both"),
    ("pipe-errexit-only", f"set -e; {E} | cat; pytest -q", UP, "both"),
    # finding 7: a proof must compare against a different file, not an alias of the edit target
    ("proof-dot-alias", f"{SED} && cmp -s f.py ./f.py && pytest -q", PO, "proof"),
    ("proof-dot-alias-reversed", f"{SED} && cmp -s ./f.py f.py && pytest -q", PO, "proof"),
    ("proof-diff-dot-alias", f"{SED} && diff -q f.py ./f.py && pytest -q", PO, "proof"),
    ("proof-hardlink-alias", f"{SED} && cmp -s f.py hard.py && pytest -q", PO, "proof"),
    ("proof-symlink-alias", f"{SED} && cmp -s f.py link.py && pytest -q", PO, "proof"),
    ("proof-distinct-file", f"{SED} && cmp -s f.py g.py && pytest -q", NONE, "proof"),
    ("proof-diff-distinct-file", f"{SED} && diff --brief f.py g.py && pytest -q", NONE, "proof"),
    ("proof-missing-file", f"{SED} && cmp -s f.py missing.py && pytest -q", NONE, "proof"),
    # finding 8: the proof must run on every path that reaches the test
    ("skipped-grep-false-and", f"set -e; {SED}; false && grep -q new f.py; pytest -q", PO, "proof"),
    ("taken-grep-true-and", f"set -e; {SED}; true && grep -q new f.py; pytest -q", NONE, "proof"),
    ("skipped-grep-true-or", f"set -e; {SED}; true || grep -q new f.py; pytest -q", PO, "proof"),
    ("taken-grep-false-or", f"set -e; {SED}; false || grep -q new f.py; pytest -q", NONE, "proof"),
    ("unknown-guard-grep", f"set -e; {SED}; mycheck && grep -q new f.py; pytest -q", PO, "proof"),
    ("plain-grep-proof", f"set -e; {SED}; grep -q new f.py; pytest -q", NONE, "proof"),
    ("fully-chained-proof", f"set -e; {SED} && grep -q new f.py && pytest -q", NONE, "proof"),
    ("no-errexit-skipped-grep", f"{SED}; false && grep -q new f.py; pytest -q", UP, "fail"),
    ("edit-exit0-unreachable", f"{SED}; exit 0; pytest -q", NONE, "proof"),
    # follow-up on finding 4: a setter guarded by a command of unknown status may or may not run
    ("unknown-and-set-e", f"grep -q needle missing.txt && set -e; {E}; pytest -q", UP, "both"),
    ("unknown-or-set-plus-e", f"set -e; mycheck || set +e; {E}; pytest -q", UP, "both"),
    # follow-up on finding 8: several unknown guards can all fail on one path
    ("two-unknown-guards", f"set -e; {SED}; mycheck && grep -q new f.py; othercheck && grep -q new f.py; pytest -q",
     PO, "proof"),
    ("three-unknown-guards", f"set -e; {SED}; a1 && grep -q new f.py; a2 && grep -q new f.py; "
     f"a3 && grep -q new f.py; pytest -q", PO, "proof"),
    ("guarded-then-plain-proof", f"set -e; {SED}; mycheck && grep -q new f.py; grep -q new f.py; pytest -q",
     NONE, "proof"),
    # quoted command words are hidden from the ordinary mask, but a hidden word is not an empty slot
    ("opaque-top-level-or-edit", f"'false' || {E}; pytest -q", UP, "both"),
    ("literal-group-still-prunes", f"{{ true; }} || {E}; pytest -q", NONE, "comment"),
    ("opaque-group-then-true-prunes", f"{{ \"false\"; true; }} || {E}; pytest -q", NONE, "comment"),
    # an unknown command inside a failure handler can fail and skip the handler's exit
    ("brace-unknown-and-exit", f"{E} || {{ cleanup && exit 1; }}; pytest -q", UP, "both"),
]
IDS = [row[0] for row in ROWS]


def _stage(root: Path) -> None:
    """Create f.py (old text), g.py (distinct), a hard link and a symlink alias of f.py."""
    (root / "f.py").write_text("old\n", encoding="utf-8")
    (root / "g.py").write_text("new\n", encoding="utf-8")
    try:
        os.link(root / "f.py", root / "hard.py")
        os.symlink("f.py", root / "link.py")
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _bash_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select Bash for the hook's parser, as the edit-and-test tests do."""
    monkeypatch.setenv("CLAUDE_CODE_SHELL", BASH)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A scratch directory staged with the files the rows refer to."""
    _stage(tmp_path)
    return tmp_path


def _expand(command: str, root: Path) -> str:
    """Substitute the working directory's absolute alias path used by some rows."""
    return command.replace("ABS", str(root / "f.py"))


@pytest.mark.parametrize(("name", "command", "expected", "mode"), ROWS, ids=IDS)
def test_hook_reports_exact_edit_rules(name: str, command: str, expected: frozenset[str],
                                       mode: str | None, work: Path) -> None:
    """`evaluate()` reports exactly the expected subset of the unchained/unproven rule ids."""
    for alias in ("hard.py", "link.py"):
        if alias in command and not (work / alias).exists():
            pytest.skip(f"{alias} unavailable")
    got = _ids(_expand(command, work), str(work)) & {U, P}
    assert got == set(expected), name


# --- Bash ground truth -----------------------------------------------------------------------

_STUBS = ("pytest(){ touch reached; }\n",)


def _translate(command: str, edit_ok: bool) -> str:
    """Swap the edit for a stand-in (`true` leaves f.py untouched, `false` fails) and prepend the test stub."""
    stand_in = "true" if edit_ok else "false"
    body = command.replace(E, stand_in).replace(SED, stand_in).replace("python3 -", stand_in)
    return _STUBS[0] + body


def _reaches_test(script: str, tmp: Path) -> bool:
    """Run SCRIPT in Bash inside TMP and report whether the test stub ran."""
    _stage(tmp)
    for alias in ("hard.py", "link.py"):
        if alias in script and not (tmp / alias).exists():
            pytest.skip(f"{alias} unavailable")
    run_bash_control(script, tmp)
    return (tmp / "reached").exists()


needs_bash = pytest.mark.skipif(not (os.path.exists(BASH) and shutil.which("touch")),
                                reason="needs bash and touch")
BASH_ROWS = [row for row in ROWS if row[3] is not None]


@needs_bash
@pytest.mark.parametrize(("name", "command", "expected", "mode"), BASH_ROWS, ids=[r[0] for r in BASH_ROWS])
def test_bash_failed_edit_reaches_test_exactly_when_unchained(
        name: str, command: str, expected: frozenset[str], mode: str, tmp_path: Path) -> None:
    """With the edit failing, the test is reached in Bash exactly when U is expected."""
    if mode == "comment":
        assert _reaches_test(_translate(command, False), tmp_path), name
        return
    command = _expand(command, tmp_path)
    assert _reaches_test(_translate(command, False), tmp_path) is (U in expected), name


@needs_bash
@pytest.mark.parametrize(("name", "command", "expected", "mode"),
                         [r for r in BASH_ROWS if r[3] in {"both", "proof"}],
                         ids=[r[0] for r in BASH_ROWS if r[3] in {"both", "proof"}])
def test_bash_unchanged_file_reaches_test_exactly_when_unproven(
        name: str, command: str, expected: frozenset[str], mode: str, tmp_path: Path) -> None:
    """With the edit a no-op (f.py unchanged), the test is reached with no proof exactly when P is expected."""
    command = _expand(command, tmp_path)
    assert _reaches_test(_translate(command, True), tmp_path) is (P in expected), name


@needs_bash
def test_bash_control_unknown_guard_skips_the_proof_and_still_reaches_the_test(tmp_path: Path) -> None:
    """A failing unknown command before `&& grep` skips the grep, yet the next line runs under errexit."""
    script = _STUBS[0] + "set -e; true; mycheck(){ return 1; }; mycheck && grep -q new f.py; pytest -q"
    assert _reaches_test(script, tmp_path)


@needs_bash
def test_bash_control_skipped_set_e_leaves_errexit_off(tmp_path: Path) -> None:
    """`false && set -e` never runs `set -e`, so a failing command does not stop the shell."""
    skipped, taken = tmp_path / "skipped", tmp_path / "taken"
    skipped.mkdir()
    taken.mkdir()
    assert _reaches_test(_STUBS[0] + "false && set -e; false; pytest -q", skipped)
    assert not _reaches_test(_STUBS[0] + "true && set -e; false; pytest -q", taken)


# --- Quote-hidden commands inside a group guarding an edit ----------------------------------
# (name, group, Bash status of the group, exact): when `exact`, the hook must reach the edit after
# `GROUP ||` exactly when Bash does; otherwise the hook deliberately keeps both outcomes
# (a hidden command's status is unknown unless a later literal settles the group).
CONT, NL = "\\\n", "\n"
GROUPS: list[tuple[str, str, int, bool]] = [
    ("literal-true", "{ true; }", 0, True),
    ("single-quoted-false", "{ 'false'; }", 1, True),
    ("double-quoted-false", '{ "false"; }', 1, True),
    ("literal-then-single", "{ true; 'false'; }", 1, True),
    ("literal-then-double", '{ true; "false"; }', 1, True),
    ("opaque-then-true", "{ 'false'; true; }", 0, True),
    ("quoted-semicolon", "{ 'false;true'; }", 127, True),
    ("quoted-andand", '{ "true && true"; }', 127, True),
    ("continuation-before-quoted", "{ true; " + CONT + '"false"; }', 1, True),
    ("escaped-newline-in-quotes", '{ true; "fal' + CONT + 'se"; }', 1, True),
    ("comment-hides-quoted", '{ true; # "false"' + NL + "}", 0, True),
    ("opaque-true-conservative", "{ 'true'; }", 0, False),
]
GROUP_IDS = [g[0] for g in GROUPS]
WRITING = "python3 - <<'EOF'" + PY_BODY
# A heredoc header is read from its own physical line, so a quote opened on an earlier line (here the
# `"fal\\<newline>se"` split) is outside what the heredoc-writer detection supports: no finding either way.
UNSUPPORTED_HEREDOC = {"escaped-newline-in-quotes"}


@needs_bash
@pytest.mark.parametrize(("name", "group", "status", "exact"), GROUPS, ids=GROUP_IDS)
def test_bash_control_group_status(name: str, group: str, status: int, exact: bool, tmp_path: Path) -> None:
    """Bash reports the group's exit status and the marker, whether or not the hook can prove it."""
    done = run_bash_control(f"{group}{NL}rc=$?; echo group-status=$rc; exit $rc", tmp_path)
    assert (done.returncode, done.stdout) == (status, f"group-status={status}{NL}"), name


@pytest.mark.parametrize(("name", "group", "status", "exact"), GROUPS, ids=GROUP_IDS)
@pytest.mark.parametrize("edit", [E, WRITING], ids=["ordinary-edit", "writing-heredoc"])
def test_hook_group_gates_edit_by_its_status(name: str, group: str, status: int, exact: bool,
                                             edit: str) -> None:
    """Failure-flow (U) and content-proof (P) rules fire independently exactly when the `||` edit is reachable."""
    if edit == WRITING and name in UNSUPPORTED_HEREDOC:
        pytest.skip("heredoc header on a line that starts inside a quote is unsupported")
    suffix = "" if edit == WRITING else "; pytest -q"
    got = _ids(f"{group} || {edit}{suffix}", ".")
    reachable = status != 0 or not exact
    assert (U in got) is reachable, name
    assert (P in got) is reachable, name


@needs_bash
@pytest.mark.parametrize(("name", "group", "status", "exact"), [g for g in GROUPS if g[3]], ids=[g[0] for g in GROUPS if g[3]])
def test_bash_edit_after_group_runs_exactly_when_the_hook_reaches_it(
        name: str, group: str, status: int, exact: bool, tmp_path: Path) -> None:
    """The edit stand-in's marker exists exactly when the group failed, matching the hook's reachability."""
    done = run_bash_control(f"{group} || touch edit-ran{NL}echo end", tmp_path)
    assert (done.returncode, done.stdout, (tmp_path / "edit-ran").exists()) == (0, "end" + NL, status != 0), name

"""Edit-and-test shell-gotchas rules and their parser regressions."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from shell_gotchas_testlib import _ids, cwd, run_bash_control, sg

# --- edit-then-test: the code under test must be the edited code (2026-12-09) ---------------
# The incident: a python heredoc's own assert stopped an edit, but the command continued with
# `;`/newlines and ran the test against the unchanged file.

UNCHAINED = "edit-then-test-unchained"
UNPROVEN = "edit-then-test-unproven"
HEREDOC_EDIT = "python3 - <<'EOF'\nfrom pathlib import Path\nPath('f.py').write_text('x')\nEOF\n"


@pytest.mark.parametrize("command", [
    "sed -i '' 's/a/b/' f.py; python3 -m pytest -q",
    HEREDOC_EDIT + "python3 -m pytest -q tests",
    "perl -pi -e 's/a/b/' f.sh\nbash scripts/f_test.sh",
    "python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\ngrep -q x f.py; pytest",
])
def test_unchained_edit_then_test_is_denied(command: str, cwd: str) -> None:
    """A test that runs even when the preceding edit failed is blocked."""
    assert UNCHAINED in _ids(command, cwd)
    assert next(r for r in sg.RULES if r.id == UNCHAINED).level == "deny"


@pytest.mark.parametrize("command", [
    "sed -i '' 's/a/b/' f.py && grep -q b f.py && python3 -m pytest -q",
    "set -e\n" + HEREDOC_EDIT + "grep -q x f.py\npytest -q",
    "set -euo pipefail; sed -i '' 's/a/b/' f.py; git diff --quiet -- f.py && exit 1; pytest",
    "python3 - <<'EOF'\nprint(1)\nEOF\npytest -q",
    "pytest -q; sed -i '' 's/a/b/' f.py",
    "echo 'sed -i x f; pytest'",
])
def test_fail_fast_or_non_edit_commands_pass(command: str, cwd: str) -> None:
    """Fail-fast chains, read-only heredocs, tests before edits and quoted text are allowed."""
    assert UNCHAINED not in _ids(command, cwd)


def test_chained_edit_without_postcondition_warns(cwd: str) -> None:
    """A fail-fast edit followed directly by a test, with no proof the edit landed, warns."""
    ids = _ids("sed -i '' 's/a/b/' f.py && python3 -m pytest -q", cwd)
    assert UNPROVEN in ids and UNCHAINED not in ids
    assert next(r for r in sg.RULES if r.id == UNPROVEN).level == "warn"


def test_postcondition_between_edit_and_test_silences_the_warning(cwd: str) -> None:
    """A check that fails when the edit is absent, chained with `&&`, counts as proof."""
    for proof in ("grep -q b f.py", "cmp -s f.py g.py"):
        assert UNPROVEN not in _ids(f"sed -i '' 's/a/b/' f.py && {proof} && pytest -q", cwd), proof


@pytest.mark.parametrize("command", [
    "sed -i '' 's/a/b/' f.py && git diff --stat -- f.py && pytest -q",  # succeeds when nothing changed
    "set -e; sed -i '' 's/a/b/' f.py && cmp -s f.py g.py || true; pytest -q",  # the failure is discarded
    "sed -i '' 's/a/b/' f.py && grep -q b f.py || true && pytest -q",
])
def test_non_proofs_still_warn(command: str, cwd: str) -> None:
    """`git diff --stat` and a proof whose failure is swallowed do not show the edit landed."""
    assert UNPROVEN in _ids(command, cwd)


# --- review round 3 ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    "python3 - <<'EOF'\nprint(1 > 0)\nEOF\npytest -q",
    "python3 - <<'EOF'\nx = 2 >3\nEOF\npytest -q",
    "node - <<'EOF'\nconsole.log(1 > 0)\nEOF\npytest -q",
])
def test_comparison_in_a_code_heredoc_is_not_an_edit(command: str, cwd: str) -> None:
    """A `>` inside python/node heredoc code is a comparison, not a shell redirect."""
    assert not ({UNCHAINED, UNPROVEN} & _ids(command, cwd))


@pytest.mark.parametrize("command", [
    "python3 - <<'EOF'\nfrom pathlib import Path\nPath('f').write_text('x')\nEOF\npytest -q",
    "python3 - <<'EOF'\nwith open('f', 'w') as h:\n    h.write('x')\nEOF\npytest -q",
    "bash <<'EOF'\necho x > f.txt\nEOF\npytest -q",
])
def test_real_writes_in_heredoc_bodies_still_count(command: str, cwd: str) -> None:
    """Python writes and shell redirects in a shell heredoc stay edits."""
    assert UNCHAINED in _ids(command, cwd)


@pytest.mark.parametrize("command", [
    "cat > f.py <<'EOF'\nx = 1\nEOF\npytest -q",
    "tee f.py <<'EOF'\nx = 1\nEOF\npytest -q",
    "cat <<'EOF' > f.py\nx = 1\nEOF\npytest -q",
    "cat >> f.py <<EOF\nx = 1\nEOF\npytest -q",
])
def test_cat_and_tee_heredoc_writers_count_as_edits(command: str, cwd: str) -> None:
    """The command header before `<<` decides whether a plain-text body is written to a file."""
    assert UNCHAINED in _ids(command, cwd)


def test_cat_to_stdout_heredoc_is_not_an_edit(cwd: str) -> None:
    """`cat <<EOF` without a file target prints; it is not an edit."""
    assert UNCHAINED not in _ids("cat <<'EOF'\nx > y\nEOF\npytest -q", cwd)


@pytest.mark.parametrize(("command", "denied"), [
    ("set -e; set +e; sed -i '' 's/a/b/' f.py; pytest -q", True),
    ("set -e; set +o errexit; sed -i '' 's/a/b/' f.py; pytest -q", True),
    ("set -o errexit; set +e; sed -i '' 's/a/b/' f.py; pytest -q", True),
    ("set -e; set +e; set -e; sed -i '' 's/a/b/' f.py; pytest -q", False),
    ("set -e; sed -i '' 's/a/b/' f.py; pytest -q", False),
    ("set -eu; sed -i '' 's/a/b/' f.py; pytest -q", False),
    ("set -o errexit; sed -i '' 's/a/b/' f.py; pytest -q", False),
    ("set -u; sed -i '' 's/a/b/' f.py; pytest -q", True),
    ("set -e; set +eu; sed -i '' 's/a/b/' f.py; pytest -q", True),
])
def test_effective_errexit_at_the_edit(command: str, denied: bool, cwd: str) -> None:
    """Only the errexit state in force at the edit protects the test."""
    assert (UNCHAINED in _ids(command, cwd)) is denied


@pytest.mark.parametrize(("command", "denied"), [
    ("sed -i '' 's/a/b/' f.py || exit 1; pytest -q", False),
    ("f() { sed -i '' 's/a/b/' f.py || return 1; pytest -q; }; f", False),
    ("sed -i '' 's/a/b/' f.py || { echo x; exit 1; }; pytest -q", False),
    ("sed -i '' 's/a/b/' f.py || exit 0; pytest -q", False),  # `exit 0` still leaves the shell (bash: test never runs)
    ("sed -i '' 's/a/b/' f.py || echo failed; pytest -q", True),
    ("sed -i '' 's/a/b/' f.py; pytest -q", True),
    ("sed -i '' 's/a/b/' f.py || { echo x; }; pytest -q", True),
    ("sed -i '' 's/a/b/' f.py; test $? -eq 0 || exit 1; pytest -q", False),
])
def test_explicit_failure_exits_make_the_test_unreachable(command: str, denied: bool, cwd: str) -> None:
    """`|| exit 1` and friends stop the shell; other handlers do not."""
    assert (UNCHAINED in _ids(command, cwd)) is denied


def test_errexit_does_not_cover_and_or_lists(cwd: str) -> None:
    """Bash exempts non-final commands of `&&`/`||` lists from errexit."""
    discarded = "set -e; sed -i '' 's/a/b/' f.py && cmp -s f.py g.py || true; pytest -q"
    assert UNCHAINED in _ids(discarded, cwd)
    assert UNPROVEN in _ids(discarded, cwd)
    assert UNCHAINED in _ids("set -e; git apply missing.patch || pytest -q", cwd)
    assert UNCHAINED not in _ids("set -e; git apply missing.patch && pytest -q", cwd)


def test_registry_text_qualifies_errexit_and_names_a_real_proof() -> None:
    """The hints must qualify `set -e` and must not offer `git diff --stat` as proof."""
    rules = {r.id: r for r in sg.RULES}
    unchained, unproven = rules[UNCHAINED], rules[UNPROVEN]
    assert "non-final" in unchained.hint and "&&" in unchained.hint
    assert "grep -q" in unproven.hint
    assert "git diff --stat" in unproven.hint and "nothing changed" in unproven.hint


def test_unchained_hint_explains_a_guarded_setter_or_handler_exit() -> None:
    """A block on `cd repo && set -e; ...` or `|| { cleanup && exit 1; }` must say why and how to fix it."""
    hint = {r.id: r for r in sg.RULES}[UNCHAINED].hint
    assert "`cd repo && set -e`" in hint and "put `set -e` first" in hint
    assert "`; exit 1`" in hint


# --- round 4 (WP-5): content-verifying proofs, interpreter-aware heredocs, ordered status ------

EDIT = "sed -i '' 's/old/new/' f.py"


@pytest.mark.parametrize("proof", [
    "test -s f.py", "[ -s f.py ]", "[[ -s f.py ]]", "test -f f.py", "wc -c < f.py", "stat -f %z f.py",
    "git diff --quiet -- f.py", "git diff --exit-code -- f.py",
])
def test_size_or_existence_forms_never_prove_the_replacement_landed(proof: str, cwd: str) -> None:
    """Negative control: a non-empty file says nothing about whether the new text is in it."""
    assert UNPROVEN in _ids(f"{EDIT} && {proof} && pytest -q", cwd), proof
    assert UNCHAINED not in _ids(f"{EDIT} && {proof} && pytest -q", cwd)


@pytest.mark.parametrize("proof", [
    "grep -q new f.py", "grep -Fq new f.py", "grep -q -- new f.py", "grep -qE 'new|newer' f.py",
    "cmp -s f.py expected.py", "diff -q f.py expected.py",
])
def test_content_checks_with_a_meaningful_operand_prove_it(proof: str, cwd: str) -> None:
    """Positive control: new text present, or the file equals the expected one."""
    assert UNPROVEN not in _ids(f"{EDIT} && {proof} && pytest -q", cwd), proof


@pytest.mark.parametrize("proof", [
    "grep -q . f.py", "grep -q '' f.py", "grep -q '.*' f.py", "grep -q new", "grep -q new < f.py",
    "grep -vq new f.py", "grep -q new f.py | cat", "cmp -s f.py", "! cmp -s f.py expected.py",
    "grep -q old f.py",  # wrong polarity: the old text still being there is the failure, not the proof
    "! grep -q new f.py",  # `!` hides grep exit 2 on a missing file
    "! grep -q old f.py",  # same: absence via `! grep` is not a distinguishing proof
    "grep -q -f patterns.txt f.py",  # pattern-file semantics are not established here
    "grep -qf patterns.txt f.py",
    "grep -q --file=patterns.txt f.py",
    "grep -q --file patterns.txt f.py",
    "grep -q -e new -f patterns.txt f.py",
    "! grep -q old missing.py",  # a negated grep on a missing file exits 2 and `!` turns it into success
])
def test_empty_operand_missing_file_or_wrong_polarity_is_advisory(proof: str, cwd: str) -> None:
    """A check with a vacuous pattern, no file, or the wrong polarity warns (never denies)."""
    ids = _ids(f"{EDIT} && {proof} && pytest -q", cwd)
    assert UNPROVEN in ids and UNCHAINED not in ids, proof


@pytest.mark.parametrize("command", [
    "cat <<'EOF'\nfrom pathlib import Path\nPath('f.py').write_text('x')\nEOF\npytest -q",
    "cat <<'EOF'\nUse python3 and open('f', 'w') to write\nEOF\npytest -q",
    "cat <<'EOF'\nsed -i s/a/b/ f.py\nEOF\npytest -q",
    "echo done <<'EOF'\nPath('f').write_text('x')\nEOF\npytest -q",
    "grep -c x <<'EOF'\nos.replace('a', 'b')\nEOF\npytest -q",
])
def test_data_heredoc_that_mentions_code_is_not_an_edit(command: str, cwd: str) -> None:
    """Negative control: the consuming command decides; `cat` and `grep` read data, not code."""
    assert not ({UNCHAINED, UNPROVEN} & _ids(command, cwd)), command


@pytest.mark.parametrize("command", [
    "python3.12 <<'EOF'\nopen('f', 'w').write('x')\nEOF\npytest -q",
    "sudo python3 - <<'EOF'\nopen('f', 'w').write('x')\nEOF\npytest -q",
    "node <<'EOF'\nrequire('fs').writeFileSync('f', 'x')\nEOF\npytest -q",
    "ruby <<'EOF'\nFile.write('f', 'x')\nEOF\npytest -q",
    "perl <<'EOF'\nopen(my $h, '>', 'f'); print $h 'x';\nEOF\npytest -q",
    "sh <<'EOF'\necho x > f\nEOF\npytest -q",
    "cat <<'EOF' | python3 -\nopen('f', 'w').write('x')\nEOF\npytest -q",
    "cat <<'EOF' | bash\necho x > f\nEOF\npytest -q",
])
def test_interpreter_consumed_heredoc_writes_still_count(command: str, cwd: str) -> None:
    """Positive control: the same bodies fed to a real interpreter are edits."""
    assert UNCHAINED in _ids(command, cwd), command


@pytest.mark.parametrize(("command", "unproven"), [
    ("set -e\nsed -i f.py && true\nset +e\ngrep -q b f.py\npytest -q", True),
    ("set -e\nsed -i f.py && true\nset +o errexit\ngrep -q b f.py\npytest -q", True),
    ("set -e\nsed -i f.py && true\nset +e\nset -e\ngrep -q b f.py\npytest -q", False),
    ("sed -i f.py && true\nset -e\ngrep -q b f.py\npytest -q", False),
    ("sed -i f.py && true\nset -o errexit\ngrep -q b f.py\npytest -q", False),
    ("sed -i f.py && true\ngrep -q b f.py\npytest -q", True),
])
def test_errexit_changes_between_edit_and_proof_apply_in_order(command: str, unproven: bool, cwd: str) -> None:
    """The proof protects the test only under the errexit state in force when it runs."""
    assert (UNPROVEN in _ids(command, cwd)) is unproven, command


@pytest.mark.parametrize("command", [
    "sed -i f.py; echo $?; pytest -q",
    "sed -i f.py; echo \"status: $?\"; pytest -q",
    "sed -i f.py; printf '%s\\n' $?; pytest -q",
    "sed -i f.py; if [ $? -ne 0 ]; then echo failed; fi; pytest -q",
    "sed -i f.py; echo $?; test $? -eq 0 || exit 1; pytest -q",  # `$?` is echo's status here
    "sed -i f.py; [ $? -eq 0 ] && echo ok; pytest -q",
])
def test_observing_the_status_does_not_stop_the_test(command: str, cwd: str) -> None:
    """Negative control: printing or branching without a failure exit still runs the test."""
    assert UNCHAINED in _ids(command, cwd), command


@pytest.mark.parametrize("command", [
    "sed -i f.py; if [ $? -ne 0 ]; then exit 1; fi; pytest -q",
    "sed -i f.py; if [ $? -ne 0 ]; then exit 0; fi; pytest -q",
    "f() { sed -i f.py; if [ $? -ne 0 ]; then return 0; fi; pytest -q; }",
    "if ! sed -i f.py; then exit 0; fi; pytest -q",
    "sed -i f.py\nif [ $? -ne 0 ]; then\n  exit 1\nfi\npytest -q",
    "f() { sed -i f.py; if [[ $? -ne 0 ]]; then return 1; fi; pytest -q; }",
    "sed -i f.py; [ $? -ne 0 ] && exit 1; pytest -q",
    "sed -i f.py; [ $? -eq 0 ] || exit 1; pytest -q",
    "sed -i f.py; test $? -eq 0 || exit 1; pytest -q",
    "if ! sed -i f.py; then exit 1; fi; pytest -q",
    "f() {\n  if ! sed -i f.py; then return 2; fi\n  pytest -q\n}",
])
def test_demonstrated_failure_exit_on_the_status_branch_counts(command: str, cwd: str) -> None:
    """Positive control: any exit/return on the failing branch makes the test unreachable."""
    assert UNCHAINED not in _ids(command, cwd), command


def test_guarded_proof_with_if_not_exit_is_a_proof(cwd: str) -> None:
    """`if ! grep -q new f; then exit 1; fi` between edit and test proves the edit landed."""
    guarded = "set -e\n" + EDIT + "\nif ! grep -q new f.py; then exit 1; fi\npytest -q"
    assert not ({UNCHAINED, UNPROVEN} & _ids(guarded, cwd))
    echoed = "set -e\n" + EDIT + "\nif ! grep -q new f.py; then echo missing; fi\npytest -q"
    assert UNPROVEN in _ids(echoed, cwd)


@pytest.mark.parametrize("command", [
    "env -u UNUSED python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "sudo -u root python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "nice -n 5 python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "timeout -s KILL 5 python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "timeout --signal=KILL -k 2 5 python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "timeout 5 python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
])
def test_wrapper_option_operands_do_not_hide_the_interpreter(command: str, cwd: str) -> None:
    """`env -u NAME` / `sudo -u user` operands are skipped so the heredoc stays a code write."""
    assert UNCHAINED in _ids(command, cwd), command


@pytest.mark.parametrize("command", [
    "env -u python3 cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
    "timeout -s KILL 5 cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
    "nice -n 5 cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
])
def test_wrapper_operands_are_not_mistaken_for_the_interpreter_either_way(command: str, cwd: str) -> None:
    """Negative control: the real command (cat) is what is classified, not an operand named python3."""
    assert UNCHAINED not in _ids(command, cwd), command


def test_registry_text_says_size_checks_and_status_printing_are_not_proof() -> None:
    """The hints state the new rules so the generated SKILL.md table teaches them."""
    rules = {r.id: r for r in sg.RULES}
    assert "test -s" in rules[UNPROVEN].hint and "! grep" in rules[UNPROVEN].hint
    assert "$?" in rules[UNCHAINED].hint


TOP_LEVEL_RETURN = [
    "git apply missing.patch; if [ $? -ne 0 ]; then return 0; fi; pytest -q",
    "sed -i f.py; if [[ $? -ne 0 ]]; then return 1; fi; pytest -q",
    "if ! sed -i f.py; then return 2; fi\npytest -q",
    "sed -i '' 's/a/b/' f.py || return 1; pytest -q",
    "sed -i '' 's/a/b/' f.py || { echo x; return 1; }; pytest -q",
    # the edit is in a function but the test is not: `return` leaves only the function
    "f() { sed -i '' 's/a/b/' f.py || return 1; }; f; pytest -q",
    # unknown context (an unterminated brace) is not proof of a function body
    "f() { sed -i '' 's/a/b/' f.py || return 1; pytest -q",
]


@pytest.mark.parametrize("command", TOP_LEVEL_RETURN)
def test_top_level_return_does_not_terminate(command: str, cwd: str) -> None:
    """Negative control: Bash reports an invalid `return` and keeps going, so the test still runs."""
    assert UNCHAINED in _ids("#!/bin/bash\n" + command, cwd), command


@pytest.mark.parametrize("command", [
    "f() { sed -i '' 's/a/b/' f.py || return 1; pytest -q; }; f",
    "function f { sed -i f.py || { echo x; return 1; }; pytest -q; }",
    "f () {\n  sed -i f.py; if [ $? -ne 0 ]; then return 1; fi\n  pytest -q\n}",
    "run_tests() { if ! sed -i f.py; then return 2; fi; pytest -q; }; run_tests",
    "sed -i '' 's/a/b/' f.py || exit 1; pytest -q",  # `exit` is always valid
])
def test_return_in_the_same_function_terminates(command: str, cwd: str) -> None:
    """Positive control: inside the function that holds both edit and test, `return` stops the test."""
    assert UNCHAINED not in _ids(command, cwd), command


def test_top_level_return_guard_is_not_a_proof_either(cwd: str) -> None:
    """The unproven-edit warning also treats a top-level `return` guard as no guard at all."""
    command = "set -e\n" + EDIT + "\nif ! grep -q new f.py; then return 1; fi\npytest -q"
    assert UNPROVEN in _ids("#!/bin/bash\n" + command, cwd)
    scoped = "f() {\nset -e\n" + EDIT + "\nif ! grep -q new f.py; then return 1; fi\npytest -q\n}"
    assert UNPROVEN not in _ids(scoped, cwd)


@pytest.mark.parametrize("command", [
    "env -S python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "env -S 'python3 -' <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "env --split-string='python3 -' <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "env --split-string 'FOO=1 python3 -' <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "env -Spython3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
    "env -u UNUSED -S python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
])
def test_env_split_string_supplies_the_interpreter(command: str, cwd: str) -> None:
    """`env -S` carries the command: the interpreter inside it must be classified, not skipped."""
    assert UNCHAINED in _ids(command, cwd), command


@pytest.mark.parametrize("command", [
    "env -S cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
    "env -S 'FOO=1 cat' <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
    "env --split-string=cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
])
def test_env_split_string_command_is_not_assumed_to_be_code(command: str, cwd: str) -> None:
    """Negative control: `env -S cat` reads the body as data, so no write is inferred."""
    assert UNCHAINED not in _ids(command, cwd), command


@pytest.mark.parametrize(("stage", "program"), [
    ("env -S python3 -", "python3"),
    ("env -S 'python3 -'", "python3"),
    ("env --split-string='nice -n 5 python3 -'", "python3"),
    ("env -u UNUSED python3", "python3"),
    ("env -S 'FOO=1 cat'", "cat"),
])
def test_command_argv_expands_env_split_string(stage: str, program: str) -> None:
    """The argv parser expands an env -S split string to find the real program."""
    assert sg._edits._command_argv(stage)[0] == program


@pytest.mark.parametrize(("interpreter", "edits"), [
    ('env -S \'python3 -c "print(1)"\'', False),
    ("python3 -m example", False),
    ("python3 script.py", False),
    ("python3 -I -W ignore -", True),
    ("python3 -c 'print(1)' -", False),
    ("python3 -- -", True),
])
def test_only_executable_stdin_is_checked(interpreter: str, edits: bool, cwd: str) -> None:
    """Only an interpreter that executes stdin should classify writes in the supplied body."""
    command = f"{interpreter} <<'EOF'\nopen('f', 'w').write('x')\nEOF\npytest -q"
    assert (UNCHAINED in _ids(command, cwd)) is edits


@pytest.mark.parametrize(("interpreter", "edits"), [
    ("bash -e", True),
    ("bash -s -- arg", True),
    ("bash -es arg", True),
    ("bash -o errexit", True),
    ("bash -c 'true'", False),
    ("bash -ec 'true'", False),
    ("bash script.sh", False),
    ("bash -- script.sh", False),
])
def test_shell_heredoc_execution_modes(interpreter: str, edits: bool, cwd: str) -> None:
    """Shell flags distinguish stdin programs from command strings and script files."""
    command = f"{interpreter} <<'EOF'\nprintf x > f\nEOF\npytest -q"
    assert (UNCHAINED in _ids(command, cwd)) is edits


@pytest.mark.parametrize(("interpreter", "body", "edits"), [
    ("python3 -", """print("open('f', 'w')")""", False),
    ("python3 -", """# Path('f').write_text('x')\nprint("x")""", False),
    ("python3 -", """open("f", mode="wb+")""", True),
    ("python3 -", """open("f", mode="rb")""", False),
    ("node -", """console.log("writeFileSync('f','x')"); /* writeFileSync('f','x') */""", False),
    ("ruby -", """puts "File.write('f','x')" # File.write('f','x')""", False),
    ("perl -", """print "open(my $h, '>', 'f')";""", False),
])
def test_heredoc_write_syntax_is_executable(interpreter: str, body: str, edits: bool, cwd: str) -> None:
    """Printed and commented calls are data, while a write-mode call is an edit."""
    assert (UNCHAINED in _ids(f"{interpreter} <<'EOF'\n{body}\nEOF\npytest -q", cwd)) is edits


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_nested_return_stops_only_the_innermost_owner(shell: str, cwd: str) -> None:
    """Returning from inner still allows outer to reach pytest, in either shell."""
    prefix = f"#!/bin/{shell}\n"
    assert UNCHAINED in _ids(prefix + "outer() { inner() { git apply x || return 1; }; inner; pytest; }; outer", cwd)
    assert UNCHAINED not in _ids(prefix + "outer() { inner() { git apply x || return 1; pytest; }; inner; }; outer", cwd)


@pytest.mark.parametrize(("shell", "denied"), [("zsh", False), ("bash", True)])
def test_configured_shell_sets_top_level_return_semantics(
    shell: str, denied: bool, cwd: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit interpreter takes precedence over the agent's configured shell."""
    command = "git apply missing.patch || return 1; pytest -q"
    monkeypatch.setenv("CLAUDE_CODE_SHELL", f"/bin/{shell}")
    assert (UNCHAINED in _ids(command, cwd)) is denied
    assert UNCHAINED in _ids("#!/bin/bash\n" + command, cwd)
    assert UNCHAINED not in _ids("#!/bin/zsh\n" + command, cwd)


# CodeRabbit review 6310921688 on cdfc7ccd: four heredoc writes the literal masking or the
# argument parser stopped seeing, and a grep proof that never looked at the replacement.
@pytest.mark.parametrize(("body", "edits"), [
    ("const x = `${require('fs').writeFileSync('f','x')}`;", True),
    ("const x = `a ${fn({k: 1})} ${require('fs').writeFileSync('f','x')} b`;", True),
    ("const x = `require('fs').writeFileSync('f','x')`;", False),
    ("const x = `${'writeFileSync(1)'}`;", False),
    ("const x = `${'}' + require('fs').writeFileSync('f','x')}`;", True),
    ("const x = `${/* } */ require('fs').writeFileSync('f','x')}`;", True),
])
def test_node_template_interpolation_is_code_and_template_text_is_not(body: str, edits: bool, cwd: str) -> None:
    """Only the ${...} expressions inside a template literal run; the surrounding text is data."""
    assert (UNCHAINED in _ids(f"node - <<'EOF'\n{body}\nEOF\npytest -q", cwd)) is edits, body


@pytest.mark.parametrize(("interpreter", "edits"), [
    ("node --require fs -", True),
    ("node -r fs -", True),
    ("node --require=fs -", True),
    ("node --import ./loader.mjs -", True),
    ("node --require fs script.js", False),
    ("node -r fs script.js", False),
])
def test_node_option_operands_are_not_the_script(interpreter: str, edits: bool, cwd: str) -> None:
    """`--require fs` consumes `fs`, so a following `-` still selects stdin as the program."""
    command = f"{interpreter} <<'EOF'\nrequire('fs').writeFileSync('f','x');\nEOF\npytest -q"
    assert (UNCHAINED in _ids(command, cwd)) is edits, interpreter


@pytest.mark.parametrize(("header", "edits"), [
    ("python3 <<'EOF' > /dev/null", True),
    ("python3 <<'EOF' >/dev/null 2>&1", True),
    ("python3 - <<'EOF' 2>err.log", True),
    ("python3 <<'EOF' < /dev/null", False),
    ("python3 < /dev/null <<'EOF'", True),
    ("python3 '>script.py' <<'EOF'", False),
    ("python3 >script.py <<'EOF'", True),
    ("python3 script.py <<'EOF' > /dev/null", False),
    ("python3 -c 'print(1)' <<'EOF' > /dev/null", False),
])
def test_shell_redirections_are_not_interpreter_arguments(header: str, edits: bool, cwd: str) -> None:
    """A redirection on the heredoc line belongs to the shell; it does not name a script."""
    command = f"{header}\nopen('f', 'w').write('x')\nEOF\npytest -q"
    assert (UNCHAINED in _ids(command, cwd)) is edits, header


@pytest.mark.parametrize(("redirects", "executes"), [
    ("<&0", True),
    ("0<&0", True),
    ("0<& 0", True),
    ("0>&0", True),
    ("< /dev/null 0<&0", False),
    ("<&-", False),
    ("0>&1", False),
])
def test_stdin_duplication_matches_bash(redirects: str, executes: bool, cwd: str, tmp_path) -> None:
    """Bash applies redirects in order, including self-duplication of the current stdin."""
    header = f"python3 <<'EOF' {redirects}"
    script = f"{header}\nopen('marker', 'w').write('x')\nEOF\n"
    # Windows reports NUL (`< /dev/null`) as a terminal, so a bare `python3` opens a REPL that never exits.
    # There, run stdin explicitly: the same "does the heredoc reach python" question, without the REPL.
    repl_guard = "python3() { command python3 -c 'import sys; exec(sys.stdin.read())'; }\n" if os.name == "nt" else ""
    run_bash_control(repl_guard + script, tmp_path)
    assert (tmp_path / "marker").exists() is executes
    assert (UNCHAINED in _ids(script + "pytest -q", cwd)) is executes


@pytest.mark.parametrize(("body", "edits"), [
    ("from pathlib import Path\nPath('f').open('w').write('x')", True),
    ("from pathlib import Path\nPath('f').open(mode='a').write('x')", True),
    ("from pathlib import Path\nwith Path('f').open('wb') as h:\n    h.write(b'x')", True),
    ("import io\nio.open('f', 'w').write('x')", True),
    ("import io as stream\nstream.open('f', 'w').write('x')", True),
    ("import io as stream\nstream.open('w', 'r').read()", False),
    ("from pathlib import Path\nPath('f').open().read()", False),
    ("from pathlib import Path\nPath('f').open('r').read()", False),
    ("import io\nio.open('w', 'r').read()", False),
])
def test_writable_attribute_open_calls_are_writes(body: str, edits: bool, cwd: str) -> None:
    """`Path.open` takes the mode first; `io.open` and friends take it second, like built-in open."""
    assert (UNCHAINED in _ids(f"python3 <<'EOF'\n{body}\nEOF\npytest -q", cwd)) is edits, body


@pytest.mark.parametrize("proof", [
    "grep -q unrelated f.py",
    "grep -Fq other f.py",
    "grep -q -e unrelated f.py",
])
def test_grep_for_text_unrelated_to_the_replacement_is_not_proof(proof: str, cwd: str) -> None:
    """`s/old/new/` then `grep unrelated` succeeds whether or not the edit landed."""
    ids = _ids(f"{EDIT} && {proof} && pytest -q", cwd)
    assert UNPROVEN in ids and UNCHAINED not in ids, proof


@pytest.mark.parametrize("proof", [
    "grep -q 'x = new' f.py",
    "grep -qi NEW f.py",
])
def test_grep_for_the_replacement_in_context_still_proves_it(proof: str, cwd: str) -> None:
    """Positive control: a pattern that contains or matches the replacement is related evidence."""
    assert UNPROVEN not in _ids(f"{EDIT} && {proof} && pytest -q", cwd), proof


def test_substitution_with_backreferences_keeps_the_existing_proof_rule(cwd: str) -> None:
    """When the replacement uses & or \\1 its final text is unknown, so any non-old grep still counts."""
    assert UNPROVEN not in _ids("sed -i '' 's/old\\(x\\)/new\\1/' f.py && grep -q newx f.py && pytest -q", cwd)


@pytest.mark.parametrize(("prefix", "runs"), [
    ("{ true; } ||", False),
    ("{ true; }||", False),
    ("{ false; } ||", True),
    ("true ||", False),
    ("false && { true; true; } ||", True),
    ("{ false || true; } ||", False),
    ("{ true && false; } ||", True),
    ("{ true; \\\n true; } ||", False),
])
def test_brace_group_reachability_matches_bash(prefix: str, runs: bool, cwd: str) -> None:
    """Treat a brace group as one gated command, including its internal list."""
    marker = "touch marker"
    run_bash_control(f"{prefix} {marker}", cwd)
    assert (Path(cwd) / "marker").exists() is runs
    edit = "sed -i 's/a/b/' f.py"
    assert (UNCHAINED in _ids(f"{prefix} {edit}; pytest", cwd)) is runs
    assert (UNPROVEN in _ids(f"{prefix} {edit} && pytest", cwd)) is runs


@pytest.mark.parametrize(("prefix", "runs"), [
    ("{ command true; } ||", False),
    ("{ { true; }; } ||", False),
    ("{ true | false; } ||", True),
])
def test_uncertain_group_status_remains_reachable(prefix: str, runs: bool, cwd: str) -> None:
    """Unknown commands and unsupported group syntax retain both outcomes."""
    run_bash_control(f"{prefix} touch marker", cwd)
    assert (Path(cwd) / "marker").exists() is runs
    edit = "sed -i 's/a/b/' f.py"
    assert UNCHAINED in _ids(f"{prefix} {edit}; pytest", cwd)
    assert UNPROVEN in _ids(f"{prefix} {edit} && pytest", cwd)

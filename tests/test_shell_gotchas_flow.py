"""Edit-then-test control flow: exit words, heredoc splitting, comments, options, pipelines, proofs (CodeRabbit 6314614004).

Each row is (command, expected rule ids, whether bash can check the reachability claim). U is
edit-then-test-unchained (the test runs although the edit failed), P is edit-then-test-unproven (no check
that the edit landed runs on every path that reaches the test). Rows marked True are also run in real bash
with the edit failing: the test is reached exactly when U is expected.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from shell_gotchas_testlib import _ids, sg

U, P = "edit-then-test-unchained", "edit-then-test-unproven"
NONE, UP = frozenset(), frozenset({U, P})
ONLY_U, ONLY_P = frozenset({U}), frozenset({P})
ROWS = [
    ('git apply missing.patch || { echo exit; }; pytest -q', UP, True),
    ('git apply missing.patch || { echo "exit"; }; pytest -q', UP, True),
    ('git apply missing.patch || { exit 1; }; pytest -q', ONLY_P, True),
    ('git apply missing.patch || { echo x; exit 1; }; pytest -q', ONLY_P, True),
    ('git apply missing.patch || { echo x && exit 1; }; pytest -q', ONLY_P, True),
    ('git apply missing.patch || { echo x || exit 1; }; pytest -q', UP, True),
    ('git apply missing.patch || { echo x; } && exit 1; pytest -q', NONE, False),
    ('git apply missing.patch || exit 0; pytest -q', ONLY_P, True),
    ('git apply missing.patch || exit 1; pytest -q', ONLY_P, True),
    ('git apply missing.patch; exit 0; pytest -q', NONE, True),
    ('git apply missing.patch && exit 0; pytest -q', ONLY_U, True),
    ('f() { git apply missing.patch || return 0; pytest -q; }; f', ONLY_P, True),
    ('git apply missing.patch || return 0; pytest -q', UP, True),
    ('git apply missing.patch || { false && exit 1; }; pytest -q', UP, True),
    ('set -e; false && set +e; git apply missing.patch; pytest -q', ONLY_P, True),
    ('set -e; true && set +e; git apply missing.patch; pytest -q', UP, True),
    ('false && set -e; git apply missing.patch; pytest -q', UP, True),
    ('true && set -e; git apply missing.patch; pytest -q', ONLY_P, True),
    ('git apply missing.patch | cat && pytest -q', UP, True),
    ('set -o pipefail; git apply missing.patch | cat && pytest -q', ONLY_P, True),
    ('set +o pipefail; git apply missing.patch | cat && pytest -q', UP, True),
    ('set -eo pipefail; git apply missing.patch | cat; pytest -q', ONLY_P, True),
    ('set -euo pipefail; git apply missing.patch | cat; pytest -q', ONLY_P, True),
    ('set -e; git apply missing.patch | cat; pytest -q', UP, True),
    ('echo x | git apply missing.patch && pytest -q', ONLY_P, True),
    ('set -o pipefail; echo x | git apply missing.patch && pytest -q', ONLY_P, True),
    ('set -o pipefail; set +o pipefail; git apply missing.patch | cat && pytest -q', UP, True),
    ('false && set -o pipefail; git apply missing.patch | cat && pytest -q', UP, True),
    ('git apply missing.patch | cat || exit 1; pytest -q', UP, True),
    ('# ; git apply missing.patch\npytest -q', NONE, False),
    ('git apply missing.patch # note\npytest -q', UP, True),
    ("# don't\ngit apply missing.patch; pytest -q", UP, True),
    ('echo a#b; git apply missing.patch; pytest -q', UP, True),
    ('echo "# x"; git apply missing.patch; pytest -q', UP, True),
    ('echo \\# x; git apply missing.patch; pytest -q', UP, True),
    ('echo $#; git apply missing.patch; pytest -q', UP, True),
    ('x=y; echo ${#x}; git apply missing.patch; pytest -q', UP, True),
    ('git apply missing.patch; pytest -q # gotcha-ok: edit-then-test-unchained,edit-then-test-unproven', NONE, False),
    ('git apply missing.patch; pytest -q # gotcha-ok: edit-then-test-unchained', ONLY_P, False),
    ('echo ok # git apply missing.patch\npytest -q', NONE, False),
    ("python3 - 'a|b' <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ('python3 - "a|b" <<\'EOF\'\nopen(\'marker\',\'w\').close()\nEOF\npytest -q', UP, False),
    ("python3 - a\\|b <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("python3 - 'a;b' <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("python3 - 'a&&b' <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("cat 'a|b' <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", NONE, False),
    ("python3 -c 'print(1|2)' <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", NONE, False),
    ("echo 'a|b' | python3 - <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("python3 - <<'EOF' 'a|b'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("cat <<'EOF' | python3 - 'a|b'\nopen('marker','w').close()\nEOF\npytest -q", UP, False),
    ("echo 'x|y'; cat <<'EOF'\nopen('marker','w').close()\nEOF\npytest -q", NONE, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py ./f.py && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py g.py && pytest -q", NONE, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py hard.py && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py link.py && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py ABS && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && cmp -s f.py missing.py && pytest -q", NONE, False),
    ("sed -i 's/old/new/' f.py && cmp -s nofile ./nofile && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && diff -q f.py ./f.py && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && diff -q f.py hard.py && pytest -q", ONLY_P, False),
    ("sed -i 's/old/new/' f.py && diff --brief f.py g.py && pytest -q", NONE, False),
    ("sed -i 's/old/new/' f.py && cmp -s ./f.py f.py && pytest -q", ONLY_P, False),
    ("set -e; sed -i 's/old/new/' f.py; false && grep -q new f.py; pytest -q", ONLY_P, False),
    ("set -e; sed -i 's/old/new/' f.py; true && grep -q new f.py; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; true || grep -q new f.py; pytest -q", ONLY_P, False),
    ("set -e; sed -i 's/old/new/' f.py; false || grep -q new f.py; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; false && grep -q new f.py || grep -q new f.py; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; false && set +e; grep -q new f.py; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; true && set +e; grep -q new f.py; pytest -q", ONLY_P, False),
    ("set -e; sed -i 's/old/new/' f.py; false && grep -q new f.py; true && grep -q new f.py; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; grep -q new f.py; pytest -q", NONE, False),
    ("sed -i 's/old/new/' f.py; false && grep -q new f.py; pytest -q", UP, False),
    ("sed -i 's/old/new/' f.py && false && grep -q new f.py; pytest -q", UP, False),
    ("sed -i 's/old/new/' f.py && exit 0; pytest -q", ONLY_U, False),
    ("sed -i 's/old/new/' f.py; exit 0; pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; mycheck && grep -q new f.py; pytest -q", ONLY_P, False),
    ("set -e; sed -i 's/old/new/' f.py && grep -q new f.py && pytest -q", NONE, False),
    ("set -e; sed -i 's/old/new/' f.py; { echo x; }; grep -q new f.py; pytest -q", NONE, False),
]
BASH = shutil.which("bash")


@pytest.fixture
def flow_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch directory with f.py, g.py, a hardlink and a symlink to f.py, evaluated as bash would."""
    monkeypatch.setenv("CLAUDE_CODE_SHELL", "/bin/bash")
    (tmp_path / "f.py").write_text("old\n", encoding="utf-8")
    (tmp_path / "g.py").write_text("new\n", encoding="utf-8")
    for name, make in (("hard.py", lambda: os.link(tmp_path / "f.py", tmp_path / "hard.py")),
                       ("link.py", lambda: os.symlink("f.py", tmp_path / "link.py"))):
        try:
            make()
        except (OSError, NotImplementedError):
            pass  # no hardlink/symlink support here: the alias rows then compare names only
    return tmp_path


def _needs_alias(command: str, root: Path) -> None:
    """Skip a row whose alias file could not be created on this platform."""
    for alias in ("hard.py", "link.py"):
        if alias in command and not (root / alias).exists():
            pytest.skip(f"{alias} unsupported on this platform")


@pytest.mark.parametrize(("command", "expected", "bash_checked"), ROWS)
def test_edit_then_test_flow_table(command: str, expected: frozenset[str], bash_checked: bool, flow_cwd: Path) -> None:
    """Every row: the hook's verdict, and (where marked) the real-bash reachability it is derived from."""
    _needs_alias(command, flow_cwd)
    command = command.replace("ABS", (flow_cwd / "f.py").as_posix())
    found = {i for i in _ids(command, str(flow_cwd)) if i in (U, P)}
    assert found == set(expected), command
    if bash_checked and BASH:
        script = "pytest(){ touch reached; }\n" + command
        subprocess.run([BASH, "-c", script], cwd=flow_cwd, capture_output=True, check=False)
        assert (flow_cwd / "reached").exists() is (U in expected), f"bash disagrees: {command!r}"


@pytest.mark.parametrize(("args", "start", "result"), [
    ("-e", set(), {"errexit"}),
    ("-- -e", set(), set()),
    ("value -e", set(), set()),
    ("-- +e", {"errexit"}, {"errexit"}),
    ("-euo pipefail", set(), {"errexit", "pipefail"}),
    ("-eo pipefail", set(), {"errexit", "pipefail"}),
    ("+o pipefail", {"pipefail", "errexit"}, {"errexit"}),
    ("-o errexit -o pipefail", set(), {"errexit", "pipefail"}),
    ("+eo pipefail", {"errexit", "pipefail"}, set()),
    ("-u", {"errexit"}, {"errexit"}),
    ("-o nounset", set(), set()),
])
def test_set_option_parsing(args: str, start: set[str], result: set[str]) -> None:
    """`set` arguments change errexit and pipefail, including combined flags like `-euo pipefail`."""
    assert sg._edits._options_after(args, frozenset(start)) == frozenset(result)


@pytest.mark.parametrize(("text", "kept"), [
    ("echo a # b", "echo a    "),
    ("echo $# x", "echo $# x"),
    ("echo ${#x}", "echo ${#x}"),
    ("echo a#b", "echo a#b"),
    ("echo '# x'", "echo '# x'"),
    ("echo \\# x", "echo \\# x"),
    ("# only\nnext", "      \nnext"),
    ("a;# c\nb", "a;   \nb"),
])
def test_comment_blanking_keeps_offsets(text: str, kept: str) -> None:
    """A `#` starts a comment only at a word start outside quotes; offsets and newlines never move."""
    blanked = sg._edits._blank_comments(text)
    assert blanked == kept
    assert len(blanked) == len(text)

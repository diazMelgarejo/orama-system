"""Direct tests for the grep proof parser."""
import importlib.util
import os
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / "bin/orama-system/skills/shell-hygiene/hooks/shell_gotchas_proof.py"
spec = importlib.util.spec_from_file_location("shell_gotchas_proof", path)
assert spec is not None and spec.loader is not None
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)


@pytest.mark.parametrize(("command", "expected"), [
    ("grep -q -A 3 'x = new' f.py", True),
    ("grep -q --context=3 new f.py", True),
    ("grep -q -A3 unrelated f.py", False),
    ("grep -q -e unrelated -e new f.py", False),
    ("grep -q -e new f.py", True),
    ("grep -q '^n(ew)$' f.py", False),
    ("grep -E -q '^n(ew)$' f.py", False),
    ("grep -Fq 'new' f.py", True),
    ("grep -Eq 'new|newer' f.py", True),
    ("grep -Eq 'new|other' f.py", False),
    ("grep -Eq '(a+)+$' f.py", False),
    ("grep -Eq 'new|e' f.py", False),
    ("grep -q -e new -e '' f.py", False),
    ("grep -q new -e new f.py", False),
    ("grep -EGq new f.py", False),
])
def test_grep_proofs(command: str, expected: bool) -> None:
    """Recognize supported checks without mistaking unrelated matches for evidence."""
    assert proof._is_proof(command, "sed -i 's/old/new/' f.py") is expected


EDIT = "sed -i 's/old/new/' f.py"


@pytest.fixture
def proof_dir(tmp_path: Path) -> Path:
    """A directory with f.py, g.py and (where the OS allows) a hardlink and a symlink to f.py."""
    (tmp_path / "f.py").write_text("old\n", encoding="utf-8")
    (tmp_path / "g.py").write_text("new\n", encoding="utf-8")
    try:
        os.link(tmp_path / "f.py", tmp_path / "hard.py")
        os.symlink("f.py", tmp_path / "link.py")
    except (OSError, NotImplementedError):
        pass
    return tmp_path


@pytest.mark.parametrize(("command", "expected"), [
    ("cmp -s f.py ./f.py", False),
    ("cmp -s ./f.py f.py", False),
    ("cmp -s f.py g.py", True),
    ("cmp -s f.py hard.py", False),
    ("cmp -s f.py link.py", False),
    ("cmp -s f.py ABS", False),
    ("diff -q f.py ./f.py", False),
    ("diff --brief f.py hard.py", False),
    ("diff -q f.py g.py", True),
    ("cmp -s f.py missing.py", True),
    ("cmp -s nofile ./nofile", False),
    ("cmp -s nofile other", True),
])
def test_same_file_comparison_is_not_a_proof(command: str, expected: bool, proof_dir: Path) -> None:
    """A cmp/diff of a file with itself (names, links or aliases) proves nothing; distinct operands do."""
    for alias in ("hard.py", "link.py"):
        if alias in command and not (proof_dir / alias).exists():
            pytest.skip(f"{alias} unsupported on this platform")
    command = command.replace("ABS", (proof_dir / "f.py").as_posix())
    assert proof._is_proof(command, EDIT, str(proof_dir)) is expected


def test_same_file_without_cwd_compares_normalized_paths() -> None:
    """With no cwd the operands are compared as normalized paths, and nothing is read or created."""
    assert proof._is_proof("cmp -s a.py ./a.py", EDIT) is False
    assert proof._is_proof("cmp -s a.py b.py", EDIT) is True


@pytest.mark.parametrize(("command", "expected"), [
    ("cmp -s f.py g.py|cat", False),
    ("cmp -s f.py 'g.py|cat'", True),
    (r"cmp -s f.py g.py\|cat", True),
    ("diff -q f.py g.py>out", False),
])
def test_operator_punctuation(command: str, expected: bool) -> None:
    """Reject unquoted operators while retaining punctuation in filenames."""
    assert proof._is_proof(command, EDIT) is expected

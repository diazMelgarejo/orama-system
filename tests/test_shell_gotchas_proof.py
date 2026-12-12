"""Direct tests for the grep proof parser."""
import importlib.util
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

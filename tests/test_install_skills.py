"""Hermetic tests for scripts/install-skills.sh (canonical-ref, idempotent sync)."""
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "install-skills.sh"
METHOD = "bin/orama-system/skills/oramasys-method/SKILL.md"
MAPPED = {
    "bin/orama-system/README.md": "orama-system/README.md",
    METHOD: "oramasys-method/SKILL.md",
    "bin/orama-system/skills/skillify/SKILL.md": "oramasys-skillify/SKILL.md",
    ".claude/skills/agent-methodology/SKILL.md": "agent-methodology/SKILL.md",
}

pytestmark = pytest.mark.skipif(
    shutil.which("rsync") is None or not Path("/bin/bash").exists(),
    reason="needs rsync and /bin/bash",
)


def _env(home):
    """Return a scrubbed subprocess env with an isolated HOME and no Git config."""
    local = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True
    ).stdout.split()
    env = {k: v for k, v in os.environ.items() if k not in local}
    env.update(
        HOME=str(home),
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    env.pop("ORAMA_SKILLS_NO_FETCH", None)
    env.pop("ORAMA_SKILLS_REF", None)
    return env


def _git(cwd, *args, env):
    """Run git in cwd and return stripped stdout, raising on failure."""
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def _write_tree(root, version):
    """Write every mapped source file with the given version text."""
    for rel in MAPPED:
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{rel} {version}\n")


@pytest.fixture
def world(tmp_path):
    """Build origin, a clone on an OLD feature branch, and an isolated HOME."""
    (tmp_path / "home").mkdir()
    env = _env(tmp_path / "home")
    origin = tmp_path / "origin.git"
    clone = tmp_path / "clone"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin), env=env)
    _git(tmp_path, "clone", "-q", f"file://{origin}", str(clone), env=env)
    _git(clone, "checkout", "-q", "-b", "main", env=env)
    _write_tree(clone, "OLD")
    _git(clone, "add", "-A", env=env)
    _git(clone, "commit", "-qm", "old", env=env)
    _git(clone, "push", "-q", "origin", "main", env=env)
    _git(clone, "branch", "feature", env=env)
    _write_tree(clone, "NEW")
    _git(clone, "commit", "-qam", "new", env=env)
    _git(clone, "push", "-q", "origin", "main", env=env)
    _git(clone, "checkout", "-q", "feature", env=env)  # working tree back to OLD
    (clone / "scripts").mkdir(exist_ok=True)
    shutil.copy(SCRIPT, clone / "scripts" / "install-skills.sh")
    return {"tmp": tmp_path, "env": env, "origin": origin, "clone": clone,
            "home": tmp_path / "home"}


def _run(w, *args, clone=None):
    """Run the copied script under /bin/bash with the world's isolated env."""
    clone = clone or w["clone"]
    return subprocess.run(
        ["/bin/bash", str(clone / "scripts" / "install-skills.sh"), *args],
        capture_output=True, text=True, env=w["env"],
    )


def _installed(w, rel):
    """Return the installed file path for a mapped destination."""
    return w["home"] / ".claude" / "skills" / rel


def test_installs_origin_main_not_checked_out_branch(world):
    """Installed content comes from origin/main even on an older branch."""
    r = _run(world)
    assert r.returncode == 0, r.stderr
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} NEW\n"
    sha = _git(world["clone"], "rev-parse", "origin/main", env=world["env"])
    stamp = _installed(world, "oramasys-method/.canonical-source").read_text()
    assert stamp == f"origin/main {sha}\n"


def test_second_run_is_unchanged_and_keeps_mtimes(world):
    """A rerun with no upstream change touches nothing."""
    _run(world)
    paths = [_installed(world, v) for v in MAPPED.values()]
    paths.append(_installed(world, "oramasys-method/.canonical-source"))
    before = [p.stat().st_mtime_ns for p in paths]
    time.sleep(0.05)
    r = _run(world)
    assert r.returncode == 0, r.stderr
    assert "unchanged" in r.stdout and "synced" not in r.stdout
    assert [p.stat().st_mtime_ns for p in paths] == before


def test_upstream_advance_arrives_on_rerun(world):
    """New upstream commits are fetched and installed."""
    _run(world)
    other = world["tmp"] / "other"
    env = world["env"]
    _git(world["tmp"], "clone", "-q", f"file://{world['origin']}", str(other), env=env)
    (other / METHOD).write_text("NEWER\n")
    _git(other, "commit", "-qam", "newer", env=env)
    _git(other, "push", "-q", "origin", "main", env=env)
    r = _run(world)
    assert r.returncode == 0, r.stderr
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == "NEWER\n"
    assert "synced oramasys-method" in r.stdout


def test_check_mode_reports_drift(world):
    """--check exits 0 when in sync and 1 with DRIFT after tampering."""
    _run(world)
    assert _run(world, "--check").returncode == 0
    target = _installed(world, "oramasys-method/SKILL.md")
    target.write_text("tampered\n")
    r = _run(world, "--check")
    assert r.returncode == 1
    assert "DRIFT: oramasys-method" in r.stdout
    assert target.read_text() == "tampered\n"  # read-only


def test_additive_keeps_global_only_files(world):
    """Files that exist only in the global copy survive a sync."""
    _run(world)
    extra = _installed(world, "oramasys-method/local-only.md")
    extra.write_text("keep\n")
    assert _run(world).returncode == 0
    assert extra.read_text() == "keep\n"
    assert _run(world, "--check").returncode == 0


def test_no_remote_falls_back_to_working_tree_with_warning(world):
    """Without any origin ref the working tree is used and a warning is printed."""
    lone = world["tmp"] / "lone"
    env = world["env"]
    _git(world["tmp"], "init", "-q", "-b", "main", str(lone), env=env)
    _write_tree(lone, "TREE")
    (lone / "scripts").mkdir()
    shutil.copy(SCRIPT, lone / "scripts" / "install-skills.sh")
    _git(lone, "add", "-A", env=env)
    _git(lone, "commit", "-qm", "x", env=env)
    r = _run(world, clone=lone)
    assert r.returncode == 0, r.stderr
    assert "working tree" in r.stderr
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} TREE\n"

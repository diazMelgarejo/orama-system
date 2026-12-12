"""Hermetic tests for scripts/install-skills.sh (one resolved commit, tri-state compare).

Exit-code contract under test: install mode exits 0 on success (including the
documented HOME/rsync setup skip) and 2 on any error; --check exits 0 clean,
1 drift, 2 comparison/setup error (a setup skip is NOT a qualification).
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

World = Dict[str, Any]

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


def _env(home: Path) -> Dict[str, str]:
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
    env.pop("ORAMA_SKILLS_ALLOW_UNPINNED", None)
    return env


def _git(cwd: Path, *args: str, env: Dict[str, str]) -> str:
    """Run git in cwd and return stripped stdout, raising on failure."""
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def _write_tree(root: Path, version: str) -> None:
    """Write every mapped source file with the given version text."""
    for rel in MAPPED:
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{rel} {version}\n")


@pytest.fixture
def outer_unpinned_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Export ORAMA_SKILLS_ALLOW_UNPINNED=1 in the outer (pytest) environment, before `world` is built."""
    monkeypatch.setenv("ORAMA_SKILLS_ALLOW_UNPINNED", "1")


@pytest.fixture
def world(tmp_path: Path) -> World:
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


def _run(w: World, *args: str, clone: Optional[Path] = None,
         env: Optional[Dict[str, str]] = None) -> "subprocess.CompletedProcess[str]":
    """Run the copied script under /bin/bash with the world's isolated env."""
    clone = clone or w["clone"]
    return subprocess.run(
        ["/bin/bash", str(clone / "scripts" / "install-skills.sh"), *args],
        capture_output=True, text=True, env=env if env is not None else w["env"],
    )


def _installed(w: World, rel: str) -> Path:
    """Return the installed file path for a mapped destination."""
    return Path(w["home"]) / ".claude" / "skills" / rel


def test_installs_origin_main_not_checked_out_branch(world: World) -> None:
    """Installed content comes from origin/main even on an older branch."""
    r = _run(world)
    assert r.returncode == 0, r.stderr
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} NEW\n"
    sha = _git(world["clone"], "rev-parse", "origin/main", env=world["env"])
    stamp = _installed(world, "oramasys-method/.canonical-source").read_text()
    assert stamp == f"origin/main {sha}\n"


def test_second_run_is_unchanged_and_keeps_mtimes(world: World) -> None:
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


def test_upstream_advance_arrives_on_rerun(world: World) -> None:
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


def test_check_mode_reports_drift(world: World) -> None:
    """--check exits 0 when in sync and 1 with DRIFT after tampering."""
    _run(world)
    assert _run(world, "--check").returncode == 0
    target = _installed(world, "oramasys-method/SKILL.md")
    target.write_text("tampered\n")
    r = _run(world, "--check")
    assert r.returncode == 1
    assert "DRIFT: oramasys-method" in r.stdout
    assert target.read_text() == "tampered\n"  # read-only


def test_additive_keeps_global_only_files(world: World) -> None:
    """Files that exist only in the global copy survive a sync."""
    _run(world)
    extra = _installed(world, "oramasys-method/local-only.md")
    extra.write_text("keep\n")
    assert _run(world).returncode == 0
    assert extra.read_text() == "keep\n"
    assert _run(world, "--check").returncode == 0


def test_no_remote_falls_back_to_working_tree_with_warning(world: World) -> None:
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


# --------------------------------------------------------------------------
# Round-4: one resolved commit, read-only --check, tri-state comparison.
# --------------------------------------------------------------------------

def _snapshot(w: World) -> Dict[str, Any]:
    """Capture refs, FETCH_HEAD and every installed file (content, mode, stamp)."""
    clone = w["clone"]
    refs = _git(clone, "for-each-ref", "--format=%(refname) %(objectname)", env=w["env"])
    fh = clone / ".git" / "FETCH_HEAD"
    files: Dict[str, Any] = {}
    root = w["home"] / ".claude" / "skills"
    if root.exists():
        for p in sorted(root.rglob("*")):
            rel = str(p.relative_to(root))
            if p.is_symlink():
                files[rel] = ("link", os.readlink(p))
            elif p.is_file():
                files[rel] = (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
            else:
                files[rel] = ("dir",)
    return {"refs": refs, "fetch_head": fh.read_bytes() if fh.exists() else None,
            "files": files}


def _stub_dir(w: World, name: str, body: str) -> Dict[str, str]:
    """Return a copy of the env whose PATH starts with a stub executable `name`."""
    d = w["tmp"] / f"stub-{name}"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text("#!/bin/bash\n" + body)
    f.chmod(0o755)
    env = dict(w["env"])
    env["PATH"] = f"{d}:{env['PATH']}"
    return env


def _advance_origin(w: World, text: str) -> str:
    """Push a new upstream commit from a throwaway clone; return its OID."""
    other = w["tmp"] / f"other-{text}"
    env = w["env"]
    _git(w["tmp"], "clone", "-q", f"file://{w['origin']}", str(other), env=env)
    (other / METHOD).write_text(f"{text}\n")
    _git(other, "commit", "-qam", text, env=env)
    _git(other, "push", "-q", "origin", "main", env=env)
    return _git(other, "rev-parse", "HEAD", env=env)


def test_archive_and_stamp_name_the_same_resolved_commit(world: World) -> None:
    """If the ref moves after resolution, archive and stamp still name the resolved OID."""
    env = world["env"]
    clone = world["clone"]
    resolved = _git(clone, "rev-parse", "origin/main", env=env)
    old = _git(clone, "rev-parse", "origin/main~1", env=env)
    real_git = shutil.which("git")
    # Wrapper: right before any `git archive`, move origin/main back to the OLD commit.
    stub_env = _stub_dir(
        world, "git",
        'for a in "$@"; do\n'
        '  if [ "$a" = archive ]; then\n'
        f'    {real_git} -C "{clone}" update-ref refs/remotes/origin/main {old}\n'
        "  fi\n"
        "done\n"
        f'exec {real_git} "$@"\n',
    )
    stub_env["ORAMA_SKILLS_NO_FETCH"] = "1"
    r = _run(world, env=stub_env)
    assert r.returncode == 0, r.stderr
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} NEW\n"
    stamp = _installed(world, "oramasys-method/.canonical-source").read_text()
    assert stamp == f"origin/main {resolved}\n"


def test_check_never_fetches_or_updates_refs(world: World) -> None:
    """--check is read-only: no fetch (FETCH_HEAD) and no ref update, even if origin advanced."""
    assert _run(world).returncode == 0
    _advance_origin(world, "NEWER")
    before = _snapshot(world)
    r = _run(world, "--check")
    assert r.returncode == 0, r.stdout + r.stderr  # compared against the LOCAL resolved ref
    assert _snapshot(world) == before


def test_permission_only_drift_is_reported_and_repaired(world: World) -> None:
    """An executable-bit-only difference is drift; --check does not repair it."""
    assert _run(world).returncode == 0
    target = _installed(world, "oramasys-method/SKILL.md")
    target.chmod(0o755)
    before = _snapshot(world)
    r = _run(world, "--check")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "DRIFT: oramasys-method" in r.stdout
    assert _snapshot(world) == before
    r = _run(world)
    assert r.returncode == 0, r.stderr
    assert "synced oramasys-method" in r.stdout
    assert stat.S_IMODE(target.stat().st_mode) & 0o111 == 0
    assert _run(world, "--check").returncode == 0


def test_symlink_type_change_is_drift(world: World) -> None:
    """Replacing an installed regular file with a symlink to equal content is drift."""
    assert _run(world).returncode == 0
    target = _installed(world, "oramasys-method/SKILL.md")
    copy = world["tmp"] / "elsewhere.md"
    copy.write_bytes(target.read_bytes())
    target.unlink()
    target.symlink_to(copy)
    before = _snapshot(world)
    r = _run(world, "--check")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "DRIFT: oramasys-method" in r.stdout
    assert _snapshot(world) == before


def test_rsync_failure_with_empty_output_is_an_error_in_check(world: World) -> None:
    """A failing rsync with no output is a comparison error (2), never clean/unchanged."""
    assert _run(world).returncode == 0
    stub_env = _stub_dir(world, "rsync", "exit 23\n")
    before = _snapshot(world)
    r = _run(world, "--check", env=stub_env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "DRIFT" not in r.stdout and "unchanged" not in r.stdout
    assert "comparison" in r.stderr.lower()
    assert _snapshot(world) == before


def test_rsync_failure_blocks_install_and_stamp_rewrite(world: World) -> None:
    """A failed comparison never installs, rewrites a stamp or prints 'unchanged'."""
    assert _run(world).returncode == 0
    _advance_origin(world, "NEWER")
    stub_env = _stub_dir(world, "rsync", "exit 23\n")
    before = _snapshot(world)
    r = _run(world, env=stub_env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "unchanged" not in r.stdout and "synced" not in r.stdout
    after = _snapshot(world)
    assert after["files"] == before["files"]  # no install, no stamp change


def test_real_clean_and_real_drift_runs(world: World) -> None:
    """Real rsync: clean -> exit 0 with no DRIFT line; tampered -> exit 1 naming the skill."""
    assert _run(world).returncode == 0
    before = _snapshot(world)
    clean = _run(world, "--check")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "DRIFT" not in clean.stdout
    assert _snapshot(world) == before
    _installed(world, "agent-methodology/SKILL.md").write_text("tampered\n")
    before = _snapshot(world)
    drift = _run(world, "--check")
    assert drift.returncode == 1
    assert drift.stdout.strip().splitlines() == ["DRIFT: agent-methodology"]
    assert _snapshot(world) == before


def test_check_requires_a_mapped_source_directory(world: World) -> None:
    """A valid ref containing no mapped directories cannot qualify the destination."""
    clone, env = world["clone"], world["env"]
    _git(clone, "rm", "-qr", "bin", ".claude", env=env)
    _git(clone, "commit", "-qm", "remove mapped skills", env=env)
    result = _run(world, "--check", env={**env, "ORAMA_SKILLS_REF": "HEAD"})
    assert result.returncode == 2, result.stderr
    assert "no source directories" in result.stderr
    assert not (world["home"] / ".claude" / "skills").exists()


def test_partial_check_reports_skipped_sources(world: World) -> None:
    """A partial source still compares available mappings and names any skipped mapping."""
    clone, env = world["clone"], world["env"]
    pinned = {**env, "ORAMA_SKILLS_REF": "HEAD"}
    assert _run(world, env=pinned).returncode == 0
    _git(clone, "rm", "-qr", ".claude/skills/agent-methodology", env=env)
    _git(clone, "commit", "-qm", "remove one mapped skill", env=env)
    before = _snapshot(world)
    result = _run(world, "--check", env=pinned)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "source missing, skipping: .claude/skills/agent-methodology" in result.stderr
    assert _snapshot(world) == before
    _installed(world, "oramasys-method/SKILL.md").write_text("drift\n")
    result = _run(world, "--check", env=pinned)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "DRIFT: oramasys-method" in result.stdout
    assert "source missing, skipping: .claude/skills/agent-methodology" in result.stderr


def test_missing_requested_ref_is_an_error_not_a_fallback(world: World) -> None:
    """An explicitly requested, unresolvable ref fails (2) and installs nothing."""
    env = dict(world["env"], ORAMA_SKILLS_REF="origin/does-not-exist",
               ORAMA_SKILLS_NO_FETCH="1")  # install-mode fetch may write FETCH_HEAD
    before = _snapshot(world)
    for args in ((), ("--check",)):
        r = _run(world, *args, env=env)
        assert r.returncode == 2, r.stdout + r.stderr
        assert "does-not-exist" in r.stderr
    assert _snapshot(world) == before
    assert not (world["home"] / ".claude").exists()


def test_check_requires_pinned_ref_unless_unpinned_allowed(world: World) -> None:
    """--check with no resolvable default ref is an error; opt-in output is labelled UNPINNED."""
    lone = world["tmp"] / "lone-check"
    env = world["env"]
    _git(world["tmp"], "init", "-q", "-b", "main", str(lone), env=env)
    _write_tree(lone, "TREE")
    (lone / "scripts").mkdir()
    shutil.copy(SCRIPT, lone / "scripts" / "install-skills.sh")
    _git(lone, "add", "-A", env=env)
    _git(lone, "commit", "-qm", "x", env=env)
    assert _run(world, clone=lone).returncode == 0  # install fallback still works
    r = _run(world, "--check", clone=lone)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "unpinned" in r.stderr.lower()
    allowed = dict(env, ORAMA_SKILLS_ALLOW_UNPINNED="1")
    r = _run(world, "--check", clone=lone, env=allowed)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "UNPINNED" in r.stdout


def test_install_fallback_is_labelled_unpinned(world: World) -> None:
    """The working-tree install fallback says UNPINNED and writes no stamp."""
    lone = world["tmp"] / "lone-install"
    env = world["env"]
    _git(world["tmp"], "init", "-q", "-b", "main", str(lone), env=env)
    _write_tree(lone, "TREE")
    (lone / "scripts").mkdir()
    shutil.copy(SCRIPT, lone / "scripts" / "install-skills.sh")
    _git(lone, "add", "-A", env=env)
    _git(lone, "commit", "-qm", "x", env=env)
    r = _run(world, clone=lone)
    assert r.returncode == 0, r.stderr
    assert "UNPINNED" in r.stdout
    assert not _installed(world, "oramasys-method/.canonical-source").exists()


def test_unpinned_install_removes_stale_canonical_stamp(world: World) -> None:
    """Pinned then unpinned install must clear .canonical-source so it cannot mislabel content."""
    assert _run(world).returncode == 0
    stamp = _installed(world, "oramasys-method/.canonical-source")
    assert stamp.is_file()
    lone = world["tmp"] / "lone-after-pin"
    env = world["env"]
    _git(world["tmp"], "init", "-q", "-b", "main", str(lone), env=env)
    _write_tree(lone, "TREE")
    (lone / "scripts").mkdir()
    shutil.copy(SCRIPT, lone / "scripts" / "install-skills.sh")
    _git(lone, "add", "-A", env=env)
    _git(lone, "commit", "-qm", "x", env=env)
    r = _run(world, clone=lone)
    assert r.returncode == 0, r.stderr
    assert "UNPINNED" in r.stdout
    assert not stamp.exists()
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} TREE\n"


def test_destination_only_extras_are_retained_and_not_drift(world: World) -> None:
    """Destination-only files and directories survive install and --check, and are not drift."""
    assert _run(world).returncode == 0
    extra_dir = _installed(world, "oramasys-method/local-sub")
    extra_dir.mkdir()
    (extra_dir / "x.md").write_text("keep\n")
    before = _snapshot(world)
    r = _run(world, "--check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _snapshot(world) == before
    assert _run(world).returncode == 0
    assert (extra_dir / "x.md").read_text() == "keep\n"


def test_check_without_rsync_is_not_a_qualification(world: World) -> None:
    """Missing rsync: install skips (0); --check exits 2 so it cannot pass as clean."""
    bindir = world["tmp"] / "nobin"
    bindir.mkdir()
    for tool in ("git", "tar", "mktemp", "rm", "cat", "awk", "dirname", "mkdir", "grep", "sed"):
        found = shutil.which(tool)
        assert found, tool
        (bindir / tool).symlink_to(found)
    env = dict(world["env"], PATH=str(bindir))
    r = _run(world, env=env)
    assert r.returncode == 0 and "rsync not found" in r.stderr
    r = _run(world, "--check", env=env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "rsync not found" in r.stderr


def _lone_clone(world: World, name: str) -> Path:
    """A repo with no origin/main, so the default ref cannot resolve."""
    lone = world["tmp"] / name
    env = world["env"]
    _git(world["tmp"], "init", "-q", "-b", "main", str(lone), env=env)
    _write_tree(lone, "TREE")
    (lone / "scripts").mkdir()
    shutil.copy(SCRIPT, lone / "scripts" / "install-skills.sh")
    _git(lone, "add", "-A", env=env)
    _git(lone, "commit", "-qm", "x", env=env)
    return lone


def test_default_refusal_holds_with_outer_unpinned_override_set(
    outer_unpinned_override: None, world: World
) -> None:
    """The scrubbed test env ignores an inherited ALLOW_UNPINNED=1: the default is still refusal."""
    assert os.environ["ORAMA_SKILLS_ALLOW_UNPINNED"] == "1"
    assert "ORAMA_SKILLS_ALLOW_UNPINNED" not in world["env"]
    lone = _lone_clone(world, "lone-outer")
    assert _run(world, clone=lone).returncode == 0  # install fallback still works
    r = _run(world, "--check", clone=lone)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "unpinned" in r.stderr.lower()


def test_explicit_opt_in_works_with_outer_unpinned_override_set(
    outer_unpinned_override: None, world: World
) -> None:
    """Explicit opt-in (set in the child env) is honoured and labelled, regardless of the outer export."""
    lone = _lone_clone(world, "lone-optin")
    assert _run(world, clone=lone).returncode == 0
    r = _run(world, "--check", clone=lone, env=dict(world["env"], ORAMA_SKILLS_ALLOW_UNPINNED="1"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "UNPINNED" in r.stdout


def test_unpinned_check_leaves_stale_stamp_alone(world: World) -> None:
    """--check stays read-only: an allowed unpinned comparison never removes a recorded stamp."""
    assert _run(world).returncode == 0
    stamp = _installed(world, "oramasys-method/.canonical-source")
    assert stamp.is_file()
    lone = _lone_clone(world, "lone-ro")
    before = _snapshot(world)
    _run(world, "--check", clone=lone, env=dict(world["env"], ORAMA_SKILLS_ALLOW_UNPINNED="1"))
    assert stamp.is_file()
    assert _snapshot(world) == before


@pytest.mark.parametrize("tool", ["git-archive", "tar"])
def test_failed_archive_or_extractor_stops_before_any_change(world: World, tool: str) -> None:
    """A failing `git archive` or `tar -x` is an error (2): no install, no stamp change, no 'synced'."""
    assert _run(world).returncode == 0
    _advance_origin(world, "NEWER")
    real_git = shutil.which("git")
    if tool == "git-archive":
        stub_env = _stub_dir(
            world, "git",
            'for a in "$@"; do\n  if [ "$a" = archive ]; then echo boom >&2; exit 1; fi\ndone\n'
            f'exec {real_git} "$@"\n',
        )
    else:
        stub_env = _stub_dir(world, "tar", "cat >/dev/null; echo boom >&2; exit 2\n")
    stub_env["ORAMA_SKILLS_NO_FETCH"] = "1"  # ref was fetched below, outside the stub
    _git(world["clone"], "fetch", "-q", "origin", "main", env=world["env"])
    before = _snapshot(world)
    r = _run(world, env=stub_env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "failed to extract" in r.stderr
    assert "synced" not in r.stdout and "unchanged" not in r.stdout
    after = _snapshot(world)
    assert after["files"] == before["files"]  # destination content and every stamp untouched
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == f"{METHOD} NEW\n"


def _no_interval_awk(w: World) -> Dict[str, str]:
    """An env whose `awk` treats `{N}` as literal text, like mawk 1.3.4 20200120, and logs each call."""
    real = shutil.which("mawk") or shutil.which("awk")
    assert real, "needs an awk"
    log = w["tmp"] / "awk-calls.log"
    body = (
        'prog="$1"; shift\n'
        f'echo called >> "{log}"\n'
        "prog=\"$(printf '%s' \"$prog\" | sed 's/{\\([0-9][0-9,]*\\)}/\\\\{\\1\\\\}/g')\"\n"
        f'exec "{real}" "$prog" "$@"\n'
    )
    return _stub_dir(w, "awk", body)


def test_drift_matcher_does_not_rely_on_interval_expressions() -> None:
    """The itemize matcher spells out its status classes instead of `{N}` intervals."""
    text = SCRIPT.read_text(encoding="utf-8")
    block = text[text.index("has_changes() {"):text.index("# Write the \"<ref> <sha>\" stamp")]
    code = "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("#"))
    assert "{9}" not in code


def test_emulated_old_awk_still_reports_content_drift(world: World) -> None:
    """With interval expressions disabled in awk, `--check` still exits 1 for changed content (`>f.st......`)."""
    assert _run(world).returncode == 0
    stub = _no_interval_awk(world)
    _installed(world, "agent-methodology/SKILL.md").write_text("tampered\n")
    before = _snapshot(world)
    r = _run(world, "--check", env=stub)
    assert r.returncode == 1, r.stdout + r.stderr
    assert r.stdout.strip().splitlines() == ["DRIFT: agent-methodology"]
    assert (world["tmp"] / "awk-calls.log").exists(), "the shim was not used, so this proves nothing"
    assert _snapshot(world) == before


def test_emulated_old_awk_still_reports_permission_only_drift(world: World) -> None:
    """`.f...p.....`-style attribute-only drift is also seen without interval expressions."""
    assert _run(world).returncode == 0
    stub = _no_interval_awk(world)
    _installed(world, "oramasys-method/SKILL.md").chmod(0o755)
    r = _run(world, "--check", env=stub)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "DRIFT: oramasys-method" in r.stdout


def test_emulated_old_awk_installs_upstream_updates_and_stamp_together(world: World) -> None:
    """The failure mode reported: a missed drift wrote the new stamp without copying the new content."""
    assert _run(world).returncode == 0
    new_oid = _advance_origin(world, "NEWER")
    stub = _no_interval_awk(world)
    r = _run(world, env=stub)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "synced oramasys-method" in r.stdout and "unchanged oramasys-method" not in r.stdout
    assert _installed(world, "oramasys-method/SKILL.md").read_text() == "NEWER\n"
    assert new_oid in (_installed(world, "oramasys-method") / ".canonical-source").read_text()


def test_emulated_old_awk_clean_install_is_clean(world: World) -> None:
    """Negative control: nothing changed, so empty itemize output stays clean (exit 0, no DRIFT)."""
    assert _run(world).returncode == 0
    stub = _no_interval_awk(world)
    r = _run(world, "--check", env=stub)
    assert r.returncode == 0 and "DRIFT" not in r.stdout, r.stdout + r.stderr
    again = _run(world, env=stub)
    assert again.returncode == 0 and "unchanged oramasys-method" in again.stdout


def _openrsync_itemize(w: World, line: str) -> Dict[str, str]:
    """An env whose `rsync --dry-run` prints LINE for every skill, in macOS openrsync's 9-character form."""
    real = shutil.which("rsync")
    assert real, "needs rsync"
    body = (
        'for a in "$@"; do\n'
        '  if [ "$a" = "--dry-run" ]; then\n'
        f"    printf '%s\\n' '{line}'\n"
        "    exit 0\n"
        "  fi\n"
        "done\n"
        f'exec "{real}" "$@"\n'
    )
    return _stub_dir(w, "rsync", body)


@pytest.mark.parametrize("line", [">fc...... SKILL.md", ".f...p... SKILL.md", "cL+++++++ link -> SKILL.md",
                                  ">f+++++++ new.md"])
def test_openrsync_itemize_lines_are_drift(world: World, line: str) -> None:
    """openrsync's 9-character itemize codes (content, mode, type change, new file) count as drift."""
    assert _run(world).returncode == 0
    r = _run(world, "--check", env=_openrsync_itemize(world, line))
    assert r.returncode == 1, r.stdout + r.stderr
    rows = r.stdout.strip().splitlines()
    assert rows and all(row.startswith("DRIFT: ") for row in rows), rows


def test_openrsync_time_only_line_is_not_drift(world: World) -> None:
    """An openrsync line that changes only the modification time (`.f..t....`) is clean, as with GNU rsync."""
    assert _run(world).returncode == 0
    r = _run(world, "--check", env=_openrsync_itemize(world, ".f..t.... SKILL.md"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DRIFT" not in r.stdout

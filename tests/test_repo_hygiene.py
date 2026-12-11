"""Tests for scripts/review/repo_hygiene.py: tracked-file scanners, git checks and CLI runs."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest


ROOT = Path(__file__).parent.parent
HYGIENE_PATH = ROOT / "scripts" / "review" / "repo_hygiene.py"


def load_repo_hygiene() -> ModuleType:
    """Load scripts/review/repo_hygiene.py as a fresh module by file path."""
    spec = importlib.util.spec_from_file_location("repo_hygiene", HYGIENE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_bash() -> str:
    """Return a bash path from HERMES_GIT_BASH_PATH, PATH or Git Bash; AssertionError if none."""
    candidates: list[str | None] = [
        os.environ.get("HERMES_GIT_BASH_PATH"),
        shutil.which("bash"),
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.extend(
            str(path)
            for path in sorted(
                Path(local_app_data).glob(
                    "GitHubDesktop/app-*/resources/app/git/usr/bin/bash.exe"
                )
            )
        )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise AssertionError("bash.exe not found; set HERMES_GIT_BASH_PATH or install Git Bash")


def test_private_generated_config_is_not_tracked():
    """Keeps the env and paths config files out of the git index."""
    tracked = subprocess.check_output(
        ["git", "-C", str(ROOT), "ls-files"],
        text=True,
    ).splitlines()

    assert ".env" not in tracked
    assert ".env.local" not in tracked
    assert ".paths" not in tracked


def test_generated_artifact_patterns_are_blocked():
    """Reports tracked generated artifacts (caches, wheels, build output) but not source files."""
    repo_hygiene = load_repo_hygiene()
    errors = repo_hygiene.check_generated_artifact_tracking(
        [
            ".DS_Store",
            "bin/shared/__pycache__/state_manager.cpython-312.pyc",
            "dist/orama_system-1.1.0.0.whl",
            "DerivedData/Build/Intermediates.noindex/file",
            "Project.xcodeproj/xcuserdata/user.xcuserdatad/UserInterfaceState.xcuserstate",
            "README.md",
        ]
    )

    assert errors == [
        "generated artifact is tracked: .DS_Store",
        "generated artifact is tracked: bin/shared/__pycache__/state_manager.cpython-312.pyc",
        "generated artifact is tracked: dist/orama_system-1.1.0.0.whl",
        "generated artifact is tracked: DerivedData/Build/Intermediates.noindex/file",
        "generated artifact is tracked: Project.xcodeproj/xcuserdata/user.xcuserdatad/UserInterfaceState.xcuserstate",
    ]


def test_git_internal_junk_is_blocked(tmp_path):
    """Reports a macOS metadata file inside the git refs directory."""
    repo_hygiene = load_repo_hygiene()
    refs_dir = tmp_path / ".git" / "refs" / "heads"
    refs_dir.mkdir(parents=True)
    (refs_dir / ".DS_Store").write_text("", encoding="utf-8")

    assert repo_hygiene.check_git_internal_junk(tmp_path) == [
        "macOS metadata file inside git refs: .git/refs/heads/.DS_Store"
    ]


def test_scan_private_verboten_literals_withholds_unsafe_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tracked path containing a registered value is reported behind a label, never verbatim."""
    registry = tmp_path / "registry.local"
    registry.write_text("forbidden_attribution=zzmachinestem\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    repo_hygiene = load_repo_hygiene()
    sub = tmp_path / "repo" / "dir"
    sub.mkdir(parents=True)
    (sub / "zzmachinestem-notes.md").write_text("mentions zzmachinestem here\n", encoding="utf-8")
    (sub / "plain.md").write_text("also zzmachinestem here\n", encoding="utf-8")

    errors = repo_hygiene.scan_private_verboten_literals(
        tmp_path / "repo", ["dir/zzmachinestem-notes.md", "dir/plain.md"]
    )

    output = "\n".join(errors)
    assert len(errors) == 2
    assert "<withheld-path-1>" in output
    assert "zzmachinestem" not in output
    assert "dir/plain.md:1" in output


def test_scan_openclaw_workstation_layout_blocks_machine_path(tmp_path):
    """Reports a machine-specific OpenClaw workspace path in a markdown file."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "setup.md"
    md.write_text(
        'Clone at ${HOME}/Documents/Terminal xCode/claude/OpenClaw/orama-system\n',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_openclaw_workstation_layout(tmp_path, ["docs/setup.md"])

    assert len(errors) == 1
    assert "machine-specific OpenClaw path" in errors[0]
    assert "docs/setup.md" in errors[0]


def test_scan_tracked_secrets_blocks_google_and_telegram_tokens(tmp_path):
    """Reports a Google API key and a Telegram token but accepts env placeholders."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "config"
    cfg.mkdir()
    bad = cfg / "bad.json"
    bad.write_text(
        "\n".join(
            [
                '{"apiKey": "AIzaSy0123456789012345678901234567890"}',
                '{"botToken": "1234567890:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef"}',
            ]
        ),
        encoding="utf-8",
    )
    good = cfg / "good.json"
    good.write_text(
        '{"apiKey": "${env:OPENCLAW_GEMINI_APIKEY}", "botToken": "${env:OPENCLAW_TELEGRAM_BOT_TOKEN}"}',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_secrets(
        tmp_path,
        ["config/bad.json", "config/good.json"],
    )

    assert len(errors) == 1
    assert "config/bad.json" in errors[0]
    assert "google_api_key" in errors[0]


@pytest.mark.unit
def test_scan_tracked_private_network_literals_blocks_config_ips(tmp_path: Path) -> None:
    """Reports a private LAN IP in config JSON but accepts affinity slugs and env placeholders."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "bin" / "orama-system" / "config"
    cfg.mkdir(parents=True)
    bad = cfg / "agent_registry.json"
    bad.write_text('{"gateway": "http://192.168.8.153:1234"}', encoding="utf-8")
    good = cfg / "routing.json"
    good.write_text(
        '{"affinity": "win-rtx5080", "gateway": "${env:LM_STUDIO_WIN_5080_ENDPOINTS}"}',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        [
            "bin/orama-system/config/agent_registry.json",
            "bin/orama-system/config/routing.json",
        ],
    )

    assert len(errors) == 1
    assert "line 1" in errors[0]
    assert "192.168.8.153" not in errors[0]


@pytest.mark.unit
def test_scan_tracked_private_network_literals_fails_closed_on_index_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reports an error when the staged blob cannot be read from the git index."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "bin" / "orama-system" / "config"
    cfg.mkdir(parents=True)
    bad = cfg / "agent_registry.json"
    bad.write_text('{"gateway": "http://192.168.8.153:1234"}', encoding="utf-8")

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """Stand-in for subprocess.run that fails as if the path were not in the index."""
        return subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout=b"",
            stderr=b"fatal: path not in index",
        )

    monkeypatch.setattr(repo_hygiene.subprocess, "run", fake_run)

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        ["bin/orama-system/config/agent_registry.json"],
        use_git_index=True,
    )

    assert len(errors) == 1
    assert "cannot read staged blob" in errors[0]


@pytest.mark.unit
def test_scan_tracked_private_network_literals_ignores_marker_inside_json_string(
    tmp_path: Path,
) -> None:
    """A suppression marker inside a JSON string does not excuse a LAN IP on the line."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "config"
    cfg.mkdir()
    bad = cfg / "agent_registry.json"
    bad.write_text(
        '{"note": "<!-- LINT-013-ok -->", "gateway": "http://192.168.8.153:1234"}',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        ["config/agent_registry.json"],
    )

    assert len(errors) == 1
    assert "line 1" in errors[0]
    assert "192.168.8.153" not in errors[0]


@pytest.mark.unit
def test_scan_tracked_private_network_literals_ignores_marker_inside_yaml_string(
    tmp_path: Path,
) -> None:
    """A suppression marker inside a quoted YAML string does not excuse a LAN IP."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "bin" / "orama-system" / "config"
    cfg.mkdir(parents=True)
    bad = cfg / "routing.yml"
    bad.write_text(
        'endpoint: "http://192.168.1.20 # lint-ignore-line LINT-013"\n',
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        ["bin/orama-system/config/routing.yml"],
    )

    assert len(errors) == 1
    assert "line 1" in errors[0]
    assert "192.168.1.20" not in errors[0]


@pytest.mark.unit
def test_scan_tracked_private_network_literals_honors_yaml_comment_suppression(
    tmp_path: Path,
) -> None:
    """A real trailing YAML comment marker suppresses the LAN IP finding."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "bin" / "orama-system" / "config"
    cfg.mkdir(parents=True)
    ok = cfg / "routing.yml"
    ok.write_text(
        "gateway: http://10.0.0.1:1234  # lint-ignore-line LINT-013\n",
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        ["bin/orama-system/config/routing.yml"],
    )

    assert errors == []


@pytest.mark.unit
def test_scan_tracked_private_network_literals_staged_index_reads_index_blob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With use_git_index the staged blob is scanned, not the clean worktree file."""
    repo_hygiene = load_repo_hygiene()
    cfg = tmp_path / "bin" / "orama-system" / "config"
    cfg.mkdir(parents=True)
    worktree = cfg / "agent_registry.json"
    worktree.write_text('{"gateway": "${env:LM_STUDIO_WIN_ENDPOINTS}"}', encoding="utf-8")
    staged_bad = '{"gateway": "http://192.168.8.153:1234"}'

    def fake_run(
        cmd: list[str], *args: object, **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Stand-in for subprocess.run returning a bad staged blob for the ``git show`` call."""
        if cmd[-2:] == ["show", ":bin/orama-system/config/agent_registry.json"]:
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout=staged_bad.encode("utf-8"),
                stderr=b"",
            )
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=b"", stderr=b""
        )

    monkeypatch.setattr(repo_hygiene.subprocess, "run", fake_run)

    errors = repo_hygiene.scan_tracked_private_network_literals(
        tmp_path,
        ["bin/orama-system/config/agent_registry.json"],
        use_git_index=True,
    )

    assert len(errors) == 1
    assert "line 1" in errors[0]
    assert "192.168.8.153" not in errors[0]


def test_scan_personal_paths_blocks_user_home(tmp_path):
    """Reports a personal absolute home path in a markdown file."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "README.md"
    md.write_text(
        "Config path: /Users/janedoe/projects/orama-system/README.md\n",
        encoding="utf-8",
    )

    errors = repo_hygiene.scan_personal_paths(tmp_path, ["docs/README.md"])

    assert len(errors) == 1
    assert "personal absolute path" in errors[0]
    assert ":1" in errors[0]
    assert "/Users/janedoe/" not in errors[0]


def test_markdown_link_hygiene_blocks_absolute_paths(tmp_path):
    """Reports a markdown link with an absolute path but not relative or https links."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "README.md"
    md.write_text(
        "\n".join(
            [
                "[relative](wiki/README.md)",
                "[github](https://github.com/example/repo/blob/main/docs/README.md)",
                "[absolute](</Users/example/repo/docs/wiki/README.md>)",
            ]
        ),
        encoding="utf-8",
    )

    errors = repo_hygiene.check_markdown_link_hygiene(tmp_path, ["docs/README.md"])

    assert errors == [
        "markdown link must be repo-relative: docs/README.md -> /Users/example/repo/docs/wiki/README.md"
    ]


def test_markdown_size_warnings_for_changed_files(tmp_path):
    """Warns for a new file over 200 lines and an existing one over 500, not a short file."""
    repo_hygiene = load_repo_hygiene()
    docs = tmp_path / "docs"
    docs.mkdir()
    new_doc = docs / "new-guide.md"
    old_doc = docs / "old-guide.md"
    small_doc = docs / "small-guide.md"
    new_doc.write_text("\n".join(["line"] * 201), encoding="utf-8")
    old_doc.write_text("\n".join(["line"] * 501), encoding="utf-8")
    small_doc.write_text("short\n", encoding="utf-8")

    warnings = repo_hygiene.check_markdown_size_warnings(
        tmp_path,
        ["docs/new-guide.md", "docs/old-guide.md", "docs/small-guide.md"],
        changed={"docs/new-guide.md", "docs/old-guide.md", "docs/small-guide.md"},
        existing={"docs/old-guide.md", "docs/small-guide.md"},
    )

    assert warnings == [
        "docs/new-guide.md has 201 lines; new markdown files over 200 lines should ask the user about offloading related content to references/ or sub-skills",
        "docs/old-guide.md has 501 lines; existing markdown files over 500 lines should ask the user about splitting or redirecting detailed content elsewhere",
    ]


def test_stale_skill_path_refs_are_blocked_in_hidden_tracked_files(tmp_path):
    """Reports stale skill path and module references, including in hidden tracked files."""
    repo_hygiene = load_repo_hygiene()
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    workflow = workflow_dir / "ci.yml"
    stale_path = "bin/" + "skills"
    stale_module = "bin" + ".skills"
    workflow.write_text(f"grep -q Quick Start {stale_path}/SKILL.md\n", encoding="utf-8")
    package_check = tmp_path / "test-package-install.py"
    package_check.write_text(f"from {stale_module}.cidf.core import x\n", encoding="utf-8")

    errors = repo_hygiene.check_stale_skill_path_refs(
        tmp_path,
        [".github/workflows/ci.yml", "test-package-install.py"],
    )

    assert errors == [
        f"stale skill path/module reference in tracked file: .github/workflows/ci.yml -> {stale_path}",
        f"stale skill path/module reference in tracked file: test-package-install.py -> {stale_module}",
    ]


def _age_lock_file(path: Path, seconds_old: float) -> None:
    """Set the modification time of ``path`` to ``seconds_old`` seconds in the past."""
    import os
    import time

    old = time.time() - seconds_old
    os.utime(path, (old, old))


def test_scan_stale_git_locks_detects_lock_files(tmp_path):
    """Reports abandoned lock files older than the stale-age threshold."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "index.lock").write_text("", encoding="utf-8")
    (git_dir / "refs" / "heads" / "main.lock").write_text("", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    # Genuinely abandoned: older than the age threshold, not an in-flight op.
    _age_lock_file(git_dir / "index.lock", repo_hygiene.STALE_LOCK_AGE_SECONDS + 60)
    _age_lock_file(
        git_dir / "refs" / "heads" / "main.lock",
        repo_hygiene.STALE_LOCK_AGE_SECONDS + 60,
    )

    errors = repo_hygiene.scan_stale_git_locks(tmp_path)

    assert len(errors) == 2
    joined = "\n".join(errors)
    assert ".git/index.lock" in joined
    assert ".git/refs/heads/main.lock" in joined
    for err in errors:
        assert "stale lock file" in err
        assert "find .git -name '*.lock' -delete" in err


def test_scan_stale_git_locks_clean_repo_returns_empty(tmp_path):
    """Reports nothing for a repo without lock files."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git" / "refs" / "heads"
    git_dir.mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    assert repo_hygiene.scan_stale_git_locks(tmp_path) == []


def test_scan_stale_git_locks_ignores_fresh_in_flight_lock(tmp_path: Path) -> None:
    """Regression (2026-10-18): a lock from the CURRENT git operation (e.g. the
    index.lock held during this very pre-commit hook run) must not be flagged.
    Reproduced identically across three separate real commit attempts, each
    with a fresh PID in the lock's own filename, before this fix."""
    repo_hygiene = load_repo_hygiene()
    git_dir = tmp_path / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    (git_dir / "index.lock").write_text("", encoding="utf-8")
    (git_dir / "next-index-12345.lock").write_text("", encoding="utf-8")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    assert repo_hygiene.scan_stale_git_locks(tmp_path) == []


def test_scan_macos_dedup_dirs_detects_finder_dedup(tmp_path):
    """Reports Finder dedup directories while skipping lookalike names and excluded trees."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / "foo 2").mkdir()
    (tmp_path / "bar 3").mkdir()
    # Negative cases — must NOT match.
    (tmp_path / "foo2").mkdir()
    (tmp_path / "foo 2.txt").write_text("not a dir", encoding="utf-8")
    # Excluded paths — dedup-like dirs inside .git / .venv must be ignored.
    (tmp_path / ".git" / "objects 2").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg 2").mkdir(parents=True)

    errors = repo_hygiene.scan_macos_dedup_dirs(tmp_path)

    assert len(errors) == 2
    joined = "\n".join(sorted(errors))
    assert "foo 2" in joined
    assert "bar 3" in joined
    assert "foo2" not in joined
    assert "objects 2" not in joined
    assert "node_modules" not in joined
    for err in errors:
        assert "macOS Finder dedup directory" in err
        assert "rm -rf" in err


def test_scan_macos_dedup_dirs_clean_tree_returns_empty(tmp_path):
    """Reports nothing for a tree without dedup directories."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "foo2.py").write_text("x = 1\n", encoding="utf-8")

    assert repo_hygiene.scan_macos_dedup_dirs(tmp_path) == []


def test_repo_hygiene_script_runs_clean():
    """Running the hygiene script on this repository exits 0."""
    result = subprocess.run(
        [sys.executable, "scripts/review/repo_hygiene.py", "."],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_scan_docv2_ordinal_collision_detects_duplicate_prefix(tmp_path):
    """Two files with the same NN- prefix should produce one error."""
    repo_hygiene = load_repo_hygiene()
    docv2 = tmp_path / "docs" / "v2"
    docv2.mkdir(parents=True)
    (docv2 / "18-master-alignment.md").write_text("# a\n", encoding="utf-8")
    (docv2 / "18-rag-and-memory.md").write_text("# b\n", encoding="utf-8")
    (docv2 / "19-gstack-optional.md").write_text("# c\n", encoding="utf-8")

    errors = repo_hygiene.scan_docv2_ordinal_collision(tmp_path)

    assert len(errors) == 1
    assert "18" in errors[0]
    assert "18-master-alignment.md" in errors[0] or "18-rag-and-memory.md" in errors[0]
    assert "ordinal collision" in errors[0]


def test_scan_docv2_ordinal_collision_three_way_collision(tmp_path):
    """Three files with the same prefix produce exactly one error (per prefix)."""
    repo_hygiene = load_repo_hygiene()
    docv2 = tmp_path / "docs" / "v2"
    docv2.mkdir(parents=True)
    for slug in ("18-a.md", "18-b.md", "18-c.md"):
        (docv2 / slug).write_text("# x\n", encoding="utf-8")

    errors = repo_hygiene.scan_docv2_ordinal_collision(tmp_path)

    assert len(errors) == 1
    assert "18" in errors[0]


def test_scan_docv2_ordinal_collision_clean_returns_empty(tmp_path):
    """Distinct ordinal prefixes (00, 01, 22) with unique slugs are accepted."""
    repo_hygiene = load_repo_hygiene()
    docv2 = tmp_path / "docs" / "v2"
    docv2.mkdir(parents=True)
    for i, slug in enumerate(["00-context.md", "01-kernel.md", "22-worktrees.md"]):
        (docv2 / slug).write_text(f"# {i}\n", encoding="utf-8")

    assert repo_hygiene.scan_docv2_ordinal_collision(tmp_path) == []


def test_scan_docv2_ordinal_collision_no_docv2_dir(tmp_path):
    """Repos without docs/v2/ must not error."""
    repo_hygiene = load_repo_hygiene()
    assert repo_hygiene.scan_docv2_ordinal_collision(tmp_path) == []


def test_scan_macos_ghost_git_refs_detects_space_numbered_file(tmp_path):
    """Files like .git/refs/heads/main 2 must be flagged as ghost refs."""
    repo_hygiene = load_repo_hygiene()
    refs_heads = tmp_path / ".git" / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (refs_heads / "main").write_text("56f2a6d7b63e8853b814d32f970b62971dc7768c\n")
    (refs_heads / "main 2").write_text("56f2a6d7b63e8853b814d32f970b62971dc7768c\n")
    errors = repo_hygiene.scan_macos_ghost_git_refs(tmp_path)
    assert len(errors) == 1
    assert "main 2" in errors[0]
    assert "ghost git ref" in errors[0]


def test_scan_macos_ghost_git_refs_detects_branch_with_number(tmp_path):
    """Subdirectory refs like .git/refs/heads/feat/my-branch 3 are caught."""
    repo_hygiene = load_repo_hygiene()
    refs_feat = tmp_path / ".git" / "refs" / "heads" / "feat"
    refs_feat.mkdir(parents=True)
    (refs_feat / "my-branch 3").write_text("abcdef1234567890abcdef1234567890abcdef12\n")
    errors = repo_hygiene.scan_macos_ghost_git_refs(tmp_path)
    assert len(errors) == 1
    assert "my-branch 3" in errors[0]


def test_scan_macos_ghost_git_refs_clean_returns_empty(tmp_path):
    """Repos with normal ref names must not flag any errors."""
    repo_hygiene = load_repo_hygiene()
    refs_heads = tmp_path / ".git" / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (refs_heads / "main").write_text("56f2a6d7b63e8853b814d32f970b62971dc7768c\n")
    (refs_heads / "feat-my-branch").write_text("abcdef1234567890abcdef1234567890abcdef12\n")
    assert repo_hygiene.scan_macos_ghost_git_refs(tmp_path) == []


def test_scan_macos_ghost_git_refs_no_git_dir(tmp_path):
    """Repos without a .git/refs dir must not error."""
    repo_hygiene = load_repo_hygiene()
    assert repo_hygiene.scan_macos_ghost_git_refs(tmp_path) == []


def test_identity_check_script_is_shell_valid():
    """scripts/git/check_identity.sh passes ``bash -n`` syntax checking."""
    subprocess.check_call([find_bash(), "-n", "scripts/git/check_identity.sh"], cwd=ROOT)


def test_identity_enforcement_is_scoped_to_cursor(monkeypatch):
    """Identity enforcement applies only to Cursor agents; humans/Codex/Claude
    pass through. Mirrors is_cursor_agent() in scripts/git/check_identity.sh."""
    repo_hygiene = load_repo_hygiene()
    for var in ("CURSOR_AGENT", "CURSOR_TRACE_ID", "CURSOR_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)

    bad = ("Random Person", "random@gmail.com")
    # Non-Cursor environment: not detected as Cursor -> identity not enforced.
    assert repo_hygiene.is_cursor_environment(*bad) is False
    # Any Cursor env var present -> detected -> identity enforced.
    monkeypatch.setenv("CURSOR_AGENT", "1")
    assert repo_hygiene.is_cursor_environment(*bad) is True
    monkeypatch.delenv("CURSOR_AGENT", raising=False)
    # Cursor-flavored identity is a positive signal even without env vars.
    assert repo_hygiene.is_cursor_environment("Cursor Agent", "cursoragent@cursor.com") is True


# ── repo_relative (new helper in repo_hygiene.py) ────────────────────────────

def test_repo_relative_returns_posix_string(tmp_path):
    """repo_relative returns a forward-slash path for a nested file."""
    repo_hygiene = load_repo_hygiene()
    nested = tmp_path / "some" / "nested" / "file.txt"
    result = repo_hygiene.repo_relative(nested, tmp_path)
    assert result == "some/nested/file.txt"
    assert "\\" not in result


def test_repo_relative_direct_child(tmp_path):
    """repo_relative returns just the file name for a direct child."""
    repo_hygiene = load_repo_hygiene()
    child = tmp_path / "file.txt"
    assert repo_hygiene.repo_relative(child, tmp_path) == "file.txt"


def test_repo_relative_deep_git_path(tmp_path):
    """repo_relative keeps a space-numbered ref path inside the git directory, forward slashes."""
    repo_hygiene = load_repo_hygiene()
    ref = tmp_path / ".git" / "refs" / "heads" / "main 2"
    result = repo_hygiene.repo_relative(ref, tmp_path)
    assert result == ".git/refs/heads/main 2"
    assert "\\" not in result


def test_scan_stale_git_locks_paths_use_posix_separators(tmp_path):
    """Regression: scan_stale_git_locks must emit forward-slash paths on all platforms."""
    repo_hygiene = load_repo_hygiene()
    lock_dir = tmp_path / ".git" / "refs" / "heads"
    lock_dir.mkdir(parents=True)
    (lock_dir / "feature.lock").write_text("", encoding="utf-8")
    _age_lock_file(lock_dir / "feature.lock", repo_hygiene.STALE_LOCK_AGE_SECONDS + 60)

    errors = repo_hygiene.scan_stale_git_locks(tmp_path)

    assert len(errors) == 1
    # Path component separator must be forward slash.
    assert ".git/refs/heads/feature.lock" in errors[0]
    assert "\\" not in errors[0]


def test_scan_macos_dedup_dirs_paths_use_posix_separators(tmp_path):
    """Regression: scan_macos_dedup_dirs must emit forward-slash paths for the rel path."""
    repo_hygiene = load_repo_hygiene()
    sub = tmp_path / "src"
    sub.mkdir()
    (sub / "lib 2").mkdir()

    errors = repo_hygiene.scan_macos_dedup_dirs(tmp_path)

    assert len(errors) == 1
    # The rel path portion uses forward slashes (the message also contains a
    # literal '\' in the gitignore pattern hint, which is expected and acceptable).
    assert "src/lib 2" in errors[0]


def test_scan_macos_ghost_git_refs_paths_use_posix_separators(tmp_path):
    """Regression: scan_macos_ghost_git_refs must emit forward-slash paths."""
    repo_hygiene = load_repo_hygiene()
    refs = tmp_path / ".git" / "refs" / "heads"
    refs.mkdir(parents=True)
    (refs / "main 2").write_text("abc123\n", encoding="utf-8")

    errors = repo_hygiene.scan_macos_ghost_git_refs(tmp_path)

    assert len(errors) == 1
    assert ".git/refs/heads/main 2" in errors[0]
    assert "\\" not in errors[0]


def test_check_git_internal_junk_paths_use_posix_separators(tmp_path):
    """Regression: check_git_internal_junk must emit forward-slash paths."""
    repo_hygiene = load_repo_hygiene()
    refs_dir = tmp_path / ".git" / "refs" / "heads"
    refs_dir.mkdir(parents=True)
    (refs_dir / ".DS_Store").write_text("", encoding="utf-8")

    errors = repo_hygiene.check_git_internal_junk(tmp_path)

    assert len(errors) == 1
    assert ".git/refs/heads/.DS_Store" in errors[0]
    assert "\\" not in errors[0]


# ── find_bash (new helper in test_repo_hygiene.py) ───────────────────────────

def test_find_bash_returns_existing_file(tmp_path, monkeypatch):
    """find_bash() must return a path to an existing file.

    Uses monkeypatching so the outcome is deterministic regardless of what
    binaries happen to be installed on the executing machine -- avoiding
    cross-runner flakiness (e.g. Windows runners without Git Bash on PATH).
    """
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", str(fake_bash))
    bash = find_bash()
    assert Path(bash).is_file(), f"find_bash() returned non-existent path: {bash}"


def test_find_bash_prefers_hermes_git_bash_path(tmp_path, monkeypatch):
    """When HERMES_GIT_BASH_PATH points at a real file, find_bash() returns it."""
    fake_bash = tmp_path / "bash"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", str(fake_bash))
    assert find_bash() == str(fake_bash)


def test_find_bash_ignores_nonexistent_hermes_git_bash_path(tmp_path, monkeypatch):
    """HERMES_GIT_BASH_PATH pointing at a missing file must be skipped.

    Monkeypatches shutil.which so the fallback returns a deterministic
    result instead of depending on machine-installed binaries.
    """
    monkeypatch.setenv("HERMES_GIT_BASH_PATH", "/no/such/bash.exe")
    # Inject a fake which()-found bash so the result is machine-independent.
    fake_bash = tmp_path / "bash_from_which"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake_bash) if name == "bash" else None)
    result = find_bash()
    assert result == str(fake_bash)


def test_find_bash_falls_back_without_env_var(tmp_path, monkeypatch):
    """Without HERMES_GIT_BASH_PATH, find_bash() falls back to shutil.which.

    Monkeypatches shutil.which to a deterministic fake so the test passes
    on any runner (including Windows without Git Bash installed).
    """
    monkeypatch.delenv("HERMES_GIT_BASH_PATH", raising=False)
    fake_bash = tmp_path / "bash_fallback"
    fake_bash.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake_bash) if name == "bash" else None)
    result = find_bash()
    assert result == str(fake_bash)


# ── check_workflow_permissions ───────────────────────────────────────────────
# check_workflow_permissions() flags GitHub Actions workflows that use a
# write-capable action/command (WORKFLOW_WRITE_MARKERS) but do not declare an
# explicit write permission. The PR added "issues: write" as a third accepted
# permission alongside the pre-existing "contents: write" and
# "pull-requests: write".

def _write_workflow(tmp_path: Path, name: str, text: str) -> Path:
    """Write a workflow file under the GitHub workflows directory and return its path."""
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True, exist_ok=True)
    path = workflow_dir / name
    path.write_text(text, encoding="utf-8")
    return path


def test_workflow_permissions_no_workflow_dir_returns_empty(tmp_path):
    """Reports nothing when the repo has no workflows directory."""
    repo_hygiene = load_repo_hygiene()
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_empty_workflow_dir_returns_empty(tmp_path):
    """Reports nothing when the workflows directory is empty."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_ignores_workflows_without_write_markers(tmp_path):
    """A workflow that never writes (no marker present) is not flagged even
    without any declared permissions block."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "readonly.yml",
        "name: CI\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n"
        "    steps:\n      - run: pytest\n",
    )
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_flags_gh_pr_marker_without_permissions(tmp_path):
    """Flags a workflow that runs ``gh pr`` without declaring any write permission."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "ci.yml",
        "name: CI\non: [push]\njobs:\n  release:\n    runs-on: ubuntu-latest\n"
        "    steps:\n      - run: gh pr create --title x\n",
    )
    errors = repo_hygiene.check_workflow_permissions(tmp_path)
    assert errors == [
        "workflow may write but lacks explicit write permission: .github/workflows/ci.yml"
    ]


def test_workflow_permissions_accepts_contents_write(tmp_path):
    """Accepts a write-marker workflow that declares contents: write."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "release.yml",
        "name: Release\npermissions:\n  contents: write\n"
        "jobs:\n  release:\n    steps:\n      - run: gh release create\n",
    )
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_accepts_pull_requests_write(tmp_path):
    """Accepts a write-marker workflow that declares pull-requests: write."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "pr.yml",
        "name: PR bot\npermissions:\n  pull-requests: write\n"
        "jobs:\n  bot:\n    steps:\n      - uses: peter-evans/create-pull-request@v6\n",
    )
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_accepts_issues_write(tmp_path):
    """'issues: write' alone satisfies the
    write-permission requirement (previously only contents/pull-requests were
    accepted, which would have wrongly flagged issue-commenting workflows)."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "comment.yml",
        "name: Comment bot\npermissions:\n  issues: write\n"
        "jobs:\n  bot:\n    steps:\n      - run: gh pr comment 1 --body hi\n",
    )
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_workflow_permissions_flags_when_only_read_permission_present(tmp_path):
    """A 'contents: read' permission must NOT satisfy the write requirement."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "push.yml",
        "name: Push\npermissions:\n  contents: read\n"
        "jobs:\n  push:\n    steps:\n      - run: git push origin main\n",
    )
    errors = repo_hygiene.check_workflow_permissions(tmp_path)
    assert errors == [
        "workflow may write but lacks explicit write permission: .github/workflows/push.yml"
    ]


def test_workflow_permissions_flags_when_only_issues_read_present(tmp_path):
    """'issues: read' must not be mistaken for 'issues: write' via substring
    matching (regression against a naive 'in' check on a shared prefix)."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "issues.yml",
        "name: Issue bot\npermissions:\n  issues: read\n"
        "jobs:\n  bot:\n    steps:\n      - run: gh release create\n",
    )
    errors = repo_hygiene.check_workflow_permissions(tmp_path)
    assert len(errors) == 1
    assert "issues.yml" in errors[0]


@pytest.mark.parametrize(
    "marker",
    [
        "softprops/action-gh-release",
        "peter-evans/create-pull-request",
        "gh pr",
        "gh release",
        "git push",
    ],
)
def test_workflow_permissions_each_marker_triggers_needs_write(tmp_path, marker):
    """Every entry in WORKFLOW_WRITE_MARKERS must independently trigger the
    write-permission requirement when no permission is declared."""
    repo_hygiene = load_repo_hygiene()
    assert marker in repo_hygiene.WORKFLOW_WRITE_MARKERS
    _write_workflow(
        tmp_path,
        "marker.yml",
        f"name: Marker\njobs:\n  job:\n    steps:\n      - run: {marker}\n",
    )
    errors = repo_hygiene.check_workflow_permissions(tmp_path)
    assert errors == [
        "workflow may write but lacks explicit write permission: .github/workflows/marker.yml"
    ]


@pytest.mark.parametrize(
    "permission",
    ["contents: write", "pull-requests: write", "issues: write"],
)
def test_workflow_permissions_any_of_three_permissions_satisfies_every_marker(
    tmp_path, permission
):
    """Each of the three accepted permissions must satisfy every write marker,
    not just a subset."""
    repo_hygiene = load_repo_hygiene()
    for marker in repo_hygiene.WORKFLOW_WRITE_MARKERS:
        workflow_dir = tmp_path / ".github" / "workflows"
        if workflow_dir.exists():
            shutil.rmtree(workflow_dir)
        _write_workflow(
            tmp_path,
            "w.yml",
            f"name: W\npermissions:\n  {permission}\n"
            f"jobs:\n  job:\n    steps:\n      - run: {marker}\n",
        )
        assert repo_hygiene.check_workflow_permissions(tmp_path) == [], (
            f"permission {permission!r} should satisfy marker {marker!r}"
        )


def test_workflow_permissions_multiple_files_report_each_violation(tmp_path):
    """Reports each violating workflow file separately and skips the compliant one."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "a.yml",
        "name: A\njobs:\n  job:\n    steps:\n      - run: git push origin main\n",
    )
    _write_workflow(
        tmp_path,
        "b.yml",
        "name: B\npermissions:\n  contents: write\n"
        "jobs:\n  job:\n    steps:\n      - run: gh release create\n",
    )
    _write_workflow(
        tmp_path,
        "c.yml",
        "name: C\njobs:\n  job:\n    steps:\n      - run: gh pr create\n",
    )

    errors = repo_hygiene.check_workflow_permissions(tmp_path)

    # Files are processed in sorted glob order: a.yml, b.yml (clean), c.yml.
    assert errors == [
        "workflow may write but lacks explicit write permission: .github/workflows/a.yml",
        "workflow may write but lacks explicit write permission: .github/workflows/c.yml",
    ]


def test_workflow_permissions_matches_yaml_extension_too(tmp_path):
    """The glob '*.y*ml' must match both .yml and .yaml workflow files."""
    repo_hygiene = load_repo_hygiene()
    _write_workflow(
        tmp_path,
        "release.yaml",
        "name: Release\njobs:\n  job:\n    steps:\n      - run: gh release create\n",
    )
    errors = repo_hygiene.check_workflow_permissions(tmp_path)
    assert errors == [
        "workflow may write but lacks explicit write permission: .github/workflows/release.yaml"
    ]


def test_workflow_permissions_ignores_non_workflow_files(tmp_path):
    """Non-YAML files in the workflows directory must be ignored entirely."""
    repo_hygiene = load_repo_hygiene()
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    (workflow_dir / "notes.txt").write_text("gh pr create\n", encoding="utf-8")
    assert repo_hygiene.check_workflow_permissions(tmp_path) == []


def test_placeholder_does_not_hide_another_value_on_the_line(tmp_path):
    """An env placeholder on a line does not hide a phone number that follows it."""
    hygiene = load_repo_hygiene()
    placeholder = '{"apiKey":"${env:PROVIDER_KEY}"}'
    path = tmp_path / "settings.json"
    path.write_text(placeholder, encoding="utf-8")
    assert hygiene.scan_tracked_secrets(tmp_path, [path.name]) == []
    phone = "44" + "7700" + "900123"
    path.write_text(placeholder[:-1] + ',"allowFrom":["+' + phone + '"]}', encoding="utf-8")
    errors = hygiene.scan_tracked_secrets(tmp_path, [path.name])
    assert len(errors) == 1 and "phone_number" in errors[0]


def test_scan_tracked_secrets_blocks_real_looking_phone_numbers(tmp_path):
    """Numbers are assembled here so that this file never holds a literal one."""
    repo_hygiene = load_repo_hygiene()
    digits = "44" + "7700" + "900123"
    blocked = {
        "channel.json": '{"allowFrom": ["whatsapp:+' + digits + '"]}',
        "bare_channel.md": "owner is tel:" + digits,
        "plus.md": "Your number (+" + digits + ") is the owner.",
        "spaced.md": "Call +" + " ".join(["44", "770", "090", "0123"]) + " today.",
        "grouped.md": "Call +" + " ".join(["44", "7700", "900123"]) + " today.",
        "pairs.md": "tel +" + " ".join(["33", "1", "99", "00", "12", "34"]),
        "trunk.md": "+" + "44 (0)" + " ".join(["7700", "900123"]),
        "channel_spaced.md": "whatsapp:+" + "-".join(["44", "7700", "900123"]),
        "joined.md": "Call +" + "447700" + " " + "900123",
        "channel_joined.md": "whatsapp:+" + "447700" + " " + "900123",
        "paren.md": "Call +" + "44(7700)" + " " + "900123",
        "channel_paren.md": "whatsapp:+" + "44(7700)" + " " + "900123",
        # A number stays a number when more digits follow it on the line.
        "listed.md": "tel:" + digits + " " + digits,
        "trailing.md": "+" + digits + " 2026",
        "double.md": "Call +" + "44" + "  (7700)  " + "900123",
        # A year or a short suffix written after a grouped number does not hide it.
        "then_year.md": "+" + " ".join(["44", "7700", "900123", "2026"]),
        "channel_then_year.md": "whatsapp:+" + " ".join(["44", "7700", "900123", "2026"]),
        "then_suffix.md": "+" + " ".join(["44", "7700", "900123", "12", "345"]),
        # A date-shaped prefix must not exempt a longer digit run.
        "date_prefix.md": "tel:+" + "2011-12-31" + "1234",
        # The fictional range excuses only itself, never a number written after it.
        "fiction_then_number.md": "whatsapp:+" + "1202" + "555" + "0143" + " " + digits,
        "fiction_then_split_number.md": "whatsapp:+" + "1202" + "555" + "0143" + " " + " ".join(["44", "770", "090", "012", "3"]),
    }
    allowed = {
        "fiction_split.md": "+" + " ".join(["1", "202", "555", "01", "43"]),
        "fiction_year.md": "+" + "1202" + "555" + "0143" + " 2026",
        "env.json": '{"allowFrom": ["${env:OPENCLAW_OWNER_ID}"]}',
        "placeholder.md": "whatsapp:<YOUR_NUMBER_E164>",
        "fiction.md": "whatsapp:+" + "1202" + "555" + "0143",
        "math.py": "total = base+" + "1700000000" + "\nwhen = (a)+" + "1700000000",
        "telegram.md": "telegram:123456789",
        "fiction_spaced.md": "+" + " ".join(["1", "(202)", "555-0143"]),
        "dated.diff": "+" + "2026-11-28 notes",
        "stamped.diff": "+" + "2026-11-28 10:00 started",
        "sizes.md": "up +100 200 more, then +1 000 000 rows",
        "overlong.md": "+" + " ".join(["12", "3456", "7890", "1234", "5678"]),
    }
    for name, text in {**blocked, **allowed}.items():
        (tmp_path / name).write_text(text + "\n", encoding="utf-8")

    errors = repo_hygiene.scan_tracked_secrets(tmp_path, sorted([*blocked, *allowed]))

    assert sorted(error.split(": ")[1].split(":")[0] for error in errors) == sorted(blocked)
    assert all("phone_number" in error and digits not in error for error in errors)


def test_registered_private_phone_is_blocked_even_without_a_prefix(tmp_path, monkeypatch):
    """Blocks a registry-listed bare phone number that has no channel prefix."""
    repo_hygiene = load_repo_hygiene()
    digits = "44" + "7700" + "900456"
    registry = tmp_path / "verboten.local"
    registry.write_text(f"private_phone={digits}\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    script = tmp_path / "verify.sh"
    script.write_text(f"for sentinel in '{digits}'; do :; done\n", encoding="utf-8")

    errors = repo_hygiene.scan_private_verboten_literals(tmp_path, ["verify.sh"])

    assert errors == ["private verboten literal in tracked file: verify.sh:1"]


def test_registered_private_phone_matches_grouped_in_exempt_file(tmp_path, monkeypatch):
    """Matches a registry phone written in groups, even in an identity-exempt file."""
    hygiene = load_repo_hygiene()
    digits = "44" + "7700" + "900456"
    registry = tmp_path / "verboten.local"
    registry.write_text(f"private_phone={digits}\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    path = next(iter(hygiene.IDENTITY_DOC_EXCEPTIONS))
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(" ".join(["44", "7700", "900456"]), encoding="utf-8")
    assert hygiene.scan_private_verboten_literals(tmp_path, [path]) == [f"private verboten literal in tracked file: {path}:1"]


def test_scanning_a_long_run_of_short_groups_takes_linear_time(tmp_path):
    """Scanning a very long run of short digit groups finishes in under two seconds."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / "long.md").write_text("+" + "12" + " 3" * 60000 + "\n", encoding="utf-8")
    started = time.monotonic()
    repo_hygiene.scan_tracked_secrets(tmp_path, ["long.md"])
    assert time.monotonic() - started < 2.0


def _run_hygiene_in_tmp_repo(tmp_path: Path, registry_text: str | None, required: bool):
    """Run the hygiene CLI in a temp git repo with a clean environment and chosen registry."""
    repo = tmp_path / "repo"
    repo.mkdir()
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\n\tname = t\n\temail = t@example.invalid\n", encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_") and k not in ("OPENCLAW_ROOT", "GITHUB_ACTIONS", "OPENCLAW_PRIVATE_LITERALS_REQUIRED")
    }
    env["GIT_CONFIG_GLOBAL"] = str(gitconfig)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    registry = tmp_path / "registry.local"
    if registry_text is not None:
        registry.write_text(registry_text, encoding="utf-8")
    env["OPENCLAW_VERBOTEN_LITERALS"] = str(registry)
    if required:
        env["OPENCLAW_PRIVATE_LITERALS_REQUIRED"] = "1"
    for args in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
    (repo / "note.txt").write_text("plain\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    return subprocess.run(
        [sys.executable, str(HYGIENE_PATH), str(repo)],
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def test_required_mode_with_missing_registry_fails_closed(tmp_path):
    """Required mode with no registry file exits non-zero with the incomplete-registry error."""
    result = _run_hygiene_in_tmp_repo(tmp_path, None, required=True)
    assert result.returncode != 0
    assert "private literal registry missing or incomplete" in result.stderr


def test_required_mode_with_incomplete_registry_fails_closed(tmp_path):
    """Required mode with a registry missing required keys exits non-zero."""
    result = _run_hygiene_in_tmp_repo(tmp_path, "verboten_word=zzsample\n", required=True)
    assert result.returncode != 0
    assert "private literal registry missing or incomplete" in result.stderr


def test_optional_mode_with_missing_registry_does_not_add_registry_error(tmp_path):
    """Optional mode with no registry file adds no registry error."""
    result = _run_hygiene_in_tmp_repo(tmp_path, None, required=False)
    assert "private literal registry missing or incomplete" not in result.stderr


# Content that trips several NON-private-literal checks. Built from escapes and concatenation so this
# test file itself carries no home path, mojibake, bidi control or secret-shaped literal.
_TRIGGER_CONTENT = (
    "see " + "/home/" + "alice/project/notes\n"
    "caf\u00c3\u00a9 broken\n"
    "bidi \u202e here\n"
    "key AIza" + "A" * 24 + "\n"
    "[link](/abs/path.md)\n"
)
_STEM_PATH = "dir/zzmachinestem-notes.md"
_PLAIN_PATH = "dir/plain.md"


def _stem_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[str]) -> Path:
    """Create a repo dir with ``names`` holding the trigger content and a stem registry."""
    registry = tmp_path / "registry.local"
    registry.write_text("forbidden_attribution=zzmachinestem\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(registry))
    repo = tmp_path / "repo"
    for name in names:
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_TRIGGER_CONTENT, encoding="utf-8")
    return repo


def _path_scanners(repo_hygiene: ModuleType, repo: Path, files: list[str]) -> dict[str, list[str]]:
    """Run every non-private-literal scanner that prints a tracked path on ``files``."""
    return {
        "personal": repo_hygiene.scan_personal_paths(repo, files),
        "mojibake": repo_hygiene.scan_mojibake(repo, files),
        "bidi": repo_hygiene.scan_bidi_controls(repo, files),
        "secrets": repo_hygiene.scan_tracked_secrets(repo, files),
        "links": repo_hygiene.check_markdown_link_hygiene(repo, files),
    }


def test_non_private_literal_findings_withhold_registered_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Personal-path, mojibake, bidi, secret and link findings withhold a registered pathname."""
    repo = _stem_repo(tmp_path, monkeypatch, [_STEM_PATH])
    repo_hygiene = load_repo_hygiene()

    results = _path_scanners(repo_hygiene, repo, [_STEM_PATH])

    assert all(results.values()), results
    for name, errors in results.items():
        output = "\n".join(errors)
        assert "<withheld-path-" in output, name
        assert "zzmachinestem" not in output, name


def test_non_private_literal_findings_keep_ordinary_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary file with the same content still shows its real path and line."""
    repo = _stem_repo(tmp_path, monkeypatch, [_PLAIN_PATH])
    repo_hygiene = load_repo_hygiene()

    results = _path_scanners(repo_hygiene, repo, [_PLAIN_PATH])

    assert "dir/plain.md:1" in "\n".join(results["personal"])
    assert "dir/plain.md:2" in "\n".join(results["mojibake"])
    assert "dir/plain.md:3" in "\n".join(results["bidi"])
    assert "dir/plain.md:4" in "\n".join(results["secrets"])
    assert "dir/plain.md" in "\n".join(results["links"])
    assert not any("<withheld-path-" in line for errors in results.values() for line in errors)


def test_shared_redactor_reuses_one_label_across_scanners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One redactor passed to several scanners gives the same path the same label."""
    repo = _stem_repo(tmp_path, monkeypatch, [_STEM_PATH])
    (repo / _STEM_PATH).write_text(_TRIGGER_CONTENT + "zzmachinestem\n", encoding="utf-8")
    repo_hygiene = load_repo_hygiene()
    registry = repo_hygiene.private_literal_gate.load_registry(repo)
    redactor = repo_hygiene.private_literal_gate.PathRedactor(registry)
    # Pre-show a different sensitive path so label 1 is taken: a scanner that ignored the shared
    # redactor and built a fresh one would report label 1 for _STEM_PATH instead of 2.
    assert redactor.show("dir/zzmachinestem-other.md") == "<withheld-path-1>"

    personal = repo_hygiene.scan_personal_paths(repo, [_STEM_PATH], redactor=redactor)
    mojibake = repo_hygiene.scan_mojibake(repo, [_STEM_PATH], redactor=redactor)
    literals = repo_hygiene.scan_private_verboten_literals(
        repo, [_STEM_PATH], redactor=redactor, registry=registry
    )

    for errors in (personal, mojibake, literals):
        joined = "\n".join(errors)
        assert "<withheld-path-2>" in joined
        assert "<withheld-path-1>" not in joined


def test_non_private_literal_findings_escape_newline_in_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newline in a filename is escaped in every finding, even with no registry at all."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent.local"))
    repo = tmp_path / "repo"
    name = "dir/line\nbreak.md"
    (repo / "dir").mkdir(parents=True)
    (repo / name).write_text(_TRIGGER_CONTENT, encoding="utf-8")
    repo_hygiene = load_repo_hygiene()

    results = _path_scanners(repo_hygiene, repo, [name])

    for key, errors in results.items():
        assert errors, key
        for error in errors:
            assert "line\\nbreak.md" in error, (key, error)
            assert "\n" not in error, (key, error)


def test_main_withholds_registered_paths_in_every_message(tmp_path: Path) -> None:
    """The CLI shows a registered pathname only as a label in errors and status lines."""
    repo = tmp_path / "repo"
    repo.mkdir()
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("[user]\n\tname = t\n\temail = t@example.invalid\n", encoding="utf-8")
    registry = tmp_path / "registry.local"
    registry.write_text("forbidden_attribution=zzmachinestem\n", encoding="utf-8")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GIT_")
        and k not in ("OPENCLAW_ROOT", "GITHUB_ACTIONS", "OPENCLAW_PRIVATE_LITERALS_REQUIRED")
    }
    env.update(
        GIT_CONFIG_GLOBAL=str(gitconfig),
        GIT_CONFIG_NOSYSTEM="1",
        OPENCLAW_VERBOTEN_LITERALS=str(registry),
    )
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    for name in (_STEM_PATH, _PLAIN_PATH):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(_TRIGGER_CONTENT, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)

    result = subprocess.run(
        [sys.executable, str(HYGIENE_PATH), str(repo)],
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "zzmachinestem" not in combined
    assert "<withheld-path-" in result.stderr
    assert "dir/plain.md:1" in result.stderr

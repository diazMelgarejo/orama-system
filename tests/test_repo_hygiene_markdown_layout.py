"""Markdown and repository-layout checks: link hygiene, size warnings, stale skill
refs, macOS dedup dirs, doc-v2 ordinal collisions and ghost git refs."""
from __future__ import annotations

from pathlib import Path

from repo_hygiene_testlib import load_repo_hygiene


def test_markdown_link_hygiene_blocks_absolute_paths(tmp_path: Path) -> None:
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


def test_markdown_size_warnings_for_changed_files(tmp_path: Path) -> None:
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


def test_stale_skill_path_refs_are_blocked_in_hidden_tracked_files(tmp_path: Path) -> None:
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


def test_scan_macos_dedup_dirs_detects_finder_dedup(tmp_path: Path) -> None:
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


def test_scan_macos_dedup_dirs_clean_tree_returns_empty(tmp_path: Path) -> None:
    """Reports nothing for a tree without dedup directories."""
    repo_hygiene = load_repo_hygiene()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "foo2.py").write_text("x = 1\n", encoding="utf-8")

    assert repo_hygiene.scan_macos_dedup_dirs(tmp_path) == []


def test_scan_docv2_ordinal_collision_detects_duplicate_prefix(tmp_path: Path) -> None:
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


def test_scan_docv2_ordinal_collision_three_way_collision(tmp_path: Path) -> None:
    """Three files with the same prefix produce exactly one error (per prefix)."""
    repo_hygiene = load_repo_hygiene()
    docv2 = tmp_path / "docs" / "v2"
    docv2.mkdir(parents=True)
    for slug in ("18-a.md", "18-b.md", "18-c.md"):
        (docv2 / slug).write_text("# x\n", encoding="utf-8")

    errors = repo_hygiene.scan_docv2_ordinal_collision(tmp_path)

    assert len(errors) == 1
    assert "18" in errors[0]


def test_scan_docv2_ordinal_collision_clean_returns_empty(tmp_path: Path) -> None:
    """Distinct ordinal prefixes (00, 01, 22) with unique slugs are accepted."""
    repo_hygiene = load_repo_hygiene()
    docv2 = tmp_path / "docs" / "v2"
    docv2.mkdir(parents=True)
    for i, slug in enumerate(["00-context.md", "01-kernel.md", "22-worktrees.md"]):
        (docv2 / slug).write_text(f"# {i}\n", encoding="utf-8")

    assert repo_hygiene.scan_docv2_ordinal_collision(tmp_path) == []


def test_scan_docv2_ordinal_collision_no_docv2_dir(tmp_path: Path) -> None:
    """Repos without docs/v2/ must not error."""
    repo_hygiene = load_repo_hygiene()
    assert repo_hygiene.scan_docv2_ordinal_collision(tmp_path) == []


def test_scan_macos_ghost_git_refs_detects_space_numbered_file(tmp_path: Path) -> None:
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


def test_scan_macos_ghost_git_refs_detects_branch_with_number(tmp_path: Path) -> None:
    """Subdirectory refs like .git/refs/heads/feat/my-branch 3 are caught."""
    repo_hygiene = load_repo_hygiene()
    refs_feat = tmp_path / ".git" / "refs" / "heads" / "feat"
    refs_feat.mkdir(parents=True)
    (refs_feat / "my-branch 3").write_text("abcdef1234567890abcdef1234567890abcdef12\n")
    errors = repo_hygiene.scan_macos_ghost_git_refs(tmp_path)
    assert len(errors) == 1
    assert "my-branch 3" in errors[0]


def test_scan_macos_ghost_git_refs_clean_returns_empty(tmp_path: Path) -> None:
    """Repos with normal ref names must not flag any errors."""
    repo_hygiene = load_repo_hygiene()
    refs_heads = tmp_path / ".git" / "refs" / "heads"
    refs_heads.mkdir(parents=True)
    (refs_heads / "main").write_text("56f2a6d7b63e8853b814d32f970b62971dc7768c\n")
    (refs_heads / "feat-my-branch").write_text("abcdef1234567890abcdef1234567890abcdef12\n")
    assert repo_hygiene.scan_macos_ghost_git_refs(tmp_path) == []


def test_scan_macos_ghost_git_refs_no_git_dir(tmp_path: Path) -> None:
    """Repos without a .git/refs dir must not error."""
    repo_hygiene = load_repo_hygiene()
    assert repo_hygiene.scan_macos_ghost_git_refs(tmp_path) == []

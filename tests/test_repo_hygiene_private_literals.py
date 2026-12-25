"""Private verboten-literal scanning, registry loading (required/optional modes) and
withholding of registered paths from every finding message."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from repo_hygiene_testlib import HYGIENE_PATH, load_repo_hygiene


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


def test_registered_private_phone_is_blocked_even_without_a_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def test_registered_private_phone_matches_grouped_in_exempt_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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


def _run_hygiene_in_tmp_repo(
    tmp_path: Path, registry_text: str | None, required: bool
) -> subprocess.CompletedProcess[str]:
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


def test_required_mode_with_missing_registry_fails_closed(tmp_path: Path) -> None:
    """Required mode with no registry file exits non-zero with the incomplete-registry error."""
    result = _run_hygiene_in_tmp_repo(tmp_path, None, required=True)
    assert result.returncode != 0
    assert "private literal registry missing or incomplete" in result.stderr


def test_required_mode_with_incomplete_registry_fails_closed(tmp_path: Path) -> None:
    """Required mode with a registry missing required keys exits non-zero."""
    result = _run_hygiene_in_tmp_repo(tmp_path, "verboten_word=zzsample\n", required=True)
    assert result.returncode != 0
    assert "private literal registry missing or incomplete" in result.stderr


def test_optional_mode_with_missing_registry_does_not_add_registry_error(tmp_path: Path) -> None:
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


def _write_or_stand_in(monkeypatch: pytest.MonkeyPatch, target: Path, text: str) -> None:
    """Write ``text`` to ``target``; where the OS refuses the name, serve those reads from a stand-in."""
    try:
        target.write_text(text, encoding="utf-8")
        return
    except OSError:
        stand_in = target.parent / "stand-in"
        stand_in.write_text(text, encoding="utf-8")
    for method in ("is_file", "read_bytes", "read_text"):
        real = getattr(Path, method)
        monkeypatch.setattr(
            Path,
            method,
            lambda path, *a, _real=real, **k: _real(stand_in if path == target else path, *a, **k),
        )


def test_non_private_literal_findings_escape_newline_in_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A newline in a filename is escaped in every finding, even with no registry at all."""
    monkeypatch.setenv("OPENCLAW_VERBOTEN_LITERALS", str(tmp_path / "absent.local"))
    repo = tmp_path / "repo"
    name = "dir/line\nbreak.md"
    (repo / "dir").mkdir(parents=True)
    _write_or_stand_in(monkeypatch, repo / name, _TRIGGER_CONTENT)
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


@pytest.mark.parametrize("hostile_index", [False, True], ids=["clean", "alternate-index"])
def test_production_exemptions_match_hygiene_and_apply_to_staged_blobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], hostile_index: bool
) -> None:
    """The indexed production list preserves hygiene's policy and still blocks other paths."""
    from test_private_literal_gate import GATE, IDENTITY_REGISTRY, LOCAL_ENV_VARS, _registry, _run_git, _staged_repo, gate

    if hostile_index:
        monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "absent-index"))
    # The staged-repo helpers already remove these variables from their subprocesses.
    # The loader invokes git itself, so it must see the same repository and index.
    for name in LOCAL_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    list_path = "scripts/review/identity_exempt_paths.txt"
    production_list = (GATE.parents[2] / list_path).read_text(encoding="utf-8")
    _registry(tmp_path, monkeypatch, IDENTITY_REGISTRY)
    approved = load_repo_hygiene().IDENTITY_DOC_EXCEPTIONS
    repo = _staged_repo(tmp_path, {list_path: production_list, **{path: "zzowner\n" for path in approved}})
    exemptions = gate.load_identity_exempt_list(repo, list_path, staged=True)
    assert exemptions == approved
    args = ["--staged", "--repo", str(repo), "--identity-exempt-list", list_path]
    assert gate.main(args) == 0
    (repo / "notes.md").write_text("zzowner\n", encoding="utf-8")
    _run_git(repo, "add", "--", "notes.md")
    assert gate.main(args) == 1
    assert "private verboten literal in notes.md:1" in capsys.readouterr().err

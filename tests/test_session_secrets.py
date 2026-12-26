"""Session-only, write-only key entry, sealed with the user's own key (1 key = 1 user).

Values are encrypted at rest with AES-256-GCM under a key that identifies one user, never sent back out, and the
session file is private. The control-plane token is the development-mode key; a multi-user deployment injects a key
provider that returns each authenticated user's own key.
"""

from __future__ import annotations

import importlib.util
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO

import pytest

from orama_system.session_secrets import (
    ControlPlaneKeyProvider,
    SessionSecrets,
    SessionSecretsError,
    StaticKeyProvider,
)

SECRET = "sk-test-value-0123456789"
KEY_A = bytes(range(32))
KEY_B = bytes(range(1, 33))


def _store(tmp_path, sid="abc123def456", user="user-a", key=KEY_A):
    return SessionSecrets(tmp_path / "state", StaticKeyProvider(user, key), session_id=sid)


def _system_tool(name: str) -> str:
    return str(Path(os.environ["SystemRoot"]) / "System32" / name)


def _acl(path: Path, scratch: Path) -> str:
    """The real access list in SDDL form, as Windows' own icacls saves it (not through the code under test)."""
    saved = scratch / "acl.txt"
    subprocess.run([_system_tool("icacls.exe"), str(path), "/save", str(saved)], check=True, capture_output=True, timeout=30)
    sddl = saved.read_text(encoding="utf-16-le").splitlines()[1]
    saved.unlink()
    return sddl


def _current_sid() -> str:
    out = subprocess.run(
        [_system_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True, timeout=30
    ).stdout
    return re.search(r"S-1-[0-9-]+", out).group(0)


def _assert_private(path: Path, scratch: Path) -> None:
    """Owner only: the mode bits on POSIX; on Windows, which ignores them, the access list."""
    directory = path.is_dir()
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == (0o700 if directory else 0o600)
        return
    sddl = _acl(path, scratch)
    assert sddl.startswith("D:P"), "entries are still inherited from the parent: " + sddl
    entries = [entry.split(";") for entry in re.findall(r"\(([^)]*)\)", sddl)]
    assert sorted(entry[5] for entry in entries) == sorted(["BA", _current_sid()]), sddl
    assert all(entry[0] == "A" and entry[1] == ("OICI" if directory else "") for entry in entries), sddl


# ---------------------------------------------------------------- at rest


def test_the_session_file_is_private_and_the_folders_too(tmp_path):
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    _assert_private(store.path, tmp_path)
    _assert_private(store.path.parent, tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
def test_a_folder_shared_with_everyone_is_not_passed_on_to_what_is_written_in_it(tmp_path: Path) -> None:
    subprocess.run(
        [_system_tool("icacls.exe"), str(tmp_path), "/grant", "*S-1-1-0:(OI)(CI)R"], check=True, capture_output=True, timeout=30
    )
    env = tmp_path / ".env"
    store = _store(tmp_path)
    store.set("TOKEN_X", SECRET)
    assert store.save(env, None) == (env, "env")
    for path in (env, store.path, store.path.parent):
        _assert_private(path, tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
def test_files_already_in_the_folder_stay_readable_by_their_owner(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.path.parent.mkdir(parents=True)
    older = store.path.parent / "session-older0000000.enc"
    older.write_bytes(b"kept")

    store.set("TOKEN_X", SECRET)
    store.set("TOKEN_Y", SECRET)

    assert older.read_bytes() == b"kept"
    assert store.names() == ["TOKEN_X", "TOKEN_Y"]


def test_a_file_that_cannot_be_made_private_is_not_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import orama_system.session_secrets as session_secrets_mod

    store = _store(tmp_path)
    store.path.parent.mkdir(parents=True)

    def refused(path: Path, *, directory: bool = False) -> None:
        if not directory:
            raise SessionSecretsError(f"cannot restrict access to {path.name}")

    monkeypatch.setattr(session_secrets_mod, "_restrict", refused)

    with pytest.raises(SessionSecretsError):
        store.set("TOKEN_X", SECRET)
    assert list(store.path.parent.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
def test_nothing_is_written_where_windows_keeps_no_access_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FAT and exFAT accept a new access list and ignore it, so the applied list is read back."""
    import orama_system.session_secrets as session_secrets_mod

    plain = tmp_path / "plain"
    plain.write_bytes(b"")
    assert not session_secrets_mod._has_protected_dacl(plain)
    session_secrets_mod._restrict(plain)
    assert session_secrets_mod._has_protected_dacl(plain)

    monkeypatch.setattr(session_secrets_mod, "_has_protected_dacl", lambda path: False)
    store = _store(tmp_path)
    with pytest.raises(SessionSecretsError, match="cannot restrict access"):
        store.set("TOKEN_X", SECRET)
    assert not [path for path in store.path.parent.rglob("*") if path.is_file()]


def test_the_value_is_not_readable_in_the_file_on_disk(tmp_path):
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    raw = store.path.read_bytes()
    assert SECRET.encode() not in raw
    assert b"WANDB_API_KEY" not in raw, "even the names are sealed"


def test_the_same_value_gives_different_bytes_each_time(tmp_path):
    a, b = _store(tmp_path, "aaaaaa111111"), _store(tmp_path, "bbbbbb222222")
    a.set("TOKEN_X", SECRET)
    b.set("TOKEN_X", SECRET)
    assert a.path.read_bytes() != b.path.read_bytes()


def test_each_user_gets_their_own_folder_named_without_the_user_id(tmp_path):
    a, b = _store(tmp_path, user="alice"), _store(tmp_path, user="bob", key=KEY_B)
    a.set("TOKEN_X", "v")
    b.set("TOKEN_X", "v")
    assert a.path.parent != b.path.parent
    assert "alice" not in str(a.path) and "bob" not in str(b.path)


# ---------------------------------------------------------------- 1 key = 1 user


def test_another_users_key_cannot_open_the_file(tmp_path):
    _store(tmp_path).set("TOKEN_X", SECRET)
    stranger = _store(tmp_path, user="user-a", key=KEY_B)
    with pytest.raises(SessionSecretsError) as err:
        stranger.environment()
    assert SECRET not in str(err.value)


def test_a_file_copied_to_another_users_folder_does_not_open_for_them(tmp_path):
    a = _store(tmp_path, user="alice")
    a.set("TOKEN_X", SECRET)
    b = _store(tmp_path, user="bob", key=KEY_A)  # even with the SAME key bytes, the user id is bound in
    b.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    b.path.write_bytes(a.path.read_bytes())
    with pytest.raises(SessionSecretsError):
        b.environment()


def test_a_file_copied_to_another_session_name_does_not_open(tmp_path):
    a = _store(tmp_path, "aaaaaa111111")
    a.set("TOKEN_X", SECRET)
    b = _store(tmp_path, "bbbbbb222222")
    b.path.write_bytes(a.path.read_bytes())
    with pytest.raises(SessionSecretsError):
        b.environment()


def test_a_tampered_file_is_refused(tmp_path):
    store = _store(tmp_path)
    store.set("TOKEN_X", SECRET)
    data = bytearray(store.path.read_bytes())
    data[-1] ^= 1
    store.path.write_bytes(bytes(data))
    with pytest.raises(SessionSecretsError):
        store.environment()


def test_a_truncated_or_foreign_file_is_refused(tmp_path):
    store = _store(tmp_path)
    store.set("TOKEN_X", SECRET)
    for junk in (b"", b"OSS1", b"not a session file at all, plain text"):
        store.path.write_bytes(junk)
        with pytest.raises(SessionSecretsError):
            store.environment()


def test_a_key_that_is_not_32_bytes_is_refused():
    with pytest.raises(SessionSecretsError):
        StaticKeyProvider("user-a", b"short").key()


# ---------------------------------------------------------------- the development key: the control plane


def test_the_control_plane_provider_derives_a_stable_32_byte_key_per_user():
    p1 = ControlPlaneKeyProvider(lambda: "token-one", "alice")
    assert len(p1.key()) == 32 and p1.key() == p1.key()
    assert p1.key() != ControlPlaneKeyProvider(lambda: "token-one", "bob").key()
    assert p1.key() != ControlPlaneKeyProvider(lambda: "token-two", "alice").key()


def test_the_control_plane_provider_never_returns_the_token_itself():
    assert b"token-one" not in ControlPlaneKeyProvider(lambda: "token-one", "alice").key()


def test_without_a_control_plane_token_it_refuses_instead_of_sealing_with_nothing():
    with pytest.raises(SessionSecretsError):
        ControlPlaneKeyProvider(lambda: "", "alice").key()


def test_rotating_the_control_plane_token_makes_old_session_files_unreadable_not_wrong(tmp_path):
    old = SessionSecrets(tmp_path / "s", ControlPlaneKeyProvider(lambda: "token-one", "alice"), session_id="abc123def456")
    old.set("TOKEN_X", SECRET)
    new = SessionSecrets(tmp_path / "s", ControlPlaneKeyProvider(lambda: "token-two", "alice"), session_id="abc123def456")
    with pytest.raises(SessionSecretsError):
        new.environment()


# ---------------------------------------------------------------- write-only behaviour


def test_names_are_listed_but_values_never_are(tmp_path):
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    store.set("OPENROUTER_API_KEY", "other-value")
    assert store.names() == ["OPENROUTER_API_KEY", "WANDB_API_KEY"]
    assert SECRET not in repr(store) and SECRET not in str(store.status())
    assert store.status() == {"OPENROUTER_API_KEY": "set", "WANDB_API_KEY": "set"}


@pytest.mark.parametrize("name", ["lower", "1ABC", "A", "HAS SPACE", "A-B", "X" * 70, "", "A=B"])
def test_bad_names_are_refused(tmp_path, name):
    with pytest.raises(SessionSecretsError):
        _store(tmp_path).set(name, "v")


@pytest.mark.parametrize(
    "value",
    ["", "line1\nline2", "nul\x00byte", "x" * 9000, "cr\rvalue", "left\u0085right", "left\u2028right", "left\u2029right"],
)
def test_bad_values_are_refused_without_echoing_them(tmp_path, value):
    with pytest.raises(SessionSecretsError) as err:
        _store(tmp_path).set("WANDB_API_KEY", value)
    assert value[:8] not in str(err.value) or value == ""


def test_a_value_with_quotes_and_unicode_survives_a_round_trip(tmp_path):
    store = _store(tmp_path)
    store.set("TOKEN_X", "it's \"quoted\" $HOME `x` \u00e9\u20ac")
    assert store.environment()["TOKEN_X"] == "it's \"quoted\" $HOME `x` \u00e9\u20ac"


def test_setting_again_replaces_the_value(tmp_path):
    store = _store(tmp_path)
    store.set("TOKEN_X", "one")
    store.set("TOKEN_X", "two")
    assert store.environment() == {"TOKEN_X": "two"}


def test_purge_removes_the_file_and_forgets_everything(tmp_path):
    store = _store(tmp_path)
    store.set("TOKEN_X", "one")
    store.purge()
    assert not store.path.exists()
    assert store.names() == []


def test_a_bad_session_id_is_refused_so_it_cannot_escape_the_folder(tmp_path):
    for sid in ("../x", "a/b", "", "x" * 40, "has space"):
        with pytest.raises(SessionSecretsError):
            SessionSecrets(tmp_path / "state", StaticKeyProvider("u", KEY_A), session_id=sid)


def test_a_generated_session_id_is_random_and_safe(tmp_path):
    a = SessionSecrets(tmp_path / "state", StaticKeyProvider("u", KEY_A))
    b = SessionSecrets(tmp_path / "state", StaticKeyProvider("u", KEY_A))
    assert a.session_id != b.session_id and a.session_id.isalnum()


# ---------------------------------------------------------------- save to .env (explicit export, plain text by nature)


def test_save_goes_to_env_when_env_is_missing_and_follows_the_example(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text("# keys\nWANDB_API_KEY=\nOPENROUTER_API_KEY=\n", encoding="utf-8")
    env = tmp_path / ".env"
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    path, kind = store.save(env, example)
    assert (path, kind) == (env, "env")
    _assert_private(env, tmp_path)
    lines = env.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# keys"
    assert "WANDB_API_KEY='%s'" % SECRET in lines and "OPENROUTER_API_KEY=" in lines


def test_save_goes_to_env_when_env_has_only_blank_values(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# empty\nWANDB_API_KEY=\n\n", encoding="utf-8")
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    assert store.save(env, None)[1] == "env"


def test_save_goes_to_a_session_env_when_env_is_already_populated_and_never_touches_it(tmp_path):
    env = tmp_path / ".env"
    env.write_text("WANDB_API_KEY=existing-secret\n", encoding="utf-8")
    store = _store(tmp_path, "sess1234abcd")
    store.set("WANDB_API_KEY", SECRET)
    path, kind = store.save(env, None)
    assert kind == "session-env" and path == tmp_path / ".env.sess1234abcd"
    _assert_private(path, tmp_path)
    assert env.read_text(encoding="utf-8") == "WANDB_API_KEY=existing-secret\n"


def test_save_never_overwrites_an_existing_target(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n", encoding="utf-8")
    (tmp_path / ".env.sess1234abcd").write_text("keep\n", encoding="utf-8")
    store = _store(tmp_path, "sess1234abcd")
    store.set("TOKEN_X", "v")
    with pytest.raises(SessionSecretsError):
        store.save(env, None)
    assert (tmp_path / ".env.sess1234abcd").read_text(encoding="utf-8") == "keep\n"


def test_save_concurrency_guard_prevents_clobbering_concurrent_env(tmp_path, monkeypatch):
    import orama_system.session_secrets as session_secrets_mod

    env = tmp_path / ".env"
    env.write_text("# empty\n", encoding="utf-8")
    store = _store(tmp_path, "sess1234abcd")
    store.set("WANDB_API_KEY", SECRET)

    orig_has_filled = session_secrets_mod._has_filled_value
    call_count = 0

    def concurrent_write_on_second_check(text: str) -> bool:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            # Simulate a concurrent writer populating .env between initial check and write
            env.write_text("CONCURRENT_KEY=super-secret\n", encoding="utf-8")
            return orig_has_filled(env.read_text(encoding="utf-8"))
        return orig_has_filled(text)

    monkeypatch.setattr(session_secrets_mod, "_has_filled_value", concurrent_write_on_second_check)

    path, kind = store.save(env, None)
    assert kind == "session-env"
    assert path == tmp_path / ".env.sess1234abcd"
    _assert_private(path, tmp_path)
    assert env.read_text(encoding="utf-8") == "CONCURRENT_KEY=super-secret\n"
    assert "WANDB_API_KEY=" in path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".env.tmp*"))


def test_save_refuses_when_nothing_was_entered(tmp_path):
    with pytest.raises(SessionSecretsError):
        _store(tmp_path).save(tmp_path / ".env", None)


# ---------------------------------------------------------------- which key a deployment may use


def test_a_new_install_has_no_default_key_and_is_told_what_to_do():
    from orama_system.session_secrets import key_provider_from_environment

    with pytest.raises(SessionSecretsError) as err:
        key_provider_from_environment({}, lambda: "token-one")
    assert "ORAMA_SESSION_KEY_MODE" in str(err.value) and "token-one" not in str(err.value)


def test_a_grandfathered_development_install_opts_in_explicitly_and_is_flagged_shared():
    from orama_system.session_secrets import key_provider_from_environment

    provider = key_provider_from_environment({"ORAMA_SESSION_KEY_MODE": "dev-control-plane"}, lambda: "token-one")
    assert isinstance(provider, ControlPlaneKeyProvider)
    assert provider.shared_stack_key is True


def test_an_unknown_mode_is_refused_rather_than_guessed():
    from orama_system.session_secrets import key_provider_from_environment

    with pytest.raises(SessionSecretsError):
        key_provider_from_environment({"ORAMA_SESSION_KEY_MODE": "per-user"}, lambda: "token-one")


# ---------------------------------------------------------------- fail closed on what counts as an empty .env (security review)


@pytest.mark.parametrize(
    "content",
    [
        "WANDB_API_KEY = real-secret\n",
        "WANDB_API_KEY =real-secret\n",
        "WANDB_API_KEY: real-secret\n",
        "export WANDB_API_KEY = 'real-secret'\n",
        '"WANDB_API_KEY"=real-secret\n',
        "WANDB_API_KEY\n",
        "some unparsed line the consumers might read\n",
    ],
)
def test_an_env_with_any_non_blank_non_comment_content_is_never_replaced(tmp_path, content):
    env = tmp_path / ".env"
    env.write_text(content, encoding="utf-8")
    store = _store(tmp_path, "sess1234abcd")
    store.set("WANDB_API_KEY", SECRET)
    path, kind = store.save(env, None)
    assert kind == "session-env" and path != env
    assert env.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("content", ["", "\n\n", "# only a comment\n", "WANDB_API_KEY=\nOTHER=''\nTHIRD=\"\"\n", "export A=\n"])
def test_an_env_that_is_strictly_empty_may_be_filled(tmp_path, content):
    env = tmp_path / ".env"
    env.write_text(content, encoding="utf-8")
    store = _store(tmp_path)
    store.set("WANDB_API_KEY", SECRET)
    assert store.save(env, None) == (env, "env")


# ---------------------------------------------------------------- publication of .env is one protected step


def _race_store(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# empty\n", encoding="utf-8")
    store = _store(tmp_path, "sess1234abcd")
    store.set("WANDB_API_KEY", SECRET)
    return env, store


@pytest.mark.parametrize("step", ["rename", "link"])
def test_a_writer_that_arrives_between_check_and_publish_keeps_its_file(tmp_path, monkeypatch, step):
    env, store = _race_store(tmp_path)
    real = getattr(os, step)

    def writer_first(src, dst, *args, **kwargs):
        if (step == "rename" and Path(src) == env) or (step == "link" and Path(dst) == env):
            monkeypatch.setattr(os, step, real)
            env.write_text("CONCURRENT_KEY=super-secret\n", encoding="utf-8")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, step, writer_first)

    path, kind = store.save(env, None)

    assert (path.name, kind) == (".env.sess1234abcd", "session-env")
    assert env.read_text(encoding="utf-8") == "CONCURRENT_KEY=super-secret\n"
    kept = [p for p in tmp_path.glob(".env.previous-*")]
    assert sorted(p.name for p in tmp_path.glob(".env*") if p not in kept) == [".env", ".env.sess1234abcd"]
    # a file that was set aside and could not be put back is kept, never deleted
    assert len(kept) == (1 if step == "link" else 0)


def test_an_empty_env_is_still_replaced_and_the_old_file_is_kept(tmp_path):
    env, store = _race_store(tmp_path)

    path, kind = store.save(env, None)

    assert (path, kind) == (env, "env") and "WANDB_API_KEY=" in env.read_text(encoding="utf-8")
    _assert_private(env, tmp_path)
    [kept] = tmp_path.glob(".env.previous-*")
    assert kept.read_text(encoding="utf-8") == "# empty\n"
    assert len(list(tmp_path.glob(".env*"))) == 2


def test_a_filesystem_without_hard_links_still_publishes(tmp_path, monkeypatch):
    env, store = _race_store(tmp_path)
    env.unlink()

    def unsupported(*_args, **_kwargs):
        raise OSError("hard links are not supported here")

    monkeypatch.setattr(os, "link", unsupported)

    path, kind = store.save(env, None)

    assert (path, kind) == (env, "env") and "WANDB_API_KEY=" in env.read_text(encoding="utf-8")
    assert [p.name for p in tmp_path.glob(".env*")] == [".env"]


# ---------------------------------------------------------------- every .env reader gets the exported value back


def _readers(env: Path) -> dict:
    root = Path(__file__).resolve().parents[1]

    def module(name, rel):
        spec = importlib.util.spec_from_file_location(name, root / rel)
        loaded = importlib.util.module_from_spec(spec)
        sys.modules[name] = loaded
        spec.loader.exec_module(loaded)
        return loaded

    from dotenv import dotenv_values

    from orama_system.portal_server import _parse_env_file

    merge = module("dotenv_merge_under_test", "scripts/mesh/dotenv_merge.py")
    probe = module("probe_lan_peer_under_test", "bin/orama-system/skills/hermes-harness/scripts/probe_lan_peer.py")
    line = next(l for l in env.read_text(encoding="utf-8").splitlines() if l.startswith("TOKEN_X="))
    found = {
        "python-dotenv": dotenv_values(env).get("TOKEN_X"),
        "portal": _parse_env_file(env).get("TOKEN_X"),
        "mesh merge": merge.read_dotenv_key(env, "TOKEN_X"),
        "peer probe": probe._parse_env_line(line)[1],
    }
    if os.name != "nt":
        script = 'source "$1" >/dev/null 2>&1; printf %s "${TOKEN_X-}"'
        found["load-local.sh"] = subprocess.run(
            ["/bin/bash", "-c", script, "bash", str(root / "scripts/env/load-local.sh")], capture_output=True,
            text=True, timeout=30, env={"PATH": os.environ["PATH"], "HOME": str(env.parent), "REPO_ROOT": str(env.parent)},
        ).stdout
    return found


@pytest.mark.parametrize("value", [
    "plain-token", "it's-valid", 'say "hi"', "a#b", "a #b", "p$HOME", "back\\slash", "sp ace", "x`y`", "\u00e9\u20ac",
])
def test_an_exported_value_is_read_back_by_every_consumer(tmp_path, value):
    env = tmp_path / ".env"
    store = _store(tmp_path, "sess1234abcd")
    store.set("TOKEN_X", value)

    store.save(env, None)

    assert _readers(env) == dict.fromkeys(_readers(env), value)


@pytest.mark.parametrize("value", [
    "both'\"quotes", "it's $HOME", "it's `x`", "it's\\n", "two\\\\slashes", "${HOME}x", " lead", "trail ",
])
def test_a_value_no_reader_could_decode_is_refused_without_echoing_it(tmp_path, value):
    env = tmp_path / ".env"
    store = _store(tmp_path, "sess1234abcd")
    store.set("TOKEN_X", value)

    with pytest.raises(SessionSecretsError) as err:
        store.save(env, None)

    assert "TOKEN_X" in str(err.value) and value.strip() not in str(err.value)
    assert not list(tmp_path.glob(".env*"))


def _can_rename_open_files(folder: Path) -> bool:
    probe = folder / "probe"
    probe.write_bytes(b"")
    with open(probe, "rb"):
        try:
            os.rename(probe, folder / "probe.moved")
        except PermissionError:
            return False
    return True


def test_a_write_through_a_handle_opened_before_the_save_is_not_lost(tmp_path):
    env, store = _race_store(tmp_path)
    with open(env, "a", encoding="utf-8") as earlier:
        _, kind = store.save(env, None)
        earlier.write("LATE_KEY=written-after-the-save\n")

    if not _can_rename_open_files(tmp_path):  # Windows: the open file cannot be set aside, so it is left in place
        assert kind == "session-env"
        assert env.read_text(encoding="utf-8") == "# empty\nLATE_KEY=written-after-the-save\n"
        assert not list(tmp_path.glob(".env.previous-*"))
        return
    assert kind == "env"
    [kept] = tmp_path.glob(".env.previous-*")
    assert "LATE_KEY=written-after-the-save" in kept.read_text(encoding="utf-8")
    assert "WANDB_API_KEY=" in env.read_text(encoding="utf-8")


# ---------------------------------------------------------------- putting the old .env back needs no new access list


def _no_links_and_refused_publication(monkeypatch: pytest.MonkeyPatch, env: Path) -> None:
    """A filesystem without hard links on which the file published at ``env`` cannot be made private."""
    import orama_system.session_secrets as session_secrets_mod

    real = session_secrets_mod._restrict

    def unsupported(*_args: object, **_kwargs: object) -> None:
        raise OSError("hard links are not supported here")

    def refused(path: Path, *, directory: bool = False) -> None:
        if path == env:
            raise SessionSecretsError("cannot restrict access to %s" % path.name)
        real(path, directory=directory)

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(session_secrets_mod, "_restrict", refused)


def test_a_refused_publication_puts_the_old_env_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, store = _race_store(tmp_path)
    before = env.read_bytes()
    if os.name == "nt":
        subprocess.run(
            [_system_tool("icacls.exe"), str(env), "/grant", "*S-1-1-0:R"], check=True, capture_output=True, timeout=30
        )
        access = _acl(env, tmp_path)
    else:
        os.chmod(env, 0o640)
    _no_links_and_refused_publication(monkeypatch, env)

    with pytest.raises(SessionSecretsError, match="cannot restrict access to .env"):
        store.save(env, None)

    assert env.read_bytes() == before
    if os.name == "nt":
        assert _acl(env, tmp_path) == access
        assert [p.name for p in tmp_path.glob(".env*")] == [".env"]
    else:
        assert stat.S_IMODE(env.stat().st_mode) == 0o640
        [kept] = tmp_path.glob(".env.previous-*")  # a copy was made, so the original stays
        assert sorted(p.name for p in tmp_path.glob(".env*")) == [".env", kept.name]


def test_a_file_that_appears_before_the_restore_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, store = _race_store(tmp_path)
    before = env.read_bytes()
    _no_links_and_refused_publication(monkeypatch, env)

    def writer_then_unsupported(source: Path, target: Path) -> None:
        if Path(source).name.startswith(".env.previous-"):
            env.write_bytes(b"CONCURRENT_KEY=synthetic\n")
        raise OSError("hard links are not supported here")

    monkeypatch.setattr(os, "link", writer_then_unsupported)

    with pytest.raises(SessionSecretsError, match="cannot restrict access"):
        store.save(env, None)

    assert env.read_bytes() == b"CONCURRENT_KEY=synthetic\n"
    [kept] = tmp_path.glob(".env.previous-*")
    assert kept.read_bytes() == before
    assert sorted(p.name for p in tmp_path.glob(".env*")) == [".env", kept.name]


def test_a_restore_that_fails_keeps_the_old_file_and_says_where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orama_system.session_secrets import EnvNotRestoredError

    env, store = _race_store(tmp_path)
    before = env.read_bytes()
    _no_links_and_refused_publication(monkeypatch, env)
    real_rename, real_read = os.rename, Path.read_bytes

    def rename(source: Path, target: Path) -> None:
        if Path(source).name.startswith(".env.previous-"):
            raise PermissionError("synthetic")
        real_rename(source, target)

    def read_bytes(path: Path) -> bytes:
        if path.name.startswith(".env.previous-"):
            raise PermissionError("synthetic")
        return real_read(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", rename)  # the Windows restore
        patch.setattr(Path, "read_bytes", read_bytes)  # the POSIX restore
        with pytest.raises(EnvNotRestoredError) as err:
            store.save(env, None)

    [kept] = tmp_path.glob(".env.previous-*")
    assert kept.read_bytes() == before and err.value.kept == kept.name
    assert [p.name for p in tmp_path.glob(".env*")] == [kept.name]
    message = str(err.value)
    assert "cannot restrict access to .env" in message and kept.name in message
    assert SECRET not in message and "# empty" not in message and str(tmp_path) not in message


def test_a_write_that_fails_part_way_leaves_no_partial_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without hard links the new .env is written in place, so a full disk must not leave half of it there."""
    env, store = _race_store(tmp_path)
    before = env.read_bytes()
    real_fdopen = os.fdopen

    def unsupported(*_args: object, **_kwargs: object) -> None:
        raise OSError("hard links are not supported here")

    class FullDisk:
        """A file that takes four bytes and then fails, as on a full disk."""

        def __init__(self, handle: BinaryIO) -> None:
            self._handle = handle

        def __enter__(self) -> FullDisk:
            return self

        def __exit__(self, *_exc: object) -> None:
            self._handle.close()

        def write(self, data: bytes) -> None:
            self._handle.write(data[:4])
            raise OSError("synthetic: disk full")

    def fdopen(fd: int, mode: str) -> BinaryIO | FullDisk:
        handle = real_fdopen(fd, mode)
        return FullDisk(handle) if env.exists() and os.path.samestat(os.fstat(fd), env.stat()) else handle

    monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(os, "fdopen", fdopen)
    if os.name != "nt":  # the POSIX restore copies through the same call; only the publication may fail here
        monkeypatch.setattr("orama_system.session_secrets._copy_exclusively", lambda a, b: b.write_bytes(a.read_bytes()))

    with pytest.raises(OSError, match="disk full"):
        store.save(env, None)

    assert env.read_bytes() == before


def test_a_partial_copy_is_removed_and_the_source_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orama_system.session_secrets import _copy_exclusively

    source, target = tmp_path / "aside", tmp_path / "target"
    source.write_bytes(b"# synthetic\n")
    _copy_exclusively(source, target)
    assert target.read_bytes() == source.read_bytes() == b"# synthetic\n"
    with pytest.raises(FileExistsError):
        _copy_exclusively(source, target)
    target.unlink()

    def fails(*_args: object) -> None:
        raise OSError("synthetic")

    monkeypatch.setattr(os, "chmod", fails)
    with pytest.raises(OSError, match="synthetic"):
        _copy_exclusively(source, target)
    assert not target.exists() and source.read_bytes() == b"# synthetic\n"


# ---------------------------------------------------------------- the volume says whether it stores access lists


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
def test_the_volume_of_a_file_and_of_a_folder_is_asked(tmp_path: Path) -> None:
    from orama_system.session_secrets import _volume_keeps_access_lists

    plain = tmp_path / "plain"
    plain.write_bytes(b"")
    assert _volume_keeps_access_lists(plain) and _volume_keeps_access_lists(tmp_path)
    with pytest.raises(OSError):
        _volume_keeps_access_lists(tmp_path / "missing")


@pytest.mark.skipif(os.name != "nt", reason="Windows access lists")
@pytest.mark.parametrize("answer", [False, OSError("synthetic API failure")], ids=["no-flag", "api-error"])
def test_a_volume_without_access_lists_is_refused_before_any_is_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool | OSError
) -> None:
    """Simulated: there is no FAT volume to test on."""
    import orama_system.session_secrets as session_secrets_mod

    applied: list[Path] = []

    def volume(path: Path) -> bool:
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(session_secrets_mod, "_volume_keeps_access_lists", volume)
    monkeypatch.setattr(session_secrets_mod, "_current_user_dacl", lambda path, *, directory: applied.append(path))
    store = _store(tmp_path)

    with pytest.raises(SessionSecretsError, match="cannot restrict access"):
        store.set("TOKEN_X", SECRET)

    assert applied == []
    assert not [path for path in store.path.parent.rglob("*") if path.is_file()]

"""Session-only, write-only key entry for the portal, sealed with the user's own key (operator ruling D5, 2026-11-27).

Keys typed into the portal never go back to the page, the logs or a repository:

* the session file is AES-256-GCM sealed under a key that identifies ONE user (1 key = 1 user), inside a mode-700
  folder that is named by a hash of the user id, and the file itself is mode 600. Windows ignores those mode bits,
  so there the folder and every file this module writes get an access list of the current user and Administrators,
  nothing inherited, and a filesystem that cannot hold one is refused;
* the user id and the session id are bound into the seal, so a file copied to another user or another session name
  does not open, and a changed byte is refused;
* the page can learn only which names are set (``status``), never a value;
* ``save`` is the one deliberate plain-text export: ``.env`` only when it is missing or has no filled value, following
  ``.env.example``; if ``.env`` is already populated the only target is ``.env.<session-id>``; an existing file is
  never overwritten, and an empty ``.env`` that is replaced is kept beside it as ``.env.previous-<random>``; if the
  new file cannot be published the old one is put back, and if that fails it stays under that name;
* ``purge`` removes the session file.

Key source. Development mode uses the control-plane token (``ControlPlaneKeyProvider``): the key is derived from the
token and the user id with HKDF-SHA256, never the token itself, and a missing token refuses instead of sealing with
nothing. A multi-user deployment injects its own ``KeyProvider`` that returns each authenticated user's key.
Rotating the token makes older session files unreadable (a clean refusal, never a wrong answer): they are
session-only by design.

Values are never put in an exception message, ``repr`` or log line. A same-user local process can still read an
exported ``.env``, as it can today.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
from pathlib import Path
from typing import Callable, Mapping, Protocol

NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
SESSION_ID_RE = re.compile(r"[A-Za-z0-9]{6,32}")
MAX_VALUE_LENGTH = 8192
KEY_LENGTH = 32
MAGIC = b"OSS1"
NONCE_LENGTH = 12
_KDF_INFO = b"orama-session-secrets-v1"
# C0 controls, DEL, and Unicode line/paragraph separators a .env line split would treat as breaks.
_FORBIDDEN_VALUE_CHARS = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")
_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)")


class SessionSecretsError(ValueError):
    """A name, value, session id, key or file was refused. The message never contains a secret value."""


class EnvNotRestoredError(SessionSecretsError):
    """The set-aside file could not be given its name back; ``kept`` is the file name it still has."""

    def __init__(self, message: str, kept: str) -> None:
        super().__init__(message)
        self.kept = kept


class KeyProvider(Protocol):
    """One user, one key. ``key()`` returns exactly 32 bytes that identify that user."""

    user_id: str

    def key(self) -> bytes: ...


class StaticKeyProvider:
    """A fixed key for one user (tests, or a deployment that already holds the user's key)."""

    def __init__(self, user_id: str, key: bytes) -> None:
        self.user_id = user_id
        self._key = key

    def key(self) -> bytes:
        if not isinstance(self._key, (bytes, bytearray)) or len(self._key) != KEY_LENGTH:
            raise SessionSecretsError("the user key must be exactly 32 bytes")
        return bytes(self._key)

    def __repr__(self) -> str:
        return "StaticKeyProvider(user_id=%r)" % self.user_id


class ControlPlaneKeyProvider:
    """Development-mode key: derived from the control-plane token and the user id (HKDF-SHA256)."""

    #: The token is shared by the whole local stack: this key identifies the stack, not one person, and any local
    #: process that can read the token can open the files. The page should say "private", not "secret".
    shared_stack_key = True

    def __init__(self, token_source: Callable[[], str], user_id: str = "local-operator") -> None:
        self._token_source = token_source
        self.user_id = user_id

    def key(self) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        token = self._token_source()
        if not token:
            raise SessionSecretsError("no control-plane token: refusing to seal session keys with nothing")
        salt = hashlib.sha256(self.user_id.encode("utf-8")).digest()
        return HKDF(algorithm=hashes.SHA256(), length=KEY_LENGTH, salt=salt, info=_KDF_INFO).derive(token.encode("utf-8"))

    def __repr__(self) -> str:
        return "ControlPlaneKeyProvider(user_id=%r)" % self.user_id


DEV_MODE = "dev-control-plane"


def key_provider_from_environment(env: Mapping[str, str], token_source: Callable[[], str]) -> KeyProvider:
    """Choose the key source for this installation; there is no silent default.

    A new installation has no key until a per-user provider is configured (for example one bound to the signed-in
    person's WebAuthn credential) and injected by the deployment. A grandfathered development installation opts in
    to the shared control-plane key explicitly with ``ORAMA_SESSION_KEY_MODE=dev-control-plane``.
    """
    mode = (env.get("ORAMA_SESSION_KEY_MODE") or "").strip()
    if mode == DEV_MODE:
        return ControlPlaneKeyProvider(token_source)
    if not mode:
        raise SessionSecretsError(
            "no session key source configured: inject a per-user key provider, or on a grandfathered development "
            "install set ORAMA_SESSION_KEY_MODE=%s" % DEV_MODE
        )
    raise SessionSecretsError("unknown ORAMA_SESSION_KEY_MODE; the only built-in mode is %s" % DEV_MODE)


def _quote(name: str, value: str) -> str:
    """Wrap a value so that every ``.env`` reader gets it back.

    Those readers strip one pair of surrounding quotes and decode no shell escapes, so the quote used must not
    occur in the value. What some reader would expand, run or rewrite is refused rather than written wrongly.
    """
    quote = "'" if "'" not in value else '"'
    # Inside double quotes a shell expands "$", runs backticks and reads backslashes; python-dotenv decodes them too.
    unsafe = ('"', "\\", "$", "`") if quote == '"' else ("\\\\",)
    if (
        _FORBIDDEN_VALUE_CHARS.search(value)
        or "${" in value
        or value != value.strip()
        or any(text in value for text in unsafe)
    ):
        raise SessionSecretsError("the value of %s cannot be written so that every .env reader gets it back" % name)
    return quote + value + quote


def _current_user_dacl(path: Path, *, directory: bool) -> None:
    """Windows: replace the access list of ``path`` with full control for the current user and Administrators.

    Inheritance from the parent is cut. A folder's entries are object and container inheritable: without that the
    files inside it are left with an empty access list, which locks out their own owner.
    """
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    def check(ok: int) -> None:
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    token = wintypes.HANDLE()
    check(advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)))  # TOKEN_QUERY
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # 1 = TokenUser; asks for the size
        user = ctypes.create_string_buffer(size.value)
        check(advapi32.GetTokenInformation(token, 1, user, size, ctypes.byref(size)))
    finally:
        kernel32.CloseHandle(token)
    text = ctypes.c_void_p()
    check(advapi32.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(user), ctypes.byref(text)))
    try:
        sid = ctypes.wstring_at(text)
    finally:
        kernel32.LocalFree(text)
    inherit = "OICI" if directory else ""
    sddl = f"D:P(A;{inherit};FA;;;{sid})(A;{inherit};FA;;;BA)"
    descriptor = ctypes.c_void_p()
    check(advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None))
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        check(advapi32.GetSecurityDescriptorDacl(
            descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)))
        # SE_FILE_OBJECT; DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        error = advapi32.SetNamedSecurityInfoW(str(path), 1, 0x00000004 | 0x80000000, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
    finally:
        kernel32.LocalFree(descriptor)


def _has_protected_dacl(path: Path) -> bool:
    """Windows: whether ``path`` really carries an access list cut off from its parent's.

    FAT and exFAT keep no access lists, and Windows still reports success when one is set there.
    """
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    descriptor = ctypes.c_void_p()
    # SE_FILE_OBJECT; DACL_SECURITY_INFORMATION
    error = advapi32.GetNamedSecurityInfoW(str(path), 1, 0x00000004, None, None, None, None, ctypes.byref(descriptor))
    if error:
        raise ctypes.WinError(error)
    try:
        control, revision = wintypes.WORD(), wintypes.DWORD()
        if not advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(control.value & 0x1000)  # SE_DACL_PROTECTED
    finally:
        kernel32.LocalFree(descriptor)


def _volume_keeps_access_lists(path: Path) -> bool:
    """Windows: whether the volume that really holds ``path`` stores access lists.

    Asked through a handle to the object itself, so a mount point or junction cannot point at the wrong volume.
    """
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetVolumeInformationByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    kernel32.GetVolumeInformationByHandleW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_READ_ATTRIBUTES; share read, write and delete; OPEN_EXISTING; FILE_FLAG_BACKUP_SEMANTICS (folders)
    handle = kernel32.CreateFileW(str(path), 0x0080, 0x7, None, 3, 0x02000000, None)
    if handle == wintypes.HANDLE(-1).value:  # INVALID_HANDLE_VALUE
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = wintypes.DWORD()
        if not kernel32.GetVolumeInformationByHandleW(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(flags.value & 0x00000008)  # FILE_PERSISTENT_ACLS
    finally:
        kernel32.CloseHandle(handle)


def _restrict(path: Path, *, directory: bool = False) -> None:
    """Make ``path`` private to its owner, or refuse: a secret is never left readable by others."""
    try:
        os.chmod(path, 0o700 if directory else 0o600)
        if os.name == "nt":
            if not _volume_keeps_access_lists(path):
                raise OSError("this volume keeps no access lists")
            _current_user_dacl(path, directory=directory)
            if not _has_protected_dacl(path):
                raise OSError("this volume keeps no access lists")
    except OSError as exc:
        raise SessionSecretsError(f"cannot restrict access to {path.name}") from exc


def _fill_private(fd: int, path: Path, data: bytes) -> None:
    """Restrict the just-opened file, then write it; on a refusal or a failed write nothing is left behind."""
    try:
        with os.fdopen(fd, "wb") as handle:
            _restrict(path)
            handle.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _write_private(path: Path, data: bytes, *, exclusive: bool) -> None:
    """Write ``data`` readable by the owner only. ``exclusive`` refuses to replace an existing file; otherwise replace atomically."""
    if exclusive:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise SessionSecretsError("refusing to overwrite an existing file: %s" % path.name) from exc
        _fill_private(fd, path, data)
        return
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    _fill_private(fd, tmp, data)
    os.replace(tmp, path)


_EMPTY_ASSIGNMENT = re.compile(r"(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*=(?:''|\"\")?")


def _has_filled_value(text: str) -> bool:
    """Fail closed: a file is "empty" only if every line is blank, a comment, or a strict ``NAME=`` with no value.

    Any other line (spaces around ``=``, ``NAME: value``, a quoted name, a bare word) might be read by a consumer
    as content, so the file counts as populated and is never replaced.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _EMPTY_ASSIGNMENT.fullmatch(stripped) is None:
            return True
    return False


def _holds_content(path: Path) -> bool:
    """Fail closed: anything that is not a readable file with no filled value counts as content."""
    try:
        return not path.is_file() or _has_filled_value(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return True


def _link_exclusively(source: Path, target: Path) -> bool:
    """Publish ``source`` as ``target`` only if nothing has that name. False if something does.

    A refusal to make the new file private is raised, not reported as False.
    """
    try:
        os.link(source, target)
    except FileExistsError:
        return False
    except OSError:  # no hard links on this filesystem: an exclusive create refuses an existing file just the same
        try:
            _write_private(target, source.read_bytes(), exclusive=True)
        except SessionSecretsError as exc:
            if isinstance(exc.__cause__, FileExistsError):
                return False
            raise
    return True


def _copy_exclusively(source: Path, target: Path) -> None:
    """Create ``target`` with the bytes and mode of ``source``. A partial copy is removed; ``source`` stays."""
    data, mode = source.read_bytes(), stat.S_IMODE(source.stat().st_mode)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(target, mode)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _restore(aside: Path, target: Path) -> None:
    """Give the set-aside file its name back, unless a file has appeared there: that one wins.

    These are the user's own bytes and never held our secret, so no access list is set. ``aside`` is removed only
    when ``target`` is the very same file; a copy leaves it, because an earlier open handle may still write to it.
    """
    try:
        try:
            os.link(aside, target)
        except FileExistsError:
            return
        except OSError:  # no hard links on this filesystem
            if os.name == "nt":
                os.rename(aside, target)  # refuses an existing target and keeps the access list
            else:
                _copy_exclusively(aside, target)
            return
    except FileExistsError:
        return
    except OSError as exc:
        raise EnvNotRestoredError(
            "cannot put %s back; it is kept as %s" % (target.name, aside.name), aside.name) from exc
    try:
        if os.path.samefile(aside, target):
            aside.unlink()
    except OSError:
        pass  # the file is back under its name; an extra name for it does no harm


def _publish_env(target: Path, staged: Path) -> bool:
    """Put ``staged`` at ``target`` only if ``target`` holds no filled value; False means another's file stands.

    The existing file is first renamed aside, so what is judged is exactly what gets replaced, and the new file is
    then created exclusively: a file that appears in between wins. The set-aside file is never deleted with anything
    in it unaccounted for: a process that opened it earlier may still write to it, so it stays beside the target as
    ``<name>.previous-<random>``. Its extra name is removed only when it is put back as the very same file.

    A publication that is refused or fails is raised after the old file is put back. If it cannot be put back,
    ``EnvNotRestoredError`` names the file that keeps it.
    """
    aside: Path | None = target.with_name("%s.previous-%s" % (target.name, secrets.token_hex(6)))
    try:
        os.rename(target, aside)
    except FileNotFoundError:
        aside = None
    except OSError:
        return False
    published = False
    try:
        if aside is None or not _holds_content(aside):
            published = _link_exclusively(staged, target)
    except BaseException as failure:
        if aside is not None:
            try:
                _restore(aside, target)
            except EnvNotRestoredError as stuck:
                first = str(failure) if isinstance(failure, SessionSecretsError) else type(failure).__name__
                raise EnvNotRestoredError("%s; %s" % (first, stuck), stuck.kept) from failure
        raise
    if aside is not None and not published:
        _restore(aside, target)
    return published


class SessionSecrets:
    """Write-only, sealed key store for one user's portal session."""

    def __init__(self, state_dir: Path, key_provider: KeyProvider, session_id: str | None = None) -> None:
        sid = session_id if session_id is not None else secrets.token_hex(6)
        if not SESSION_ID_RE.fullmatch(sid):
            raise SessionSecretsError("the session id must be 6 to 32 letters or digits")
        self.session_id = sid
        self._keys = key_provider
        user_folder = hashlib.sha256(key_provider.user_id.encode("utf-8")).hexdigest()[:16]
        self._dir = Path(state_dir) / user_folder
        self.path = self._dir / ("session-%s.enc" % sid)

    def __repr__(self) -> str:
        return "SessionSecrets(session_id=%r, user=%r)" % (self.session_id, self._keys.user_id)

    def _aad(self) -> bytes:
        return b"v1|" + self._keys.user_id.encode("utf-8") + b"|" + self.session_id.encode("ascii")

    def _seal(self, values: dict[str, str]) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce = os.urandom(NONCE_LENGTH)
        payload = json.dumps(values, sort_keys=True).encode("utf-8")
        return MAGIC + nonce + AESGCM(self._keys.key()).encrypt(nonce, payload, self._aad())

    def _open(self, blob: bytes) -> dict[str, str]:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(blob) < len(MAGIC) + NONCE_LENGTH + 16 or not blob.startswith(MAGIC):
            raise SessionSecretsError("not a session secrets file")
        nonce = blob[len(MAGIC) : len(MAGIC) + NONCE_LENGTH]
        try:
            payload = AESGCM(self._keys.key()).decrypt(nonce, blob[len(MAGIC) + NONCE_LENGTH :], self._aad())
            data = json.loads(payload.decode("utf-8"))
        except (InvalidTag, ValueError) as exc:
            raise SessionSecretsError("cannot open the session file: wrong user key, other session, or changed file") from exc
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise SessionSecretsError("the session file has an unexpected shape")
        return data

    def environment(self) -> dict[str, str]:
        """The stored name-to-value map, for the launcher process only; never send this to the page."""
        if not self.path.is_file():
            return {}
        return self._open(self.path.read_bytes())

    def names(self) -> list[str]:
        return sorted(self.environment())

    def status(self) -> dict[str, str]:
        return {name: "set" for name in self.names()}

    def set(self, name: str, value: str) -> None:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise SessionSecretsError("the name must be 2 to 64 characters: capital letters, digits, underscore")
        if not isinstance(value, str) or not value or len(value) > MAX_VALUE_LENGTH or _FORBIDDEN_VALUE_CHARS.search(value):
            raise SessionSecretsError("the value is empty, too long or contains a control character")
        current = self.environment()
        current[name] = value
        self._dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _restrict(self._dir, directory=True)
        _write_private(self.path, self._seal(current), exclusive=False)

    def purge(self) -> None:
        self.path.unlink(missing_ok=True)

    def save(self, env_path: Path, example_path: Path | None) -> tuple[Path, str]:
        """Save to ``.env`` if it is missing or has no filled value, else to ``.env.<session-id>``.

        Returns ``(path, "env" | "session-env")``. This is the one plain-text export, and only on the operator's
        explicit request. The new file follows ``.env.example`` (its comments and keys, filled where this session has
        a value), then appends any other session names. An existing target is never overwritten.
        """
        env_path = Path(env_path)
        values = self.environment()
        if not values:
            raise SessionSecretsError("nothing to save: no key was entered in this session")
        populated = env_path.is_file() and _has_filled_value(env_path.read_text(encoding="utf-8"))
        if populated or (env_path.exists() and not env_path.is_file()):
            target, kind = env_path.with_name("%s.%s" % (env_path.name, self.session_id)), "session-env"
        else:
            target, kind = env_path, "env"
        quoted = {name: _quote(name, value) for name, value in values.items()}
        lines: list[str] = []
        used: set[str] = set()
        template = Path(example_path) if example_path else None
        if template is not None and template.is_file():
            for line in template.read_text(encoding="utf-8").splitlines():
                match = _ASSIGNMENT.match(line)
                if match and not line.lstrip().startswith("#"):
                    key = match.group(1)
                    used.add(key)
                    lines.append("%s=%s" % (key, quoted[key]) if key in quoted else "%s=" % key)
                else:
                    lines.append(line)
        lines.extend("%s=%s" % (key, val) for key, val in sorted(quoted.items()) if key not in used)
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        if kind == "env":
            staged = target.with_name("%s.tmp-%s" % (target.name, secrets.token_hex(6)))
            _write_private(staged, payload, exclusive=True)
            try:
                if _publish_env(target, staged):
                    return target, kind
            finally:
                staged.unlink(missing_ok=True)
            target, kind = target.with_name("%s.%s" % (target.name, self.session_id)), "session-env"
        # A session-env target must be new and never overwrite an existing file.
        _write_private(target, payload, exclusive=True)
        return target, kind

#!/usr/bin/env python3
"""Repository hygiene gate: scans tracked files for policy violations.

Canonical rules: bin/orama-system/cidf/SKILL.md (LINT-006, LINT-007) and
docs/v2/47-portable-memory-local-topology-invariant.md (orama-system).
"""
from __future__ import annotations

import argparse
import fnmatch
import ipaddress
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

_GIT_SCRIPTS = Path(__file__).resolve().parent.parent / "git"
if str(_GIT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GIT_SCRIPTS))
import audit_engine  # noqa: E402
import private_literal_gate  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stale_plan_check  # noqa: E402


def repo_relative(path: Path, root: Path) -> str:
    """Return repo-relative paths with POSIX separators for stable messages."""
    return path.relative_to(root).as_posix()


def _collapsed(values: Iterable[str]) -> list[str]:
    """Return ``values`` with inner whitespace removed, dropping any that become empty."""
    return ["".join(value.split()) for value in values if "".join(value.split())]


def private_literal_values(root: Path, key: str) -> list[str]:
    """Return the registry values stored under ``key`` in the local-only literal registry.

    Whitespace inside a value is collapsed (legacy behaviour kept for the identity audit).
    A workspace setting that cannot be resolved yields ``[]``: that configuration error is
    reported once, content-free, by ``private_literal_gate.registry_decision``, and this
    lookup must never turn it into a traceback.
    """
    try:
        return _collapsed(private_literal_gate.private_literal_values(key, root))
    except private_literal_gate.WorkspaceSettingError:
        return []


def registry_literal_values_fn(registry: private_literal_gate.Registry) -> Callable[[Path, str], list[str]]:
    """Return an identity-audit lookup backed by one loaded ``Registry`` snapshot.

    Same whitespace-collapsing behaviour as ``private_literal_values``, but it never re-reads
    the registry and never raises, whatever state the snapshot is in (an invalid workspace
    setting simply has no values).
    """

    def lookup(_root: Path, key: str) -> list[str]:
        """Return the snapshot's values for ``key``."""
        return _collapsed(registry.get(key))

    return lookup


# Identity policy: scripts/git/identity-policy.json via audit_engine.py
# (docs/plans/2026-07-24-unified-identity-audit-integrated-plan.md).
FORBIDDEN_TOKENS: tuple[()] = ()
IDENTITY_DOC_EXCEPTIONS = {
    ".mailmap",
    "docs/wiki/08-git-hygiene-and-branching.md",
    # v2 spec doc — quotes forbidden tokens as YAML config examples, not leaks
    "docs/v2/11-idempotency-and-guard-patterns.md",
    # Identity-allowlist scripts and their own docs/tests: the operator's own
    # approved (owner_gmail/owner_name) identity is SUPPOSED to appear here --
    # that is the entire purpose of an allowlist. Without this exemption,
    # scan_private_verboten_literals() flags every file that correctly lists
    # the operator's own already-approved identity as if it were a leak.
    "scripts/git/audit_attribution.sh",
    "scripts/git/check_identity.sh",
    "scripts/git/identity-policy.json",
    "scripts/review/repo_hygiene.py",
    "tests/test_audit_engine.py",
    "docs/next/2026-07-24-plan-unified-identity-audit.md",
    "docs/plans/2026-07-24-unified-identity-audit-integrated-plan.md",
}
# Personal-path leak protection (OpSec) — block any tracked file from containing
# an absolute path under /Users/<anything>/ or /home/<anything>/. Developer
# workstation paths in public docs are a dox risk and hurt portability.
# Pattern intentionally matches the username segment so the check fails even
# if someone copies a teammate's path. Use ~, $REPO_ROOT, or <workspace> instead.
PERSONAL_PATH_PATTERN = re.compile(
    r"(?:/Users/|/home/)([A-Za-z][A-Za-z0-9._-]+)/"
    r"|C:\\Users\\[^\\\"\s]+\\?",
    re.IGNORECASE,
)
# Username segments that are documentation placeholders, not real leaks.
# These appear in .paths.example, skill protocol docs, etc., and should be
# allowed so example commands stay readable. A real workstation username
# like "lawrencecyremelgarejo" will not match this set.
PERSONAL_PATH_PLACEHOLDERS = frozenset({
    "you", "user", "example", "username", "name", "youruser", "yourname",
    "<user>", "<username>", "USERNAME", "USER",
})
PERSONAL_PATH_EXCEPTIONS = {
    # The script itself names the pattern in source as documentation.
    "scripts/review/repo_hygiene.py",
    # Hygiene test asserts the rule against fixture content — must contain
    # a sample personal path to verify detection.
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
}
# Machine-specific OpenClaw workstation layout — never commit; use $OPENCLAW_ROOT,
# detect_openclaw_root(), or ~-relative placeholders in docs.
OPENCLAW_WORKSTATION_LAYOUT = re.compile(
    r"(?:\$\{HOME\}|\$HOME|~)?/?Documents/Terminal\s+xCode/claude/OpenClaw"
)
OPENCLAW_WORKSTATION_EXCEPTIONS = {
    "scripts/review/repo_hygiene.py",
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
}
# Hidden / bidirectional Unicode controls — these can hide malicious code in
# diffs (Trojan-Source style). Block in all tracked files except the hygiene
# script and its tests, which name the codepoints for documentation.
BIDI_CONTROL_CHARS = {
    "‪": "LRE", "‫": "RLE", "‬": "PDF",
    "‭": "LRO", "‮": "RLO",
    "⁦": "LRI", "⁧": "RLI", "⁨": "FSI", "⁩": "PDI",
}
BIDI_CONTROL_EXCEPTIONS = {
    "scripts/review/repo_hygiene.py",
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
}
PRIVATE_GENERATED_TRACKED = {".env", ".env.local", ".paths"}
MARKDOWN_LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
NEW_MARKDOWN_LINE_WARN = 200
EXISTING_MARKDOWN_LINE_WARN = 500
GENERATED_ARTIFACT_PATTERNS = (
    ".DS_Store",
    "*/.DS_Store",
    "._*",
    "*/._*",
    "__pycache__/*",
    "*/__pycache__/*",
    "*.pyc",
    "*.pyo",
    ".pytest_cache/*",
    "*/.pytest_cache/*",
    ".mypy_cache/*",
    "*/.mypy_cache/*",
    "dist/*",
    "*/dist/*",
    "build/*",
    "*/build/*",
    "DerivedData/*",
    "*/DerivedData/*",
    "*.egg-info/*",
    "*.whl",
    "*.tar.gz",
    "*.db",
    "*.sqlite",
    "*.sqlite3",
    "*.duckdb",
    "*.lmdb",
    "*.mdb",
    "*.har",
    "*.webm",
    "*.mp4",
    "*.log",
    "logs/*",
    "data/*",
    "runtime/*",
    "state/*",
    "sessions/*",
    "screenshots/*",
    "captures/*",
    "ui-captures/*",
    "recordings/*",
    "playwright-report/*",
    "test-results/*",
    "*.xcuserstate",
    "*.xcscmblueprint",
    "*.xcodeproj/xcuserdata/*",
    "*.xcworkspace/xcuserdata/*",
    "*.xcuserdatad/*",
)
WORKFLOW_WRITE_MARKERS = (
    "softprops/action-gh-release",
    "peter-evans/create-pull-request",
    "gh pr",
    "gh release",
    "git push",
)
LEGACY_NAME = "ultrathink-system"
STALE_SKILL_REF_TOKENS = (
    "bin/" + "skills",
    "bin" + ".skills",
)
HISTORICAL_HINTS = (
    "previous identity",
    "renamed",
    "historical",
    "archive",
    "migration",
    "provenance",
    "carried over",
)
# High-confidence secret patterns — block literals in tracked files (pre-commit + CI).
# Placeholders like ${env:VAR} and documentation examples are allowed.
SECRET_PATTERN_EXCEPTIONS = {
    "scripts/review/repo_hygiene.py",
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
}

# Private LAN / link-local literals must not ship in tracked config or docs.
# Hardware affinity slugs (win-rtx3080, win-rtx5080) are allowed; RFC1918 IPs are not.
PRIVATE_NETWORK_CONFIG_PREFIXES = (
    "bin/orama-system/config/",
    "bin/config/",
    "config/",
)
PRIVATE_NETWORK_SCAN_PREFIX_EXCEPTIONS = (
    "tests/",
    "docs/LESSONS.md",
    "web/package-lock.json",
    "package-lock.json",
    "pnpm-lock.yaml",
)
PRIVATE_NETWORK_SCAN_FILE_EXCEPTIONS = {
    "scripts/review/repo_hygiene.py",
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
}
# Staged-diff gate. Same classes as Perpetua-Tools scripts/review/repo_hygiene_core.py:
# RFC1918, IPv4/IPv6 loopback, ULA (fc00::/7), and CGNAT (100.64.0.0/10).
# Checked on added index lines only, so unstaged local overlay drift is ignored.
_PROHIBITED_RFC1918_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_PROHIBITED_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_PROHIBITED_ULA_NET = ipaddress.ip_network("fc00::/7")
_PROHIBITED_ADDRESS_SCAN_EXCEPTIONS = frozenset({
    "scripts/review/repo_hygiene.py",
    "tests/test_repo_hygiene_markdown_layout.py",
    "tests/test_repo_hygiene_network_literals.py",
    "tests/test_repo_hygiene_paths_secrets.py",
    "tests/test_repo_hygiene_private_literals.py",
    "tests/test_repo_hygiene_status_cli.py",
    "tests/test_repo_hygiene_tracking.py",
    "tests/test_repo_hygiene_workflow.py",
    "tests/test_repo_hygiene_private_ranges.py",
})
# Candidate extraction only. Classification uses ipaddress.ip_address so a
# partial IPv6 grammar cannot drop compressed forms, and a trailing colon
# (IPv4 port) cannot hide the host. Bracketed literals keep an optional port.
_STAGED_ADDRESS_TOKEN_RE = re.compile(
    r"(?i)(?<![\w:])(?:"
    r"\[[0-9a-f:.]+\](?::\d+)?"
    r"|::ffff:(?:\d{1,3}\.){3}\d{1,3}"
    r"|(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?"
    r"|(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}"
    r")(?![\w])"
)
_HUNK_NEW_START_RE = re.compile(r"\+(\d+)(?:,\d+)?")
PRIVATE_NETWORK_LITERAL_RE = re.compile(
    r"(?<!\w)"
    r"(?:"
    r"169\.254\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r")"
    r"(?!\w)"
)
PRIVATE_NETWORK_LINE_OK_RE = re.compile(
    r"(?:<!--\s*LINT-013-ok\s*-->|#\s*lint-ignore-line\s+LINT-013)",
    re.IGNORECASE,
)
_JSON_STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_YAML_SINGLE_QUOTED_SCALAR_RE = re.compile(r"'([^'\\]|\\.)*'")
_YAML_DOUBLE_QUOTED_SCALAR_RE = re.compile(r'"([^"\\]|\\.)*"')


def _line_outside_json_strings(line: str) -> str:
    """Strip JSON string contents so markers embedded in values cannot bypass LINT-013."""
    return _JSON_STRING_LITERAL_RE.sub('""', line)


def _line_outside_yaml_strings(line: str) -> str:
    """Strip YAML quoted scalar contents so in-value # cannot bypass LINT-013."""
    stripped = _YAML_DOUBLE_QUOTED_SCALAR_RE.sub('""', line)
    return _YAML_SINGLE_QUOTED_SCALAR_RE.sub("''", stripped)


def _private_network_line_allowed(
    line: str, *, is_json: bool, is_yaml: bool = False
) -> bool:
    """Return True when a private-network literal on this line is explicitly allowed."""
    if is_json:
        check_line = _line_outside_json_strings(line)
    elif is_yaml:
        check_line = _line_outside_yaml_strings(line)
    else:
        check_line = line
    return bool(PRIVATE_NETWORK_LINE_OK_RE.search(check_line))


def _redactor_for(
    redactor: private_literal_gate.PathRedactor | None,
    root: Path | None = None,
) -> private_literal_gate.PathRedactor:
    """Return ``redactor``, or build one from a single registry snapshot for a standalone call.

    Every path this checker prints goes through the returned redactor: a pathname that matches
    the private-literal registry is withheld as ``<withheld-path-N>`` and control characters in
    any other path are escaped. An empty registry still escapes control characters.
    """
    if redactor is not None:
        return redactor
    return private_literal_gate.PathRedactor(private_literal_gate.load_registry(root))


def _format_line_refs(line_numbers: list[int], *, limit: int = 3) -> str:
    """Return a short, literal-free summary of one-based line numbers (for stderr messages)."""
    shown = sorted(set(line_numbers))[:limit]
    if not shown:
        return "unknown line"
    if len(shown) == 1:
        return f"line {shown[0]}"
    return "lines " + ", ".join(str(n) for n in shown)


def _emit_hygiene_errors(errors: list[str], redactor: private_literal_gate.PathRedactor) -> None:
    """Print hygiene failures without echoing matched secret or literal material (CodeQL-safe)."""
    for error in errors:
        print(f"ERROR: {redactor.scrub_message(error)}", file=sys.stderr)


def _read_tracked_file_text(
    root: Path,
    rel: str,
    *,
    use_git_index: bool,
    redactor: private_literal_gate.PathRedactor | None = None,
) -> tuple[str | None, str | None]:
    """Return (text, error). error is set when the scan must fail closed."""
    show = _redactor_for(redactor, root).show
    if use_git_index:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f":{rel}"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", errors="replace").strip()
            msg = f"LINT-013: cannot read staged blob for {show(rel)}"
            if detail:
                msg = f"{msg} ({detail})"
            return None, msg
        try:
            return proc.stdout.decode("utf-8"), None
        except UnicodeDecodeError:
            return None, f"LINT-013: cannot decode staged blob for {show(rel)} as UTF-8"
    path = root / rel
    if not path.is_file():
        return None, None
    try:
        return path.read_text(encoding="utf-8"), None
    except UnicodeDecodeError:
        return None, f"LINT-013: cannot decode {show(rel)} as UTF-8"

class PhoneNumberPattern:
    """A channel-prefixed or +E.164 number of 10 to 15 digits, solid or grouped in any way.

    The pattern only finds candidates; the digits are counted in code. A candidate longer than a number is still
    reported when its first unbroken group is a whole number, so a list of numbers cannot pass, or when it is a
    number followed by years or groups of up to three digits. (A longer unrelated suffix still hides a grouped
    number: no rule can tell it from one long run.) The reserved
    fictional 555-01xx range and a date that starts an added diff line pass. Bare digits are caught only by the
    ``private_phone`` entries of the local literal registry. Offers ``search`` like a compiled pattern.
    """

    _CANDIDATE = re.compile(
        r"(?:\b(?:whatsapp|tel|sms|signal|imessage):\+?|(?<![\w)\]])\+)"
        r"(?P<number>\d(?:[ .()-]{0,3}\d)*)",
        re.IGNORECASE,
    )
    _FICTION = re.compile(r"1\d{3}55501\d\d")  # matched against digits only, whatever the grouping
    _DATE = re.compile(r"\d{4}-\d\d-\d\d")
    _SUFFIX = re.compile(r"(?:19|20)\d\d|\d{1,3}")  # a year or a short extension after a number

    # After a complete date on an added-diff line, a short clock hour may still be in the
    # candidate (colons stop the match). A longer glued digit run after the date is a number.
    _DATE_CLOCK_REST = re.compile(r" \d{1,2}")

    def _is_fiction(self, groups: list[str]) -> bool:
        """Excuse a fictional number followed only by years and at most three extension digits."""
        digits = ""
        for taken, group in enumerate(groups, start=1):
            digits += group
            if len(digits) >= 11:
                suffixes = groups[taken:]
                extension_digits = sum(len(suffix) for suffix in suffixes if len(suffix) != 4)
                return (
                    self._FICTION.fullmatch(digits) is not None
                    and extension_digits <= 3
                    and all(map(self._SUFFIX.fullmatch, suffixes))
                )
        return False

    def search(self, text: str) -> re.Match[str] | None:
        """Return the first match that looks like a private phone number, or None."""
        for found in self._CANDIDATE.finditer(text):
            number = found["number"]
            if self._is_fiction(re.findall(r"\d+", number)):
                continue
            dated = self._DATE.match(number)
            if (
                dated is not None
                and found.start() == 0
                and text.startswith("+")
                and (
                    dated.end() == len(number)
                    or self._DATE_CLOCK_REST.fullmatch(number[dated.end() :]) is not None
                )
            ):
                continue
            groups = re.findall(r"\d+", number)
            kept = list(groups)
            total = sum(map(len, kept))
            while len(kept) > 1 and total > 15 and self._SUFFIX.fullmatch(kept[-1]):
                total -= len(kept.pop())
            if any(10 <= digits <= 15 for digits in (total, len(groups[0]))):
                return found
        return None


SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str] | PhoneNumberPattern, str], ...] = (
    (
        "google_api_key",
        re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
        "Google API key (AIza...)",
    ),
    (
        "telegram_bot_token",
        re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),
        "Telegram bot token (bot_id:secret)",
    ),
    (
        "github_pat",
        re.compile(r"\bghp_[0-9A-Za-z]{20,}\b"),
        "GitHub personal access token",
    ),
    (
        "openai_api_key",
        re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
        "OpenAI API key",
    ),
    (
        "anthropic_api_key",
        re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"),
        "Anthropic API key",
    ),
    (
        "aws_access_key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "AWS access key ID (AKIA...)",
    ),
    (
        "private_key",
        re.compile(r"-----BEGIN (RSA |EC |OPENSSH |PRIVATE )?PRIVATE KEY-----"),
        "Private key block",
    ),
    ("phone_number", PhoneNumberPattern(), "phone number"),
)
SECRET_PLACEHOLDER_MARKERS = (
    "${env:",
    "${ENV:",
    "<YOUR_",
    "<your_",
    "REPLACE_ME",
    "CHANGEME",
    "xxx",
)


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a git command in ``root`` and return the completed process."""
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=False,
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def run_git_bytes(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run a git command in ``root`` and return its raw byte output (paths stay lossless)."""
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _decode_git_bytes(data: bytes) -> str:
    """Decode Git output without losing a byte, on every OS.

    Not ``os.fsdecode``: on Windows its error handler rejects bytes that are not UTF-8.
    """
    return data.decode("utf-8", "surrogateescape")


def _decode_git_name(raw: bytes) -> str:
    """Decode one listed name as the filesystem would, surrogate-escaping what it cannot express."""
    try:
        return os.fsdecode(raw)
    except UnicodeDecodeError:
        return _decode_git_bytes(raw)


def _nul_paths(proc: subprocess.CompletedProcess[bytes], what: str) -> list[str]:
    """Decode a ``-z`` path listing losslessly; a failed or unterminated listing raises."""
    if proc.returncode != 0:
        raise RuntimeError(_decode_git_bytes(proc.stderr).strip() or f"{what} failed")
    if proc.stdout and not proc.stdout.endswith(b"\0"):
        raise RuntimeError(f"{what} output is not NUL-terminated")
    return [_decode_git_name(field) for field in proc.stdout.split(b"\0")[:-1] if field]


def tracked_files(root: Path) -> list[str]:
    """List the repository's tracked files relative to ``root`` (``-z``: real, unquoted names).

    Where the filesystem cannot express a byte of a name, it is surrogate-escaped and
    ``check_unscannable_names`` reports it.
    """
    return _nul_paths(run_git_bytes(root, "ls-files", "-z"), "git ls-files")


def staged_tracked_files(root: Path) -> list[str]:
    """Paths with staged index entries (pre-commit / staged-blob scans), real unquoted names."""
    proc = run_git_bytes(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    return _nul_paths(proc, "git diff --cached")


def check_unscannable_names(
    files: list[str],
    root: Path | None = None,
    redactor: private_literal_gate.PathRedactor | None = None,
) -> list[str]:
    """Report tracked names whose content this filesystem cannot open (fail closed).

    Where the filesystem error handler is not surrogateescape (Windows), a name with a
    non-UTF-8 byte is checked out under a different spelling, so the content scans would
    silently skip the file.
    """
    if sys.getfilesystemencodeerrors() == "surrogateescape":
        return []
    show = _redactor_for(redactor, root).show
    return [
        f"tracked name is not UTF-8, so its content cannot be scanned here: {show(rel)}"
        for rel in files
        if any("\udc80" <= char <= "\udcff" for char in rel)
    ]


_GIT_SIMPLE_ESCAPES = {
    ord("a"): 0x07,
    ord("b"): 0x08,
    ord("t"): 0x09,
    ord("n"): 0x0A,
    ord("v"): 0x0B,
    ord("f"): 0x0C,
    ord("r"): 0x0D,
    ord('"'): 0x22,
    ord("\\"): 0x5C,
}


def decode_git_path(text: str) -> str:
    """Return the real pathname for a Git path spelling (shared path contract).

    Text that does not start with ``"`` is already a plain name. A quoted spelling is decoded
    from Git's C-style form (backslash, double quote, the a/b/t/n/v/f/r escapes and three-digit
    octal bytes) to bytes and then decoded as UTF-8 with surrogateescape, so no byte is lost.
    Malformed quoting raises ValueError.
    """
    if not text.startswith('"'):
        return text
    raw = text.encode("utf-8", "surrogateescape")
    out = bytearray()
    i, n = 1, len(raw)
    while i < n:
        byte = raw[i]
        if byte == 0x22:
            if i != n - 1:
                raise ValueError("unescaped quote inside quoted git path")
            return _decode_git_bytes(bytes(out))
        if byte != 0x5C:
            out.append(byte)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        esc = raw[i]
        if esc in _GIT_SIMPLE_ESCAPES:
            out.append(_GIT_SIMPLE_ESCAPES[esc])
            i += 1
        elif 0x30 <= esc <= 0x37:
            digits = raw[i : i + 3]
            if len(digits) != 3 or any(not 0x30 <= d <= 0x37 for d in digits) or int(digits, 8) > 255:
                raise ValueError("malformed octal escape in quoted git path")
            out.append(int(digits, 8))
            i += 3
        else:
            raise ValueError("unknown escape in quoted git path")
    raise ValueError("unterminated quoted git path")


class StatusRecord(NamedTuple):
    """One ``git status --porcelain=v1 -z`` record: ``xy``, complete ``path``, rename/copy ``orig``."""

    xy: str
    path: str
    orig: str | None


def parse_status_z(data: bytes) -> list[StatusRecord]:
    """Parse ``git status --porcelain=v1 -z`` bytes into records (shared path contract).

    Records are ``XY<space>path<NUL>``; an ``R``/``C`` in X or Y is followed by an ``orig<NUL>`` field.
    No arrow is ever parsed. Paths are decoded losslessly. Malformed input raises ValueError.
    """
    if data and not data.endswith(b"\0"):
        raise ValueError("status output is not NUL-terminated")
    fields = data.split(b"\0")[:-1]
    records: list[StatusRecord] = []
    i = 0
    while i < len(fields):
        head = _decode_git_bytes(fields[i])
        i += 1
        if len(head) < 4 or head[2] != " ":
            raise ValueError("malformed status record")
        xy, path = head[:2], head[3:]
        orig: str | None = None
        if xy[0] in "RC" or xy[1] in "RC":
            if i >= len(fields) or not fields[i]:
                raise ValueError("rename or copy record is missing its original path")
            orig = _decode_git_bytes(fields[i])
            i += 1
        records.append(StatusRecord(xy, path, orig))
    return records


def is_binary(path: Path) -> bool:
    """Return True when the file looks binary (contains a NUL byte)."""
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return True
    return b"\0" in chunk


def scan_forbidden_identity(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report tracked files that carry a forbidden identity token."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if rel in IDENTITY_DOC_EXCEPTIONS:
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for token in FORBIDDEN_TOKENS:
            if token in text:
                errors.append(f"forbidden identity token in tracked file: {show(rel)}")
                break
    return errors


def scan_private_verboten_literals(
    root: Path,
    files: list[str],
    *,
    redactor: private_literal_gate.PathRedactor | None = None,
    registry: private_literal_gate.Registry | None = None,
) -> list[str]:
    """Report ``path:line`` for tracked files that contain private-registry literals.

    Registry loading and matching live in scripts/git/private_literal_gate.py; the
    matched value is never reported. The operator identity keys (owner_gmail,
    owner_name) are exempt in IDENTITY_DOC_EXCEPTIONS; every other key applies to
    every file. Paths are rendered through one PathRedactor so a pathname that itself
    contains a registered value is withheld behind a stable label.
    """
    if registry is None:
        registry = private_literal_gate.load_registry(root)
    if redactor is None:
        redactor = private_literal_gate.PathRedactor(registry)
    errors: list[str] = []
    for rel in files:
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line in private_literal_gate.scan_text(
            rel, text, registry, identity_exempt_paths=IDENTITY_DOC_EXCEPTIONS
        ):
            errors.append(f"private verboten literal in tracked file: {redactor.show(rel)}:{line}")
    return errors


def scan_openclaw_workstation_layout(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block committed references to the legacy machine-specific OpenClaw tree path."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if rel in OPENCLAW_WORKSTATION_EXCEPTIONS:
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if not OPENCLAW_WORKSTATION_LAYOUT.search(line):
                continue
            errors.append(
                f"machine-specific OpenClaw path in tracked file: {show(rel)}:{line_no} — "
                "use $OPENCLAW_ROOT, detect_openclaw_root(), or ORAMA_INSTALL_DIR"
            )
            break
    return errors


def scan_personal_paths(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block absolute /Users/<name>/ or /home/<name>/ paths in tracked files.

    Workstation paths in committed files are an OpSec leak (developer name,
    directory layout, sometimes machine hostname). They also break portability.
    Use ~, $REPO_ROOT, or <workspace> placeholders instead.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if rel in PERSONAL_PATH_EXCEPTIONS:
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            m = PERSONAL_PATH_PATTERN.search(line)
            if not m:
                continue
            # The captured username segment; allow well-known doc placeholders.
            username = m.group(1) if m.lastindex and m.lastindex >= 1 else None
            if username and username in PERSONAL_PATH_PLACEHOLDERS:
                continue
            errors.append(
                f"personal absolute path in tracked file: {show(rel)}:{line_no} "
                "— use $HOME/, %USERPROFILE%\\, or $REPO_ROOT"
            )
            break
    return errors


# discover.py previously patched live LAN IPs directly into PT's git-tracked
# config/devices.yml and config/models.yml (patch_devices_yml / patch_models_yml,
# removed 2026-07-08). Every start.ps1/start.sh run dirtied both repos with
# ephemeral DHCP topology, and a careless `git add -A` could commit live LAN
# IPs to the public GitHub repo. Verified before removal: nothing reads the
# live IP back out of tracked config (grep across Perpetua-Tools' orchestrator/
# and src/perpetua/ — zero hits); ModelRegistry's `${VAR:-default}` expansion
# prefers the env var, which lan_discovery.py already syncs from the
# authoritative, UNTRACKED ~/.openclaw/state/last_discovery.json. Block
# reintroduction of that write path.
_DISCOVER_TRACKED_CONFIG_WRITE_PATTERN = re.compile(
    r'''["']config["']\s*/\s*["'](?:devices|models)\.yml["']'''
)
_DISCOVER_REGRESSION_FUNCTION_NAMES = ("patch_devices_yml", "patch_models_yml")


def scan_discover_tracked_config_writes(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block discover.py from writing live LAN topology into tracked config/*.yml.

    See the note above _DISCOVER_TRACKED_CONFIG_WRITE_PATTERN for the incident
    this guards against. Live topology belongs only in
    ~/.openclaw/state/last_discovery.json and the gitignored .env.lmstudio —
    never in git-tracked Perpetua-Tools config/devices.yml or config/models.yml.
    """
    target = "scripts/discover.py"
    show = _redactor_for(redactor, root).show
    if target not in files:
        return []
    path = root / target
    if not path.is_file() or is_binary(path):
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    errors: list[str] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if _DISCOVER_TRACKED_CONFIG_WRITE_PATTERN.search(line):
            errors.append(
                f"discover.py regression: {show(target)}:{line_no}: constructs a path into "
                "PT's tracked config/devices.yml or config/models.yml — live LAN "
                "topology must only go to ~/.openclaw/state/last_discovery.json "
                "and .env.lmstudio (gitignored), never tracked YAML"
            )
        for fn_name in _DISCOVER_REGRESSION_FUNCTION_NAMES:
            if f"def {fn_name}(" in line:
                errors.append(
                    f"discover.py regression: {show(target)}:{line_no}: reintroduces "
                    f"{fn_name}() — removed 2026-07-08 as a doxxing/hygiene risk, "
                    "see the comment above write_env_lmstudio() in this file"
                )
    return errors


def scan_bidi_controls(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block Unicode BiDi control characters (Trojan-Source defense).

    These invisible characters can reorder source code so the rendered
    text differs from the parsed AST. CVE-2021-42574. Mostly relevant
    in code, but markdown can hide them in code fences too.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if rel in BIDI_CONTROL_EXCEPTIONS:
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            for ch, name in BIDI_CONTROL_CHARS.items():
                if ch in line:
                    errors.append(
                        f"BiDi control char in tracked file: {show(rel)}:{line_no}: "
                        f"U+{ord(ch):04X} ({name})"
                    )
                    break
            else:
                continue
            break
    return errors


# Mojibake (LINT-007) — UTF-8 text mis-decoded as cp1252/latin-1 then re-saved.
# Signature: a UTF-8 multibyte lead char (U+00C2-U+00EF) immediately followed by a
# continuation byte (U+0080-U+00BF) OR a cp1252 high-punctuation codepoint. In clean
# English/Greek UTF-8 these never co-occur; in mojibake they always do. Markers are
# written as \u escapes so this file contains no literal mojibake to self-trip on.
MOJIBAKE_RE = re.compile(
    "[\u00c2-\u00ef](?:"
    "[\u0080-\u00bf]"
    "|[\u2013\u2014\u2018-\u201e\u2020-\u2022\u2026\u2030\u2039\u203a\u20ac\u2122"
    "\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc]"
    ")"
)


def scan_mojibake(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block UTF-8 mojibake byte pairs in tracked text (LINT-007).

    Mojibake is text written in one charset and read as another — classically
    UTF-8 bytes decoded as Windows-1252 (e.g. an em-dash U+2014 = E2 80 94 becomes
    the three chars a-circumflex + euro + quote). The most common trigger is a tool
    reading/writing a file without an explicit encoding on a cp1252-default platform
    (Windows). Root cause + repair: docs/LESSONS.md 2026-06-10.

    Describe mojibake by codepoint, never with a literal example, or this gate will
    flag your own doc — there are intentionally no content exceptions.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            m = MOJIBAKE_RE.search(line)
            if m:
                errors.append(
                    f"UTF-8 mojibake in tracked file: {show(rel)}:{line_no}: "
                    f"U+{ord(m.group()[0]):04X} mis-decoded sequence "
                    f"(see docs/LESSONS.md 2026-06-10 / CIDF LINT-007)"
                )
                break
    return errors


def check_private_generated_tracking(
    files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report tracked paths that belong to private generated output."""
    show = _redactor_for(redactor).show
    return [
        f"private/generated config is tracked: {show(rel)}"
        for rel in files
        if rel in PRIVATE_GENERATED_TRACKED
    ]


def check_markdown_link_hygiene(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report broken or non-portable links in tracked markdown files."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if not rel.endswith(".md"):
            continue
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for target in MARKDOWN_LINK_PATTERN.findall(text):
            normalized = target.strip()
            if normalized.startswith("<") and normalized.endswith(">"):
                normalized = normalized[1:-1].strip()
            if normalized.startswith(("http://", "https://", "#", "mailto:")):
                continue
            if normalized.startswith("file://") or normalized.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", normalized):
                errors.append(f"markdown link must be repo-relative: {show(rel)} -> {normalized}")
    return errors


def changed_markdown_files(root: Path) -> set[str]:
    """Return the markdown files changed relative to HEAD."""
    changed: set[str] = set()
    for args in (
        ("diff", "--name-only", "--diff-filter=ACMR", "HEAD", "--", "*.md"),
        ("diff", "--cached", "--name-only", "--diff-filter=ACMR", "HEAD", "--", "*.md"),
    ):
        proc = run_git(root, *args)
        if proc.returncode == 0:
            changed.update(line for line in proc.stdout.splitlines() if line.endswith(".md"))
    return changed


def exists_in_head(root: Path, rel: str) -> bool:
    """Return True when ``rel`` exists in the HEAD commit."""
    proc = run_git(root, "cat-file", "-e", f"HEAD:{rel}")
    return proc.returncode == 0


def check_markdown_size_warnings(
    root: Path,
    files: list[str],
    changed: set[str] | None = None,
    existing: set[str] | None = None,
    *,
    redactor: private_literal_gate.PathRedactor | None = None,
) -> list[str]:
    """Report oversized markdown files as warnings."""
    show = _redactor_for(redactor, root).show
    warnings: list[str] = []
    changed = changed_markdown_files(root) if changed is None else changed
    for rel in sorted(changed):
        if rel not in files or not rel.endswith(".md"):
            continue
        path = root / rel
        if not path.is_file():
            continue
        try:
            line_count = len(path.read_text(encoding="utf-8").splitlines())
        except UnicodeDecodeError:
            continue
        existed_before = rel in existing if existing is not None else exists_in_head(root, rel)
        if not existed_before and line_count > NEW_MARKDOWN_LINE_WARN:
            warnings.append(
                f"{show(rel)} has {line_count} lines; new markdown files over "
                f"{NEW_MARKDOWN_LINE_WARN} lines should ask the user about offloading "
                "related content to references/ or sub-skills"
            )
        if existed_before and line_count > EXISTING_MARKDOWN_LINE_WARN:
            warnings.append(
                f"{show(rel)} has {line_count} lines; existing markdown files over "
                f"{EXISTING_MARKDOWN_LINE_WARN} lines should ask the user about splitting "
                "or redirecting detailed content elsewhere"
            )
    return warnings


def check_generated_artifact_tracking(
    files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report tracked generated artifacts that must not be committed."""
    show = _redactor_for(redactor).show
    errors: list[str] = []
    for rel in files:
        if any(fnmatch.fnmatch(rel, pattern) for pattern in GENERATED_ARTIFACT_PATTERNS):
            errors.append(f"generated artifact is tracked: {show(rel)}")
    return errors


MACOS_DEDUP_DIR_PATTERN = re.compile(r" [2-9]$")
MACOS_DEDUP_EXCLUDED_DIRS = frozenset({".git", ".venv", "node_modules", ".tox"})


STALE_LOCK_AGE_SECONDS = 300  # 5 min — well past any single git op, short of a crash


def scan_stale_git_locks(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block stale .git/*.lock files (D5) — these wedge git operations.

    Interrupted git operations or macOS Finder activity can leave .lock files
    inside the .git directory (index.lock, refs/heads/<branch>.lock, etc).
    Until removed, subsequent git commands fail with "another process holds
    the lock." Doctrine fix: `find .git -name '*.lock' -delete`.

    This hygiene check itself normally runs FROM a git hook (pre-commit),
    which means git's own index.lock — and any sibling lock a wrapping tool
    creates for the same in-flight operation — legitimately exists at the
    exact moment this scan runs. Flagging that lock unconditionally would
    fail every commit on every repo, always (caught 2026-10-18: reproduced
    identically across three separate commit attempts, each with a fresh
    PID in the lock's own filename). Age-gate instead of existence-gate: a
    lock younger than STALE_LOCK_AGE_SECONDS is presumed to be the current
    operation holding it, not an abandoned one.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    git_dir = root / ".git"
    if not git_dir.exists():
        return errors
    now = time.time()
    for dirpath, _dirnames, filenames in os.walk(git_dir):
        for name in filenames:
            if not name.endswith(".lock"):
                continue
            full = Path(dirpath) / name
            try:
                age = now - full.stat().st_mtime
            except OSError:
                continue
            if age < STALE_LOCK_AGE_SECONDS:
                continue
            rel = repo_relative(full, root)
            errors.append(
                f"stale lock file: {show(rel)} — fix: find .git -name '*.lock' -delete"
            )
    return errors


def scan_macos_dedup_dirs(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block macOS Finder dedup directories (D6) — '<name> 2/', '<name> 3/'.

    When Finder copies into a directory that already contains a file/dir of
    the same name, it appends ' 2', ' 3', etc. These shadow real paths and
    contaminate git status / worktree state. Doctrine fix: delete the dir
    and ensure `.gitignore` contains the dedup patterns.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    if not root.exists():
        return errors
    for dirpath, dirnames, _filenames in os.walk(root):
        # Prune excluded directories in-place so os.walk skips them.
        dirnames[:] = [d for d in dirnames if d not in MACOS_DEDUP_EXCLUDED_DIRS]
        for d in dirnames:
            if MACOS_DEDUP_DIR_PATTERN.search(d):
                full = Path(dirpath) / d
                rel = repo_relative(full, root)
                errors.append(
                    f"macOS Finder dedup directory: {show(rel)} — "
                    f"fix: rm -rf '{show(rel)}' and verify .gitignore contains '*\\ <N>/' pattern"
                )
    return errors


# Pattern that matches the leading numeric prefix in docs/v2/NN-slug.md filenames.
_DOCV2_ORDINAL_PATTERN = re.compile(r"^(\d+)-")


def scan_macos_ghost_git_refs(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Detect macOS APFS ghost files in .git/refs/ (D10 — ghost git ref files).

    When APFS deduplication or Finder copies a git refs directory, it may
    create files like ``main 2``, ``feat/my-branch 2`` alongside the real ref
    files.  Git silently treats these as loose refs named
    ``refs/heads/main 2`` (with a literal space), which breaks
    ``git repack -Ad``, ``git gc``, and ``git fsck`` with::

        fatal: bad object refs/heads/main 2

    The fix is to delete these files — their SHA content is redundant with
    the matching loose ref or packed-refs entry, and they carry no useful
    information.
    """
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    git_refs = root / ".git" / "refs"
    if not git_refs.is_dir():
        return errors
    _ghost_pattern = re.compile(r".+\s+\d+$")
    for path in git_refs.rglob("*"):
        if path.is_file() and _ghost_pattern.match(path.name):
            rel = repo_relative(path, root)
            errors.append(
                f"macOS ghost git ref file: {show(rel)} — "
                f"fix: rm '{show(rel)}' (duplicate of "
                f"'{show((path.parent / path.name.rsplit(' ', 1)[0]).as_posix())}')"
            )
    return errors


def scan_docv2_ordinal_collision(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Detect duplicate numeric prefixes in docs/v2/ (D7 — multi-agent collision).

    When parallel agents independently add a docs/v2/NN-*.md file, they each
    compute "the current highest number" from disk and both claim the same
    ordinal (e.g., two files named 18-*). Git silently accepts both because
    the slugs differ — no merge conflict is raised. This scanner catches the
    collision at commit time.

    Fix: rename the newer file to the next free ordinal and update all
    cross-references. Use `ls docs/v2/ | grep '^[0-9]' | sort -V | tail -1`
    to determine the highest existing number, then claim next_free = highest + 1.
    Update docs/v2/README.md "Next free slot" line accordingly.
    """
    show = _redactor_for(redactor, root).show
    docv2 = root / "docs" / "v2"
    if not docv2.is_dir():
        return []
    seen: dict[int, list[str]] = {}
    for p in docv2.iterdir():
        if not p.is_file() or p.suffix != ".md":
            continue
        m = _DOCV2_ORDINAL_PATTERN.match(p.name)
        if m:
            n = int(m.group(1))
            seen.setdefault(n, []).append(p.name)
    errors: list[str] = []
    for n, names in sorted(seen.items()):
        if len(names) > 1:
            colliders = ", ".join(show(name) for name in sorted(names))
            errors.append(
                f"docs/v2 ordinal collision on prefix {n:02d}: {colliders} — "
                f"rename all but the oldest to the next free slot and update refs"
            )
    return errors


def check_git_internal_junk(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """
    Detect macOS metadata files stored under the repository's Git refs directory.
    
    Returns:
        list[str]: A list of error messages, one for each `.DS_Store` file found under `.git/refs`, or an empty list if the refs directory does not exist.
    """
    show = _redactor_for(redactor, root).show
    git_dir = root / ".git"
    refs_dir = git_dir / "refs"
    if not refs_dir.exists():
        return []
    return [
        f"macOS metadata file inside git refs: {show(repo_relative(path, root))}"
        for path in refs_dir.rglob(".DS_Store")
    ]


def is_cursor_environment(name: str, email: str) -> bool:
    """
    Detect whether the current environment or provided identity indicates a Cursor agent commit.

    This returns true when one of the Cursor-specific environment variables is present (CURSOR_AGENT, CURSOR_TRACE_ID, CURSOR_SESSION_ID) or when the provided git identity appears Cursor-related (the name contains "cursor" or the email ends with "@cursor.com" or "@cursor.sh"). Mirrors the is_cursor_agent() gate in scripts/git/check_identity.sh — keep the two in sync.

    Detection is only a PROXY for *when* to run the attribution guard: the Cursor
    environment is the one place the VERBOTEN personal email gets auto-injected as
    a co-author, so that is where we enforce. Cursor Agent itself is an allowed
    author/co-author identity; the actual hard ban is the VERBOTEN pattern (held in
    the private pattern lib + stripped by commit-msg.strip-coauthor).

    Parameters:
        name (str): Git committer name (e.g., output of `git config user.name`).
        email (str): Git committer email (e.g., output of `git config user.email`).

    Returns:
        true if the environment or identity indicates a Cursor agent commit, false otherwise.
    """
    return audit_engine.is_cursor_agent_context(name, email)


def check_identity(root: Path, registry: private_literal_gate.Registry | None = None) -> list[str]:
    """
    Check the repository's configured git user identity and enforce approved Cursor-agent identities.
    
    Parameters:
        root (Path): Repository root where git configuration is read.
        registry (Registry | None): The run's single registry snapshot; when given, the audit
            reads private identity literals from it instead of re-reading the registry.

    Returns:
        list[str]: A list of error messages describing identity problems; empty if the configured identity is acceptable or enforcement is not applicable.
    """
    name = run_git(root, "config", "user.name").stdout.strip()
    email = run_git(root, "config", "user.email").stdout.strip()
    if os.getenv("GITHUB_ACTIONS") == "true" and not name and not email:
        return []
    # Identity enforcement is scoped to Cursor agent commits only — Cursor is the
    # only environment that injects non-approved authors / co-author trailers.
    # Human, Codex, and Claude CLI commits pass through unchecked (mirrors
    # scripts/git/check_identity.sh). Every OTHER hygiene check in this file
    # (forbidden identity tokens, workstation paths, secrets, bidi, links)
    # stays global and unconditional.
    if not audit_engine.is_cursor_agent_context(name, email):
        return []
    try:
        result = audit_engine.is_approved_identity(
            name,
            email,
            root=root,
            repo_name=root.name,
            private_literal_values_fn=(
                registry_literal_values_fn(registry) if registry is not None else private_literal_values
            ),
            profile="configured",
        )
    except audit_engine.IdentityPolicyError as exc:
        return [f"identity policy error: {exc}"]
    if result.approved:
        return []
    return [
        "git identity mismatch: "
        f"found {name or '<unset>'} <{email or '<unset>'}>; "
        f"{result.reason}"
    ]


CC_OPENCLAW_SUBMODULE = "bin/orama-system/skills/openclaw-skills/cc-openclaw"


def _gitlink_sha(root: Path, rel_path: str) -> str | None:
    """Return the gitlink commit sha recorded for ``rel_path``, or None."""
    mode_line = run_git(root, "ls-files", "-s", rel_path).stdout.strip()
    if not mode_line:
        return None
    parts = mode_line.split()
    if not parts or parts[0] != "160000":
        return None
    return parts[1] if len(parts) > 1 else None


def check_ecc(root: Path, files: list[str]) -> list[str]:
    """Validate the ECC submodule pointer and related tracked files."""
    if ".ecc" not in files:
        return []
    ecc_path = root / ".ecc"
    mode = run_git(root, "ls-files", "-s", ".ecc").stdout.strip().split()
    is_gitlink = bool(mode and mode[0] == "160000")
    if is_gitlink and not (root / ".gitmodules").exists():
        return [".ecc is tracked as a gitlink but .gitmodules is absent"]
    if is_gitlink and ecc_path.is_symlink():
        return [".ecc is a gitlink in index but a symlink in the working tree"]
    return []


def check_cc_openclaw_gitlink(root: Path) -> list[str]:
    """F8: cc-openclaw submodule must be a pinned gitlink with .gitmodules entry."""
    errors: list[str] = []
    gitmodules = root / ".gitmodules"
    if not gitmodules.exists():
        return [f"{CC_OPENCLAW_SUBMODULE} gitlink check skipped: .gitmodules missing"]

    text = gitmodules.read_text(encoding="utf-8")
    if f'path = {CC_OPENCLAW_SUBMODULE}' not in text:
        errors.append(f"{CC_OPENCLAW_SUBMODULE} missing from .gitmodules")

    pinned = _gitlink_sha(root, CC_OPENCLAW_SUBMODULE)
    if pinned is None:
        errors.append(f"{CC_OPENCLAW_SUBMODULE} is not tracked as a git submodule (mode 160000)")
        return errors

    submodule_dir = root / CC_OPENCLAW_SUBMODULE
    if submodule_dir.exists() and (submodule_dir / ".git").exists():
        head = run_git(submodule_dir, "rev-parse", "HEAD").stdout.strip()
        if head and head != pinned:
            errors.append(
                f"{CC_OPENCLAW_SUBMODULE} working tree ({head[:12]}) "
                f"does not match pinned gitlink ({pinned[:12]})"
            )
    return errors


def check_workflow_permissions(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report workflows that may write but lack an explicit write permission."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    workflow_dir = root / ".github" / "workflows"
    if not workflow_dir.exists():
        return errors
    for path in sorted(workflow_dir.glob("*.y*ml")):
        text = path.read_text(encoding="utf-8")
        needs_write = any(marker in text for marker in WORKFLOW_WRITE_MARKERS)
        if not needs_write:
            continue
        rel = path.relative_to(root).as_posix()
        if (
            "contents: write" not in text
            and "pull-requests: write" not in text
            and "issues: write" not in text
        ):
            errors.append(f"workflow may write but lacks explicit write permission: {show(rel)}")
    return errors


def check_stale_skill_path_refs(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Report references to skill paths that no longer exist."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for token in STALE_SKILL_REF_TOKENS:
            if token in text:
                errors.append(f"stale skill path/module reference in tracked file: {show(rel)} -> {token}")
                break
    return errors


def _line_has_secret_placeholder(line: str) -> bool:
    """Return True when the line holds an obvious secret placeholder."""
    return any(marker in line for marker in SECRET_PLACEHOLDER_MARKERS)


def _tracked_secret_on_line(line: str, pattern: re.Pattern[str] | PhoneNumberPattern) -> bool:
    """Return True when ``line`` matches a high-confidence secret pattern (never returns the match)."""
    if isinstance(pattern, PhoneNumberPattern):
        return pattern.search(line) is not None
    return any(
        not _line_has_secret_placeholder(match.group())
        for match in pattern.finditer(line)
    )


def check_skill_quality(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """LINT-010/011/012 — catch three recurring silent failures in SKILL.md files.

    LINT-010: all-``1.`` numbered lists in ``## Procedure`` sections.
      Agent runtimes (Hermes, Codex, OpenCode) consume SKILL.md as raw text.
      When every step is ``1.``, step-tracking and procedure parsing break
      silently — the bug that hit 9 openclaw-skills SKILL.md files.

    LINT-011: ``(deprecated)`` inside ``trigger:`` frontmatter strings.
      Trigger strings are routing matchers; injecting ``(deprecated)`` means
      the route only fires when a user literally types that word.

    LINT-012: ``hermes -z`` in any tracked Markdown file.
      ``hermes -z`` is a retired flag (returns an error in current builds).
      Current syntax: ``hermes chat --query "..." --safe-mode --max-turns 1``.
    """
    import re

    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    PROCEDURE_FENCE_RE = re.compile(r"```[a-z]*\n.*?```", re.DOTALL)
    ALL_ONES_RE = re.compile(r"(?m)^1\. .+\n(?:(?!^[^1]).*\n)*?1\. ")
    DEPRECATED_TRIGGER_RE = re.compile(
        r'^(\s*trigger:\s*"[^"\n]*)\(deprecated\)', re.MULTILINE
    )

    for rel in files:
        if not rel.endswith(".md"):
            continue
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        # LINT-011: (deprecated) in trigger strings
        if DEPRECATED_TRIGGER_RE.search(text):
            errors.append(
                f"LINT-011: (deprecated) inside trigger: string — breaks routing: {show(rel)}"
            )

        # LINT-012: hermes -z
        # Skip files that self-document LINT-012 (<!-- lint-ignore LINT-012 -->)
        lint012_exempt = "<!-- lint-ignore LINT-012 -->" in text
        if not lint012_exempt and "hermes -z" in text:
            errors.append(
                f"LINT-012: retired 'hermes -z' flag in markdown — use 'hermes chat --query': {show(rel)}"
            )

        # LINT-013: raw LAN IP literals in skill, plan, or reference docs.
        # IPs must come from env vars (WIN_IP, MAC_IP, LM_STUDIO_*_ENDPOINT).
        # Code-fallback defaults (in .py files) are allowed; docs are not.
        # Exempt: lan-endpoint-contract.md, file-level <!-- lint-ignore LINT-013 -->,
        # or line-level <!-- LINT-013-ok --> / # lint-ignore-line LINT-013 on same line.
        if not rel.endswith(".py") and "<!-- lint-ignore LINT-013 -->" not in text:
            _LAN_RE = re.compile(
                r"(?<!\w)(?:192\.168\.|10\.\d+\.|172\.(?:1[6-9]|2[0-9]|3[01])\.)\d+\.\d+(?!\w)"
            )
            _LINE_OK_RE = re.compile(
                r"(?:<!--\s*LINT-013-ok\s*-->|#\s*lint-ignore-line\s+LINT-013)",
                re.IGNORECASE,
            )
            _ip_hits: list[str] = []
            if "lan-endpoint-contract" not in rel and "windows-provider-routing" not in rel:
                for line_no, line in enumerate(text.splitlines(), start=1):
                    if _LINE_OK_RE.search(line):
                        continue
                    if _LAN_RE.search(line):
                        _ip_hits.append(line_no)
            if _ip_hits:
                errors.append(
                    f"LINT-013: raw LAN IP literal at {_format_line_refs(_ip_hits)} in {show(rel)}"
                    " — use $WIN_IP/$MAC_IP/LM_STUDIO_*_ENDPOINT env vars"
                    " or line-level <!-- LINT-013-ok -->"
                )

        # LINT-014: argv-form secret passing in skill/plan/doc files (S1).
        lint014_exempt = (
            "<!-- lint-ignore LINT-014 -->" in text
            or "lint-ignore" in text and "LINT-014" in text
        )
        if not lint014_exempt and not rel.endswith(".py"):
            _ARGV_SECRET_RE = re.compile(
                r"security\s+add-generic-password\s+.*-w\s+[\"']?\$",
                re.IGNORECASE,
            )
            if _ARGV_SECRET_RE.search(text):
                errors.append(
                    f"LINT-014: argv secret passing in {show(rel)}"
                    " — use store_keychain_secret.sh (stdin pipe)"
                )



        # LINT-015: unlabeled fenced code blocks in skill/reference markdown (v2 mandatory).
        # Every opening ``` fence must carry a language specifier (bash, python, text, yaml,
        # json, etc.). Unlabeled fences prevent syntax highlighting, confuse renderers, and
        # signal intent ambiguity. Only skill/reference .md files are scanned (not docs/v2,
        # CHANGELOG, or historical docs that are too large to fix retroactively).
        # Exempt: files with <!-- lint-ignore LINT-015 --> pragma.
        _SKILL_PATHS = ("bin/orama-system/skills/", "bin/orama-system/references/",
                        ".agents/skills/", ".claude/skills/")
        _in_skill_tree = any(rel.startswith(p) for p in _SKILL_PATHS)
        if (rel.endswith(".md") and _in_skill_tree
                and "<!-- lint-ignore LINT-015 -->" not in text):
            lines_list = text.splitlines()
            fence_depth = 0
            for lno, ln in enumerate(lines_list, 1):
                if re.match(r"^```\s*$", ln):
                    if fence_depth % 2 == 0:  # opening fence
                        errors.append(
                            f"LINT-015: unlabeled fenced code block at {show(rel)}:{lno} "
                            "— add a language specifier (bash/python/text/yaml/json/…)"
                        )
                    fence_depth += 1
                elif re.match(r"^```", ln):
                    fence_depth += 1

        # LINT-010: only scan SKILL.md ## Procedure sections
        if not path.name == "SKILL.md":
            continue
        proc_idx = text.find("## Procedure")
        if proc_idx == -1:
            continue
        proc_text = text[proc_idx:]
        # Strip code fences — numbered lists inside fences are file content
        stripped = PROCEDURE_FENCE_RE.sub("", proc_text)
        if ALL_ONES_RE.search(stripped):
            errors.append(
                f"LINT-010: all-'1.' numbered list in ## Procedure (steps not sequential): {show(rel)}"
            )

    return errors


def scan_tracked_private_network_literals(
    root: Path,
    files: list[str],
    *,
    use_git_index: bool = False,
    redactor: private_literal_gate.PathRedactor | None = None,
) -> list[str]:
    """Block committed private/link-local IPs in tracked config/registry files."""
    redactor = _redactor_for(redactor, root)
    show = redactor.show
    errors: list[str] = []
    for rel in files:
        if rel in PRIVATE_NETWORK_SCAN_FILE_EXCEPTIONS:
            continue
        if any(rel.startswith(prefix) for prefix in PRIVATE_NETWORK_SCAN_PREFIX_EXCEPTIONS):
            continue
        if not any(rel.startswith(prefix) for prefix in PRIVATE_NETWORK_CONFIG_PREFIXES):
            continue
        if not rel.endswith((".json", ".yml", ".yaml")):
            continue
        text, read_err = _read_tracked_file_text(
            root, rel, use_git_index=use_git_index, redactor=redactor
        )
        if read_err:
            errors.append(read_err)
            continue
        if text is None:
            continue
        is_json = rel.endswith(".json")
        is_yaml = rel.endswith((".yml", ".yaml"))
        hits: list[str] = []
        for line_no, line in enumerate(text.splitlines(), start=1):
            if _private_network_line_allowed(line, is_json=is_json, is_yaml=is_yaml):
                continue
            if PRIVATE_NETWORK_LITERAL_RE.search(line):
                hits.append(line_no)
        if hits:
            errors.append(
                f"LINT-013: private network literal at {_format_line_refs(hits)} in {show(rel)}"
                " — use ${env:LM_STUDIO_*_ENDPOINTS} or runtime discovery;"
                " affinity slugs (hardware tier categories) stay in config, not IPs"
            )
    return errors


def scan_tracked_secrets(
    root: Path, files: list[str], *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Block committed API keys, bot tokens, and other high-confidence secrets."""
    show = _redactor_for(redactor, root).show
    errors: list[str] = []
    for rel in files:
        if rel in SECRET_PATTERN_EXCEPTIONS:
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            for kind, pattern, label in SECRET_PATTERNS:
                if _tracked_secret_on_line(line, pattern):
                    errors.append(
                        f"tracked secret pattern ({kind}): {show(rel)}:{line_no} — {label}; "
                        "use ${env:VAR} placeholders or move to .env"
                    )
                    break
            else:
                continue
            break
    return errors


def classify_legacy_name_refs(root: Path, files: list[str]) -> tuple[int, int]:
    """Count active versus historical or allowed legacy-name references."""
    active = 0
    historical = 0
    for rel in files:
        if rel == "scripts/review/repo_hygiene.py":
            continue
        path = root / rel
        if not path.is_file() or is_binary(path):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for line in lines:
            if LEGACY_NAME not in line:
                continue
            lower = line.lower()
            if any(hint in lower for hint in HISTORICAL_HINTS) or "docs/recovery/" in rel:
                historical += 1
            else:
                active += 1
    return active, historical


def _classify_prohibited_address(token: str) -> str | None:
    """Return rfc1918, loopback, ula, or cgnat when token is a prohibited literal."""
    try:
        addr = ipaddress.ip_address(token)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        return "loopback"
    if isinstance(addr, ipaddress.IPv4Address) and addr in _PROHIBITED_CGNAT_NET:
        return "cgnat"
    if any(addr in net for net in _PROHIBITED_RFC1918_NETS):
        return "rfc1918"
    if isinstance(addr, ipaddress.IPv6Address) and addr in _PROHIBITED_ULA_NET:
        return "ula"
    return None


def _parsed_address_token(raw: str) -> str | None:
    """Return a complete address literal, or None when the candidate is not one.

    Bracketed IPv6 drops the brackets and any trailing port. A bare token is
    parsed whole first, so a compressed address is not split on its last
    hextet. Only a token ipaddress rejects is retried with a trailing ``:port``
    removed (``192.168.0.1:8080``).
    """
    token = raw
    if token.startswith("[") and "]" in token:
        token = token[1:token.index("]")]
    try:
        ipaddress.ip_address(token)
    except ValueError:
        host, sep, port = token.rpartition(":")
        if not sep or not port.isdigit() or not host or host.endswith(":"):
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return None
        return host
    return token


def _prohibited_classes_in_text(text: str) -> list[str]:
    """Return the prohibited address classes found in ``text``."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _STAGED_ADDRESS_TOKEN_RE.finditer(text):
        token = _parsed_address_token(match.group())
        if token is None:
            continue
        kind = _classify_prohibited_address(token)
        if kind and kind not in seen:
            seen.add(kind)
            found.append(kind)
    return found


def _apply_diff_file_header(raw: str, prefix: str) -> str | None:
    """Return the complete path from a ``---``/``+++`` header, or None for /dev/null.

    Git quotes the spelling (C-style escapes) and appends a tab after names it must pad. The
    quoting is decoded to bytes first; only then is the ``a/``/``b/`` ``prefix`` removed.
    """
    spelled = raw[4:]
    if spelled.endswith("\t"):
        spelled = spelled[:-1]
    if spelled == "/dev/null":
        return None
    path = decode_git_path(spelled)
    if path.startswith(prefix):
        path = path[len(prefix) :]
    return path


def _iter_staged_added_lines(diff_text: str) -> Iterator[tuple[str, int, str]]:
    """Yield (path, new_line_no, line_text) for added lines in a cached diff.

    ``---``/``+++`` are file headers only before the first hunk of a file. Inside a hunk a line
    starting ``+++`` or ``---`` is content. A malformed quoted header raises ValueError.
    """
    rel: str | None = None
    new_line: int | None = None
    in_hunk = False
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            rel = None
            new_line = None
            in_hunk = False
            continue
        if raw.startswith("@@"):
            in_hunk = True
            match = _HUNK_NEW_START_RE.search(raw)
            new_line = int(match.group(1)) if match else None
            continue
        if in_hunk:
            if rel is None or new_line is None:
                continue
            if raw.startswith("+"):
                yield rel, new_line, raw[1:]
                new_line += 1
            elif raw.startswith("-") or raw.startswith("\\"):
                continue
            else:
                new_line += 1
            continue
        if raw.startswith("--- "):
            _apply_diff_file_header(raw, "a/")
        elif raw.startswith("+++ "):
            rel = _apply_diff_file_header(raw, "b/")


def _address_scan_diff_spec(
    diff_base: str | None,
    diff_head: str | None,
) -> tuple[list[str], str] | str:
    """Return ``(git diff args, finding location)`` or an error string.

    No endpoints means the index (``--cached``), which pre-commit uses.
    Both endpoints mean the three-dot range CI passes for a pull request.
    """
    if (diff_base is None) != (diff_head is None):
        return "diff base and head must both be set"
    if diff_base is None:
        return ["--cached"], "staged file"
    if (
        not diff_base
        or not diff_head
        or diff_base.startswith("-")
        or diff_head.startswith("-")
    ):
        return "diff refs must be non-empty and must not start with '-'"
    return [f"{diff_base}...{diff_head}"], "commit range"


def scan_staged_prohibited_address_literals(
    root: Path,
    *,
    diff_base: str | None = None,
    diff_head: str | None = None,
    redactor: private_literal_gate.PathRedactor | None = None,
) -> list[str]:
    """Block prohibited address literals on added lines.

    Default is ``git diff --cached`` so pre-commit ignores unstaged overlay
    drift. CI passes ``diff_base`` and ``diff_head`` to scan the pull-request
    range, because a CI checkout has an empty index. Error text names the
    path, line, and address class, never the literal.
    """
    show = _redactor_for(redactor, root).show
    spec = _address_scan_diff_spec(diff_base, diff_head)
    if isinstance(spec, str):
        return [f"prohibited private-range scan failed: {spec}"]
    diff_args, where = spec
    proc = run_git_bytes(
        root,
        "diff",
        *diff_args,
        "-U0",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--diff-filter=ACMRT",
    )
    if proc.returncode != 0:
        detail = _decode_git_bytes(proc.stderr).strip() or "git diff failed"
        return [f"prohibited private-range scan failed: {detail}"]
    errors: list[str] = []
    reported: set[tuple[str, int, str]] = set()
    try:
        for rel, line_no, line in _iter_staged_added_lines(_decode_git_bytes(proc.stdout)):
            if rel in _PROHIBITED_ADDRESS_SCAN_EXCEPTIONS:
                continue
            for kind in _prohibited_classes_in_text(line):
                key = (rel, line_no, kind)
                if key in reported:
                    continue
                reported.add(key)
                errors.append(
                    f"prohibited private-range literal ({kind}) in {where}: {show(rel)}:{line_no}"
                )
    except ValueError as exc:
        return [f"prohibited private-range scan failed: unreadable diff header ({exc})"]
    return errors


def _render_status_record(
    record: StatusRecord, redactor: private_literal_gate.PathRedactor
) -> str:
    """Render one status record: redactor and escaping applied to each complete path."""
    if record.xy == "##":
        return redactor.scrub_message(f"## {record.path}")
    show = redactor.show
    if record.orig is not None:
        return f"{record.xy} {show(record.orig)} -> {show(record.path)}"
    return f"{record.xy} {show(record.path)}"


def report_status(
    root: Path, *, redactor: private_literal_gate.PathRedactor | None = None
) -> list[str]:
    """Return the repository status summary lines (complete paths rendered through the redactor).

    Reads ``git status --porcelain=v1 -z --branch`` so a filename is never split on arrow text
    or matched in Git's quoted spelling. A git or parse failure raises RuntimeError (fail closed).
    """
    redactor = _redactor_for(redactor, root)
    status = run_git_bytes(root, "status", "--porcelain=v1", "-z", "--branch")
    if status.returncode != 0:
        raise RuntimeError(f"git status failed: {_decode_git_bytes(status.stderr).strip()}")
    try:
        records = parse_status_z(status.stdout)
    except ValueError as exc:
        raise RuntimeError(f"git status output unreadable: {exc}") from exc
    warnings = ["\n".join(_render_status_record(r, redactor) for r in records)]

    shallow = run_git(root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode == 0:
        warnings.append(f"shallow={shallow.stdout.strip()}")
    return warnings


def scan_link_targets(
    root: Path,
    *,
    redactor: private_literal_gate.PathRedactor | None = None,
    registry: private_literal_gate.Registry | None = None,
) -> list[str]:
    """Check the target text of every tracked symbolic link like the content of a file.

    The content scans open a path, which follows a link: they read the file behind it, or
    nothing for a folder or a dangling link, and never the text that the link publishes. Each
    text is read from the index and given to the same scans as a plain file, the form in which
    Git for Windows checks a link out. A link that cannot be read is an error.
    """
    if registry is None:
        registry = private_literal_gate.load_registry(root)
    redactor = redactor or private_literal_gate.PathRedactor(registry)
    listing = run_git_bytes(root, "ls-files", "--stage", "-z")
    if listing.returncode != 0:
        return ["tracked links cannot be scanned: git ls-files failed"]
    errors: list[str] = []
    for record in filter(None, listing.stdout.split(b"\0")):
        meta, _, raw_name = record.partition(b"\t")
        mode, oid, _stage = meta.decode("ascii").split()
        if mode != "120000":
            continue
        rel = _decode_git_name(raw_name)
        blob = run_git_bytes(root, "cat-file", "blob", oid)
        # Any byte is allowed in a target; the scans pass over a file that is not text.
        text = blob.stdout.replace(b"\0", b"?").decode("utf-8", "replace").encode("utf-8")
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / rel
            try:
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_bytes(text)
                readable = blob.returncode == 0 and copy.is_file() and copy.read_bytes() == text
            except (OSError, ValueError):
                readable = False
            if not readable:
                errors.append(f"tracked link cannot be scanned: {redactor.show(rel)}")
                continue
            for scan in (
                scan_forbidden_identity,
                scan_personal_paths,
                scan_openclaw_workstation_layout,
                scan_bidi_controls,
                scan_mojibake,
                scan_tracked_secrets,
            ):
                errors.extend(scan(Path(folder), [rel], redactor=redactor))
            errors.extend(
                scan_private_verboten_literals(Path(folder), [rel], redactor=redactor, registry=registry)
            )
    return errors


def main() -> int:
    """Run every hygiene check against the repository and return the exit code."""
    parser = argparse.ArgumentParser(description="Repo hygiene guard for orama-system salvage work")
    parser.add_argument("repo", nargs="?", default=".", help="repository root")
    parser.add_argument(
        "--address-diff-base",
        default=None,
        help="base ref for the prohibited-address scan (CI); omit to scan the index",
    )
    parser.add_argument(
        "--address-diff-head",
        default=None,
        help="head ref for the prohibited-address scan (CI); required with --address-diff-base",
    )
    args = parser.parse_args()
    # A console or pipe encoding (cp1252 on Windows) may not hold a tracked name.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    root = Path(args.repo).resolve()
    registry = private_literal_gate.load_registry(root)
    redactor = private_literal_gate.PathRedactor(registry)
    try:
        files = tracked_files(root)
    except RuntimeError as exc:
        _emit_hygiene_errors([f"tracked-file enumeration failed: {exc}"], redactor)
        return 1
    print(f"private-literal registry: {private_literal_gate.registry_status(registry)}", file=sys.stderr)

    errors: list[str] = []
    registry_problem = private_literal_gate.require_usable_registry(registry, root=root)
    if registry_problem:
        errors.append(registry_problem)
    errors.extend(check_identity(root, registry))
    errors.extend(check_unscannable_names(files, root, redactor))
    errors.extend(scan_forbidden_identity(root, files, redactor=redactor))
    errors.extend(
        scan_private_verboten_literals(root, files, redactor=redactor, registry=registry)
    )
    errors.extend(scan_personal_paths(root, files, redactor=redactor))
    errors.extend(scan_discover_tracked_config_writes(root, files, redactor=redactor))
    errors.extend(scan_openclaw_workstation_layout(root, files, redactor=redactor))
    errors.extend(scan_bidi_controls(root, files, redactor=redactor))
    errors.extend(scan_mojibake(root, files, redactor=redactor))
    errors.extend(scan_tracked_secrets(root, files, redactor=redactor))
    link_errors = scan_link_targets(root, redactor=redactor, registry=registry)
    # Where a link is checked out as a plain file, the scans above already reported it.
    errors.extend(error for error in link_errors if error not in errors)
    try:
        staged = staged_tracked_files(root)
    except RuntimeError as exc:
        _emit_hygiene_errors([*errors, f"staged-file enumeration failed: {exc}"], redactor)
        return 1
    staged_set = set(staged)
    config_scan_files = [
        rel
        for rel in files
        if rel.endswith((".json", ".yml", ".yaml"))
        and any(rel.startswith(prefix) for prefix in PRIVATE_NETWORK_CONFIG_PREFIXES)
        and rel not in PRIVATE_NETWORK_SCAN_FILE_EXCEPTIONS
        and not any(rel.startswith(prefix) for prefix in PRIVATE_NETWORK_SCAN_PREFIX_EXCEPTIONS)
    ]
    staged_configs = [rel for rel in config_scan_files if rel in staged_set]
    other_configs = [rel for rel in config_scan_files if rel not in staged_set]
    if staged_configs:
        errors.extend(
            scan_tracked_private_network_literals(
                root, staged_configs, use_git_index=True, redactor=redactor
            )
        )
    if other_configs:
        errors.extend(
            scan_tracked_private_network_literals(
                root, other_configs, use_git_index=False, redactor=redactor
            )
        )
    errors.extend(check_private_generated_tracking(files, redactor=redactor))
    errors.extend(check_markdown_link_hygiene(root, files, redactor=redactor))
    errors.extend(check_generated_artifact_tracking(files, redactor=redactor))
    errors.extend(check_ecc(root, files))
    errors.extend(check_cc_openclaw_gitlink(root))
    errors.extend(check_workflow_permissions(root, redactor=redactor))
    errors.extend(check_stale_skill_path_refs(root, files, redactor=redactor))
    errors.extend(check_git_internal_junk(root, redactor=redactor))
    errors.extend(scan_stale_git_locks(root, redactor=redactor))
    errors.extend(scan_macos_dedup_dirs(root, redactor=redactor))
    errors.extend(scan_macos_ghost_git_refs(root, redactor=redactor))
    errors.extend(scan_docv2_ordinal_collision(root, redactor=redactor))
    errors.extend(
        scan_staged_prohibited_address_literals(
            root,
            diff_base=args.address_diff_base,
            diff_head=args.address_diff_head,
            redactor=redactor,
        )
    )
    warnings = check_markdown_size_warnings(root, files, redactor=redactor)
    stale_warnings, stale_note = stale_plan_check.check_stale_plans(
        root, args.address_diff_base, args.address_diff_head, redactor=redactor
    )
    warnings = [*warnings, *stale_warnings]
    if stale_note:
        print(f"INFO: {stale_note}")
    active_legacy, historical_legacy = classify_legacy_name_refs(root, files)

    try:
        status_lines = report_status(root, redactor=redactor)
    except RuntimeError as exc:
        errors.append(str(exc))
        status_lines = []
    for line in status_lines:
        print(f"INFO: {line}")
    print(
        "INFO: legacy name references "
        f"active={active_legacy} historical_or_allowed={historical_legacy}"
    )
    for warning in warnings:
        print(f"WARNING: {warning}")

    if errors:
        _emit_hygiene_errors(errors, redactor)
        return 1

    print("OK: repo hygiene checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

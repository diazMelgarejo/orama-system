#!/usr/bin/env python3
"""Refuse two review findings on lines a change adds (stdlib only, forward-only).

Rule 1 (tracked ``*.py``): a signature with an added line must be fully annotated, as Ruff
ANN001/ANN201/ANN202 mean it. ``*args``/``**kwargs``, a method's first parameter, lambdas,
overload implementations and dunder/class/static method returns are not judged, and
``# noqa`` / ``# noqa: ANN...`` waives a line, as it does in Ruff.

Rule 2 (shell files): an added ``echo``/``printf`` must not put a raw expansion inside a JSON
string. A ``$(..json..)`` call or a ``*_json`` variable counts as escaped. Limits: JSON held
in variables, heredocs, other commands and strings spanning lines without a trailing
backslash are not seen; round-trip tests prove behaviour.

CLI: ``--staged`` (index, pre-commit) or ``--range BASE HEAD`` (CI). Exit 0 clean,
1 findings, 2 usage or git error. Git plumbing comes from check_bash32_compat.py.
"""
from __future__ import annotations

import argparse
import ast
import re
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "git"))
import check_bash32_compat as shared

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
_RAW_JSON = ("raw shell expansion inside a JSON string; escape the value with a json_escape "
             "function or keep it in a *_json variable")
_NOQA = re.compile(rb"#\s*noqa\b(?:\s*:\s*([A-Z0-9, ]+))?", re.IGNORECASE)
_EXPANSION = (r"\$\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)|\$\{(?:[^{}]|\{[^{}]*\})*\}"
              r"|\$(?:[A-Za-z_]\w*|[0-9@*#?$!-])|`[^`]*`")
_ESCAPED = re.compile(r"\$(?:\(\(|\{#|[#?$!]|\{\w*_json\}|\w*_json\Z|\(\s*\w*json\w*[\s)])")
_TOKEN = re.compile(
    r"(?P<space>\s+)|(?P<stop>[;|&<>)])|'(?P<single>[^']*)'"
    rf'|"(?P<double>(?:\\.|{_EXPANSION}|[^"\\])*)"|(?P<raw>{_EXPANSION})|\\(?P<escape>.)|(?P<char>.)',
    re.DOTALL,
)
_IN_DOUBLE = re.compile(rf'\\([$`"\\])|({_EXPANSION})')


def _definitions(node: ast.AST, in_class: bool, overloads: set[str]) -> Iterator[tuple]:
    """Yield ``(def, is_method, decorator names)`` for every def Ruff would judge."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _DEFS):
            names = {getattr(d, "attr", getattr(d, "id", "")) for d in child.decorator_list}
            if "overload" in names:
                overloads.add(child.name)
            if "overload" in names or child.name not in overloads:
                yield child, in_class, names
            yield from _definitions(child, False, set())
        elif isinstance(child, ast.ClassDef):
            yield from _definitions(child, True, set())
        else:
            yield from _definitions(child, in_class, overloads)


def _waived(line: bytes, code: bytes) -> bool:
    """True when ``line`` carries a ``# noqa`` that covers ``code``, as Ruff reads it."""
    noqa = _NOQA.search(line)
    return noqa is not None and (noqa[1] is None or code in noqa[1])


def python_problems(source: bytes, added: set[int]) -> list[tuple[int, str]]:
    """Missing annotations in signatures (``def`` to the line before the body) with added lines."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as exc:
        line = getattr(exc, "lineno", None) or min(added)
        return [(line, f"does not parse as Python ({getattr(exc, 'msg', exc)}); fix the syntax")]
    lines = source.splitlines()
    found: list[tuple[int, str]] = []
    for node, is_method, names in _definitions(tree, False, set()):
        first = node.body[0]
        start = min([first.lineno] + [d.lineno for d in getattr(first, "decorator_list", [])])
        # A body that begins after the colon on the same line shares that line with the signature.
        own_line = not lines[start - 1][:first.col_offset].strip()
        if added.isdisjoint(range(node.lineno, max(node.lineno, start - own_line) + 1)):
            continue
        spec = node.args
        params = spec.posonlyargs + spec.args
        if is_method and "staticmethod" not in names:
            params = params[1:]
        for param in params + spec.kwonlyargs:
            if param.annotation is None:
                message = f"parameter '{param.arg}' of {node.name}() has no type annotation; add one (name: Type)"
                found.append((param.lineno, message))
        dunder = node.name.startswith("__") and node.name.endswith("__")
        if node.returns is None and not dunder and not (is_method and names & {"staticmethod", "classmethod"}):
            message = f"{node.name}() has no return annotation; add '-> Type' ('-> None' if it returns nothing)"
            found.append((node.lineno, message))
    return [(line, message) for line, message in found
            if not _waived(lines[line - 1], b"ANN001" if message.startswith("parameter") else b"ANN20")]


def _mark(expansion: str) -> str:
    """NUL for a raw expansion, a harmless character for an already escaped or numeric one."""
    return "0" if _ESCAPED.match(expansion) else "\0"


def _words(text: str) -> list[str]:
    """Shell words of one command's arguments, with every expansion replaced by its mark."""
    words: list[str] = []
    word: str | None = None
    for token in _TOKEN.finditer(text):
        kind, value = token.lastgroup, token.group(token.lastgroup)
        if kind == "stop" or (value == "#" and word is None):
            break
        if kind == "space":
            if word is not None:
                words.append(word)
            word = None
            continue
        if kind == "double":
            value = _IN_DOUBLE.sub(lambda m: m.group(1) or _mark(m.group(2)), value)
        elif kind == "raw":
            value = _mark(value)
        word = (word or "") + value
    return words if word is None else words + [word]


def _output(command: str, words: list[str]) -> str:
    """The text ``echo`` or ``printf`` would print, as far as it can be read statically."""
    while words and words[0] in ("-n", "-e", "-E", "--"):
        words = words[1:]
    if command == "echo" or not words:
        return " ".join(words)
    if words[0] == "-v":
        words = words[2:] or [""]
    values = iter(words[1:])

    def fill(spec: re.Match[str]) -> str:
        """Replace one printf conversion with its argument."""
        if spec.group(1) is None:
            return "%"
        return next(values, "") if spec.group(1) in "sbq" else "0"

    return re.sub(r"%%|%[-+ #0-9.*]*([A-Za-z])", fill, words[0])


def _raw_in_json(text: str) -> bool:
    """True when a NUL mark sits inside a string of JSON-looking ``text``."""
    # An object key or a quoted array element; a shell test such as [ "$a" = b ] is neither.
    if not re.search(r'[\[{,]\s*"[^"]*"\s*[:,\]}]', text):
        return False
    inside = False
    for token in re.findall(r'\\[^\0]|"|\0', text):
        if token == '"':
            inside = not inside
        elif token == "\0" and inside:
            return True
    return False


def shell_problems(source: str, added: set[int]) -> list[tuple[int, str]]:
    """Raw expansions in JSON built by ``echo``/``printf`` on added logical lines."""
    found: list[tuple[int, str]] = []
    logical, numbers = "", []
    for number, line in enumerate(source.split("\n"), 1):
        line = line.rstrip("\r")
        numbers.append(number)
        if (len(line) - len(line.rstrip("\\"))) % 2:
            logical += line[:-1]
            continue
        logical, command_line, touched = "", logical + line, sorted(added.intersection(numbers))
        numbers = []
        if not touched or command_line.lstrip().startswith("#"):
            continue
        for call in re.finditer(r"(?<![\w$./-])(echo|printf)(?=\s)", command_line):
            if _raw_in_json(_output(call.group(1), _words(command_line[call.end():]))):
                found.append((touched[0], _RAW_JSON))
                break
    return found


def check(repo: Path, diff_args: list[str]) -> list[str]:
    """Return ``path:line: message`` for every finding in the blobs ``diff_args`` changes."""
    findings: list[str] = []
    for change in shared._changes(repo, diff_args):
        if change.mode not in shared.SCANNED_MODES:
            continue
        blob = shared._git(repo, "cat-file", "blob", change.oid)
        path = change.path.decode("utf-8", "surrogateescape")
        python = path.endswith(".py")
        if not python and not shared.is_shell_path(path, blob[:shared.HEAD_BYTES]):
            continue
        added = shared._added_lines(repo, change, blob)
        if not added:
            continue
        problems = (python_problems(blob, added) if python
                    else shell_problems(blob.decode("utf-8", "replace"), added))
        findings += [f"{path}:{line}: {message}" for line, message in sorted(problems)]
    return findings


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: 0 clean, 1 findings, 2 usage or git error."""
    parser = argparse.ArgumentParser(description="Check added Python signatures and shell JSON")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="lines added in the index (commit time)")
    mode.add_argument("--range", nargs=2, metavar=("BASE", "HEAD"), help="lines added between two commits (CI)")
    parser.add_argument("--repo", default=".", help="repository root (default: current directory)")
    args = parser.parse_args(argv)
    try:
        diff_args = ["--cached"] if args.staged else ["{}...{}".format(*args.range)]
        findings = check(Path(args.repo), diff_args)
    except (RuntimeError, OSError) as exc:
        print(f"error: added-code check failed closed: {exc}", file=sys.stderr)
        return 2
    for finding in findings:
        print(finding, file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

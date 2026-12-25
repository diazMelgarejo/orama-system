#!/usr/bin/env python3
"""Run the pinned Markdown linter on tracked first-party files."""

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.17.2"


def ignored(path: str, patterns: list[str]) -> bool:
    """Return whether the configured exclusions cover a tracked path."""
    return path == "CHANGELOG.md" or any(
        fnmatch.fnmatchcase(path, pattern)
        or fnmatch.fnmatchcase("x/" + path, pattern)
        for pattern in patterns
    )


def linter_command(package: Path, binary: Path) -> list[str]:
    """Return the command that starts the installed linter.

    npm's ``.bin`` entry is a shell script on Windows, and its ``.cmd`` twin would let
    ``cmd.exe`` interpret characters in a filename. So Node runs the package's own entry there.
    """
    if os.name != "nt":
        return [str(binary)]
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("node is not on PATH")
    entry = json.loads(package.read_text(encoding="utf-8"))["bin"]["markdownlint-cli2"]
    return [node, str(package.parent / entry)]


def main() -> int:
    """Select eligible files, run the pinned linter, and verify its count."""
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("changed", "debt"))
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args()
    if args.mode == "changed" and not args.base:
        parser.error("changed mode requires --base")

    config = (ROOT / ".markdownlint-cli2.jsonc").read_text(encoding="utf-8")
    config = re.sub(r"(?m)^\s*//.*$", "", config)
    patterns = json.loads(config)["ignores"]
    command = ["git", "ls-files", "-z", "--", "*.md"]
    if args.mode == "changed":
        command = ["git", "diff", "--name-only", "-z", "--diff-filter=ACMR",
                   args.base, args.head, "--", "*.md"]
    names = subprocess.check_output(command, cwd=ROOT).decode().split("\0")
    files = [name for name in names if name and not ignored(name, patterns)]
    if not files:
        if args.mode == "changed":
            print("No eligible Markdown files changed; lint skipped.")
            return 0
        print("ERROR: full debt scan selected zero Markdown files", file=sys.stderr)
        return 1

    package = ROOT / "node_modules/markdownlint-cli2/package.json"
    binary = ROOT / "node_modules/.bin/markdownlint-cli2"
    if not package.exists() or json.loads(package.read_text(encoding="utf-8"))["version"] != VERSION or not binary.exists():
        print(f"ERROR: install markdownlint-cli2@{VERSION} locally", file=sys.stderr)
        return 1
    try:
        command = linter_command(package, binary)
    except (KeyError, TypeError, FileNotFoundError) as exc:
        print(f"ERROR: cannot start markdownlint-cli2: {exc}", file=sys.stderr)
        return 1
    # A tracked filename must not be interpreted as a glob or an option.
    globs = ["./" + re.sub(r"([*?\[\]{}!()\\])", r"\\\1", name) for name in files]
    result = subprocess.run([*command, *globs], cwd=ROOT, text=True, encoding="utf-8",
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout, end="")
    count = re.search(r"(?m)^Linting: (\d+) file\(s\)\s*$", result.stdout)
    if not count or int(count.group(1)) != len(files):
        print(f"ERROR: expected {len(files)} files; linter count missing or different", file=sys.stderr)
        return 1
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""PreToolUse guard for the Bash tool: stop commands that are fine in bash on Linux but fail or
misbehave under zsh and the BSD tools on macOS, or that dump secrets, before they run.

Every rule is data (id, level, summary, fix hint) with bad and good fixtures. `--self-test` runs the
fixtures, `--markdown` renders the rule table that shell-hygiene/SKILL.md embeds (a test keeps the
two equal), and the same registry drives the hook, so the rules, the docs and the tests cannot drift.

Hook protocol (Claude Code PreToolUse): JSON on stdin; exit 2 blocks and feeds stderr back to the
model; exit 0 with a JSON `additionalContext` warns without blocking.

Controls:
  # gotcha-ok: <id>[,<id>] (or `all`)   in the command: skip those rules for that command
  SHELL_GOTCHAS_MODE=enforce|warn|off   enforce (default) blocks; warn downgrades every block to a
                                        warning (staged rollout); off disables the hook
  --report                              show how often each rule fired (from the log)
  SHELL_GOTCHAS_LOG=<file>              usage log (rule ids and a command hash only, never the
                                        command text); default $XDG_STATE_HOME/shell-gotchas/usage.log,
                                        else the same path under ~/.local/state; never written inside
                                        the Claude configuration directory
"""

from __future__ import annotations

import glob
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import sys
import tempfile
import time
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """A loader that always compiles the source file and never consults cached bytecode."""

    def get_code(self, fullname: str) -> types.CodeType:
        """Compile the current source bytes; a timestamp-valid .pyc may hold different code."""
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


def _load_sibling(name: str) -> types.ModuleType:
    """Load a sibling module from the source file beside the invoked entry point.

    Symlinks are not resolved: dependencies are installed beside the entry point that was run.
    The module is not registered in ``sys.modules``, so a same-named module loaded earlier is never
    used instead, and code in the siblings must not look itself up there (pickling, dataclasses).
    """
    path = str(Path(__file__).absolute().parent / f"{name}.py")
    loader = _SourceOnlyLoader(name, path)
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


_edits = _load_sibling("shell_gotchas_edits")
STMT = _edits.STMT
_command_list = _edits._command_list
_edit_test_pairs = _edits._edit_test_pairs
_edit_then_test_unchained = _edits._edit_then_test_unchained
_mask_quotes = _edits._mask_quotes
_test_reached = _edits._test_reached
_simulate = _edits._simulate
LITERAL_STATUS = _edits.LITERAL_STATUS
SYNTAX_WORD = re.compile(r"[})]|fi|done|esac|then|do|else|set\b.*|(?:\[\[?|test)[ \t]+\"?\$\?.*")  # not a command that can fail
strip_heredocs = _edits.strip_heredocs
_is_proof = _load_sibling("shell_gotchas_proof")._is_proof

BASH_COMMAND = re.compile(r"(?:^|[\s;&|(])(?:[^\s;&|()]*/)?bash[ \t]+(?:-[A-Za-z]*[ \t]+)*-c[ \t]+(?P<body>'[^']*'|\"(?:\\.|[^\"\\])*\")")
ESCAPE = re.compile(r"#[ \t]*gotcha-ok[ \t]*:[ \t]*([\w,*-]+)")
CREATES_FILES = re.compile(r"\b(?:touch|mkdir|cp|mv|tar|unzip|gunzip|make|cmake|npm|pnpm|yarn|pip3?|python3?|node|cargo|go|curl|wget|git[ \t]+(?:checkout|pull|clone|restore|reset|stash|merge|rebase))\b|>")
NO_WORDS = {"echo", "printf", "test", "[", "[[", "cd", "export", "read", "unset", "return", "local"}
RESERVED = "status|pipestatus|path|argv|options|commands|aliases|functions|nameddirs"
LIST_PRODUCERS = r"(?:ls|find|fd|rg|grep|git[ \t]+(?:ls-files|diff|status|log|branch|tag)|sort|uniq|cut|tr|awk|sed|cat|head|tail)"
COMMAND_WORDS = r"(?:git|gh|python3?|node|npm|pnpm|pytest|curl|codex|ls|grep|rg|sed|awk|find|docker|make)"


@dataclass(frozen=True)
class Rule:
    """One guarded shell gotcha: what it is, how to fix it, and fixtures that prove it."""

    id: str
    level: str  # "deny" blocks the command, "warn" adds context without blocking
    summary: str
    hint: str
    check: Callable[[str, str], bool]  # (heredoc-stripped command, cwd) -> fires?
    bad: tuple[str, ...]
    good: tuple[str, ...]
    zsh_only: bool = False  # skipped when the command's body runs under bash
    raw: bool = False  # check sees the full command, heredoc bodies included


def pat(pattern: str) -> Callable[[str, str], bool]:
    """Return a check that fires when *pattern* matches anywhere in the command."""
    regex = re.compile(pattern, re.M)
    return lambda command, _cwd: bool(regex.search(command))


def _bash4_in_zsh(command: str, _cwd: str) -> bool:
    """Bash-4 case conversion or `mapfile`/`readarray`, including inside `$(...)` bodies."""
    expansions = _mask_quotes(command, double=False)
    executable = _mask_quotes(command)
    return bool(re.search(r"\$\{[A-Za-z_]\w*(?:,,|\^\^|,|\^)\}", expansions)
                or re.search(STMT + r"(?:mapfile|readarray)\b", executable, re.M)
                or any(_bash4_in_zsh(body, _cwd) for body in _cmdsubs(command)))


def _quote_contexts(command: str) -> list[str | None]:
    """Track simple shell quote context; this is not a shell parser."""
    contexts: list[str | None] = []
    quote = None
    substitutions: list[tuple[str | None, int]] = []
    i = 0
    while i < len(command):
        c = command[i]
        contexts.append(quote)
        if c == "\\" and quote != "'" and i + 1 < len(command) and (
            quote is None or command[i + 1] in '$`"\\\n'
        ):
            contexts.append("escaped")
            i += 2
            continue
        if c == "$" and quote != "'" and command[i:i + 2] == "$(":
            substitutions.append((quote, 1))
            contexts.append(quote)
            quote = None
            i += 2
            continue
        if quote is None and substitutions and c in "()":
            parent_quote, depth = substitutions[-1]
            depth += 1 if c == "(" else -1
            if depth:
                substitutions[-1] = (parent_quote, depth)
            else:
                substitutions.pop()
                quote = parent_quote
        elif quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
        i += 1
    return contexts


def _cmdsubs(command: str, *, contexts: list[str | None] | None = None) -> list[str]:
    """Find executable $(...) bodies, ignoring single quotes and escaped dollars."""
    bodies = []
    if contexts is None:
        contexts = _quote_contexts(command)
    i = 0
    while i < len(command):
        c = command[i]
        if c == "$" and contexts[i] not in ("'", "escaped") and command[i:i + 2] == "$(" and command[i:i + 3] != "$((":
            start = i + 2
            j, depth, inner_quote = start, 1, None
            while j < len(command) and depth:
                ch = command[j]
                if ch == "\\" and inner_quote != "'":
                    j += 2
                    continue
                if ch == "'" and inner_quote != '"':
                    inner_quote = None if inner_quote == "'" else "'"
                elif ch == '"' and inner_quote != "'":
                    inner_quote = None if inner_quote == '"' else '"'
                elif inner_quote is None:
                    depth += (ch == "(") - (ch == ")")
                j += 1
            if depth == 0:
                bodies.append(command[start:j - 1])
                i = j
                continue
        i += 1
    return bodies


def _after_cmdsub(command: str, start: int) -> int:
    """Return the index just past the `$( ... )` that opens at or after *start*."""
    i, depth = command.index("$(", start) + 2, 1
    while i < len(command) and depth:
        depth += (command[i] == "(") - (command[i] == ")")
        i += 1
    return i


def _unquoted_list_var(command: str, _cwd: str) -> bool:
    """A multi-word `$(...)` result stored in a variable and then used unquoted as arguments."""
    for m in re.finditer(r"(?<![\w$])([A-Za-z_]\w*)=\"?\$\([ \t]*" + LIST_PRODUCERS + r"\b", command):
        name, end = m.group(1), _after_cmdsub(command, m.start())
        for stmt in re.split(r"[;&|\n]+", command[end:]):
            words = stmt.split()
            if words and words[0] not in NO_WORDS and re.search(r"(?<![\"'\w$])\$\{?" + name + r"\}?(?=\s|$)", stmt):
                return True
    return False


def _command_in_variable(command: str, _cwd: str) -> bool:
    """A command line stored in a string variable and then run as `$VAR args`."""
    pattern = r"""(?<![\w$])([A-Za-z_]\w*)=(["'])""" + COMMAND_WORDS + r"""\b[^"']*\2"""
    return any(re.search(STMT + r"\$\{?" + m.group(1) + r"\}?[ \t]", command) for m in re.finditer(pattern, command))


def _unmatched_glob(command: str, cwd: str) -> bool:
    """An unquoted glob that matches nothing in the working directory aborts the whole zsh command."""
    if re.search(r"\b(?:cd|pushd|ssh|docker|kubectl)\b|nonomatch|setopt|\(N\)|nullglob", command):
        return False
    for stmt in re.split(r"[;&|\n]+", command):
        if CREATES_FILES.search(stmt):
            return False  # later globs may match files this command is about to create
        if not stmt.strip() or stmt.lstrip().startswith(("case ", "[[", "[ ", "if [", "for ", "while ")):
            continue
        try:
            tokens = shlex.split(stmt, posix=False)
        except ValueError:
            continue
        for tok in tokens[1:]:
            if tok in ("[", "[[") or tok.startswith("-") or re.search(r"[\"'`$\\{]", tok):
                continue
            if re.fullmatch(r"[A-Za-z0-9_./~*?\[\]-]+", tok) and re.search(r"[*?\[]", tok):
                path = os.path.expanduser(tok) if tok.startswith("~") else os.path.join(cwd, tok)
                if not glob.glob(path):
                    return True
    return False


def _env_dump(command: str, _cwd: str) -> bool:
    """`env`, `printenv` or `export -p` with no filter that drops the values."""
    start = STMT + r"(?:env|printenv|export[ \t]+-p|declare[ \t]+-x|typeset[ \t]+-x)[ \t]*(?=\||;|&|$)"
    safe = r"\|[ \t]*(?:cut[ \t]+-d[ \t]*=[ \t]*-f[ \t]*1(?=[ \t|]|$)|wc\b|grep[ \t]+-\w*[cq]\w*)"
    # Only this statement's pipeline counts: cut it at the first `;`, `&`, `&&`, `||` or newline (an `N>&M` redirection is not a separator).
    return any(not re.search(safe, re.split(r";|(?<!>)&|\|\||\n", command[m.end():], maxsplit=1)[0]) for m in re.finditer(start, command, re.M))


def _commit_without_message(command: str, _cwd: str) -> bool:
    """`git commit` that would open an editor: no message flag in its arguments."""
    flags = r"(?:^|[ \t])(?:-[A-Za-z]*[mFC][A-Za-z]*(?:[ \t=]|$)|--message|--file|--no-edit|--allow-empty-message|--reuse-message)"
    return any(
        not re.search(flags, m.group(1))
        for m in re.finditer(STMT + r"git[ \t]+(?:-[cC][ \t]+\S+[ \t]+)*commit\b([^;&|\n]*)", command, re.M)
    )


def _codex_review_stdin(command: str, _cwd: str) -> bool:
    """`codex review` without `< /dev/null` waits silently on stdin."""
    args = r"((?:[0-9]*>&[0-9-]*|[^;&|\n])*)"  # arguments, keeping `2>&1`-style fd redirections inside the capture
    return any(not re.search(r"<[ \t]*/dev/null", m.group(1)) for m in re.finditer(STMT + r"codex[ \t]+review\b" + args, command, re.M))


def _edit_then_test_unproven(command: str, _cwd: str) -> bool:
    """A fail-fast edit is followed by a test with no usable check that the edit landed.

    A proof counts only when it verifies content (see `_is_proof`) and its own failure keeps the
    test from running (not swallowed by `|| true`, and under the errexit state in force at that point).
    Every path that reaches the test needs such a proof running on it: the path where nothing fails, and
    each path where one non-literal command between the edit and the test fails (a skipped or failed
    check proves nothing on that path). A test no path reaches is not this rule's concern.
    """
    for between, raw, opts, return_ok in _edit_test_pairs(command):
        elements = _command_list(between, raw, return_ok)
        last = len(elements) - 1
        proofs = [k for k, element in enumerate(elements[:last]) if _is_proof(element[2], elements[0][2], _cwd)]
        paths = [frozenset()] + [frozenset({m}) for m in range(1, last) if elements[m][1] not in LITERAL_STATUS and not SYNTAX_WORD.fullmatch(elements[m][1])]
        for faults in paths:
            reached, executed = _simulate(elements, faults, opts)
            if reached and not any(k in executed and k not in faults
                                   and not _test_reached(elements, faults | {k}, opts) for k in proofs):
                return True
    return False


RULES: tuple[Rule, ...] = (
    Rule("zsh-set-unquoted", "deny", "`set -- $var` does not word-split in zsh",
         "use an array (`args=(a b); set -- \"${args[@]}\"`) or loop with `while IFS= read -r x`",
         pat(STMT + r"set[ \t]+--[ \t]+\$\{?[A-Za-z_]\w*\}?(?=[\s;&|)]|$)"),
         ("for s in 'a 1'; do set -- $s; done",), ('set -- "$@"', "set -- a b"), zsh_only=True),
    Rule("zsh-for-scalar", "warn", "`for x in $var` iterates once over a scalar in zsh",
         "iterate an array (`\"${arr[@]}\"`), a glob, or `while IFS= read -r x` over the lines",
         pat(r"\bfor[ \t]+\w+[ \t]+in[ \t]+\$\{?[A-Za-z_]\w*\}?[ \t]*(?:;|\n|$)"),
         ("for f in $files; do echo $f; done",),
         ('for f in "${files[@]}"; do :; done', "for f in $(ls); do :; done", "for f in a b; do :; done"), zsh_only=True),
    Rule("zsh-unquoted-list-var", "warn", "a multi-line `$(...)` result is passed unquoted, so zsh sends it as one word",
         "build an array, pass globs, or use `xargs`/`while IFS= read -r`; never `cmd $LIST`",
         _unquoted_list_var,
         ('F="$(ls tests | grep id)"; pytest $F', "files=$(git diff --name-only); git add $files"),
         ('F="$(ls)"; echo "$F"', "n=$(git rev-parse HEAD); echo $n", 'F="$(ls)"; printf "%s\\n" $F'), zsh_only=True),
    Rule("zsh-command-in-variable", "deny", "a command line stored in a string variable is not split into words by zsh",
         "use a function or an array (`GIT=(git -C dir); \"${GIT[@]}\" status`)",
         _command_in_variable, ('GIT="git -C /x"; $GIT status',),
         ('X="git"; echo "$X"', 'GIT=(git -C /x); "${GIT[@]}" status'), zsh_only=True),
    Rule("zsh-reserved-var", "deny", "assigning `status`, `path`, `argv`... clobbers a zsh special parameter",
         "rename it (`job_status`, `file_path`); `path` is tied to PATH and breaks every later command",
         lambda c, _cwd: bool(
             re.search(STMT + r"(?:(?:local|typeset|declare|export|readonly)[ \t]+(?:-\w+[ \t]+)*)?(?:" + RESERVED + r")=(?!=)", c, re.M)
             or re.search(r"\bfor[ \t]+(?:" + RESERVED + r")[ \t]+in\b", c)
             or re.search(r"\bread[ \t]+(?:-\w+[ \t]+)*(?:" + RESERVED + r")\b(?!\w)", c)),
         ("status=$?; echo $status", "path=$(pwd); ls", "while IFS= read -r path; do :; done < f",
          "for path in a b; do :; done", "local status=1"),
         ("job_status=$?", "my_path=$(pwd)", 'export PATH="$PATH:/x"', "echo path=$x"), zsh_only=True),
    Rule("zsh-unmatched-glob", "warn", "an unquoted glob with no match aborts the whole command in zsh (`no matches found`)",
         "quote the pattern for the tool, use `find`, or add `(N)`; check the files exist first",
         _unmatched_glob, ("ls *.zzz",), ("ls *.txt", 'ls "*.zzz"', "make && ls *.zzz", "touch a.zzz; ls *.zzz"), zsh_only=True),
    Rule("zsh-colon-modifier", "warn", "`$var:x` starts a history-style modifier in zsh (`$sha:src/a.py` is rewritten)",
         "brace the name: `\"${sha}:src/a.py\"`",
         pat(r"\$[A-Za-z_]\w*:[ahrestluAQqxfFg&]"),
         ('git show "$sha:src/a.py"',), ('git show "${sha}:src/a.py"', 'echo "$PATH:/x"'), zsh_only=True),
    Rule("git-worktree-relative", "warn", "`git -C <repo> worktree add <relative>` resolves the path from <repo>, not the shell",
         "pass an absolute path, then `git -C <repo> status` to confirm the checkout stayed clean",
         pat(STMT + r"git[ \t]+-C[ \t]+\S+[ \t]+worktree[ \t]+add[ \t]+(?:-\w+[ \t]+(?:\S+[ \t]+)?)?(?![/~$\"'-])\S"),
         ("git -C /repo worktree add ../x -b y",), ("git -C /repo worktree add /abs/x -b y", "git -C /repo status")),
    Rule("echo-backslash", "deny", "zsh and BSD `echo` interpret backslash sequences (`\\copy`, `\\n`) inside quotes",
         "use `printf '%s\\n' 'text'` for literal text",
         pat(STMT + r"""echo[ \t]+(?:-\w+[ \t]+)*(?:"[^"\n]*\\[A-Za-z][^"\n]*"|'[^'\n]*\\[A-Za-z][^'\n]*')"""),
         (r'echo "\copy t from f"', r"echo '\n'"), (r'printf "%s\n" "\copy t"', 'echo "hello"')),
    Rule("bsd-cat-A", "deny", "macOS `cat` has no `-A`", "use `cat -et file` or `od -c file | head`",
         pat(STMT + r"cat[ \t]+(?:-\w+[ \t]+)*-\w*A\w*"), ("cat -A file",), ("cat -et file", "cat file")),
    Rule("bsd-grep-P", "deny", "macOS `grep` has no `-P` (Perl regex)", "use `grep -E`, `rg -P`, or `git grep -P`",
         pat(STMT + r"grep[ \t]+(?:-\S+[ \t]+)*-\w*P\w*"),
         ("grep -P '\\d+' f", "ls | grep -oP 'a'"), ("git grep -P 'a'", "rg -P 'a'", "grep -E 'a' f")),
    Rule("bsd-sed-inplace", "deny", "BSD `sed -i` needs a suffix argument; `sed -i 's/a/b/' f` fails",
         "use `sed -i '' 's/a/b/' f`, or write with python3",
         pat(r"\bsed[ \t]+(?:-[A-Za-z]+[ \t]+)*-i[ \t]+(?!''|\"\")"),
         ("sed -i 's/a/b/' f", "sed -i -e 's/a/b/' f"),
         ("sed -i '' 's/a/b/' f", "sed -i.bak 's/a/b/' f", "sed 's/a/b/' f")),
    Rule("bsd-sed-word-boundary", "warn", "BSD `sed` has no `\\b` word boundary", "use `[[:<:]]`/`[[:>:]]`, or python3",
         pat(r"\bsed\b[^|;\n]*\\b"), (r"sed 's/\bfoo\b/x/' f",), ("sed 's/foo/x/' f", "sed -E 's/foo|bar/x/' f")),
    Rule("secret-env-dump", "deny", "dumping the environment prints every secret in it",
         "list names only (`env | cut -d= -f1`) or test one value (`printenv NAME | wc -c`)",
         _env_dump, ("env | grep -i url", "printenv", "export -p | grep DB", "env | grep X; echo | wc -l"),
         ("env FOO=1 python3 x.py", "printenv HOME", "env | cut -d= -f1", "env | wc -l", "env | grep PATH | wc -l")),
    Rule("secret-file-read", "warn", "reading a credentials or `.env` file prints its values",
         "count or list keys (`grep -c`, `cut -d= -f1`) and never paste the values",
         pat(r"\b(?:cat|head|tail|less|more|bat)[ \t]+[^|;&\n]*(?:\.env(?:\.\w+)?\b|\.netrc|credentials|id_rsa|id_ed25519|\.pem\b|\.gbrain/config\.json|\.aws/|\.ssh/)"),
         ("cat ~/.gbrain/config.json", "head -3 .env"), ("cat README.md", "ls ~/.ssh", "grep -c KEY .env")),
    Rule("git-interactive", "deny", "interactive git commands wait for a terminal that is not there",
         "use non-interactive forms (`git add <paths>`, `git rebase <base>`, `git diff`)",
         pat(STMT + r"git[ \t]+(?:rebase[ \t]+(?:-\S+[ \t]+)*(?:-i\b|--interactive)|add[ \t]+(?:-\S+[ \t]+)*(?:-[pi]\b|--patch|--interactive)|(?:mergetool|difftool)\b)"),
         ("git rebase -i HEAD~3", "git add -p", "git difftool"), ("git rebase origin/main", "git add -A", "git diff --stat")),
    Rule("git-commit-no-message", "deny", "`git commit` without a message opens an editor and hangs",
         "pass `-m \"msg\"` or `-F -` with a heredoc, or `--no-edit` when amending",
         _commit_without_message, ("git commit", "git commit -a", "git commit --amend"),
         ("git commit -m x", "git commit -q -F -", "git commit --amend --no-edit", 'git commit -am "x"', "git commit -qm x")),
    Rule("codex-review-stdin", "deny", "`codex review` blocks silently on stdin", "end the command with `< /dev/null`",
         _codex_review_stdin, ('codex review "x"', 'codex review "x" 2>&1'),
         ('codex review "x" < /dev/null', 'codex review "x" 2>&1 < /dev/null')),
    Rule("kill-by-pattern", "warn", "`pkill -f` and `kill $(pgrep -f ...)` match the wrapper shell and this command itself",
         "match with a bracket (`pgrep -f '[s]erver'`), use a pid file, or kill a known pid",
         pat(STMT + r"pkill[ \t]+-f\b|\bkill[ \t]+(?:-\w+[ \t]+)*\$\([ \t]*pgrep[ \t]+-f"),
         ("pkill -f server", "kill $(pgrep -f server)"), ("kill 1234", "pgrep -f '[s]erver'")),
    Rule("bash4-in-zsh", "deny", "`${var,,}`, `${var^^}`, `mapfile` and `readarray` are bash 4+; they fail in zsh and bash 3.2",
         "use `tr '[:upper:]' '[:lower:]'` and `while IFS= read -r line`",
         _bash4_in_zsh,
         ("x=${y,,}", "mapfile -t a < f"), ("x=$(echo \"$y\" | tr A-Z a-z)", "echo ok"), zsh_only=True),
    Rule("edit-then-test-unchained", "deny",
         "a test in the same command still runs when the edit before it failed (`;`, newline or `||`)",
         "chain edit, proof and test with `&&`, e.g. `edit && grep -q '<expected new text>' <file> && pytest`; "
         "`set -e` is weaker: it does not abort on failures in if-conditions or non-final commands of "
         "`&&`/`||` lists (`set -e; git apply missing.patch || pytest -q` still runs pytest), "
         "and `|| exit 1` (or `if ! ...; then exit 1; fi`) is needed for a handled failure; "
         "printing `$?` does not stop anything",
         _edit_then_test_unchained,
         ("sed -i '' 's/a/b/' f.py; pytest -q",
          "python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
          "env -u UNUSED python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
          "cat > f.py <<'EOF'\nx = 1\nEOF\npytest -q",
          "tee f.py <<'EOF'\nx = 1\nEOF\npytest -q",
          "set -e; set +e; sed -i '' 's/a/b/' f.py; pytest -q",
          "set -e; set +o errexit; sed -i '' 's/a/b/' f.py; pytest -q",
          "set -e; sed -i '' 's/a/b/' f.py && cmp -s f.py g.py || true; pytest -q",
          "set -e; git apply missing.patch || pytest -q",
          "sed -i '' 's/a/b/' f.py || echo failed; pytest -q",
          "sed -i f.py; echo $?; pytest -q",
          "sed -i f.py; if [ $? -ne 0 ]; then echo failed; fi; pytest -q",
          "cat <<'EOF' | python3 -\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
          "env -S python3 - <<'EOF'\nopen('f.py', 'w').write('x')\nEOF\npytest -q",
          "#!/bin/bash\nsed -i '' 's/a/b/' f.py || return 1; pytest -q",
          "#!/bin/bash\nif ! sed -i f.py; then return 2; fi; pytest -q"),
         ("cat <<'EOF'\nPath('f.py').write_text('x')\nEOF\npytest -q",
          "sed -i f.py; if [ $? -ne 0 ]; then exit 1; fi; pytest -q",
          "sed -i f.py; if [ $? -ne 0 ]; then exit 0; fi; pytest -q",
          "if ! sed -i f.py; then exit 1; fi; pytest -q",
          "sed -i '' 's/a/b/' f.py && grep -q b f.py && pytest -q",
          "python3 - <<'EOF'\nprint(1)\nEOF\npytest -q",
          "python3 - <<'EOF'\nprint(1 > 0)\nEOF\npytest -q",
          "cat <<'EOF'\nx > y\nEOF\npytest -q",
          "pytest -q; sed -i '' 's/a/b/' f.py",
          "set -e; sed -i '' 's/a/b/' f.py; pytest -q",
          "set -eu; set +e; set -e; sed -i '' 's/a/b/' f.py; pytest -q",
          "sed -i '' 's/a/b/' f.py || exit 1; pytest -q",
          "f() { sed -i '' 's/a/b/' f.py || return 1; pytest -q; }",
          "sed -i '' 's/a/b/' f.py || { echo x; exit 1; }; pytest -q"), raw=True),
    Rule("edit-then-test-unproven", "warn",
         "the test may run against code the edit never reached: nothing checks that the edit landed",
         "put a check that fails when the edit is absent between edit and test: "
         "`grep -q '<expected new text>' <file>` or `cmp -s <file> <expected>` "
         "(`! grep` is not proof: a missing file exits 2 and `!` hides it; file size such as "
         "`test -s` proves nothing; `git diff --stat` succeeds when nothing changed; and "
         "`|| true` discards the check)",
         _edit_then_test_unproven,
         ("sed -i '' 's/a/b/' f.py && pytest -q",
          "sed -i '' 's/a/b/' f.py && git diff --stat -- f.py && pytest -q",
          "set -e; sed -i '' 's/a/b/' f.py && cmp -s f.py g.py || true; pytest -q",
          "sed -i '' 's/a/b/' f.py && test -s f.py && pytest -q",
          "sed -i '' 's/a/b/' f.py && grep -q . f.py && pytest -q",
          "sed -i '' 's/old/new/' f.py && grep -q old f.py && pytest -q",
          "sed -i '' 's/old/new/' f.py && ! grep -q old f.py && pytest -q",
          "sed -i '' 's/old/new/' f.py && grep -q -f patterns.txt f.py && pytest -q",
          "set -e; sed -i f.py && true; set +e; grep -q b f.py; pytest -q"),
         ("sed -i '' 's/a/b/' f.py && grep -q b f.py && pytest -q", "pytest -q",
          "sed -i '' 's/a/b/' f.py && cmp -s f.py g.py && pytest -q"), raw=True),
    Rule("gnu-only-flags", "deny", "GNU-only flags that BSD tools on macOS reject (`date -d`, `stat -c`, `find -printf`, ...)",
         "use `date -v`, `stat -f`, `python3`, `base64 | tr -d '\\n'`, `sed '$d'`, `xargs -0`",
         pat(r"\bdate[ \t]+(?:-\w+[ \t]+)*-d\b|\bstat[ \t]+(?:-\w+[ \t]+)*-c\b|\bfind\b[^|;\n]*-printf\b|\bbase64[ \t]+(?:-\w+[ \t]+)*-w\d*(?=[ \t]|$)|\bhead[ \t]+-n[ \t]*-\d|\bxargs[ \t]+(?:-\w+[ \t]+)*-d\b"),
         ("date -d yesterday", "stat -c %s f", "find . -printf '%p'", "base64 -w0 f", "head -n -1 f", "xargs -d x ls"),
         ("date -v-1d", "stat -f %z f", "head -n 5 f", "xargs -0 ls")),
    Rule("bsd-date-nanoseconds", "warn", "BSD `date` has no `%N`; it prints a literal `N`", "use python3 `time.time_ns()`",
         pat(r"\bdate\b[^|;\n]*%N"), ("date +%s%N",), ("date +%s",)),
)


def _in_single_quotes(contexts: list[str | None], index: int) -> bool:
    """True when *index* sits inside a single-quoted shell span."""
    return contexts[index] == "'"


def evaluate(command: str, cwd: str) -> list[Rule]:
    """Return the rules that fire for *command*, after the escape marker and bash-body skips."""
    escaped = {i for m in ESCAPE.finditer(command) for i in m.group(1).split(",")}
    if escaped & {"all", "*"}:
        return []
    stripped = strip_heredocs(command)
    contexts = _quote_contexts(stripped)
    caller_expansions = _cmdsubs(stripped, contexts=contexts)
    # Prevent raw statement patterns from interpreting literal openers as syntax.
    outer_chars = list(stripped)
    for i in range(len(stripped) - 1):
        if stripped[i:i + 2] == "$(" and contexts[i] in ("'", "escaped"):
            outer_chars[i + 1] = " "
    outer_input = "".join(outer_chars)

    def mask_bash_body(match: re.Match[str]) -> str:
        """Blank a `bash -c` body (it runs under bash), keeping caller-side expansions."""
        body = match.group("body")
        # Parameter expansions in double-quoted bash arguments run in the caller.
        if body.startswith('"') and not _in_single_quotes(contexts, match.start()):
            caller_expansions.extend(re.findall(
                r"\$\{[A-Za-z_]\w*(?:,,|\^\^|,|\^)\}", _mask_quotes(body, double=False),
            ))
        return match.group(0)[:match.start("body") - match.start()] + "''"

    if re.match(r"^#!.*\bbash\b", command):
        outer_scopes = ()
    else:
        outer = BASH_COMMAND.sub(mask_bash_body, outer_input)
        outer_scopes = (outer, *caller_expansions)
    return [
        rule for rule in RULES
        if rule.id not in escaped
        and any(rule.check(scope, cwd) for scope in (
            (command,) if rule.raw else outer_scopes if rule.zsh_only else (stripped,)))
    ]


def markdown() -> str:
    """Render the rule table embedded in shell-hygiene/SKILL.md."""
    lines = ["| Rule | Level | What goes wrong | Fix |", "| --- | --- | --- | --- |"]
    for r in RULES:
        summary, hint = (text.replace("|", "\\|") for text in (r.summary, r.hint))  # an unescaped pipe splits a GFM cell
        lines.append(f"| `{r.id}` | {r.level} | {summary} | {hint} |")
    return "\n".join(lines)


def self_test() -> int:
    """Run every rule's fixtures in a scratch directory; return the number of failures."""
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, "exists.txt"), "w", encoding="utf-8").close()
        for rule in RULES:
            for case, should_fire in [(b, True) for b in rule.bad] + [(g, False) for g in rule.good]:
                fired = rule.id in {r.id for r in evaluate(case, tmp)}
                if fired != should_fire:
                    failures += 1
                    print(f"FAIL {rule.id}: {'missed' if should_fire else 'false positive on'}: {case}", file=sys.stderr)
    print(f"shell-gotchas self-test: {len(RULES)} rules, {failures} failure(s)")
    return failures


def log_path() -> str:
    """The usage log: SHELL_GOTCHAS_LOG, else the user's state directory (never the Claude config dir)."""
    explicit = os.environ.get("SHELL_GOTCHAS_LOG")
    if explicit:
        return explicit
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "shell-gotchas", "usage.log")


def _log(rules: list[Rule], command: str, mode: str) -> None:
    """Append rule ids and a command hash to the usage log; never the command text."""
    path = log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        entry = {"ts": int(time.time()), "mode": mode, "rules": [r.id for r in rules],
                 "cmd": hashlib.sha256(command.encode("utf-8")).hexdigest()[:12]}
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def report() -> int:
    """Print how often each rule fired, from the usage log, to tune or demote noisy rules."""
    path = log_path()
    counts: dict[str, int] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                for rule_id in json.loads(line).get("rules", []):
                    counts[rule_id] = counts.get(rule_id, 0) + 1
    except (OSError, ValueError):
        pass
    for rule_id, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"{n:5d}  {rule_id}")
    print(f"{sum(counts.values())} firing(s) across {len(counts)} rule(s) in {path}")
    return 0


def main(argv: list[str]) -> int:
    """Hook entry point: read the PreToolUse payload and block or warn."""
    if "--report" in argv:
        return report()
    if "--markdown" in argv:
        print(markdown())
        return 0
    if "--self-test" in argv:
        return 1 if self_test() else 0
    mode = os.environ.get("SHELL_GOTCHAS_MODE", "enforce")
    if mode == "off":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if not command:
        return 0
    fired = evaluate(command, data.get("cwd") or os.getcwd())
    if not fired:
        return 0
    _log(fired, command, mode)
    blocking = [r for r in fired if r.level == "deny" and mode == "enforce"]
    lines = [f"  [{r.id}] {r.summary} -- {r.hint}" for r in fired]
    escape = "If the command is correct as written, add `# gotcha-ok: <rule-id>` to it."
    if blocking:
        sys.stderr.write("BLOCKED by shell-gotchas (zsh/macOS shell traps); fix the command and retry:\n"
                         + "\n".join(lines) + "\n" + escape + "\n")
        return 2
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "additionalContext": "shell-gotchas warning:\n" + "\n".join(lines)}}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

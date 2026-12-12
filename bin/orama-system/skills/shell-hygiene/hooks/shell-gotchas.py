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

import ast
import glob
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Callable

STMT = r"(?:^|[;&|(\n]|\bthen\b|\bdo\b|\belse\b)[ \t]*"
HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)(\w+)\1[^\n]*\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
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


def _mask_quotes(command: str, *, double: bool = True) -> str:
    """Mask quoted text, retaining double-quoted expansions when requested."""
    chars = list(command)
    quote = None
    i = 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'" and i + 1 < len(command):
            chars[i:i + 2] = "  "
            i += 2
            continue
        if quote is None and c in "'\"":
            quote = c
            chars[i] = " "
        elif c == quote:
            quote = None
            chars[i] = " "
        elif quote == "'" or (quote == '"' and double):
            chars[i] = " "
        i += 1
    return "".join(chars)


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


# Edit and test statements may also open a `{ ...; }` group or function body.
BRACE_STMT = r"(?:^|[;&|(\n{]|\bthen\b|\bdo\b|\belse\b)[ \t]*"
EDIT_STMT = re.compile(BRACE_STMT + r"(?:sed[ \t]+(?:-[A-Za-z]*[ \t]+)*(?:-i|--in-place)\b|perl[ \t]+-[A-Za-z]*i"
                       r"|git[ \t]+apply\b|patch[ \t])", re.M)
# A `cat`/`tee` command line that sends its stdin to a file (`>&2` and `/dev/null` are not files).
HEREDOC_WRITER = re.compile(r"\b(?:cat|tee)\b[^\n]*(?:>(?!&|[ \t]*/dev/null)|\btee\b)|\btee[ \t]")
HEREDOC_OPERATOR = re.compile(r"<<-?[ \t]*(['\"]?)\w+\1")
SINGLE_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
# What a heredoc body is, decided by the command that consumes it (never by what the body mentions).
CODE_CONSUMER = re.compile(r"(?:python|pypy)[\d.]*|node(?:js)?|deno|bun|ruby|perl|php")
SHELL_CONSUMER = re.compile(r"(?:ba|z|da|k|)sh")
WRAPPERS = {"sudo", "env", "time", "command", "nice", "exec", "nohup", "timeout"}
# Wrappers whose first non-option word is an operand (`timeout 5 cmd`), not the command.
WRAPPER_POSITIONAL = {"timeout": 1}
# Wrapper flags that take a following operand (so `env -u UNUSED python3` skips UNUSED).
WRAPPER_VALUE_OPTS = {
    "env": frozenset({"-u", "-C", "-P", "-S", "--unset", "--chdir", "--path", "--split-string"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-T", "-r", "-t",
                       "--user", "--group", "--host", "--prompt", "--close-from", "--role", "--type"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
}
# Tokenize simple foreign-language literals and comments before looking at call sites.
# Python has a standard parser; the other supported interpreters use lexical evidence only.
CODE_LITERAL = r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`"""
JS_NONCODE = re.compile(CODE_LITERAL + r"|//[^\n]*|/\*[\s\S]*?(?:\*/|$)")
HASH_NONCODE = re.compile(CODE_LITERAL + r"|\#[^\n]*")
FOREIGN_CALL = re.compile(r"\b(?:writeFileSync|appendFileSync|File\.write)\s*\(")
FOREIGN_OPEN = re.compile(r"\b(?:File\.open|open)\s*\([^;\n)]*?,")
JS_PROGRAMS = ("node", "nodejs", "bun", "deno")
# Node options whose operand is the next word (`node --require fs -` still runs stdin).
NODE_VALUE_OPTS = frozenset({
    "-r", "--require", "--import", "--loader", "--experimental-loader", "--input-type", "-C",
    "--conditions", "--env-file", "--title", "--redirect-warnings", "--openssl-config", "--icu-data-dir",
})
# A shell redirection word on the interpreter's line: `>`, `2>`, `&>`, `>>`, `<`, `2>&1`, `>/dev/null`.
SHELL_REDIRECT = re.compile(r"(?:\d*|&)(?:>>|>\||>&|<&|>|<)(?P<target>.*)")
# Python `open` reached through an attribute: `io.open(file, mode)` style modules take the mode
# second, like built-in open; everything else (`Path.open(mode)`) takes it first.
MODULE_OPENS = frozenset({"io", "codecs", "gzip", "bz2", "lzma", "tarfile", "builtins"})
OPEN_MODE = re.compile(r"[rwaxbtU+]{1,4}(?::[\w|]*)?")

# Writes made by shell text in a heredoc body (only when the body is fed to a shell).
SHELL_WRITE = re.compile(r"\bsed[ \t]+-i|^[^#\n]*[^<>&\d]>[ \t]*[\w./\"'$]", re.M)
TEST_STMT = re.compile(BRACE_STMT + r"(?P<cmd>(?:python3?[ \t]+-m[ \t]+)?pytest\b|(?:bash[ \t]+)?\S*_test\.sh\b"
                       r"|python3?[ \t]+-m[ \t]+unittest\b|npm[ \t]+(?:run[ \t]+)?test\b|bash[ \t]+-n\b)", re.M)
SET_STMT = re.compile(STMT + r"set(?P<args>[ \t][^;&|\n]*)", re.M)
# `|| exit 1`, `|| return 1` and `|| { ...; exit 1; }` leave the shell when the command before them fails.
# `return` only counts inside a function (or sourced script): at the top level Bash reports an error and
# carries on, so `*_EXIT[False]` accepts `exit` alone. Where the context is unknown, `return` is not trusted.
def _exit_patterns(words: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Build the (failure-exit, success-exit) patterns for an alternation of exit words."""
    failure = re.compile(r"\|\|[ \t]*(?:\{[^}]*\b(?:" + words + r")\b(?![ \t]+0\b)[^}]*\}"
                         r"|(?:" + words + r")\b(?![ \t]+0\b)[^;&|\n]*)")
    success = re.compile(r"&&[ \t]*(?:" + words + r")\b(?![ \t]+0\b)[^;&|\n]*")
    return failure, success


FAILURE_EXIT = {True: _exit_patterns("exit|return")[0], False: _exit_patterns("exit")[0]}
SUCCESS_EXIT = {True: _exit_patterns("exit|return")[1], False: _exit_patterns("exit")[1]}
# `if ! CMD; then exit N; fi` leaves the shell when CMD fails; so does an `if [ $? -ne 0 ]; then exit N; fi`
# that directly follows the command it inspects. Any `exit`/`return` in the `then` branch terminates
# (including `exit 0`); a `then` branch that only prints does neither. A `return` guard is rewritten to
# RETURN_MARK, which only terminates where `return` is valid (see `_edit_test_pairs`).
_THEN_EXIT = r"(?:;|\n)\s*then\s+(?P<kw>exit|return)\b[^;\n]*(?:;|\n)\s*fi\b"
GUARD_NOT = re.compile(r"\bif[ \t]+![ \t]+(?P<cmd>[^;\n]+?)[ \t]*" + _THEN_EXIT)
GUARD_STATUS = re.compile(r"[ \t]*(?:;|\n)[ \t]*if[ \t]+(?:\[\[?|test)[ \t]+\"?\$\?\"?[ \t]+(?:-ne|!=|-gt)[ \t]+\"?0\"?"
                          r"[ \t]*(?:\]\]?)?[ \t]*" + _THEN_EXIT)
# A `$?` comparison as a command of its own: its status follows the status of the command before it.
STATUS_TEST = re.compile(r"(?:\[\[?|test)[ \t]+\"?\$\?\"?[ \t]+(?P<op>-ne|!=|-gt|-eq|==)[ \t]+\"?0\"?[ \t]*(?:\]\]?)?")
SET_ELEMENT = re.compile(r"set(?P<args>[ \t].*)?$")
TRIVIAL_PATTERNS = {"", ".", ".*", "^", "$", "^$", "^.*$", ".+", "\\w", "[[:space:]]", "*"}
SUBSTITUTION = re.compile(r"s(?P<d>[^\w\s\\])(?P<old>.*?)(?P=d)(?P<new>.*?)(?P=d)[gIp0-9]*$")
EXIT_MARK = "\x00EXIT\x00"  # cannot occur in typed text, so a command cannot spoof an exit
RETURN_MARK = "\x00RETURN\x00"  # a guard's `return`: an exit inside a function, a no-op at the top level
FUNCTION_OPEN = re.compile(r"(?:^|(?<=[;&|{(\n]))[ \t]*(?:function[ \t]+[\w:.-]+(?:[ \t]*\([ \t]*\))?|[\w:.-]+[ \t]*\([ \t]*\))"
                           r"[ \t]*\n?[ \t]*\{", re.M)
LIST_SEPARATORS = re.compile(r"(&&|\|\||;|\n|(?<![&>|])&(?![&>]))")


def _env_split_string(words: list[str], i: int) -> tuple[int, list[str]] | None:
    """For `env -S STR`, `-SSTR`, `--split-string STR` or `--split-string=STR` at words[i]: (words used, STR split)."""
    opt = words[i]
    if opt in ("-S", "--split-string"):
        if i + 1 >= len(words):
            return 1, []
        used, value = 2, words[i + 1]
    elif opt.startswith("--split-string="):
        used, value = 1, opt.partition("=")[2]
    elif opt.startswith("-S"):
        used, value = 1, opt[2:]
    else:
        return None
    try:
        return used, shlex.split(value)
    except ValueError:
        return used, value.split()


def _command_argv(stage: str) -> list[str]:
    """The program a pipeline stage runs: leading assignments and wrappers skipped, path and version kept."""
    try:
        words = shlex.split(stage)
    except ValueError:
        words = stage.split()
    i = 0
    while i < len(words):
        word = words[i]
        if re.fullmatch(r"\w+=.*", word):
            i += 1
            continue
        if word in WRAPPERS:
            wrapper, i = word, i + 1
            while i < len(words):
                opt = words[i]
                if re.fullmatch(r"\w+=.*", opt):
                    i += 1
                    continue
                if opt == "--":
                    i += 1
                    break
                if not opt.startswith("-") or opt == "-":
                    break
                name, _, attached = opt.partition("=")
                split = _env_split_string(words, i) if wrapper == "env" else None
                if split is not None:
                    # The split string IS the command: splice its words in so that its interpreter is classified.
                    consumed, inner = split
                    words[i:i + consumed] = inner
                    continue
                i += 1
                if not attached and name in WRAPPER_VALUE_OPTS.get(wrapper, ()):
                    if i < len(words):
                        i += 1
            i += WRAPPER_POSITIONAL.get(wrapper, 0)  # e.g. the DURATION of `timeout 5 cmd`
            continue
        if word.startswith("-"):
            i += 1
            continue
        return [os.path.basename(word), *words[i + 1:]]
    return []


def _stdin_is_program(program: str, args: list[str]) -> bool:
    """Recognize interpreter invocations that select stdin as the program, including explicit '-'."""
    if SHELL_CONSUMER.fullmatch(program):
        stdin_selected = False
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "--":
                return stdin_selected or index + 1 == len(args)
            if arg == "-":
                return True
            if not arg.startswith(("-", "+")) or len(arg) == 1:
                return stdin_selected
            if arg.startswith("--"):
                index += 1
                continue
            options = arg[1:]
            if "c" in options:
                return False
            if "s" in options and arg.startswith("-"):
                stdin_selected = True
            # Shell -o/+o and Bash -O/+O take an option name when present.
            if options in ("o", "O") and index + 1 < len(args):
                index += 1
            index += 1
        return True
    python = program.startswith(("python", "pypy"))
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            return args[index + 1:index + 2] in ([], ["-"])
        if arg == "-":
            return True
        if not arg.startswith("-"):
            return False  # script, module subcommand, or other positional operand
        if python:
            if re.fullmatch(r"-[bBdEiIOPqRsSuvx]*(?:[cm].*|[hV])", arg) or arg.startswith("--"):
                return False
            if arg in ("-W", "-X"):
                index += 1  # the following word is an option value, not a script
        elif re.fullmatch(r"-[A-Za-z]*[ceEp].*", arg) or arg.startswith(("--eval", "--print", "--check")):
            return False
        elif program in JS_PROGRAMS and arg in NODE_VALUE_OPTS:
            index += 1  # `--require fs`: the operand is a module, not the script
        index += 1
    return True


def _strip_redirections(args: list[str]) -> list[str]:
    """Drop shell redirections (`> /dev/null`, `2>&1`, `<in`) that share the interpreter's line."""
    kept, index = [], 0
    while index < len(args):
        redirect = SHELL_REDIRECT.fullmatch(args[index])
        if redirect:
            index += 1 if redirect.group("target") else 2
            continue
        kept.append(args[index])
        index += 1
    return kept


def _heredoc_consumer(prefix: str, header: str) -> str:
    """Return the stdin interpreter, following direct cat/tee pipelines, or empty for data."""
    stages = SINGLE_PIPE.split(prefix.rsplit("|", 1)[-1] + HEREDOC_OPERATOR.sub(" ", header, count=1))
    for stage in stages:
        argv = _command_argv(stage)
        if not argv:
            continue
        program, args = argv[0], _strip_redirections(argv[1:])
        if CODE_CONSUMER.fullmatch(program) or SHELL_CONSUMER.fullmatch(program):
            return program if _stdin_is_program(program, args) else ""
        if program not in ("cat", "tee"):
            break
    return ""


def _python_writes(body: str) -> bool:
    """Recognize Python write calls and writable open modes on the parsed program."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError):
        return False
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        if isinstance(func, ast.Attribute):
            if func.attr in {"write_text", "write_bytes"}:
                return True
            if isinstance(func.value, ast.Name) and (func.value.id, func.attr) in {
                ("os", "replace"), ("shutil", "copy"), ("shutil", "copy2"),
                ("shutil", "copyfile"), ("shutil", "copytree"), ("shutil", "move"),
            }:
                return True
            if func.attr == "open":
                module = isinstance(func.value, ast.Name) and func.value.id in MODULE_OPENS
                mode = _open_mode(call, 1 if module else 0)
                if mode is not None and OPEN_MODE.fullmatch(mode) and any(c in mode for c in "wax+"):
                    return True
        if isinstance(func, ast.Name) and func.id == "open":
            mode = _open_mode(call, 1)
            if mode is not None and any(c in mode for c in "wax+"):
                return True
    return False


def _open_mode(call: ast.Call, position: int) -> str | None:
    """The constant `mode=` keyword, else the constant positional argument at *position*."""
    mode = next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
    if mode is None and len(call.args) > position:
        mode = call.args[position]
    return mode.value if isinstance(mode, ast.Constant) and isinstance(mode.value, str) else None


def _mask_js(text: str) -> str:
    """Blank JS strings and comments, keeping template `${...}` expressions (themselves masked) in place."""
    def keep_code(match: re.Match[str]) -> str:
        literal = match.group()
        return _template_code(literal) if literal.startswith("`") else " " * len(literal)
    return JS_NONCODE.sub(keep_code, text)


def _template_code(literal: str) -> str:
    """A template literal with its text blanked and each `${...}` expression kept at its offset."""
    out, index, end = [" "] * len(literal), 1, len(literal) - 1
    while index < end:
        if literal[index] == "\\":
            index += 2
            continue
        if not literal.startswith("${", index):
            index += 1
            continue
        depth, cursor = 1, index + 2
        while cursor < end and depth:
            depth += {"{": 1, "}": -1}.get(literal[cursor], 0)
            cursor += 1
        expr_end = cursor - 1 if depth == 0 else cursor
        out[index + 2:expr_end] = _mask_js(literal[index + 2:expr_end])
        index = cursor
    return "".join(out)


def _foreign_writes(program: str, body: str) -> bool:
    """Check foreign write-call syntax outside simple literals/comments, preserving literal mode offsets."""
    if program in JS_PROGRAMS:
        code = _mask_js(body)
    else:
        code = HASH_NONCODE.sub(lambda m: " " * len(m.group()), body)
    if FOREIGN_CALL.search(code):
        return True
    return any(re.match(r"""\s*['"](?:[wax][+bt]*|>>?)['"]""", body[m.end():]) for m in FOREIGN_OPEN.finditer(code))


def _heredoc_writes(prefix: str, header: str, body: str) -> bool:
    """True when a heredoc writes a file: a `cat`/`tee` writer, or a code or shell body that writes.

    *prefix* is the command text before `<<` on its line, *header* the rest of that line. Only the
    consuming command makes a body code: python/node/ruby/perl bodies are scanned for real write
    calls, shell bodies for redirects, and a `cat <<EOF` data block is never scanned.
    """
    if HEREDOC_WRITER.search(prefix + header):
        return True
    program = _heredoc_consumer(prefix, header)
    if program.startswith(("python", "pypy")):
        return _python_writes(body)
    if SHELL_CONSUMER.fullmatch(program):
        return bool(SHELL_WRITE.search(body))
    return bool(program and _foreign_writes(program, body))


def _heredoc_edit_ends(command: str) -> list[int]:
    """Offsets in the heredoc-stripped command just after each writing heredoc's `<<DELIM`."""
    ends, removed = [], 0
    for m in HEREDOC.finditer(command):
        header = m.group(0).partition("\n")[0]
        body = m.group(0)[len(header) + 1:].rsplit("\n", 1)[0]
        if header.startswith("<<-"):
            body = "\n".join(line.lstrip("\t") for line in body.split("\n"))
        line_start = command.rfind("\n", 0, m.start()) + 1
        prefix = re.split(r";|&&|\|\|", command[line_start:m.start()])[-1]
        operator = HEREDOC_OPERATOR.match(header)
        if operator and _heredoc_writes(prefix, header, body):
            ends.append(m.start() - removed + operator.end())
        removed += len(m.group(0)) - len(header)
    return ends


def _errexit_after(args: str, on: bool) -> bool:
    """The errexit state after `set <args>`, starting from *on*."""
    tokens, i = args.split(), 0
    while i < len(tokens):
        token = tokens[i]
        if token in ("-o", "+o") and i + 1 < len(tokens):
            on = (token == "-o") if tokens[i + 1] == "errexit" else on
            i += 2
            continue
        if re.fullmatch(r"[-+][A-Za-z]+", token) and "e" in token:
            on = token[0] == "-"
        i += 1
    return on


def _errexit_before(masked: str, end: int) -> bool:
    """Whether `set -e` / `set -o errexit` is the effective option state at offset *end*."""
    on = False
    for m in SET_STMT.finditer(masked, 0, end):
        on = _errexit_after(m.group("args"), on)
    return on


def _normalize_guards(command: str) -> str:
    """Rewrite `if ! CMD; then exit 1; fi` and `CMD; if [ $? -ne 0 ]; then exit 1; fi` as `CMD || exit`.

    Only text outside heredoc bodies is touched. A `then` branch without a failure exit is left alone.
    """
    out, last = [], 0
    for m in HEREDOC.finditer(command):
        body_start = m.start() + len(m.group(0).partition("\n")[0])
        out.append(command[last:body_start])
        out.append(None)
        out.append(command[body_start:m.end()])
        last = m.end()
    out.append(command[last:])
    rewritten = []
    for i, piece in enumerate(out):
        if piece is None or (i and out[i - 1] is None):
            rewritten.append(piece or "")
            continue
        mark = lambda g: EXIT_MARK if g.group("kw") == "exit" else RETURN_MARK  # noqa: E731
        piece = GUARD_NOT.sub(lambda g: g.group("cmd") + " || " + mark(g), piece)
        rewritten.append(GUARD_STATUS.sub(lambda g: " || " + mark(g), piece))
    return "".join(rewritten)


def _function_spans(masked: str) -> list[tuple[int, int]]:
    """(start, end) of each brace-bodied function definition in *masked*; an unterminated body is skipped."""
    spans = []
    for m in FUNCTION_OPEN.finditer(masked):
        depth = 0
        for i in range(m.end() - 1, len(masked)):
            depth += (masked[i] == "{") - (masked[i] == "}")
            if depth == 0:
                spans.append((m.end() - 1, i))
                break
    return spans


def _edit_test_pairs(command: str) -> list[tuple[str, str, bool, bool]]:
    """Return (masked text, raw text, errexit effective at the edit, `return` valid) between each edit and the next test.

    A return protects the next test in the same innermost function or at the top level of zsh.

    Edits: `sed -i`, `perl -i`, `git apply`, `patch`, and heredocs that write files (a writing
    `cat`/`tee` command line, or a body that writes). Quoted text is ignored in the masked text; the
    raw text, the same length, keeps it so that a proof's pattern can be read.
    """
    # The hook targets the agent shell. An explicit script interpreter overrides the configured shell.
    shebang = re.match(r"^#![^\n]*?\b(bash|zsh|sh|dash|ksh)\b", command)
    shell = shebang[1] if shebang else os.path.basename(
        os.environ.get("CLAUDE_CODE_SHELL") or os.environ.get("SHELL") or "zsh"
    )
    command = _normalize_guards(command)
    stripped = strip_heredocs(command)
    masked = _mask_quotes(stripped)
    edits = [m.end() for m in EDIT_STMT.finditer(masked)] + _heredoc_edit_ends(command)
    tests = [m.start("cmd") for m in TEST_STMT.finditer(masked)]
    functions = _function_spans(masked)
    pairs = []
    for e in sorted(edits):
        later = [t for t in tests if t >= e]
        if later:
            t = later[0]
            edit_owner = max((lo for lo, hi in functions if lo < e < hi), default=None)
            test_owner = max((lo for lo, hi in functions if lo < t < hi), default=None)
            return_ok = edit_owner == test_owner and (edit_owner is not None or shell == "zsh")
            between, raw = masked[e:t], stripped[e:t]
            neutral = EXIT_MARK if return_ok else "return"
            pairs.append((between.replace(RETURN_MARK, neutral), raw.replace(RETURN_MARK, neutral),
                          _errexit_before(masked, e), return_ok))
    return pairs


def _sub(masked: str, raw: str, pattern: re.Pattern[str], replace: Callable[[re.Match[str]], str]) -> tuple[str, str]:
    """Apply one rewrite, found in *masked*, to both strings so that they stay the same length."""
    spans = [(m.start(), m.end(), replace(m)) for m in pattern.finditer(masked)]
    for start, end, text in reversed(spans):
        masked, raw = masked[:start] + text + masked[end:], raw[:start] + text + raw[end:]
    return masked, raw


def _command_list(between: str, raw: str, return_ok: bool = False) -> list[tuple[str, str, str]]:
    """Split the text from an edit to its test into [(separator before, command, raw command)].

    The first element is the rest of the edit command; a final empty-text element stands for the test.
    """
    pad = lambda m: (m.group(1) or "") + " " * (len(m.group(0)) - len(m.group(1) or ""))  # noqa: E731
    between, raw = _sub(between, raw, re.compile(r"(&&|\|\|)[ \t]*\\?\n|\\\n"), pad)
    between, raw = _sub(between, raw, FAILURE_EXIT[return_ok], lambda _m: f"|| {EXIT_MARK}")
    between, raw = _sub(between, raw, SUCCESS_EXIT[return_ok], lambda _m: f"&& {EXIT_MARK}")
    elements, last, sep = [], 0, ""
    for m in LIST_SEPARATORS.finditer(between):
        elements.append((sep, between[last:m.start()].strip(), raw[last:m.start()].strip()))
        sep, last = m.group(1), m.end()
    elements.append((sep, between[last:].strip(), raw[last:].strip()))
    if not elements[-1][1] and len(elements) > 1:
        return elements  # the trailing separator already introduced the test
    return elements + [(";", "", "")]


def _test_reached(elements: list[tuple[str, str, str]], failing: int, errexit: bool) -> bool:
    """Simulate bash over *elements*: does the last one (the test) still run?

    Element *failing* exits non-zero and the others succeed, except a `$?` comparison, whose status
    follows the command before it. `&&`/`||` follow the status of the command before them; errexit
    (changed in statement order by `set` elements) stops the shell only on a failing final command
    of a list, never on the exempt non-final commands of an `&&`/`||` list. `EXIT_MARK` leaves the shell.
    """
    status, i, last = 0, 0, len(elements) - 1
    while i <= last:
        j = i + 1
        while j <= last and elements[j][0] in ("&&", "||"):
            j += 1
        ran = None
        for k in range(i, j):
            sep, text, _raw = elements[k]
            if k > i and (status != 0) == (sep == "&&"):
                continue  # `&&` skips after a failure, `||` after a success
            if k == last:
                return True
            if text == EXIT_MARK:
                return False
            check = STATUS_TEST.fullmatch(text)
            if check:
                status = int((status == 0) == (check.group("op") in ("-ne", "!=", "-gt")))
            else:
                status = 1 if k == failing else 0
            setting = SET_ELEMENT.fullmatch(text)
            if setting and k != failing:
                errexit = _errexit_after(setting.group("args") or "", errexit)
            ran = k
        if errexit and status != 0 and ran == j - 1:
            return False
        i = j
    return False


def _edit_then_test_unchained(command: str, _cwd: str) -> bool:
    """A test still runs after the edit before it failed: `;`, a newline or `||`, errexit not covering it.

    Printing or comparing `$?` is not handling: only a failure exit on the failing branch stops the test.
    """
    return any(_test_reached(_command_list(between, raw, return_ok), 0, errexit)
               for between, raw, errexit, return_ok in _edit_test_pairs(command))


def _grep_proves(tokens: list[str], negated: bool, old: str | None, new: str | None) -> bool:
    """`grep` with a real pattern and a file: new text present.

    Negated `! grep` is never proof: a missing file makes grep exit 2, and `!` turns that error into
    success. Pattern-file forms (`-f`/`--file`) are also rejected when their patterns cannot be
    established from the command text alone.
    """
    if negated:
        return False
    pattern, files, i, invert, fixed, fold = None, [], 1, False, False, False
    while i < len(tokens):
        token = tokens[i]
        if token == "--":
            rest = tokens[i + 1:]
            pattern, files = (pattern, files + rest) if pattern is not None else (rest[0] if rest else None, files + rest[1:])
            break
        if token in ("-e", "--regexp") and i + 1 < len(tokens):
            pattern, i = tokens[i + 1], i + 2
            continue
        if token in ("-f", "--file") or token.startswith("--file="):
            return False  # pattern-file semantics are not visible here
        if token.startswith("-") and token != "-":
            short = not token.startswith("--")
            if short and "f" in token:
                return False
            invert = invert or token == "--invert-match" or (short and "v" in token)
            fixed = fixed or token == "--fixed-strings" or (short and "F" in token)
            fold = fold or token == "--ignore-case" or (short and "i" in token)
        elif pattern is None:
            pattern = token
        else:
            files.append(token)
        i += 1
    if invert or pattern is None or pattern.strip() in TRIVIAL_PATTERNS or not files:
        return False  # `-v` succeeds on any other line; a vacuous pattern or stdin proves nothing
    if any(f in ("-", "/dev/null") or f[:1] in "<>|" or ">&" in f for f in files):
        return False
    if old is not None and pattern == old:
        return False  # finding the old text is the failure, not the proof
    return _relates_to_replacement(pattern, new, fixed=fixed, fold=fold)


def _relates_to_replacement(pattern: str, new: str | None, *, fixed: bool, fold: bool) -> bool:
    """Whether finding *pattern* is evidence for the replacement text *new*.

    The pattern must contain the replacement or match it. When the final text is unknown (no
    substitution, a deletion, or a replacement using `&` or `\\1`) any non-vacuous pattern counts.
    """
    if not new or "&" in new or re.search(r"\\[0-9]", new):
        return True
    literal = re.sub(r"\\(.)", r"\1", new)
    if fold:
        pattern, literal = pattern.lower(), literal.lower()
    if literal in pattern:
        return True
    if fixed:
        return pattern in literal
    try:
        return re.search(pattern, literal) is not None
    except re.error:
        return pattern in literal


def _is_proof(raw: str, edit_raw: str) -> bool:
    """Whether *raw* exits non-zero when the requested replacement is absent, by verifying content.

    Content checks only: `grep` for the new text, or `cmp -s`/`diff -q` of the file against an
    expected one. `! grep` is not proof (a missing file exits 2 and `!` hides that error). File
    size (`test -s`) and a bare `git diff` succeed or fail regardless of what the file says, so
    they are not proof. A `sed s/old/new/` edit also fixes the polarity: looking for the old text
    is not a proof.
    """
    text = raw.strip()
    negated = text.startswith("!")
    try:
        tokens = shlex.split(text[1:] if negated else text)
        edit_tokens = shlex.split(edit_raw)
    except ValueError:
        return False
    if not tokens or "|" in tokens or any(t in ("&", "<", ">") for t in tokens):
        return False
    old = new = None
    for token in edit_tokens:
        sub = SUBSTITUTION.match(token)
        if sub:
            old, new = sub.group("old"), sub.group("new")
    if tokens[0] == "grep":
        return _grep_proves(tokens, negated, old, new)
    operands = [t for t in tokens[1:] if not t.startswith("-")]
    expected = tokens[0] == "cmp" and "-s" in tokens or tokens[0] == "diff" and ("-q" in tokens or "--brief" in tokens)
    return bool(expected and not negated and len(operands) == 2 and operands[0] != operands[1])


def _edit_then_test_unproven(command: str, _cwd: str) -> bool:
    """A fail-fast edit is followed by a test with no usable check that the edit landed.

    A proof counts only when it verifies content (see `_is_proof`) and its own failure keeps the
    test from running (not swallowed by `|| true`, and under the errexit state in force at that point).
    """
    for between, raw, errexit, return_ok in _edit_test_pairs(command):
        elements = _command_list(between, raw, return_ok)
        if not any(_is_proof(element[2], elements[0][2]) and not _test_reached(elements, k, errexit)
                   for k, element in enumerate(elements)):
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


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies: they are data for another program, not commands to lint."""
    return HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)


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

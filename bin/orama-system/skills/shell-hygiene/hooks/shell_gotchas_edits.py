"""Edit and test sequencing checks for the shell hygiene hook."""

from __future__ import annotations

import ast
import os
import re
import shlex
from typing import Callable, Collection

STMT = r"(?:^|[;&|(\n]|\bthen\b|\bdo\b|\belse\b)[ \t]*"
HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)(\w+)\1[^\n]*\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)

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


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies: they are data for another program, not commands to lint."""
    return HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], command)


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
SHELL_REDIRECT = re.compile(r"(?P<fd>\d*|&)(?P<op>>>|>\||>&|<&|>|<)(?P<target>.*)")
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
    word = r"(?:" + words + r")\b"
    # Inside a group the word must start a command: after `{`, `;`, a newline, `&&` or a keyword, never an operand.
    failure = re.compile(r"\|\|[ \t]*(?:\{(?:[^}]*?(?:[;\n{]|&&|\bthen\b|\bdo\b|\belse\b))?[ \t]*" + word + r"[^}]*\}"
                         r"|" + word + r"[^;&|\n]*)")
    success = re.compile(r"&&[ \t]*" + word + r"[^;&|\n]*")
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
EXIT_MARK = "\x00EXIT\x00"  # cannot occur in typed text, so a command cannot spoof an exit
RETURN_MARK = "\x00RETURN\x00"  # a guard's `return`: an exit inside a function, a no-op at the top level
FUNCTION_OPEN = re.compile(r"(?:^|(?<=[;&|{(\n]))[ \t]*(?:function[ \t]+[\w:.-]+(?:[ \t]*\([ \t]*\))?|[\w:.-]+[ \t]*\([ \t]*\))"
                           r"[ \t]*\n?[ \t]*\{", re.M)
LIST_SEPARATORS = re.compile(r"(&&|\|\||;|\n|(?<![&>|])&(?![&>]))")
EXIT_WORD = re.compile(r"exit\b[^;&|\n]*")
LEADING_KEYWORDS = re.compile(r"^(?:(?:[{(]|\b(?:then|do|else)\b)[ \t]*)+")
# Status of a command the analysis can decide without running it. Any other command may succeed or
# fail, and the path analysis follows both outcomes.
LITERAL_STATUS = {"false": 1, "true": 0, ":": 0}
SYNTAX_WORD = re.compile(r"[})]|fi|done|esac|then|do|else|set\b.*|(?:\[\[?|test)[ \t]+\"?\$\?.*")  # not a command that can fail
ECHO_WORD = re.compile(r"echo\b.*")  # fails only when its output cannot be written, so it counts as succeeding


def _known_status(text: str) -> int | None:
    """The status of a command the analysis can decide without running it, else None (it may go either way)."""
    if text in LITERAL_STATUS:
        return LITERAL_STATUS[text]
    return 0 if SYNTAX_WORD.fullmatch(text) or ECHO_WORD.fullmatch(text) else None


def _blank_comments(text: str) -> str:
    """Blank shell comments (a `#` that starts a word, outside quotes), keeping offsets and newlines."""
    out, quote, i = list(text), None, 0
    while i < len(text):
        char = text[i]
        if char == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = None if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "#" and (i == 0 or text[i - 1] in " \t\n;&|()<>"):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        i += 1
    return "".join(out)


def _split_unquoted(text: str, pattern: re.Pattern[str]) -> list[str]:
    """Split *text* at *pattern* matches found outside quotes and escapes."""
    pieces, last = [], 0
    for m in pattern.finditer(_mask_quotes(text)):
        pieces.append(text[last:m.start()])
        last = m.end()
    return pieces + [text[last:]]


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


def _protect_quoted_redirects(text: str) -> str:
    """Preserve quoted redirect characters through shlex's quote removal."""
    out, quote, escaped = [], None, False
    for char in text:
        if escaped:
            out.append({"<": "\ue000", ">": "\ue001"}.get(char, char))
            escaped = False
        elif char == "\\" and quote != "'":
            out.append(char)
            escaped = True
        elif char in "'\"" and (quote is None or quote == char):
            quote = None if quote else char
            out.append(char)
        else:
            out.append({"<": "\ue000", ">": "\ue001"}.get(char, char) if quote else char)
    return "".join(out)


def _strip_redirections(args: list[str]) -> tuple[list[str], bool | None]:
    """Drop redirects and track whether this heredoc remains the source of stdin."""
    kept, index, heredoc_stdin = [], 0, None
    while index < len(args):
        if args[index] == "__ORAMA_HEREDOC_STDIN__":
            heredoc_stdin = True
            index += 1
            continue
        redirect = SHELL_REDIRECT.fullmatch(args[index])
        if redirect:
            fd, op = redirect.group("fd", "op")
            target = redirect.group("target") or (args[index + 1] if index + 1 < len(args) else "")
            if fd == "0" or (fd == "" and op.startswith("<")):
                # Duplicating stdin onto itself leaves its current source unchanged.
                if not (op in ("<&", ">&") and target == "0"):
                    heredoc_stdin = False
            index += 1 if redirect.group("target") else 2
            continue
        kept.append(args[index].replace("\ue000", "<").replace("\ue001", ">"))
        index += 1
    return kept, heredoc_stdin


def _heredoc_consumer(prefix: str, header: str) -> str:
    """Return the stdin interpreter, following direct cat/tee pipelines, or empty for data."""
    stage_text = _split_unquoted(prefix, SINGLE_PIPE)[-1] + HEREDOC_OPERATOR.sub(" __ORAMA_HEREDOC_STDIN__ ", header, count=1)
    stages = _split_unquoted(_protect_quoted_redirects(stage_text), SINGLE_PIPE)
    piped_stdin = False
    for stage in stages:
        argv = _command_argv(stage)
        if not argv:
            continue
        program = argv[0]
        args, heredoc_stdin = _strip_redirections(argv[1:])
        if CODE_CONSUMER.fullmatch(program) or SHELL_CONSUMER.fullmatch(program):
            return program if (piped_stdin if heredoc_stdin is None else heredoc_stdin) and _stdin_is_program(program, args) else ""
        if program not in ("cat", "tee"):
            break
        piped_stdin = piped_stdin if heredoc_stdin is None else heredoc_stdin
    return ""


def _python_writes(body: str) -> bool:
    """Recognize Python write calls and writable open modes on the parsed program."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError):
        return False
    module_aliases = {alias.asname or alias.name for node in ast.walk(tree)
                      if isinstance(node, ast.Import) for alias in node.names
                      if alias.name in MODULE_OPENS}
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
                module = isinstance(func.value, ast.Name) and func.value.id in MODULE_OPENS | module_aliases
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
        """Keep interpolation code and blank out other matched text."""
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
            char = literal[cursor]
            if char in "'\"":
                quote = char
                cursor += 1
                while cursor < end:
                    if literal[cursor] == "\\":
                        cursor += 2
                    elif literal[cursor] == quote:
                        cursor += 1
                        break
                    else:
                        cursor += 1
                continue
            if literal.startswith("//", cursor):
                newline = literal.find("\n", cursor + 2, end)
                cursor = end if newline < 0 else newline + 1
                continue
            if literal.startswith("/*", cursor):
                close = literal.find("*/", cursor + 2, end)
                cursor = end if close < 0 else close + 2
                continue
            depth += {"{": 1, "}": -1}.get(char, 0)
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
        prefix = _split_unquoted(command[line_start:m.start()], re.compile(r";|&&|\|\|"))[-1]
        operator = HEREDOC_OPERATOR.match(header)
        if operator and _heredoc_writes(prefix, header, body):
            ends.append(m.start() - removed + operator.end())
        removed += len(m.group(0)) - len(header)
    return ends


def _options_after(args: str, opts: frozenset[str]) -> frozenset[str]:
    """The `errexit`/`pipefail` options in force after `set <args>`, starting from *opts*."""
    tokens, i, now = args.split(), 0, set(opts)
    while i < len(tokens):
        token = tokens[i]
        if token == "--" or not re.fullmatch(r"[-+][A-Za-z]+", token):
            break
        letters = re.fullmatch(r"([-+])([A-Za-z]+)", token)
        if letters and "e" in letters[2]:
            (now.add if letters[1] == "-" else now.discard)("errexit")
        if letters and letters[2].endswith("o") and i + 1 < len(tokens):
            if tokens[i + 1] in ("errexit", "pipefail"):
                (now.add if letters[1] == "-" else now.discard)(tokens[i + 1])
            i += 1
        i += 1
    return frozenset(now)


def _split_shell_list(text: str) -> list[str]:
    """Split a masked command list, retaining logical operators across newlines."""
    continued = re.sub(r"(&&|\|\|)[ \t]*\n", r"\1", text)
    return LIST_SEPARATORS.split(continued)


def _options_before(masked: str, end: int) -> frozenset[str]:
    """Options surely in force at offset *end*: on in every state the shell can be in there.

    `set` words run only on the paths that reach them: an `&&`/`||` list skips them by the status
    before it, and a command whose status is unknown may go either way, so both outcomes are kept.
    An option on in only some states counts as off, the reading under which more paths reach a test.
    """
    pieces, sep = [], ""
    for piece in _split_shell_list(masked[:end]):
        if piece in ("&&", "||", ";", "\n", "&"):
            sep = piece if piece in ("&&", "||") else ""
            continue
        if piece.strip():
            pieces.append((sep, LEADING_KEYWORDS.sub("", piece.strip())))
    states = {(0, frozenset())}  # (status of the last command, options)
    for index, (sep, text) in enumerate(pieces):
        ends_list = index + 1 == len(pieces) or pieces[index + 1][0] == ""
        nxt = set()
        for status, opts in states:
            if sep and (status != 0) == (sep == "&&"):
                nxt.add((status, opts))
                continue
            setting = SET_ELEMENT.fullmatch(text)
            if setting:
                outcomes, opts = (0,), _options_after(setting.group("args") or "", opts)
            else:
                known = _known_status(text)
                outcomes = (0, 1) if known is None else (known,)
            nxt.update((s, opts) for s in outcomes if not (s and ends_list and "errexit" in opts))
        states = nxt
    return frozenset.intersection(*(opts for _s, opts in states)) if states else frozenset()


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


def _edit_reachable(prefix: str) -> bool:
    """Whether the command after prefix can run, accounting for its AND/OR list."""
    pieces = _split_shell_list(prefix)
    statuses = {0}
    sep = ""
    for piece in pieces:
        if piece in ("&&", "||", ";", "\n", "&"):
            sep = piece if piece in ("&&", "||") else ""
        elif piece.strip():
            command = LEADING_KEYWORDS.sub("", piece.strip())
            # A closing brace carries the status of its compound command; it is
            # not a successful command in its own right. The flat list parser
            # cannot always recover that status, so keep both possibilities.
            known = None if command == "}" else _known_status(command)
            outcomes = {0, 1} if known is None else {known}
            statuses = {result for status in statuses for result in (
                {status} if sep and (status != 0) == (sep == "&&") else outcomes)}
    return any(not sep or (status == 0) == (sep == "&&") for status in statuses)


def _heredoc_reachable(masked: str, end: int) -> bool:
    """Check the list guard before the command consuming a writing heredoc."""
    separators = list(LIST_SEPARATORS.finditer(masked, 0, end))
    return _edit_reachable(masked[:separators[-1].end()] if separators else "")


def _edit_test_pairs(command: str) -> list[tuple[str, str, frozenset[str], bool]]:
    """Return (masked text, raw text, options in force at the edit, `return` valid) between each edit and the next test.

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
    stripped = _blank_comments(stripped)  # offsets kept; commented-out text is neither an edit nor a test
    masked = _mask_quotes(stripped)
    edits = [m.end() for m in EDIT_STMT.finditer(masked) if _edit_reachable(masked[:m.start() + (masked[m.start():m.start()+1] in ";&|\n")])] + [
        end for end in _heredoc_edit_ends(command)
        if stripped[end - 1:end].strip() and _heredoc_reachable(masked, end)]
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
                          _options_before(masked, e), return_ok))
    return pairs


def _sub(masked: str, raw: str, pattern: re.Pattern[str], replace: Callable[[re.Match[str]], str]) -> tuple[str, str]:
    """Apply one rewrite, found in *masked*, to both strings so that they stay the same length."""
    spans = [(m.start(), m.end(), replace(m)) for m in pattern.finditer(masked)]
    for start, end, text in reversed(spans):
        masked, raw = masked[:start] + text + masked[end:], raw[:start] + text + raw[end:]
    return masked, raw


def _group_statuses(text: str, return_ok: bool) -> set[int]:
    """Whether an `|| exit` / `|| { ...; exit; }` match executes its exit word on every path through the group.

    The exit can be skipped by `false &&`, or by a command of unknown status that fails before `&& exit`.
    Return the statuses of paths that finish without exiting.
    """
    if "{" not in text:
        return set()
    word = re.compile(r"(?:exit|return)\b" if return_ok else r"exit\b")
    statuses, sep = {0}, ""
    for piece in _split_shell_list(text[text.index("{") + 1:text.rindex("}")]):
        if piece in ("&&", "||"):
            sep = piece
            continue
        if piece in (";", "\n", "&"):
            sep = ""
            continue
        command = LEADING_KEYWORDS.sub("", piece.strip())
        if not command:
            continue
        nxt = set()
        for status in statuses:
            if sep and (status != 0) == (sep == "&&"):
                nxt.add(status)
            elif not word.match(command):  # an exit word ends that path
                known = _known_status(command)
                nxt.update((0, 1) if known is None else (known,))
        statuses = nxt
    return statuses


def _group_replacement(text: str, return_ok: bool) -> str:
    """Represent each possible continuing status of a failure handler."""
    statuses = _group_statuses(text, return_ok)
    if not statuses:
        return f"|| {EXIT_MARK}"
    if statuses == {0}:
        return "|| :"
    if statuses == {1}:
        return "|| false"
    return "|| __unknown_group_status"


def _command_list(between: str, raw: str, return_ok: bool = False) -> list[tuple[str, str, str]]:
    """Split the text from an edit to its test into [(separator before, command, raw command)].

    The first element is the rest of the edit command; a final empty-text element stands for the test.
    """
    pad = lambda m: (m.group(1) or "") + " " * (len(m.group(0)) - len(m.group(1) or ""))  # noqa: E731
    between, raw = _sub(between, raw, re.compile(r"(&&|\|\|)[ \t]*\\?\n|\\\n"), pad)
    between, raw = _sub(between, raw, FAILURE_EXIT[return_ok],
                        lambda m: _group_replacement(m[0], return_ok))
    between, raw = _sub(between, raw, SUCCESS_EXIT[return_ok], lambda _m: f"&& {EXIT_MARK}")
    elements, last, sep = [], 0, ""
    for m in LIST_SEPARATORS.finditer(between):
        elements.append((sep, between[last:m.start()].strip(), raw[last:m.start()].strip()))
        sep, last = m.group(1), m.end()
    elements.append((sep, between[last:].strip(), raw[last:].strip()))
    if not elements[-1][1] and len(elements) > 1:
        return elements  # the trailing separator already introduced the test
    return elements + [(";", "", "")]


def _simulate(elements: list[tuple[str, str, str]], failing: Collection[int],
              opts: frozenset[str]) -> tuple[bool, set[int]]:
    """Simulate bash over *elements*: (does the last one, the test, still run, indices of the elements that ran).

    The elements in *failing* exit non-zero; the others succeed unless they are `false`, and a `$?` comparison
    follows the command before it. `&&`/`||` follow the status of the command before them; errexit
    (changed in statement order by `set` elements) stops the shell only on a failing final command
    of a list, never on the exempt non-final commands of an `&&`/`||` list. `EXIT_MARK` leaves the shell.
    """
    status, i, last, executed = 0, 0, len(elements) - 1, set()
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
                return True, executed
            text = LEADING_KEYWORDS.sub("", text)
            if text == EXIT_MARK or EXIT_WORD.fullmatch(text):
                return False, executed
            executed.add(k)
            check = STATUS_TEST.fullmatch(text)
            if check:
                status = int((status == 0) == (check.group("op") in ("-ne", "!=", "-gt")))
            else:
                status = 1 if k in failing else LITERAL_STATUS.get(text, 0)
                if k in failing and "pipefail" not in opts and SINGLE_PIPE.search(text):
                    status = 0  # a later pipeline stage decides the status
            setting = SET_ELEMENT.fullmatch(text)
            if setting and k not in failing:
                opts = _options_after(setting.group("args") or "", opts)
            ran = k
        if "errexit" in opts and status != 0 and ran == j - 1:
            return False, executed
        i = j
    return False, executed


def _test_reached(elements: list[tuple[str, str, str]], failing: Collection[int], opts: frozenset[str]) -> bool:
    """Whether the last element (the test) still runs when the *failing* elements exit non-zero."""
    return _simulate(elements, failing, opts)[0]


def _run_element(text: str, k: int, status: int, opts: frozenset[str], edit_ok: bool,
                 proofs: Collection[int]) -> tuple[frozenset[str], list[tuple[int, bool]]] | None:
    """Run element *k*: (options after it, [(status, proved)] per possible outcome), or None if it exits."""
    if text == EXIT_MARK or EXIT_WORD.fullmatch(text):
        return None
    check = STATUS_TEST.fullmatch(text)
    setting = SET_ELEMENT.fullmatch(text)
    if check:
        return opts, [(int((status == 0) == (check.group("op") in ("-ne", "!=", "-gt"))), False)]
    if k == 0:  # the rest of the edit command
        failed = 0 if "pipefail" not in opts and SINGLE_PIPE.search(text) else 1
        return opts, [(0 if edit_ok else failed, False)]
    if setting:
        return _options_after(setting.group("args") or "", opts), [(0, False)]
    known = _known_status(text)
    if known is not None:
        return opts, [(known, False)]
    return opts, [(0, k in proofs), (1, False)]  # unknown status: both outcomes; a proof proves only on success


def _reaches_test(elements: list[tuple[str, str, str]], opts: frozenset[str], edit_ok: bool,
                  proofs: Collection[int] = ()) -> bool:
    """Whether the test (the last element) can run with no successful proof on the way.

    Follows every path at once: a command of unknown status (including a proof) may succeed or fail,
    `&&`/`||` follow the status before them, a `set` element changes options for what follows, errexit
    stops the shell when the final command of an `&&`/`||` list fails, and `EXIT_MARK`/`exit` leave the
    shell. States are (status, options, proved, ran the list's final command), merged as they repeat,
    so the work grows with the number of elements, not the number of paths.
    """
    last = len(elements) - 1
    states = {(0, opts, False, False)}
    i = 0
    while i < last and states:
        j = i + 1
        while j <= last and elements[j][0] in ("&&", "||"):
            j += 1
        for k in range(i, j):
            sep, text = elements[k][0], LEADING_KEYWORDS.sub("", elements[k][1])
            nxt = set()
            for status, now, proved, _ran in states:
                if k > i and (status != 0) == (sep == "&&"):
                    nxt.add((status, now, proved, False))
                    continue
                if k == last:
                    if not proved:
                        return True
                    continue
                run = _run_element(text, k, status, now, edit_ok, proofs)
                if run is not None:
                    after, outcomes = run
                    nxt.update((s, after, proved or p, k == j - 1) for s, p in outcomes)
            states = nxt
        states = {(s, o, p, False) for s, o, p, ran in states if not ("errexit" in o and s and ran)}
        i = j
    return any(not proved for _s, _o, proved, _r in states) if i == last else False


def _edit_then_test_unchained(command: str, _cwd: str) -> bool:
    """A test still runs after the edit before it failed: `;`, a newline or `||`, errexit not covering it.

    Printing or comparing `$?` is not handling: only a failure exit on the failing branch stops the test.
    Commands of unknown status between the edit and the test may fail as well as succeed.
    """
    return any(_reaches_test(_command_list(between, raw, return_ok), opts, edit_ok=False)
               for between, raw, opts, return_ok in _edit_test_pairs(command))

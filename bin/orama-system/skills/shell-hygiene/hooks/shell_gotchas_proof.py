"""Conservative recognition of content checks following an edit."""
import os
import re
import shlex

TRIVIAL_PATTERNS = {"", ".", ".*", "^", "$", "^$", "^.*$", ".+", "\\w", "[[:space:]]", "*"}
SUBSTITUTION = re.compile(r"s(?P<d>[^\w\s\\])(?P<old>.*?)(?P=d)(?P<new>.*?)(?P=d)[gIp0-9]*$")


def _relates_to_replacement(pattern: str, new: str | None, *, fixed: bool, fold: bool, extended: bool = False) -> bool:
    """Check literal alternatives only; never execute a user-supplied regex."""
    alternatives = pattern.split("\n")
    if extended and not fixed:
        alternatives = [part for alternative in alternatives for part in alternative.split("|")]
    for alternative in alternatives:
        if alternative.strip() in TRIVIAL_PATTERNS:
            return False
        literal_pattern = alternative
        if not fixed:
            literal_pattern = literal_pattern.removeprefix("^").removesuffix("$")
            # BRE parentheses are literal; ERE parentheses are operators. Reject all other
            # operators and escapes rather than translating regex dialects or evaluating them.
            operators = r".[$*\\^" + ("+?(){}|" if extended else "")
            if any(char in operators for char in literal_pattern):
                return False
        if not literal_pattern:
            return False
        if new and "&" not in new and not re.search(r"\\[0-9]", new):
            literal_new = re.sub(r"\\(.)", r"\1", new)
            if fold:
                literal_pattern, literal_new = literal_pattern.lower(), literal_new.lower()
            if literal_new not in literal_pattern:
                return False
    return True


def _grep_proves(tokens: list[str], negated: bool, old: str | None, new: str | None) -> bool:
    """Accept supported grep forms only when every pattern supports the replacement."""
    if negated:
        return False
    patterns, files = [], []
    fold = positional_pattern = False
    syntaxes: set[str] = set()
    end_options = False
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if not end_options and token == "--":
            end_options = True
        elif not end_options and token.startswith("--"):
            name, equal, value = token.partition("=")
            if name in ("--regexp", "--after-context", "--before-context", "--context"):
                if not equal:
                    i += 1
                    if i >= len(tokens):
                        return False
                    value = tokens[i]
                if name == "--regexp":
                    if positional_pattern:
                        return False
                    patterns.append(value)
                elif not value.isdigit():
                    return False
            elif equal:
                return False
            elif name in ("--fixed-strings", "--extended-regexp", "--basic-regexp"):
                syntaxes.add(name)
            elif name == "--ignore-case":
                fold = True
            elif name not in ("--quiet", "--silent", "--line-number", "--no-messages", "--word-regexp", "--line-regexp"):
                return False
        elif not end_options and token.startswith("-") and token != "-":
            opts = token[1:]
            j = 0
            while j < len(opts):
                opt = opts[j]
                if opt in "eABC":
                    value = opts[j + 1:]
                    if not value:
                        i += 1
                        if i >= len(tokens):
                            return False
                        value = tokens[i]
                    if opt == "e":
                        if positional_pattern:
                            return False
                        patterns.append(value)
                    elif not value.isdigit():
                        return False
                    break
                if opt in "FEG":
                    syntaxes.add({"F": "--fixed-strings", "E": "--extended-regexp", "G": "--basic-regexp"}[opt])
                elif opt == "i":
                    fold = True
                elif opt not in "qsnwx":
                    return False
                j += 1
        elif not patterns:
            positional_pattern = True
            patterns.append(token)
        else:
            files.append(token)
        i += 1
    if not patterns or not files or any(f in ("-", "/dev/null") or f[:1] in "<>|" or ">&" in f for f in files):
        return False
    if len(syntaxes) > 1:
        return False
    fixed = "--fixed-strings" in syntaxes
    extended = "--extended-regexp" in syntaxes
    return all(p != old and _relates_to_replacement(p, new, fixed=fixed, fold=fold, extended=extended) for p in patterns)


def _same_file(first: str, second: str, cwd: str) -> bool:
    """Whether two operands name one file: by identity when both exist (links), else by normalized path."""
    paths = [os.path.join(cwd, p) if cwd else p for p in (first, second)]
    try:
        return os.path.samefile(*paths)
    except OSError:
        return os.path.normpath(paths[0]) == os.path.normpath(paths[1])


def _has_unquoted_operator(text: str) -> bool:
    """Reject shell syntax while preserving quoted and escaped filename characters."""
    quote = ""
    escaped = False
    for char in text:
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "|&<>;()":
            return True
    return False


def _is_proof(raw: str, edit_raw: str, cwd: str = "") -> bool:
    """Whether a supported content check demonstrates the replacement; *cwd* resolves relative operands."""
    text = raw.strip()
    negated = text.startswith("!")
    try:
        tokens = shlex.split(text[1:] if negated else text)
        edit_tokens = shlex.split(edit_raw)
    except ValueError:
        return False
    if not tokens or _has_unquoted_operator(text):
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
    return bool(expected and not negated and len(operands) == 2 and not _same_file(*operands, cwd))

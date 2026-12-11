#!/usr/bin/env bash
# Preventive markdown gate: lint every STAGED .md file with the same config CI uses
# Canonical rule: bin/orama-system/references/markdown-editing-rule.md (orama-system).
# (.markdownlint-cli2.jsonc, so its ignores apply). Fails closed: if markdownlint-cli2
# is missing the commit is rejected with install instructions, never silently skipped.
# Same script in orama-system and Perpetua-Tools; wired into .githooks/pre-commit.
#
# ONE STAGED UNIVERSE. The linter sees the INDEX, not the worktree (whatever GIT_INDEX_FILE points
# at, so commit-clean's frozen tree): the changed .md blobs plus the markdownlint configuration that
# governs them are materialized from the index into a temp dir at identical relative paths, and the
# pinned linter runs there. Unstaged edits can neither break nor mask a staged commit. The linter's
# stdout goes to stderr (commit-clean keeps stdout for the SHA).
#
# The pinned linter (markdownlint-cli2@0.17.2) is the only authority on which files are eligible:
#  * It enumerates the snapshot itself ('**/*.md', --no-globs so a config "globs" entry cannot add
#    files). The snapshot holds nothing but the staged Markdown and its configuration, so almost no
#    staged path is written as a glob: {a,b}.md or [x]/a.md need no escaping, and the linter's own
#    ignore handling (base ignores through its globby enumeration with dot:true, nested config
#    ignores per directory, inline disables) decides what is skipped. There is no second glob engine
#    here. (Handing explicit ':path' literals was rejected: the linter then applies its ignores with
#    micromatch without dot:true, which no longer ignores e.g. .claude/**/SKILL.md.)
#  * The one gap, measured: the linter's walker cannot see a path containing \n, \r, U+2028 or
#    U+2029. Those (and only those) are also handed as escaped static globs, the route CI takes. A
#    path that would need both that route and a character it cannot express is refused outright,
#    as is any path with a backslash (the linter rewrites it to '/' and then cannot open the file).
#  * A recorder rule, injected through --config, writes every path the linter really processed.
#    That set is verified against the staged set exactly: nothing outside it, nothing twice, never
#    more than the linter's own "Linting: N file(s)" count. The staged paths that were not
#    processed (ignored by the config, or disabled inline) are named on stderr.
#  * The count line must be present, well formed and unique, or the gate refuses. One exception: when
#    the staged ROOT options set noProgress (JavaScript truthiness), the linter prints no count. The
#    root options override the gate's --config, so progress cannot be forced back on; the gate then
#    decides from the exit code plus the recorder, which must have loaded (it loads even when every
#    file is ignored) and whose processed set is verified exactly as above. A count that appears
#    anyway is still validated.
#
# Configuration dependencies are read from the same index, never from the worktree: for the root and
# every ancestor directory of a staged file, the active .markdownlint-cli2.{jsonc,yaml} and
# .markdownlint.{jsonc,json,yaml,yml} (plus a root package.json that carries a "markdownlint-cli2"
# key) and the whole chain of repository-local `extends` files they name. A missing, deleted,
# unmerged or symlinked dependency, an `extends` that leaves the repository (absolute, ~, ../ above
# the root), a package-name `extends`, a cycle, and an executable config (.cjs/.mjs, which the linter
# would execute) are all refused with a message; nothing is guessed. Not supported by design: the
# linter's "gitignore" option (the snapshot has no .gitignore).
#
# ONE CONFIGURATION READER. Every staged configuration (JSONC, YAML, the package.json key, each
# `extends` dependency) is interpreted before the CLI runs by one reader per syntax, never by a
# pattern per spelling: JSON through the JSON decoder, YAML through a small subset that REFUSES by
# name every form it does not read (anchors, aliases, tags, directives, merge or complex keys, block
# scalars, several documents, tab indentation, multi-line scalars or flow collections, repeated keys).
# The reader decides the option keys, their value types, `extends`, and noProgress. A module-loading
# option (customRules, markdownItPlugins, outputFormatters) is refused whenever the key is PRESENT,
# whatever its value: even `[]` or null replaces the gate's recorder in the linter's option merge.
# The gate-owned recorder injected via --config is the only allowed custom rule.
set -uo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT" || exit 1

# Work area: NUL listings captured from git (so a failing git command is seen, which a process
# substitution would hide) and the snapshot dir the linter runs in.
WORK="$(mktemp -d "${TMPDIR:-/tmp}/check_markdown_lint.XXXXXX")" || exit 1
trap 'rm -rf -- "$WORK"' EXIT
SNAP="$WORK/snap"
mkdir -p "$SNAP" || exit 1

# Collect changed .md blobs: "<blob id> <path>" pairs, regular files only. An empty successful
# diff is a pass; a failing diff (for example an unreadable diff.orderFile) fails the gate.
git diff --cached --raw -z --no-abbrev --no-renames --no-ext-diff --diff-filter=ACMRT -- '*.md' >"$WORK/diff.z"
diff_rc=$?
if [ "$diff_rc" -ne 0 ]; then
  echo "check_markdown_lint: git diff could not list the staged Markdown (exit ${diff_rc}); not linting" >&2
  exit 1
fi
# Report a malformed NUL stream from git and stop (never lint a partial list).
malformed() {
  echo "check_markdown_lint: malformed git diff output (${1}); not linting" >&2
  exit 1
}
BLOBS=()
FILES=()
meta=""
while IFS= read -r -d '' meta; do
  IFS= read -r -d '' path || malformed "metadata without a path"
  meta="${meta#:}"
  # shellcheck disable=SC2086 # intentional split: <old mode> <new mode> <old id> <new id> <status>
  set -- $meta
  [ "$#" -eq 5 ] || malformed "unexpected metadata fields"
  new_mode="$2"
  new_id="$4"
  case "$new_id" in
    "" | *[!0-9a-f]*) malformed "object id is not hexadecimal" ;;
  esac
  [ "${#new_id}" -ge 40 ] || malformed "object id is abbreviated"
  case "$new_mode" in
    100644|100755) ;;
    120000)
      echo "check_markdown_lint: skipping symlink ${path} (not linted)" >&2
      continue
      ;;
    *) continue ;;
  esac
  case "$path" in
    *.md) ;;
    *) continue ;;
  esac
  BLOBS+=("$new_id")
  FILES+=("$path")
  meta=""
done <"$WORK/diff.z"
[ -z "$meta" ] || malformed "unterminated record"
[ "${#FILES[@]}" -eq 0 ] && exit 0
printf '%s\0' "${FILES[@]}" >"$WORK/staged.z" || exit 1

if command -v markdownlint-cli2 >/dev/null 2>&1; then
  LINT=(markdownlint-cli2)
elif command -v npx >/dev/null 2>&1; then
  LINT=(npx --yes markdownlint-cli2@0.17.2)
else
  echo "check_markdown_lint: markdownlint-cli2 not found." >&2
  echo "  install: npm install -g markdownlint-cli2@0.17.2" >&2
  exit 1
fi

# Write one blob into the snapshot dir at its repo-relative path: materialize <blob id> <path>.
# The parent comes from parameter expansion, not dirname inside $(...), which would drop a
# trailing newline of the last directory component.
materialize() {
  local dir="."
  [[ "$2" == */* ]] && dir="${2%/*}"
  mkdir -p -- "$SNAP/$dir" || return 1
  git cat-file blob "$1" >"$SNAP/$2" || return 1
}

i=0
while [ "$i" -lt "${#FILES[@]}" ]; do
  materialize "${BLOBS[$i]}" "${FILES[$i]}" || {
    echo "check_markdown_lint: cannot read staged blob for ${FILES[$i]}" >&2
    exit 1
  }
  i=$((i + 1))
done

# Materialize the configuration (and the recorder) from the index. See the header for the rules.
python3 -I - "$SNAP" "$WORK" <<'PY' || exit 1
import json, os, posixpath, re, subprocess, sys

snap, work = sys.argv[1], sys.argv[2]


def die(message):
    print("check_markdown_lint: " + message, file=sys.stderr)
    sys.exit(1)


def git(*args):
    done = subprocess.run(["git", *args], stdout=subprocess.PIPE)
    if done.returncode != 0:
        die("git %s could not list the index (exit %d); not linting" % (args[0], done.returncode))
    return done.stdout


index, unmerged = {}, set()
for record in git("ls-files", "-s", "-z").split(b"\0"):
    if not record:
        continue
    meta, _, raw_path = record.partition(b"\t")
    mode, blob, stage = meta.decode("ascii").split()
    path = os.fsdecode(raw_path)
    if stage == "0":
        index[path] = (mode, blob)
    else:
        unmerged.add(path)

with open(os.path.join(work, "staged.z"), "rb") as handle:
    staged = [os.fsdecode(item) for item in handle.read().split(b"\0") if item]
dirs = {""}
for name in staged:
    parent = posixpath.dirname(name)
    while parent and parent not in dirs:
        dirs.add(parent)
        parent = posixpath.dirname(parent)


def reject_constant(name):
    """json.loads hook: NaN and Infinity are not JSON, and the linter's JSONC parser refuses them."""
    raise ValueError("%s is not valid JSON" % name)


def strip_jsonc(text):
    """Comments and trailing commas removed outside strings; raises ValueError if still not JSON."""
    if text.startswith("﻿"):
        text = text[1:]
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            in_string = ch != '"'
            i += 1
        elif ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated comment")
            out.append(" ")
            i = end + 2
        else:
            out.append(ch)
            i += 1
    text = "".join(out)
    result, in_string, i = [], False, 0
    while i < len(text):
        ch = text[i]
        if in_string:
            result.append(ch)
            if ch == "\\" and i + 1 < len(text):
                result.append(text[i + 1])
                i += 2
                continue
            in_string = ch != '"'
        elif ch == '"':
            in_string = True
            result.append(ch)
        elif ch == ",":
            j = i + 1
            while j < len(text) and text[j] in " \t\r\n":
                j += 1
            if j >= len(text) or text[j] not in "}]":
                result.append(ch)
        else:
            result.append(ch)
        i += 1
    return json.loads("".join(result), parse_constant=reject_constant)


# ---- The one configuration reader -------------------------------------------------------------------
# Every staged configuration is interpreted here, by one reader per syntax, before the linter sees it:
#  * JSON / JSONC: the JSON decoder (so "customRules" is the key customRules, never a text match).
#  * YAML: a deliberately small block/flow subset below. The pinned linter bundles js-yaml and
#    jsonc-parser, but a PATH shim, an `npx` run or a stub linter gives the gate no stable way to load
#    them, and a second parser that guesses is worse than none. So the subset REFUSES, by name, every
#    construct it does not read: anchors, aliases, tags, directives, merge keys, complex keys, block
#    scalars, multiple documents, tabs for indentation, multi-line scalars or flow collections, and
#    repeated keys (js-yaml rejects those too).
YAML_NULLS = ("", "~", "null", "Null", "NULL")
YAML_NUMBER = re.compile(
    r"[-+]?(?:0b[01_]+|0x[0-9a-fA-F_]+|0o?[0-7_]+|[0-9][0-9_]*(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?"
    r"|\.[0-9_]+(?:[eE][-+]?[0-9]+)?|\.(?:inf|Inf|INF))|\.(?:nan|NaN|NAN)"
)
YAML_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f",
                "r": "\r", "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85",
                "_": "\xa0", "L": " ", "P": " "}
YAML_INDICATORS = {"&": "an anchor", "*": "an alias", "!": "a tag", "|": "a block scalar",
                   ">": "a block scalar", "@": "a reserved indicator", "`": "a reserved indicator"}


def parse_yaml(text, path):
    """Parse the supported YAML subset into Python values; every other form is refused by name."""

    def bad(why, number=None):
        where = "" if number is None else " (line %d)" % number
        die("unsupported YAML in %r%s: %s; use JSONC or a plainer YAML form" % (path, where, why))

    def resolve(plain):
        if plain in YAML_NULLS:
            return None
        if plain in ("true", "True", "TRUE"):
            return True
        if plain in ("false", "False", "FALSE"):
            return False
        if YAML_NUMBER.fullmatch(plain):
            digits = plain.replace("_", "")
            try:
                return int(digits, 0)
            except ValueError:
                try:
                    return float(digits.replace(".inf", "inf").replace(".Inf", "inf")
                                 .replace(".INF", "inf").replace(".nan", "nan").replace(".NaN", "nan")
                                 .replace(".NAN", "nan"))
                except ValueError:
                    return plain
        return plain

    def quoted(s, i, number):
        """Decode the quoted scalar starting at s[i]; returns (value, index after the closing quote)."""
        quote, out, i = s[i], [], i + 1
        while i < len(s):
            ch = s[i]
            if quote == "'":
                if ch == "'":
                    if s.startswith("''", i):
                        out.append("'")
                        i += 2
                        continue
                    return "".join(out), i + 1
                out.append(ch)
                i += 1
            elif ch == '"':
                return "".join(out), i + 1
            elif ch == "\\":
                if i + 1 >= len(s):
                    bad("a quoted scalar continued on the next line", number)
                code = s[i + 1]
                width = {"x": 2, "u": 4, "U": 8}.get(code)
                if width:
                    digits = s[i + 2:i + 2 + width]
                    if len(digits) != width or not re.fullmatch(r"[0-9a-fA-F]+", digits):
                        bad("a malformed escape in a quoted scalar", number)
                    try:
                        out.append(chr(int(digits, 16)))
                    except (ValueError, OverflowError):
                        bad("an out-of-range escape in a quoted scalar", number)
                    i += 2 + width
                elif code in YAML_ESCAPES:
                    out.append(YAML_ESCAPES[code])
                    i += 2
                else:
                    bad("an unknown escape in a quoted scalar", number)
            else:
                out.append(ch)
                i += 1
        bad("a quoted scalar continued on the next line", number)

    def skip(s, i):
        while i < len(s) and s[i] in " \t":
            i += 1
        return i

    def only_comment(rest, number):
        stripped = rest.strip()
        if stripped and not (stripped.startswith("#") and rest[:1] in " \t"):
            bad("unexpected text after a value", number)

    def flow_node(s, i, number, depth):
        """One node of a single-line flow collection; returns (value, next index)."""
        i = skip(s, i)
        if i >= len(s):
            bad("a flow collection continued on the next line", number)
        ch = s[i]
        if ch in "[{":
            if depth > 16:
                bad("flow collections nested too deeply", number)
            return flow_collection(s, i, number, depth + 1)
        if ch in "\"'":
            return quoted(s, i, number)
        if ch in YAML_INDICATORS:
            bad(YAML_INDICATORS[ch], number)
        start = i
        while i < len(s):
            if s[i] in ",]}":
                break
            if s[i] == ":" and (i + 1 >= len(s) or s[i + 1] in " \t,]}"):
                break
            if s[i] == "#" and i > start and s[i - 1] in " \t":
                break
            i += 1
        plain = s[start:i].strip()
        if not plain:
            bad("an empty entry in a flow collection", number)
        return resolve(plain), i

    def flow_collection(s, i, number, depth):
        """A flow sequence or mapping that opens at s[i] and closes on this line."""
        is_seq = s[i] == "["
        close = "]" if is_seq else "}"
        out = [] if is_seq else {}
        i += 1
        while True:
            i = skip(s, i)
            if i >= len(s):
                bad("a flow collection continued on the next line", number)
            if s[i] == close:
                return out, i + 1
            if is_seq:
                value, i = flow_node(s, i, number, depth)
                out.append(value)
            else:
                key, i = flow_node(s, i, number, depth)
                if not isinstance(key, str):
                    key = str(key)
                i = skip(s, i)
                if i >= len(s) or s[i] != ":":
                    bad("a flow mapping entry without ':'", number)
                if key in out:
                    die("duplicate key %r in %r" % (key, path))
                value, i = flow_node(s, i + 1, number, depth)
                out[key] = value
            i = skip(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
            elif i >= len(s) or s[i] != close:
                bad("a malformed flow collection", number)

    def inline(rest, number):
        """A value written after 'key:' or '- ' on one line."""
        s = rest.strip()
        if not s or (s.startswith("#") and rest[:1] in " \t"):
            return None
        ch = s[0]
        if ch in "\"'":
            value, end = quoted(s, 0, number)
            only_comment(s[end:], number)
            return value
        if ch in "[{":
            value, end = flow_collection(s, 0, number, 0)
            only_comment(s[end:], number)
            return value
        if ch in YAML_INDICATORS:
            bad(YAML_INDICATORS[ch], number)
        if s.startswith(("- ", "? ")) or s in ("-", "?"):
            bad("a block indicator inside a value", number)
        cut = re.search(r"[ \t]#", s)
        plain = (s[:cut.start()] if cut else s).strip()
        if ": " in plain or plain.endswith(":") or ":\t" in plain:
            bad("a mapping nested on one line or a colon inside a plain scalar", number)
        return resolve(plain)

    def split_key(content, number):
        """(key, remainder) of a 'key: value' line; refuses what is not a plain or quoted key."""
        if content[0] in "\"'":
            key, end = quoted(content, 0, number)
            after = content[end:].lstrip(" \t")
            if not after.startswith(":") or (len(after) > 1 and after[1] not in " \t"):
                bad("a quoted scalar that is not a mapping key", number)
            return key, after[1:]
        if content[0] in YAML_INDICATORS:
            bad(YAML_INDICATORS[content[0]], number)
        if content[0] == "?" and (len(content) == 1 or content[1] in " \t"):
            bad("a complex mapping key", number)
        if content[0] in "[{":
            bad("a flow collection used as a mapping key", number)
        found = re.search(r":(?:[ \t]|$)", content)
        if not found:
            bad("a line that is not 'key: value'", number)
        key = content[:found.start()].strip()
        if not key or re.search(r"[ \t]#", key):
            bad("an empty or commented mapping key", number)
        if key == "<<":
            bad("a merge key", number)
        return key, content[found.end():]

    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    if "\r" in text or any(ord(c) < 32 and c not in "\t\n" for c in text) or "\x7f" in text:
        bad("a control character")
    lines, seen_marker = [], False
    for number, raw in enumerate(text.split("\n"), 1):
        body = raw.lstrip(" ")
        if not body.strip() or body.lstrip().startswith("#") and body[:1] != "\t":
            continue
        if body[:1] == "\t":
            bad("a tab used for indentation", number)
        indent = len(raw) - len(body)
        content = body.rstrip()
        if content.startswith("%") and indent == 0:
            bad("a directive", number)
        if indent == 0 and (content == "---" or re.match(r"---[ \t]+#", content)):
            if lines or seen_marker:
                bad("more than one document", number)
            seen_marker = True
            continue
        if indent == 0 and (content.startswith(("--- ", "...")) or content == "..."):
            bad("a document marker with content or a document end", number)
        lines.append((number, indent, content))
    if not lines:
        return None
    pos = [0]

    def node(indent):
        number, here, content = lines[pos[0]]
        if content == "-" or content.startswith("- "):
            return sequence(here)
        return mapping(here)

    def child(indent, number):
        """The value of an empty 'key:' / '-' entry: a deeper block, or null."""
        if pos[0] < len(lines) and lines[pos[0]][1] > indent:
            return node(lines[pos[0]][1])
        return None

    def sequence(indent):
        items = []
        while pos[0] < len(lines):
            number, here, content = lines[pos[0]]
            if here != indent or not (content == "-" or content.startswith("- ")):
                if here > indent:
                    bad("inconsistent indentation (a wrapped scalar?)", number)
                break
            pos[0] += 1
            rest = content[1:]
            if not rest.strip() or (rest.strip().startswith("#") and rest[:1] in " \t"):
                items.append(child(indent, number))
            else:
                items.append(inline(rest, number))
        return items

    def mapping(indent):
        result = {}
        while pos[0] < len(lines):
            number, here, content = lines[pos[0]]
            if here < indent:
                break
            if here > indent:
                bad("inconsistent indentation (a wrapped scalar?)", number)
            if content == "-" or content.startswith("- "):
                bad("a sequence entry where a mapping key was expected", number)
            key, rest = split_key(content, number)
            if key in result:
                die("duplicate key %r in %r (line %d)" % (key, path, number))
            pos[0] += 1
            if not rest.strip() or (rest.strip().startswith("#") and rest[:1] in " \t"):
                if (pos[0] < len(lines) and lines[pos[0]][1] == indent
                        and (lines[pos[0]][2] == "-" or lines[pos[0]][2].startswith("- "))):
                    result[key] = sequence(indent)  # 'key:' followed by a same-indent '- ' list
                else:
                    result[key] = child(indent, number)
            else:
                result[key] = inline(rest, number)
        return result

    first_number, first_indent, first = lines[0]
    if first[0] in "[{" and len(lines) == 1:
        pos[0] = 1
        return inline(first, first_number)
    if len(lines) == 1 and not (first == "-" or first.startswith("- ")) \
            and first[0] not in "\"'" and not re.search(r":(?:[ \t]|$)", first):
        pos[0] = 1
        return inline(first, first_number)  # a bare scalar document
    value = node(first_indent)
    if pos[0] < len(lines):
        bad("content after the end of the document structure", lines[pos[0]][0])
    return value


def js_truthy(value):
    """JavaScript truthiness of a parsed value (how the linter tests an option such as noProgress)."""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)):
        return not (value == 0 or value != value)
    if isinstance(value, str):
        return value != ""
    return True  # true, any list, any mapping (an empty array is truthy in JavaScript)


MODULE_OPTION_KEYS = ("customRules", "markdownItPlugins", "outputFormatters")


def parse_config(text, path, how):
    """Parse one staged configuration file: how is 'jsonc', 'yaml' or 'either' (JSONC first, then YAML,
    the order the linter itself tries for .markdownlint.* files and `extends` dependencies)."""
    if how == "yaml":
        return parse_yaml(text, path)
    try:
        return strip_jsonc(text)
    except ValueError as error:
        if how == "jsonc":
            die("cannot parse %r as JSONC (%s)" % (path, error))
    return parse_yaml(text, path)


def options_of(obj, path, kind):
    """The options object of a markdownlint-cli2 file; refuses a wrong shape and any module loading.

    A module-loading key is refused whatever its value: even `customRules: []` or `null` replaces the
    gate's own recorder when the linter merges options (measured on 0.17.2 and 0.24.2), so merely
    ignoring "empty" values would silently remove the gate's evidence.
    """
    if kind == "pkg":
        if not isinstance(obj, dict):
            die("%r must contain a JSON object" % path)
        options, what = obj.get("markdownlint-cli2"), "the markdownlint-cli2 key of %r" % path
    else:
        options, what = obj, repr(path)
    if options is None:
        return {}
    if not isinstance(options, dict):
        die("%s must be an object (a mapping of options)" % what)
    for key in MODULE_OPTION_KEYS:
        if key in options:
            die("staged config %s sets %s (module loading escapes the snapshot); remove it "
                "(the gate-owned recorder is the only allowed custom rule)" % (what, key))
    config = options.get("config")
    if config is not None and not isinstance(config, dict):
        die("config in %s must be an object (a mapping of rules)" % what)
    return options


def read_config(text, path, kind):
    """(options or None, [extends references]) of one staged configuration file."""
    if kind == "cli2":
        how = "yaml" if path.endswith(".yaml") else "jsonc"
    elif kind == "pkg":
        how = "jsonc"
    else:
        how = "either"
    obj = parse_config(text, path, how)
    options = None
    if kind in ("cli2", "pkg"):
        options = options_of(obj, path, kind)
        holder = options.get("config")
    elif obj is None:
        holder = None
    elif isinstance(obj, dict):
        holder = obj
    else:
        die("%r must be an object (a mapping of rules)" % path)
    refs = holder.get("extends") if isinstance(holder, dict) else None
    if not js_truthy(refs):
        return options, []
    if not isinstance(refs, str):
        die("extends in %r must be a string" % path)
    return options, [refs]


def resolve(config, ref):
    if ref == "~" or ref.startswith("~/") or ref.startswith("/") or "\\" in ref or re.match(r"[A-Za-z]:", ref):
        die("extends %r in %r is an external or non-portable path; only repository-local "
            "relative paths are supported" % (ref, config))
    if "\0" in ref:
        die("extends in %r contains a NUL byte" % config)
    target = posixpath.normpath(posixpath.join(posixpath.dirname(config), ref))
    if target == "." or target == ".." or target.startswith("../"):
        die("extends %r in %r points outside the repository snapshot" % (ref, config))
    return target


def fetch(path):
    """Materialize one stage-zero regular blob; returns its text."""
    if path in unmerged and path not in index:
        die("config file %r is unmerged in the index; resolve it first" % path)
    entry = index.get(path)
    if entry is None:
        die("config dependency %r is missing from the index (never staged, deleted, or a "
            "package/external reference); stage it or fix the extends" % path)
    mode, blob = entry
    if mode == "120000":
        die("config dependency %r is a symlink in the index; symlinked config is not supported" % path)
    if mode not in ("100644", "100755"):
        die("config dependency %r is not a regular file in the index (mode %s)" % (path, mode))
    data = git("cat-file", "blob", blob)
    destination = os.path.join(snap, path)
    try:
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        with open(destination, "wb") as handle:
            handle.write(data)
    except OSError as error:
        die("cannot materialize %r: %s" % (path, error))
    return data.decode("utf-8", "replace")


def walk(path, kind, chain):
    """Materialize a configuration file and its `extends` chain; returns the file's options (or None)."""
    if path in chain:
        die("extends cycle: %s" % " -> ".join(chain + (path,)))
    if len(chain) > 32:
        die("extends chain deeper than 32 files at %r" % path)
    options, refs = read_config(fetch(path), path, kind)
    for ref in refs:
        walk(resolve(path, ref), "dep", chain + (path,))
    return options


def active(directory, names):
    for name in names:
        path = posixpath.join(directory, name)
        if path in index or path in unmerged:
            if name.endswith((".cjs", ".mjs")):
                die("executable markdownlint config %r would run staged code; use .jsonc/.json/.yaml "
                    "(refusing)" % path)
            return path
    return None


CLI2 = (".markdownlint-cli2.jsonc", ".markdownlint-cli2.yaml", ".markdownlint-cli2.cjs", ".markdownlint-cli2.mjs")
MDL = (".markdownlint.jsonc", ".markdownlint.json", ".markdownlint.yaml", ".markdownlint.yml",
       ".markdownlint.cjs", ".markdownlint.mjs")
root_options = None
for directory in sorted(dirs):
    options_path = active(directory, CLI2)
    if options_path:
        found_options = walk(options_path, "cli2", ())
        if directory == "":
            root_options = found_options
    elif directory == "" and "package.json" in index:
        entry_text = git("cat-file", "blob", index["package.json"][1]).decode("utf-8", "replace")
        try:
            package = strip_jsonc(entry_text)
        except ValueError:
            die("cannot parse the root package.json")
        if isinstance(package, dict) and "markdownlint-cli2" in package:
            root_options = walk("package.json", "pkg", ())
    config = active(directory, MDL)
    if config:
        walk(config, "mdl", ())

# Progress. The linter prints "Linting: N file(s)" unless the ROOT options say noProgress (nested
# options never do). The root options override --config (measured: mergeOptions(argv, root)), so the
# gate cannot force progress back on for its own run. When silence was requested the gate therefore
# decides from the recorder and the exit code instead; it records that decision for the verifier.
if root_options is not None and js_truthy(root_options.get("noProgress")):
    with open(os.path.join(work, "no_progress"), "w", encoding="utf-8") as handle:
        handle.write("1")

# Linter arguments: the linter's own enumeration of the snapshot ('**/*.md') plus, only for the few
# names its walker cannot see (a \n, \r, U+2028 or U+2029 in the path: the walker's regular
# expressions do not match them, measured on 0.17.2), the path as an escaped static glob. The static
# route cannot express a path containing '"', '\\', '{', '|' or '}', so a name that needs both routes
# is refused here rather than being silently skipped.
WALKER_BLIND = ("\n", "\r", "\u2028", "\u2029")
GLOB_BLIND = ('"', "\\", "{", "|", "}")
arguments = ["**/*.md"]
for name in staged:
    if "\\" in name:
        die("staged path %s cannot be handed to the linter (it rewrites a backslash to '/' and then "
            "cannot open the file); rename it" % ascii(name))
    if not any(ch in name for ch in WALKER_BLIND):
        continue
    if any(ch in name for ch in GLOB_BLIND):
        die("staged path %s cannot be handed to the linter (it needs both a line separator and a "
            "glob-hostile character); rename it" % ascii(name))
    escaped = "".join("\\" + ch if ch in "*?[](){}" else ch for ch in name)
    # A leading ':' is the linter's literal-file selector (it would strip it and open another path);
    # '-', '!', '#', '@' and '+' are an option, a negation, a negation and CLI syntax. './' disarms all.
    arguments.append("./" + escaped if name[:1] in "-!#@+:" else escaped)
with open(os.path.join(work, "args.z"), "wb") as handle:
    for argument in arguments:
        handle.write(os.fsencode(argument) + b"\0")

# The recorder: a markdownlint rule that only notes which files the linter really processed.
recorder = os.path.join(work, "recorder.cjs")
with open(recorder, "w", encoding="utf-8") as handle:
    handle.write(
        '"use strict";\n'
        'const fs = require("node:fs");\n'
        # Loaded once per run, even when every file is ignored (measured on 0.17.2 and 0.24.2): the
        # evidence that the linter reached its lint stage when noProgress hides the count line.
        'if (process.env.ORAMA_MDLINT_LOADED) { fs.writeFileSync(process.env.ORAMA_MDLINT_LOADED, "1"); }\n'
        "module.exports = {\n"
        '  names: ["orama-staged-recorder"], description: "records processed files", tags: ["orama"],\n'
        '  parser: "none",\n'
        '  function: (params) => { fs.appendFileSync(process.env.ORAMA_MDLINT_RECORD, params.name + "\\0"); },\n'
        "};\n"
    )
# customRules only: a competing `config` object here would override inherited Markdown rule
# settings from a root .markdownlint.json when a child supplies ignores-only CLI2 options.
with open(os.path.join(work, "gate.markdownlint-cli2.jsonc"), "w", encoding="utf-8") as handle:
    json.dump({"customRules": [recorder]}, handle)
PY

LINT_ARGS=()
while IFS= read -r -d '' arg; do
  LINT_ARGS+=("$arg")
done <"$WORK/args.z"
[ "${#LINT_ARGS[@]}" -ge 1 ] || { echo "check_markdown_lint: no linter arguments; not linting" >&2; exit 1; }
LINT_OUT="$WORK/lint.out"
: >"$WORK/linted.z"
(cd "$SNAP" && ORAMA_MDLINT_RECORD="$WORK/linted.z" ORAMA_MDLINT_LOADED="$WORK/recorder.loaded" \
  "${LINT[@]}" --no-globs \
  --config "$WORK/gate.markdownlint-cli2.jsonc" "${LINT_ARGS[@]}") >"$LINT_OUT" 2>&1
lint_rc=$?
cat -- "$LINT_OUT" >&2
if [ "$lint_rc" -ne 0 ]; then
  echo "check_markdown_lint: staged markdown violates the CI lint rules (see above)." >&2
  echo "  Rule of thumb: wrap prose at 100 columns (tables, headings, code are exempt)." >&2
  exit 1
fi

# Verify what the linter says it did against what was staged. Fails closed on a missing, malformed,
# repeated or impossible count line, on a processed path that was not staged, and on a duplicate.
python3 -I - "$SNAP" "$WORK" <<'PY' || exit 1
import os, re, sys

snap, work = os.path.realpath(sys.argv[1]), sys.argv[2]


def refuse(message):
    print("check_markdown_lint: " + message + "; refusing", file=sys.stderr)
    sys.exit(1)


with open(os.path.join(work, "staged.z"), "rb") as handle:
    staged = [os.fsdecode(item) for item in handle.read().split(b"\0") if item]
with open(os.path.join(work, "linted.z"), "rb") as handle:
    processed = [item.decode("utf-8", "surrogateescape") for item in handle.read().split(b"\0") if item]
with open(os.path.join(work, "lint.out"), "rb") as handle:
    lines = handle.read().decode("utf-8", "replace").split("\n")

silent = os.path.exists(os.path.join(work, "no_progress"))
loaded = os.path.exists(os.path.join(work, "recorder.loaded"))
counts = [line for line in lines if line.startswith("Linting:")]
count = None
if counts or not silent:
    if len(counts) != 1:
        refuse("linter count line is %s (expected exactly one 'Linting: N file(s)')"
               % ("missing" if not counts else "repeated"))
    # 0.17.2 prints "N file(s)"; later releases print "1 file" / "N files".
    found = re.fullmatch(r"Linting: (\d+) (?:file\(s\)|files?)", counts[0])
    if not found:
        refuse("linter count line is malformed: %r" % counts[0])
    count = int(found.group(1))
elif not loaded:
    # Silence was requested (the staged root options set noProgress), so a missing count line proves
    # neither success nor failure. The recorder, loaded by every real run, is the evidence instead.
    refuse("the linter printed no progress line (noProgress is set) and the gate's recorder never ran, "
           "so nothing shows that it checked anything")

relative = []
for path in processed:
    if not path.startswith(snap + "/"):
        refuse("linter processed a path outside the staged snapshot: %r" % path)
    relative.append(path[len(snap) + 1:])
known = set(staged)
seen = set(relative)
unexpected = [path for path in relative if path not in known]
if unexpected:
    refuse("linter processed %d path(s) that were not staged, e.g. %r" % (len(unexpected), unexpected[0]))
if len(seen) != len(relative):
    refuse("linter processed a staged path more than once")
if count is not None and not len(relative) <= count <= len(staged):
    refuse("linter count %d is inconsistent with %d processed of %d staged file(s)"
           % (count, len(relative), len(staged)))

skipped = [path for path in staged if path not in seen]
if skipped:
    print("check_markdown_lint: %d of %d staged Markdown file(s) not linted (excluded by the markdownlint "
          "config ignores, or disabled inline):" % (len(skipped), len(staged)), file=sys.stderr)
    for path in skipped:
        print("  " + ascii(path), file=sys.stderr)
PY

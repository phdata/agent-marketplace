#!/usr/bin/env python3
"""
toolkit_usage.py - record every Toolkit CLI invocation a plugin teaches or runs.

Usage (from the repo root; Python 3.9+ standard library only):

    python3 .github/scripts/toolkit_usage.py            # rewrite <plugin>/toolkit-usage.json
    python3 .github/scripts/toolkit_usage.py --check    # exit 1 if any committed file is stale

Scans every plugin that has a toolkit.json: its Markdown (skills, commands, agents, references,
hooks) and its Python scripts. README.md, evals/ and tests/ are left out: they describe or test
the plugin, they are not what an agent runs. An invocation is found in three places only, which
keeps prose such as "the toolkit writes the rows" out:

  - a line of a shell code fence (```bash, ```sh, ```shell, ```console, ```powershell, ```cmd,
    or no language) where `toolkit` is in command position: at the start, after a prompt `$`,
    after `&&` `||` `;` `|` `(` `$(`, or after `VAR=value` assignments. Lines ending in `\\`,
    a PowerShell backtick or a cmd `^` are joined first, and `#` comments are dropped;
  - an inline code span that starts with `toolkit ` (`toolkit ds exec ...`);
  - a code span in a Python docstring or comment, as in Markdown;
  - a Python list literal whose first element is "toolkit" or an expression naming the toolkit
    binary (`[shutil.which("toolkit"), "ds", "list"]`, `[str(binary), "admin", "shell"]`).

Each invocation is stored as written, split into `command` (the leading bare words, which may
include positional arguments: `ds scan prod` cannot be told from a subcommand without the CLI's
own command list) and `args` (everything after). Placeholders such as `<datasource>`, `$VAR` or
`{{x}}` are kept as written; the contract checker resolves the real command path against a
release's cli-surface.json by longest match and treats placeholders as unknown values.

Output: <plugin>/toolkit-usage.json beside toolkit.json, one per plugin, because each plugin
declares its own supported range and a break has to name the plugin to fix.

Exit codes: 0 written / up to date, 1 --check found a stale or missing file, 2 usage error.
"""

import argparse
import ast
import json
import os
import re
import shlex
import sys

try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except (AttributeError, ValueError):
    pass

USAGE_FILE = "toolkit-usage.json"
SCHEMA_VERSION = 1
SKIP_DIRS = {"evals", "tests", ".claude-plugin", "__pycache__"}
SKIP_FILES = {"README.md"}
SHELL_LANGS = {"", "bash", "sh", "shell", "zsh", "console", "terminal", "powershell", "pwsh",
               "ps1", "cmd", "bat", "batch"}
TOOLKIT_NAMES = {"toolkit", "toolkit.bat", "toolkit.cmd", "toolkit.exe"}
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w+-]*)")
INLINE_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
PLACEHOLDER_RE = re.compile(r"<[^<>\s]+>")
# Words that keep the next token in command position.
PREFIX_WORDS = {"$", ">", "PS>", "then", "do", "else", "time", "exec", "sudo", "env", "!",
                "if", "while", "until", "&", "nohup"}
ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
COMMAND_WORD_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def is_operator(token):
    return bool(token) and all(c in "();<>|&" for c in token)


def is_toolkit(token):
    return os.path.basename(token.replace("\\", "/")) in TOOLKIT_NAMES


def tokenize(text):
    """Shell-ish tokens with operators split out; placeholders survive. None when unparseable."""
    holders = []

    def hold(m):
        holders.append(m.group(0))
        return "@PH%d@" % (len(holders) - 1)

    lexer = shlex.shlex(PLACEHOLDER_RE.sub(hold, text), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:  # unbalanced quotes
        return None
    return [re.sub(r"@PH(\d+)@", lambda m: holders[int(m.group(1))], t) for t in tokens]


def invocations_in(tokens):
    """Every token list that follows `toolkit` in command position."""
    found = []
    command_position = True
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if is_operator(token) or token.endswith("$"):  # `x=$(` splits as `x=$`, `(`
            command_position = True
        elif command_position and is_toolkit(token):
            argv = []
            i += 1
            while i < len(tokens) and not is_operator(tokens[i]):
                argv.append(tokens[i])
                i += 1
            if argv and i < len(tokens) and argv[-1].isdigit() and tokens[i][0] in "<>":
                argv.pop()  # the 2 of 2>&1
            found.append(argv)
            command_position = False
            continue
        elif command_position and (token in PREFIX_WORDS or ASSIGNMENT_RE.match(token)
                                   or re.match(r"^PS .*>$", token)):
            pass
        else:
            command_position = False
        i += 1
    return found


def logical_lines(lines, lang=""):
    """(first line number, joined text) for fence lines, joining continuations."""
    marks = {"powershell": "`", "pwsh": "`", "ps1": "`", "cmd": "^", "bat": "^", "batch": "^"}
    mark = marks.get(lang, "\\")
    out, buf, start = [], [], None
    for number, line in lines:
        if start is None:
            start = number
        stripped = line.rstrip()
        if stripped.endswith(mark):
            buf.append(stripped[:-1])
            continue
        buf.append(stripped)
        out.append((start, " ".join(buf)))
        buf, start = [], None
    if buf:
        out.append((start, " ".join(buf)))
    return out


def scan_markdown(text):
    """(line, argv) for every invocation in a Markdown file."""
    found, prose = [], []
    fence, fence_lang, fence_lines = None, "", []
    for number, line in enumerate(text.splitlines(), 1):
        m = FENCE_RE.match(line)
        if fence is None and m:
            fence, fence_lang, fence_lines = m.group(1), m.group(2).lower(), []
            continue
        if fence is not None:
            if line.strip().startswith(fence[0] * len(fence)) and not line.strip().strip(fence[0]):
                if fence_lang in SHELL_LANGS:
                    for start, joined in logical_lines(fence_lines, fence_lang):
                        found.extend((start, argv) for argv in invocations_in(tokenize(joined) or []))
                fence = None
            else:
                fence_lines.append((number, line))
            continue
        prose.append((number, line))
    return found + scan_inline(prose)


def scan_inline(lines):
    """(line, argv) for code spans that start with `toolkit `, including spans that wrap."""
    found, pending = [], None
    for number, line in lines:
        if pending:
            number, line = pending[0], pending[1] + " " + line.strip()
        # A span left open at the end of a line continues on the next one (once).
        if line.count("`") % 2 and not pending:
            pending = (number, line)
            continue
        pending = None
        for span in INLINE_RE.findall(line):
            span = re.sub(r"^\$\s+", "", span.strip())
            first = span.split(None, 1)[0] if span else ""
            if is_toolkit(first) and " " in span:
                tokens = tokenize(span) or span.split()
                found.extend((number, argv) for argv in invocations_in(tokens)[:1])
    return found


def scan_python(text):
    """(line, argv) for every list literal that runs the toolkit."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.List) or len(node.elts) < 2:
            continue
        head = node.elts[0]
        if isinstance(head, ast.Constant) and isinstance(head.value, str):
            if not is_toolkit(head.value):
                continue
        elif not re.search(r"toolkit|binary", ast.get_source_segment(text, head) or "", re.I):
            continue
        argv = []
        for elt in node.elts[1:]:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                argv.append(elt.value)
            else:
                argv.append("<%s>" % (ast.get_source_segment(text, elt) or "expr"))
        # A real call names a subcommand or an option next; this drops tuples that merely
        # list launcher names ("toolkit", "toolkit.bat", ...).
        if argv and (COMMAND_WORD_RE.match(argv[0]) or argv[0].startswith("-")):
            found.append((node.lineno, argv))
    # Docstrings and comments name commands in code spans, as Markdown does.
    return found + scan_inline(enumerate(text.splitlines(), 1))


def split_command(argv):
    words = []
    for token in argv:
        if not COMMAND_WORD_RE.match(token):
            break
        words.append(token)
    return " ".join(words), argv[len(words):]


def plugin_usage(plugin_dir):
    commands = {}
    for dirpath, dirnames, filenames in os.walk(plugin_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES or not name.endswith((".md", ".py")):
                continue
            path = os.path.join(dirpath, name)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            rel = os.path.relpath(path, plugin_dir).replace(os.sep, "/")
            hits = scan_python(text) if name.endswith(".py") else scan_markdown(text)
            for line, argv in sorted(hits, key=lambda h: h[0]):
                command, args = split_command(argv)
                entry = commands.setdefault(command, {"flags": set(), "uses": []})
                entry["flags"].update(a.split("=", 1)[0] for a in args if a.startswith("-"))
                entry["uses"].append({"args": args, "at": "%s:%d" % (rel, line)})
    return {
        "commands": {c: {"flags": sorted(e["flags"]), "uses": e["uses"]}
                     for c, e in sorted(commands.items())},
        "generatedBy": ".github/scripts/toolkit_usage.py",
        "schemaVersion": SCHEMA_VERSION,
    }


def render(usage):
    """Stable JSON, one command per line, so diffs stay readable and the file stays small."""
    dumps = lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True)  # noqa: E731
    items = ["    %s: %s" % (dumps(c), dumps(e)) for c, e in usage["commands"].items()]
    return ('{\n  "commands": {\n%s\n  },\n  "generatedBy": %s,\n  "schemaVersion": %d\n}\n'
            % (",\n".join(items), dumps(usage["generatedBy"]), usage["schemaVersion"]))


def plugin_dirs(root):
    return [os.path.join(root, d) for d in sorted(os.listdir(root))
            if os.path.isfile(os.path.join(root, d, "toolkit.json"))]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--root", default=".")
    p.add_argument("--check", action="store_true",
                   help="write nothing; exit 1 if a committed toolkit-usage.json is stale")
    args = p.parse_args(argv)
    root = os.path.abspath(args.root)
    stale = []
    for plugin_dir in plugin_dirs(root):
        text = render(plugin_usage(plugin_dir))
        out = os.path.join(plugin_dir, USAGE_FILE)
        try:
            with open(out, encoding="utf-8", newline="") as f:
                current = f.read()
        except OSError:
            current = None
        name = os.path.basename(plugin_dir)
        if current == text:
            continue
        if args.check:
            stale.append(name)
            continue
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("wrote %s/%s" % (name, USAGE_FILE))
    if stale:
        for name in stale:
            print("FAIL %s/%s is stale or missing" % (name, USAGE_FILE))
        print("run: python3 .github/scripts/toolkit_usage.py, and commit the result")
        return 1
    if args.check:
        print("ok: every %s is up to date" % USAGE_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())

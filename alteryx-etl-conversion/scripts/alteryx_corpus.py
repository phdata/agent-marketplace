#!/usr/bin/env python3
"""
alteryx_corpus.py - what an Alteryx export holds, before spending anything on it.

Usage (run with whichever Python 3 is on PATH - `python3` on macOS/Linux, `python` or
`py` on Windows):

    python3 alteryx_corpus.py count   [corpus-dir]
    python3 alteryx_corpus.py list    [corpus-dir]
    python3 alteryx_corpus.py targets [corpus-dir] [--all]
    python3 alteryx_corpus.py find    <target> [corpus-dir]
    python3 alteryx_corpus.py macros  [corpus-dir]

Default corpus directory is ./alteryx-workflows.

`count`    workflows, analytic apps, macros, and the Output tools inside them.
`targets`  one row per Output tool: the table or file it writes, whether extraction
           keeps it, its write mode, and the load strategy that mode implies. TSV.
           Only the Outputs that become specs unless `--all`.
`list`     one row per document: kind, Output count, and macro calls.
`find`     which workflow and tool write a given table or file.
`macros`   every macro call and whether it resolves inside this corpus. A call that
           does not resolve is not inlined, and its target's spec stays free text.

Why this exists: `agent etl-extract --etl-platform=alteryx --dry-run` reports the
(workflow, target) pairs it would run, which is the number that matters - but for
Alteryx it reports `0 expression requests` and `up to 0 expression batch(es)`, because
the Alteryx extractor translates its own expressions inside itself rather than handing
them to the service that prints that line. So the dry run is the authority on *what*
will run and not on *what it will cost*. This script answers the scope questions
offline, before any toolkit command: how many Outputs are really targets, which write
modes are in play (they decide every load strategy), and which macro calls will fail to
inline.

This is an independent reading of the workflow XML for planning. The extractor's own
log is authoritative - where the two disagree, believe the log and tell us.

What it knows, taken from the toolkit's own parser:

* An Output tool is a node whose `GuiSettings/@Plugin` ends in `DbFileOutput`.
* Its `Configuration/File` text is `<location>|||<table-or-sheet>`. A location with a
  driver prefix of two or more letters (`odbc:`, `aka:`, `oci:`) names a database; a
  bare path, or a one-letter prefix (a Windows drive), names a file.
* Extraction keeps every database target by default and skips file targets unless
  `--include-flat-files` or a matching `--include-target` is passed. The staging- and
  audit-name heuristics that Informatica and procedure extraction apply do NOT apply
  to Alteryx: a table called `STG_ORDERS` is kept like any other.
* `Configuration/FormatSpecificOptions/OutputOption` is the write mode, and it alone
  decides the load strategy. Blank means overwrite.
* A tool carrying `<Disable>True</Disable>`, or sitting in a container configured
  `<Disabled value="True"/>`, does not run - and an Output fed only by disabled tools
  writes nothing, so extraction drops it.

No third-party packages: this runs the same on Windows, macOS, and Linux.

Exit codes: 0 success, 2 usage error, 3 no corpus or no documents found.
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Windows consoles, and any redirected output, default to the locale encoding - cp1252 on
# most Western installs - which cannot represent characters that routinely show up in the
# text this script prints back: a workflow name, a table name, or a path with CJK or an
# arrow in it. Printing one raises UnicodeEncodeError and kills the script mid-report, so
# degrade to a replacement character instead of dying.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):  # not a TextIOWrapper (captured/replaced stream)
        pass

DEFAULT_CORPUS = "alteryx-workflows"

WORKFLOW_EXT = {".yxmd": "workflow", ".yxwz": "app"}
MACRO_EXT = {".yxmc": "macro"}
DOCUMENT_EXT = dict(WORKFLOW_EXT, **MACRO_EXT)

PART_SEPARATOR = "|||"
# `odbc:`, `aka:`, `oci:` - two or more leading word characters, so a one-letter prefix
# stays a Windows drive letter and its value stays a file path.
DRIVER_PREFIX = re.compile(r"^([A-Za-z][A-Za-z0-9_]+):")

OUTPUT_PLUGIN = "dbfileoutput"

# The toolkit's own write-mode buckets. Anything else is an error there, so it is
# reported as unknown here rather than guessed at.
APPEND_MODE = "append"
UPDATING = ("update", "upsert")
REPLACING = ("overwrite", "create", "delete", "removefile")

STRATEGY = {
    "append": "INCREMENTAL_APPEND",
    "update": "INCREMENTAL_MERGE",
    "replace": "FULL_REFRESH",
}


def fail(message, hint=None, code=3):
    sys.stderr.write("alteryx_corpus: {}\n".format(message))
    if hint:
        sys.stderr.write("hint: {}\n".format(hint))
    sys.exit(code)


def documents(root, extensions):
    """Every file under root with one of these extensions, sorted."""
    if not root.exists():
        fail("no such directory: {}".format(root),
             "pass the corpus directory, or copy the export into ./{}"
             .format(DEFAULT_CORPUS))
    if root.is_file():
        return [root] if root.suffix.lower() in extensions else []
    return sorted(p for p in root.rglob("*") if p.suffix.lower() in extensions)


def write_mode_bucket(mode):
    """The toolkit's bucket for a write mode: append, update, replace, or None."""
    text = (mode or "").strip().lower()
    if not text:
        return "replace"        # a format without the option overwrites
    if text.startswith(APPEND_MODE):
        return "append"
    if any(text.startswith(m) for m in UPDATING):
        return "update"
    if any(text.startswith(m) for m in REPLACING):
        return "replace"
    return None                 # extraction raises on a mode it does not know


def data_source(text):
    """An Input's or Output's `File` value, split as the toolkit splits it.

    Returns (kind, name) where kind is 'db' or 'file'. For a database the name is the
    table; for a file it is the path, with any sheet or table part appended.
    """
    raw = (text or "").strip()
    location, separator, part = raw.partition(PART_SEPARATOR)
    location, part = location.strip(), part.strip()
    if DRIVER_PREFIX.match(location):
        return "db", part or location
    name = location
    if separator and part:
        name = "{}{}{}".format(location, PART_SEPARATOR, part)
    return "file", name


def text_of(element, *path):
    """The text of a nested child, or '' - without raising on a missing level."""
    node = element
    for name in path:
        if node is None:
            return ""
        node = node.find(name)
    return (node.text or "").strip() if node is not None else ""


def plugin_key(node):
    """The last dot-segment of a node's Plugin attribute, lowercased, as the toolkit
    keys its tool types by."""
    gui = node.find("GuiSettings")
    if gui is None:
        return ""
    return (gui.get("Plugin") or "").rsplit(".", 1)[-1].lower()


def macro_reference(node):
    """The macro a node calls, as saved, or ''."""
    engine = node.find("EngineSettings")
    return (engine.get("Macro") or "").strip() if engine is not None else ""


def closes_its_children(node):
    """Whether this node is a container configured off, which disables everything
    nested inside it however deep."""
    if plugin_key(node) != "toolcontainer":
        return False
    config = node.find("Properties/Configuration")
    if config is None:
        return False
    flag = config.find("Disabled")
    return ((flag.get("value") if flag is not None else "") or "").strip().lower() == "true"


def walk_nodes(nodes_element, disabled=False):
    """Every Node under this element, in document order, paired with whether something
    containing it is switched off.

    A node's nested tools hang off the node itself as `ChildNodes`, holding `Node`
    elements directly - not off its `Configuration`, and with no second `Nodes` level.
    Any node may carry them, so the walk does not test for a container first; only the
    *disabling* is a container's doing.
    """
    if nodes_element is None:
        return
    for node in nodes_element.findall("Node"):
        yield node, disabled
        children = node.find("ChildNodes")
        if children is not None:
            for found in walk_nodes(children, disabled or closes_its_children(node)):
                yield found


def read_document(path):
    """One document's Output tools and macro calls, or None when it does not parse."""
    try:
        root = ET.parse(str(path)).getroot()
    except ET.ParseError as err:
        return {"path": path, "error": str(err), "outputs": [], "macros": []}

    outputs, macros = [], []
    for node, in_disabled in walk_nodes(root.find("Nodes")):
        key = plugin_key(node)
        reference = macro_reference(node)
        if reference:
            macros.append({"tool": node.get("ToolID", "?"), "reference": reference})
            continue
        if key != OUTPUT_PLUGIN:
            continue
        config = node.find("Properties/Configuration")
        if config is None:
            continue
        kind, name = data_source(text_of(config, "File"))
        mode = text_of(config, "FormatSpecificOptions", "OutputOption")
        own_switch = text_of(config, "Disable").lower() == "true"
        bucket = write_mode_bucket(mode)
        outputs.append({
            "tool": node.get("ToolID", "?"),
            "kind": kind,
            "name": name,
            "mode": mode or "(blank)",
            "bucket": bucket,
            "strategy": STRATEGY.get(bucket, "UNKNOWN MODE"),
            "enabled": not (own_switch or in_disabled),
        })
    return {"path": path, "error": None, "outputs": outputs, "macros": macros}


def corpus(root):
    """Every workflow and app, read. Macros are read only where they are called, so
    they are counted but not scanned for targets."""
    docs = documents(root, WORKFLOW_EXT)
    if not docs:
        fail("no .yxmd or .yxwz documents under {}".format(root),
             "an Alteryx package (.yxzp) is a zip - unzip it into {} first"
             .format(root))
    return [read_document(path) for path in docs]


def kept(output):
    """Whether extraction emits a spec for this Output with no extra flags."""
    return output["enabled"] and output["kind"] == "db"


def cmd_count(root):
    docs = corpus(root)
    macros = documents(root, MACRO_EXT)
    apps = sum(1 for d in docs if d["path"].suffix.lower() == ".yxwz")
    unparsed = [d for d in docs if d["error"]]
    outputs = [o for d in docs for o in d["outputs"]]
    specs = [o for o in outputs if kept(o)]

    print("{} document(s) in {}".format(len(docs) + len(macros), root))
    print("  {} workflow(s) (.yxmd)".format(len(docs) - apps))
    print("  {} analytic app(s) (.yxwz)".format(apps))
    print("  {} macro(s) (.yxmc), read only where a workflow calls one".format(len(macros)))
    print("")
    print("{} Output tool(s):".format(len(outputs)))
    print("  {} write a database table and are enabled -> {} spec(s)"
          .format(len(specs), len(specs)))
    skipped_file = [o for o in outputs if o["enabled"] and o["kind"] == "file"]
    disabled = [o for o in outputs if not o["enabled"]]
    if skipped_file:
        print("  {} write a file - skipped unless --include-flat-files"
              .format(len(skipped_file)))
    if disabled:
        print("  {} are disabled, or sit in a disabled container".format(len(disabled)))
    unknown = [o for o in specs if o["bucket"] is None]
    if unknown:
        print("")
        print("{} Output(s) use a write mode the toolkit does not know, which fails the "
              "run:".format(len(unknown)))
        for o in unknown:
            print("  {} tool {}: {}".format(o["name"], o["tool"], o["mode"]))
    if unparsed:
        print("")
        print("{} document(s) did not parse as Alteryx XML:".format(len(unparsed)))
        for d in unparsed:
            print("  {}: {}".format(d["path"], d["error"]))
    print("")
    print("Expect {} (workflow, target) pair(s) from etl-extract. Confirm with "
          "--dry-run.".format(len(specs)))


def cmd_list(root):
    docs = corpus(root)
    print("kind\tdocument\toutputs\tspecs\tmacro calls")
    for d in docs:
        kind = WORKFLOW_EXT.get(d["path"].suffix.lower(), "?")
        if d["error"]:
            kind = "UNPARSED"
        print("{}\t{}\t{}\t{}\t{}".format(
            kind, d["path"], len(d["outputs"]),
            sum(1 for o in d["outputs"] if kept(o)), len(d["macros"])))


def cmd_targets(root, show_all):
    docs = corpus(root)
    rows = []
    for d in docs:
        for o in d["outputs"]:
            if not show_all and not kept(o):
                continue
            rows.append((d["path"], o))
    if not rows:
        print("No Output tools write a database table under {}.".format(root))
        print("Pass --all to see file and disabled Outputs, or run etl-extract with "
              "--include-flat-files for file targets.")
        return
    print("document\ttool\ttarget\tkind\tenabled\twrite mode\tload strategy")
    for path, o in rows:
        print("{}\t{}\t{}\t{}\t{}\t{}\t{}".format(
            path, o["tool"], o["name"], o["kind"],
            "yes" if o["enabled"] else "no", o["mode"], o["strategy"]))


def cmd_find(root, wanted):
    docs = corpus(root)
    needle = wanted.strip().lower()
    hits = []
    for d in docs:
        for o in d["outputs"]:
            name = o["name"].lower()
            # A qualified target matches on its last part too, so `orders` finds
            # `crm.orders` the way a user asks for it.
            if needle == name or name.endswith("." + needle) or needle in name:
                hits.append((d["path"], o))
    if not hits:
        print("Nothing writes '{}' in {}.".format(wanted, root))
        print("'targets' lists every target; a name only an upstream tool mentions is "
              "not a target.")
        return
    for path, o in hits:
        print("{}\ttool {}\t{}\t{} ({})".format(
            path, o["tool"], o["name"], o["mode"], o["strategy"]))


def cmd_macros(root):
    docs = corpus(root)
    available = documents(root, MACRO_EXT)
    by_name = {}
    for path in available:
        by_name.setdefault(path.name.lower(), []).append(path)

    calls = [(d["path"], m) for d in docs for m in d["macros"]]
    if not calls:
        print("No macro calls in {}.".format(root))
        return

    print("{} macro call(s) across {} document(s)".format(len(calls), len(docs)))
    print("")
    unresolved = 0
    for path, call in calls:
        reference = call["reference"]
        relative = reference.replace("\\", "/")
        beside = (path.parent / relative).resolve()
        candidates = by_name.get(Path(relative).name.lower(), [])
        if beside.exists():
            state = "inlined (beside its caller)"
        elif len(candidates) == 1:
            state = "inlined ({})".format(candidates[0])
        elif candidates:
            state = "AMBIGUOUS: matches {}".format(", ".join(str(c) for c in candidates))
            unresolved += 1
        else:
            state = "NOT INLINED: not among the inputs"
            unresolved += 1
        print("  {} tool {}: {}".format(path, call["tool"], reference))
        print("    {}".format(state))
    print("")
    if unresolved:
        print("{} call(s) will not inline. Each one keeps its target's spec free text, "
              "and its tools are described by kind only - the conversion cannot see "
              "inside them.".format(unresolved))
        print("A macro installed with Alteryx rather than exported is the usual cause: "
              "copy it into the corpus from the Designer machine.")
    else:
        print("Every macro call resolves inside this corpus.")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="alteryx_corpus.py",
        description="What an Alteryx export holds, before spending anything on it.")
    sub = parser.add_subparsers(dest="command")

    def with_corpus(name, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("corpus", nargs="?", default=DEFAULT_CORPUS,
                       help="corpus directory (default: ./{})".format(DEFAULT_CORPUS))
        return p

    with_corpus("count", "workflows, apps, macros, and Output tools")
    with_corpus("list", "one row per document")
    p_targets = with_corpus("targets", "one row per Output tool, as TSV")
    p_targets.add_argument("--all", action="store_true",
                           help="include file and disabled Outputs")
    p_find = sub.add_parser("find", help="which workflow writes a target")
    p_find.add_argument("target")
    p_find.add_argument("corpus", nargs="?", default=DEFAULT_CORPUS)
    with_corpus("macros", "every macro call, and whether it resolves")

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2

    root = Path(args.corpus)
    if args.command == "count":
        cmd_count(root)
    elif args.command == "list":
        cmd_list(root)
    elif args.command == "targets":
        cmd_targets(root, args.all)
    elif args.command == "find":
        cmd_find(root, args.target)
    elif args.command == "macros":
        cmd_macros(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())

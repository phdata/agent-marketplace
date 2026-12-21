#!/usr/bin/env python3
"""
check_toolkit_contract.py - check the plugins' recorded toolkit calls against a release's CLI.

Usage (from the repo root; Python 3.9+ standard library only):

    python3 .github/scripts/check_toolkit_contract.py --surface latest
    python3 .github/scripts/check_toolkit_contract.py --surface 0.123.0 --json-report report.json
    python3 .github/scripts/check_toolkit_contract.py --surface path/to/cli-surface.json

--surface takes a cli-surface.json file, a release version (downloaded from
https://repo.phdata.io/toolkit-cli/<version>/cli-surface.json), or `latest` (the version
https://repo.phdata.io/toolkit-cli/latest names, which must be inside every plugin's
toolkit.json range). Each plugin's toolkit-usage.json (written by toolkit_usage.py) is checked
when the surface's version is inside that plugin's range; a plugin whose range excludes it is
listed as skipped.

For every recorded use the command path is resolved by longest match of its leading words
against the surface's command paths and aliases, then reported as a break:

  unknown-command     no command has that path, or a word after a command group is not one of
                      its subcommands
  unknown-flag        an option the command does not have (inherited options count; --no-X is
                      accepted when --X is negatable, and the reverse)
  unknown-enum-value  a literal value that is not one of the option's enumValues, compared
                      without case; placeholders such as <ds> or $VAR are never judged

Not checked: positional argument counts and required options. Documentation shows commands
in part (`toolkit ds exec` in prose), so a missing argument cannot be told from an omitted one.

Output: one line per break, and with --json-report a JSON file for the fix workflow
(reportVersion 1: surface, checked, skipped, breaks[] with plugin, kind, command, flag, value,
at[], suggestions[], message).

Exit codes: 0 no breaks, 1 at least one break, 2 usage error, unreadable input, a surface
schemaVersion this script does not know, or `latest` outside a plugin's range, 3 the release
publishes no cli-surface.json (HTTP 404).
"""

import argparse
import difflib
import json
import os
import re
import sys
import urllib.error
import urllib.request

try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except (AttributeError, ValueError):
    pass

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir,
                                "toolkit-core", "scripts"))
sys.dont_write_bytecode = True
from toolkit_range import parse_version, satisfies  # noqa: E402

REPO_URL = "https://repo.phdata.io/toolkit-cli"
SUPPORTED_SCHEMA = 1
REPORT_VERSION = 1
USAGE_FILE = "toolkit-usage.json"
COMMAND_WORD_RE = re.compile(r"^[a-z][a-z0-9-]*$")
EXIT_BREAKS, EXIT_USAGE, EXIT_NOT_PUBLISHED = 1, 2, 3


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Stop(EXIT_NOT_PUBLISHED, "not published: %s (HTTP %d)" % (url, e.code))
        raise Stop(EXIT_USAGE, "cannot download %s: HTTP %d" % (url, e.code))
    except (urllib.error.URLError, OSError) as e:
        raise Stop(EXIT_USAGE, "cannot download %s: %s" % (url, e))


def load_surface(spec):
    """(surface dict, where it came from)."""
    if os.path.isfile(spec):
        source = os.path.abspath(spec)
        with open(spec, encoding="utf-8") as f:
            text = f.read()
    else:
        if parse_version(spec) is None:
            raise Stop(EXIT_USAGE, "--surface %r is not a file, a X.Y.Z version or 'latest'" % spec)
        source = "%s/%s/cli-surface.json" % (REPO_URL, spec)
        try:
            text = fetch(source)
        except Stop as e:
            if e.code == EXIT_NOT_PUBLISHED:
                raise Stop(e.code, "toolkit %s publishes no cli-surface.json (%s). Releases made "
                           "before the toolkit started publishing it do not carry one, so this "
                           "release cannot be contract-checked." % (spec, source))
            raise
    try:
        surface = json.loads(text)
    except ValueError as e:
        raise Stop(EXIT_USAGE, "%s is not JSON: %s" % (source, e))
    schema = surface.get("schemaVersion") if isinstance(surface, dict) else None
    if schema != SUPPORTED_SCHEMA:
        raise Stop(EXIT_USAGE, "%s has schemaVersion %r; this checker understands only %d. Update "
                   ".github/scripts/check_toolkit_contract.py for the new schema before trusting "
                   "any result." % (source, schema, SUPPORTED_SCHEMA))
    if not isinstance(surface.get("commands"), list):
        raise Stop(EXIT_USAGE, "%s has no commands list" % source)
    return surface, source


class Surface:
    def __init__(self, data):
        self.version = str(data.get("version", ""))
        self.commands = {"": {"options": data.get("options") or [], "parameters": []}}
        self.paths = {"": ""}  # spelling (path or alias path) -> canonical path
        for command in data["commands"]:
            path = command["path"]
            self.commands[path] = command
            self.paths[path] = path
            parent = path.rsplit(" ", 1)[0] + " " if " " in path else ""
            for alias in command.get("aliases") or []:
                self.paths[parent + alias] = path
        self.groups = {p.rsplit(" ", 1)[0] for p in self.commands if " " in p}

    def resolve(self, words):
        """(canonical path, number of words used) by longest match; (None, 0) when none."""
        for n in range(len(words), 0, -1):
            path = self.paths.get(" ".join(words[:n]))
            if path is not None:
                return path, n
        return None, 0

    def subcommands(self, path):
        prefix = path + " " if path else ""
        return sorted({p[len(prefix):].split(" ")[0] for p in self.commands
                       if p.startswith(prefix) and p != path})

    def option_names(self, path):
        names = {}
        for option in self.commands[path].get("options") or []:
            for name in option.get("names") or []:
                names[name] = option
                if option.get("negatable") and name.startswith("--"):
                    negated = "--" + name[5:] if name.startswith("--no-") else "--no-" + name[2:]
                    names.setdefault(negated, option)
        return names


def arity_max(arity):
    top = str(arity or "0").split("..")[-1]
    return float("inf") if top == "*" else int(top)


def is_literal(value):
    return bool(value) and not re.search(r"[<>${}*]|\.\.\.", value)


def check_use(surface, command, args):
    """Breaks for one recorded use: dicts with kind, command, flag, value, suggestions, message."""
    words = command.split() if command else []
    tokens = words + list(args)
    path, used = surface.resolve(words) if words else ("", 0)
    if path is None:
        return [{"kind": "unknown-command", "command": command, "flag": None, "value": None,
                 "message": "no command `toolkit %s`" % command,
                 "suggestions": difflib.get_close_matches(command,
                                                          [p for p in surface.commands if p])}]
    rest = tokens[used:]
    if rest and path in surface.groups and COMMAND_WORD_RE.match(rest[0]) \
            and not surface.commands[path].get("parameters"):
        tried = (path + " " + rest[0]).strip()
        return [{"kind": "unknown-command", "command": tried, "flag": None, "value": None,
                 "message": "`toolkit %s` has no subcommand %r" % (path, rest[0]),
                 "suggestions": [(path + " " + s).strip() for s in difflib.get_close_matches(
                     rest[0], surface.subcommands(path))]}]
    names = surface.option_names(path)
    breaks = []
    i = 0
    while i < len(rest):
        token = rest[i]
        i += 1
        if not token.startswith("-") or token == "-" or not is_literal(token.split("=", 1)[0]):
            continue
        name, eq, value = token.partition("=")
        option = names.get(name)
        if option is None:
            breaks.append({"kind": "unknown-flag", "command": path, "flag": name, "value": None,
                           "message": "`%s` has no option %s"
                           % (("toolkit " + path).strip(), name),
                           "suggestions": difflib.get_close_matches(name, sorted(names))})
            continue
        values = [value] if eq else []
        if not eq:
            limit = arity_max(option.get("arity"))
            while len(values) < limit and i < len(rest) and not rest[i].startswith("-"):
                values.append(rest[i])
                i += 1
        allowed = option.get("enumValues") or []
        lower = {a.lower() for a in allowed}
        for v in values:
            # A synopsis offers `json|yaml`; a split option takes `A,B`.
            alternatives = re.split(r"[|,]", v)
            if not allowed or not all(is_literal(a) for a in alternatives):
                continue
            for alt in alternatives:
                if alt.lower() not in lower:
                    breaks.append({"kind": "unknown-enum-value", "command": path, "flag": name,
                                   "value": alt,
                                   "message": "%s %r is not one of: %s"
                                   % (name, alt, ", ".join(allowed)),
                                   "suggestions": difflib.get_close_matches(alt, allowed)})
    return breaks


def plugin_ranges(root):
    out = {}
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name, "toolkit.json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                out[name] = json.load(f).get("version", "*")
    return out


def run(args):
    root = os.path.abspath(args.root)
    ranges = plugin_ranges(root)
    if args.plugin:
        unknown = sorted(set(args.plugin) - set(ranges))
        if unknown:
            raise Stop(EXIT_USAGE, "no toolkit.json in: %s" % ", ".join(unknown))
        ranges = {p: r for p, r in ranges.items() if p in args.plugin}
    spec = args.surface
    if spec == "latest":
        spec = fetch(REPO_URL + "/latest").strip()
        outside = sorted(p for p, r in ranges.items()
                         if parse_version(spec) is None or not satisfies(parse_version(spec), r)[0])
        if outside:
            raise Stop(EXIT_USAGE, "the latest toolkit release, %s, is outside the toolkit.json "
                       "range of: %s. Pass --surface <version> for the newest release inside "
                       "their ranges." % (spec, ", ".join(outside)))
        print("latest toolkit release: %s" % spec)
    data, source = load_surface(spec)
    surface = Surface(data)
    version = parse_version(surface.version)

    breaks, skipped, checked, uses = {}, [], [], 0
    for plugin, spec_range in ranges.items():
        if version is not None and not satisfies(version, spec_range)[0]:
            skipped.append({"plugin": plugin, "reason": "%s is outside its range %s"
                            % (surface.version, spec_range)})
            continue
        usage_path = os.path.join(root, plugin, USAGE_FILE)
        try:
            with open(usage_path, encoding="utf-8") as f:
                usage = json.load(f)
        except (OSError, ValueError) as e:
            raise Stop(EXIT_USAGE, "cannot read %s (%s); run .github/scripts/toolkit_usage.py"
                       % (usage_path, e))
        checked.append(plugin)
        for command, entry in sorted(usage.get("commands", {}).items()):
            for use in entry.get("uses", []):
                uses += 1
                for b in check_use(surface, command, use.get("args", [])):
                    key = (plugin, b["kind"], b["command"], b["flag"], b["value"])
                    merged = breaks.setdefault(key, dict(b, plugin=plugin, at=[]))
                    merged["at"].append("%s/%s" % (plugin, use["at"]))

    report = {
        "breaks": [breaks[k] for k in sorted(breaks, key=lambda k: tuple(str(x) for x in k))],
        "checked": {"plugins": checked, "uses": uses},
        "ok": not breaks,
        "reportVersion": REPORT_VERSION,
        "skipped": skipped,
        "surface": {"schemaVersion": data["schemaVersion"], "source": source,
                    "version": surface.version},
    }
    for b in report["breaks"]:
        hint = " (did you mean %s?)" % ", ".join(b["suggestions"]) if b["suggestions"] else ""
        print("BREAK %s %s: %s%s" % (b["plugin"], b["kind"], b["message"], hint))
        for at in b["at"]:
            print("      at %s" % at)
    for s in skipped:
        print("skipped %s: %s" % (s["plugin"], s["reason"]))
    print("%s: %d break(s) in %d use(s) across %d plugin(s), against toolkit %s"
          % ("FAIL" if breaks else "ok", len(breaks), uses, len(checked), surface.version))
    if args.json_report:
        with open(args.json_report, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2, sort_keys=True)
            f.write("\n")
    return EXIT_BREAKS if breaks else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--surface", required=True,
                   help="cli-surface.json path, a release version, or 'latest'")
    p.add_argument("--root", default=".")
    p.add_argument("--plugin", action="append", help="check only this plugin (repeatable)")
    p.add_argument("--json-report", metavar="FILE", help="also write the report as JSON")
    args = p.parse_args(argv)
    try:
        return run(args)
    except Stop as e:
        print("ERROR %s" % e)
        return e.code


if __name__ == "__main__":
    sys.exit(main())

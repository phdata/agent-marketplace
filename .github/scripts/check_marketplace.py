#!/usr/bin/env python3
"""
check_marketplace.py - structural checks across the marketplace that `claude plugin validate`
does not make, because it looks at one plugin at a time.

Usage (from the repo root; Python 3.8+ standard library only):

    python3 .github/scripts/check_marketplace.py [--root DIR]

Checks:
  1. every marketplace entry points at a directory whose .claude-plugin/plugin.json exists and
     carries the same name;
  2. every plugin directory in the repo is listed in the marketplace (no orphans);
  3. every plugin has a MAJOR.MINOR.PATCH version;
  4. every dependency names a plugin in this marketplace, and that plugin's CURRENT version
     satisfies the declared range. A version bump that leaves a dependent's range behind (0.3.x
     -> 0.4.0 under "^0.3") makes the dependent uninstallable, and nothing else catches it before
     users do;
  5. no plugin ships a top-level bin/ directory (claude.ai org marketplaces reject the plugin at
     sync: bin/ joins PATH without appearing on the admin approval surface);
  6. the root README has an install line for every plugin;
  7. every plugin that calls the Toolkit CLI - toolkit-core, and every plugin that depends on it -
     has a toolkit.json beside .claude-plugin/plugin.json, {"version": "<range>"}, declaring
     the toolkit releases it supports (plugin.json has no field for external tools), and the
     range parses and matches at least one version. toolkit-core's toolkit_check.py reads the
     same file to tell users on an unsupported toolkit what to do;
  8. every plugin with a toolkit.json has a toolkit-usage.json that matches what
     .github/scripts/toolkit_usage.py extracts from it now. The contract check
     (check_toolkit_contract.py) reads those files, so a stale one checks calls the plugin no
     longer makes and misses the ones it does.

Ranges, both dependency ranges and toolkit.json ranges, are parsed by
toolkit-core/scripts/toolkit_range.py, the module toolkit_check.py uses on users' machines, so
CI and the plugins agree on what a range means.

Exit codes: 0 all checks pass, 1 at least one failure, 2 usage or unreadable marketplace.
"""

import argparse
import json
import os
import sys

TOOLKIT_CORE = "toolkit-core"
TOOLKIT_JSON = "toolkit.json"

# One range parser for the whole marketplace: the one toolkit-core ships to users.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir,
                                TOOLKIT_CORE, "scripts"))
sys.dont_write_bytecode = True
from toolkit_range import parse_version, range_problem, satisfies  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import toolkit_usage  # noqa: E402


def calls_toolkit(name, manifest):
    """toolkit-core runs the CLI itself, and every plugin that depends on it runs it through it."""
    return name == TOOLKIT_CORE or any(
        (dep or {}).get("name") == TOOLKIT_CORE for dep in manifest.get("dependencies") or [])


def check_toolkit_json(plugin_dir, name, manifest, fail):
    """Check 7. Returns the declared range, or None."""
    path = os.path.join(plugin_dir, TOOLKIT_JSON)
    if not os.path.isfile(path):
        if calls_toolkit(name, manifest):
            fail("%s: calls the Toolkit CLI but has no %s declaring the supported toolkit range"
                 ' (e.g. {"version": ">=0.122.0 <1.0.0"})' % (name, TOOLKIT_JSON))
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        fail("%s: cannot read %s (%s)" % (name, TOOLKIT_JSON, e))
        return None
    spec = data.get("version") if isinstance(data, dict) else None
    if not isinstance(spec, str) or not spec.strip():
        fail('%s: %s needs a "version" range string' % (name, TOOLKIT_JSON))
        return None
    problem = range_problem(spec)
    if problem:
        fail("%s: %s: %s" % (name, TOOLKIT_JSON, problem))
        return None
    return spec


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--root", default=".")
    args = p.parse_args(argv)
    root = os.path.abspath(args.root)
    failures = []

    def fail(msg):
        failures.append(msg)

    market_path = os.path.join(root, ".claude-plugin", "marketplace.json")
    try:
        with open(market_path, encoding="utf-8") as f:
            market = json.load(f)
    except (OSError, ValueError) as e:
        sys.stderr.write("cannot read %s: %s\n" % (market_path, e))
        return 2

    manifests = {}
    listed_dirs = set()
    toolkit_ranges = 0
    for entry in market.get("plugins") or []:
        name, source = entry.get("name"), entry.get("source")
        if not name or not isinstance(source, str):
            fail("marketplace entry without a name or a local source: %r" % entry)
            continue
        plugin_dir = os.path.normpath(os.path.join(root, source))
        listed_dirs.add(plugin_dir)
        manifest_path = os.path.join(plugin_dir, ".claude-plugin", "plugin.json")
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError) as e:
            fail("%s: cannot read %s (%s)" % (name, os.path.relpath(manifest_path, root), e))
            continue
        if manifest.get("name") != name:
            fail("%s: marketplace name differs from plugin.json name %r" % (name, manifest.get("name")))
        if parse_version(manifest.get("version")) is None:
            fail("%s: version %r is not MAJOR.MINOR.PATCH" % (name, manifest.get("version")))
        if os.path.isdir(os.path.join(plugin_dir, "bin")):
            fail("%s: ships a top-level bin/ directory; use scripts/ instead" % name)
        manifests[name] = manifest
        if check_toolkit_json(plugin_dir, name, manifest, fail):
            toolkit_ranges += 1
            usage_path = os.path.join(plugin_dir, toolkit_usage.USAGE_FILE)
            try:
                with open(usage_path, encoding="utf-8", newline="") as f:
                    current = f.read()
            except OSError:
                current = None
            if current != toolkit_usage.render(toolkit_usage.plugin_usage(plugin_dir)):
                fail("%s: %s is stale or missing; run python3 .github/scripts/toolkit_usage.py "
                     "and commit the result" % (name, toolkit_usage.USAGE_FILE))

    for child in sorted(os.listdir(root)):
        plugin_dir = os.path.join(root, child)
        if os.path.isfile(os.path.join(plugin_dir, ".claude-plugin", "plugin.json")) \
                and os.path.normpath(plugin_dir) not in listed_dirs:
            fail("%s: has a plugin.json but is not listed in marketplace.json" % child)

    for name, manifest in sorted(manifests.items()):
        for dep in manifest.get("dependencies") or []:
            dep_name, spec = dep.get("name"), dep.get("version", "*")
            target = manifests.get(dep_name)
            if target is None:
                fail("%s: depends on %r, which is not in this marketplace" % (name, dep_name))
                continue
            version = parse_version(target.get("version"))
            if version is None:
                continue  # already reported above
            ok, problem = satisfies(version, spec)
            if problem:
                fail("%s: dependency %s %r: %s" % (name, dep_name, spec, problem))
            elif not ok:
                fail("%s: requires %s %s, but %s is at %s"
                     % (name, dep_name, spec, dep_name, target.get("version")))

    readme_path = os.path.join(root, "README.md")
    try:
        with open(readme_path, encoding="utf-8") as f:
            readme = f.read()
        for name in sorted(manifests):
            if "/plugin install %s@" % name not in readme:
                fail("%s: no '/plugin install %s@...' line in README.md" % (name, name))
    except OSError as e:
        fail("cannot read README.md: %s" % e)

    deps = sum(len(m.get("dependencies") or []) for m in manifests.values())
    if failures:
        for msg in failures:
            print("FAIL " + msg)
        print("%d problem(s) across %d plugins" % (len(failures), len(manifests)))
        return 1
    print("ok: %d plugins, %d dependency ranges resolve, %d toolkit ranges valid, no orphans, "
          "toolkit usage current, no bin/, README lists all" % (len(manifests), deps, toolkit_ranges))
    return 0


if __name__ == "__main__":
    sys.exit(main())

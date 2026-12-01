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
  6. the root README has an install line for every plugin.

Exit codes: 0 all checks pass, 1 at least one failure, 2 usage or unreadable marketplace.
"""

import argparse
import json
import os
import re
import sys

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
PARTIAL_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?$")


def parse_version(text):
    m = VERSION_RE.match(text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def satisfies(version, spec):
    """npm-style range check for the forms plugin manifests use: ^, ~, >=, exact, *."""
    spec = spec.strip()
    if spec in ("*", "", "x"):
        return True, None
    op = ""
    for candidate in ("^", "~", ">="):
        if spec.startswith(candidate):
            op, spec = candidate, spec[len(candidate):].strip()
            break
    m = PARTIAL_RE.match(spec)
    if not m:
        return False, "unsupported range syntax"
    parts = [int(p) if p is not None else None for p in m.groups()]
    major, minor, patch = parts
    low = (major, minor or 0, patch or 0)
    if op == ">=":
        return version >= low, None
    if op == "^":
        if major > 0:
            high = (major + 1, 0, 0)
        elif minor is not None and minor > 0:
            high = (0, minor + 1, 0)
        elif minor is None:
            high = (1, 0, 0)
        elif patch is not None:
            high = (0, 0, patch + 1)
        else:
            high = (0, 1, 0)
        return low <= version < high, None
    if op == "~":
        high = (major + 1, 0, 0) if minor is None else (major, minor + 1, 0)
        return low <= version < high, None
    # exact, allowing a partial version to mean "any patch/minor"
    if minor is None:
        return version[0] == major, None
    if patch is None:
        return version[:2] == (major, minor), None
    return version == low, None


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
    print("ok: %d plugins, %d dependency ranges resolve, no orphans, no bin/, README lists all"
          % (len(manifests), deps))
    return 0


if __name__ == "__main__":
    sys.exit(main())

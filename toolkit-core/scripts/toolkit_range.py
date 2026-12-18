"""
toolkit_range.py - npm-style version ranges, and reading `toolkit --version`.

One parser for every range in this marketplace: plugin dependency ranges in plugin.json, and the
supported Toolkit CLI range each plugin declares in its toolkit.json ({"version": ">=0.122.0
<1.0.0"}). toolkit_check.py uses it on users' machines; .github/scripts/check_marketplace.py
imports it from here in CI, so the two can never disagree about what a range means.

Supported range forms (the subset of npm syntax the manifests use):

    *  x  (empty)       any version
    1.2.3  1.2  1       exact; a partial version means any minor/patch below it
    ^1.2.3  ~1.2        caret and tilde, with npm's 0.x rules
    >=1.2  >1.2  <=1.2  <1.2  =1.2.3
    >=0.122.0 <1.0.0    comparators separated by spaces must ALL hold

`||` alternatives and hyphen ranges are rejected as unsupported rather than misread.

Python 3.8+ standard library only.
"""

import re

VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
PARTIAL_RE = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?$")
COMPARATOR_RE = re.compile(r"^(\^|~|>=|<=|>|<|=)?\s*(.*)$")
# A release prints a plain version; a local or dev build prints the short git hash of its commit.
RELEASE_IN_TEXT = re.compile(r"(?<![\d.])(\d+)\.(\d+)\.(\d+)(?![\d.])")
DEV_HASH = re.compile(r"^[0-9a-f]{7,40}$")


def parse_version(text):
    """(major, minor, patch) for a strict MAJOR.MINOR.PATCH string, else None."""
    m = VERSION_RE.match((text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def format_version(version):
    return ".".join(str(part) for part in version)


def _comparator(token):
    """A list of (op, bound) pairs equivalent to one comparator, or raise ValueError."""
    op, rest = COMPARATOR_RE.match(token).groups()
    op = op or ""
    if rest in ("*", "x", "X") and op == "":
        return []
    m = PARTIAL_RE.match(rest.strip())
    if not m:
        raise ValueError("unsupported range syntax %r" % token)
    major, minor, patch = (int(p) if p is not None else None for p in m.groups())
    low = (major, minor or 0, patch or 0)

    if op in (">=", "<"):
        return [(op, low)]
    if op == ">":
        # >1.2 means >=1.3.0; >1.2.3 means >1.2.3.
        if patch is not None:
            return [(">", low)]
        return [(">=", (major + 1, 0, 0) if minor is None else (major, minor + 1, 0))]
    if op == "<=":
        if patch is not None:
            return [("<=", low)]
        return [("<", (major + 1, 0, 0) if minor is None else (major, minor + 1, 0))]
    if op == "^":
        if major > 0:
            high = (major + 1, 0, 0)
        elif minor is None:
            high = (1, 0, 0)
        elif minor > 0:
            high = (0, minor + 1, 0)
        elif patch is not None:
            high = (0, 0, patch + 1)
        else:
            high = (0, 1, 0)
        return [(">=", low), ("<", high)]
    if op == "~":
        high = (major + 1, 0, 0) if minor is None else (major, minor + 1, 0)
        return [(">=", low), ("<", high)]
    # exact (with or without "="); a partial version means any minor/patch below it
    if minor is None:
        return [(">=", low), ("<", (major + 1, 0, 0))]
    if patch is None:
        return [(">=", low), ("<", (major, minor + 1, 0))]
    return [(">=", low), ("<=", low)]


def parse_range(spec):
    """The comparator list a range means, or raise ValueError when it is not supported syntax."""
    if not isinstance(spec, str):
        raise ValueError("range must be a string, not %r" % (spec,))
    spec = spec.strip()
    if "||" in spec or re.search(r"\s-\s", spec):
        raise ValueError("unsupported range syntax %r ('||' and hyphen ranges are not supported)"
                         % spec)
    # Let an operator stand apart from its version (">= 0.122"), as npm does.
    tokens = re.sub(r"(\^|~|>=|<=|>|<|=)\s+", r"\1", spec).split()
    comparators = []
    for token in tokens:
        comparators.extend(_comparator(token))
    return comparators


def range_problem(spec):
    """None when the range is valid, otherwise why not. Also rejects ranges nothing satisfies."""
    try:
        comparators = parse_range(spec)
    except ValueError as e:
        return str(e)
    lows = [b for op, b in comparators if op in (">=", ">")]
    highs = [b for op, b in comparators if op in ("<", "<=")]
    if lows and highs:
        low, high = max(lows), min(highs)
        strict = any(op == ">" and b == low for op, b in comparators) \
            or any(op == "<" and b == high for op, b in comparators)
        if low > high or (low == high and strict):
            return "range %r matches no version" % spec
    return None


def satisfies(version, spec):
    """(ok, problem): whether version (a tuple) is in range spec; problem set on bad syntax."""
    try:
        comparators = parse_range(spec)
    except ValueError as e:
        return False, str(e)
    tests = {
        ">=": lambda b: version >= b,
        ">": lambda b: version > b,
        "<": lambda b: version < b,
        "<=": lambda b: version <= b,
    }
    return all(tests[op](bound) for op, bound in comparators), None


def lower_bound(spec):
    """The lowest version the range admits, as a string, or None when it has no lower bound."""
    lows = [b for op, b in parse_range(spec) if op in (">=", ">")]
    return format_version(max(lows)) if lows else None


def read_toolkit_version(output):
    """Classify `toolkit --version` output.

    Returns ("release", (major, minor, patch)) for a released build, ("dev", hash) for a local or
    unreleased build, which prints the short git hash of its commit instead of a version, and
    ("unknown", first line) for anything else.
    """
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    first = lines[0] if lines else ""
    if DEV_HASH.match(first):
        return "dev", first
    for line in lines:
        m = RELEASE_IN_TEXT.search(line)
        if m:
            return "release", tuple(int(x) for x in m.groups())
    return "unknown", first

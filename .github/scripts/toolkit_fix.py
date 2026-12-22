#!/usr/bin/env python3
"""
toolkit_fix.py - the deterministic half of the fix-PR loop (.github/workflows/toolkit-fix.yml).
The agent proposes a plugin change; everything that decides whether that change may become a
pull request is here, so it is enforced by the workflow and not by the prompt.

    findings REPORT --out FILE [--tier2-report FILE]
                                      run-toolkit-checks --json-report (and run-tier2-evals
                                      --json-report: its regressions) -> fingerprinted findings
    plan FINDINGS --repo OWNER/NAME   per finding: fix, comment (open PR), issue (attempts
                                      used up) or skip (ran today / already tracked); uses `gh`
    bundle FINDINGS --fingerprint FP --toolkit-dir DIR --out DIR
                                      the agent's input: finding, file lines, output, --help
    guard [--base REF [--head REF] | --hook] [--release X.Y.Z] [--raise-minimum]
                                      path and toolkit.json rules for a change (default: the
                                      working tree), or a Claude Code PreToolUse hook that
                                      applies the path rules to every edit in the session
    render issue|repeat|slack|verify  text for an issue, a repeat comment, a Slack payload or a
                                      verify comment (public fields only, except slack)

A fingerprint is tkfix-<12 hex> of tier, plugin, command, step or eval case, and kind; it goes in every
PR, comment and issue the loop writes, and is what `plan` searches for. Python 3.9+ stdlib.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "toolkit-core" / "scripts"))
import toolkit_range  # noqa: E402

MAX_ATTEMPTS = 2
MAX_FIXES = 3
SURFACE_URL = "https://repo.phdata.io/toolkit-cli/%s/cli-surface.json"
# Never changed by a fix PR, wherever they sit.
FORBIDDEN = [re.compile(p) for p in (r"^\.github/", r"(^|/)CODEOWNERS$", r"(^|/)[^/]*allowlist[^/]*$",
                                     r"(^|/)\.claude/", r"(^|/)\.claude-plugin/marketplace\.json$")]
# Fixed by editing .github/scripts/toolkit_smoke.py, which a fix PR may not touch.
NOT_AGENT_FIXABLE = {"stale-flow"}


def redact(text):
    """The toolkit auth token, wherever it would be written out."""
    token = os.environ.get("TOOLKIT_AUTH_TOKEN", "")
    return text.replace(token, "***") if len(token) >= 8 and text else text


def fingerprint(tier, plugin, key, kind):
    raw = "|".join(str(p) for p in (tier, plugin, key, kind))
    return "tkfix-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def findings_from_report(report):
    version = (report.get("toolkit") or {}).get("version")
    out = []
    for b in ((report.get("tier0") or {}).get("report") or {}).get("breaks") or []:
        key = b.get("command", "")
        if b.get("flag"):
            key += " " + b["flag"]
        if b.get("value") is not None:
            key += "=" + str(b["value"])
        out.append({"tier": 0, "plugin": b["plugin"], "key": key, "kind": b["kind"],
                    "message": b.get("message", ""), "at": b.get("at") or [],
                    "suggestions": b.get("suggestions") or [], "output": ""})
    for b in (report.get("tier1") or {}).get("breaks") or []:
        out.append({"tier": 1, "plugin": b["plugin"], "key": b["step"], "kind": b["kind"],
                    "message": b.get("message", ""), "at": b.get("at") or [], "suggestions": [],
                    "output": b.get("output", "")})
    # Tier 2 (run-tier2-evals): only a case that passed on the previous release counts.
    for r in (report.get("tier2") or {}).get("regressions") or []:
        out.append({"tier": 2, "plugin": r["plugin"], "key": r["case"], "kind": r["kind"],
                    "message": r.get("message", ""), "at": r.get("at") or [], "suggestions": [],
                    "output": ""})
    for f in out:
        f["fingerprint"] = fingerprint(f["tier"], f["plugin"], f["key"], f["kind"])
        f["toolkitVersion"] = version
        f["message"], f["output"] = redact(f["message"]), redact(f["output"])
    unique = {}
    for f in out:
        unique.setdefault(f["fingerprint"], f)
    return list(unique.values())


def gh_json(args):
    done = subprocess.run(["gh"] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        raise SystemExit("gh %s failed: %s" % (" ".join(args), done.stderr.decode("utf-8", "replace")))
    return json.loads(done.stdout.decode("utf-8") or "[]")


def plan_finding(finding, repo, today, gh=gh_json):
    """{action, reason, pr?, issue?} for one finding."""
    fp = finding["fingerprint"]
    if finding["kind"] in NOT_AGENT_FIXABLE:
        return {"action": "skip", "reason": "%s is fixed in .github/, which a fix PR may not touch"
                % finding["kind"]}
    if gh(["cache", "list", "--repo", repo, "--key", "toolkit-fix-%s-%s" % (fp, today),
           "--json", "key"]):
        return {"action": "skip", "reason": "already handled today"}
    search = "%s in:body" % fp
    prs = gh(["pr", "list", "--repo", repo, "--state", "all", "--search", search,
              "--json", "number,state,url"])
    open_prs = [p for p in prs if p["state"] == "OPEN"]
    if open_prs:
        return {"action": "comment", "reason": "open fix PR", "pr": open_prs[0]["number"]}
    attempts = len([p for p in prs if p["state"] == "CLOSED"])
    if attempts >= MAX_ATTEMPTS:
        issues = gh(["issue", "list", "--repo", repo, "--state", "open", "--search", search,
                     "--json", "number"])
        if issues:
            return {"action": "skip", "reason": "tracked in issue #%d" % issues[0]["number"]}
        return {"action": "issue", "reason": "%d fix PRs closed unmerged" % attempts}
    return {"action": "fix", "reason": "attempt %d of %d" % (attempts + 1, MAX_ATTEMPTS)}


def make_plan(findings, repo, today, gh=gh_json, max_fixes=MAX_FIXES):
    plan = []
    for f in findings:
        step = dict(plan_finding(f, repo, today, gh), fingerprint=f["fingerprint"], plugin=f["plugin"])
        if step["action"] == "fix" and sum(p["action"] == "fix" for p in plan) >= max_fixes:
            step.update(action="skip", reason="over the %d-fix limit for one run; next run" % max_fixes)
        plan.append(step)
    return plan


def help_words(finding):
    """The toolkit command a finding is about, as words for `toolkit <words> --help`."""
    if finding.get("tier") == 2:  # an eval case, not a command
        return []
    words = []
    for word in re.sub(r"^toolkit\s+", "", finding["key"].strip()).split():
        if not re.match(r"^[a-z][a-z0-9-]*$", word):
            break
        words.append(word)
    return words[:3]


def source_lines(at, root, context=3):
    path, _, line = at.partition(":")
    try:
        lines = (root / path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return "(%s: not found)" % path
    n = int(line) if line.isdigit() else 1
    lo, hi = max(1, n - context), min(len(lines), n + context)
    return "\n".join("%s%4d  %s" % (">" if i == n else " ", i, lines[i - 1]) for i in range(lo, hi + 1))


def fetch_surface(version, toolkit_dir):
    local = Path(toolkit_dir) / "cli-surface.json" if toolkit_dir else None
    if local and local.is_file():
        return local.read_text(encoding="utf-8")
    if not version or not re.match(r"^\d+\.\d+\.\d+$", version):
        return None
    try:
        with urllib.request.urlopen(SURFACE_URL % version, timeout=60) as r:
            return r.read().decode("utf-8")
    except (urllib.error.URLError, OSError):
        return None


def run_help(toolkit, words):
    env = {k: v for k, v in os.environ.items() if k != "TOOLKIT_AUTH_TOKEN"}  # --help needs none
    try:
        done = subprocess.run([str(toolkit)] + words + ["--help"], env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        text = done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        text = str(e)
    return redact("\n".join(text.splitlines()[:200]))


def make_bundle(finding, toolkit_dir, out, root=REPO):
    out.mkdir(parents=True, exist_ok=True)
    plugin, version = finding["plugin"], finding["toolkitVersion"]
    try:
        rng = json.loads((root / plugin / "toolkit.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        rng = None
    toolkit = Path(toolkit_dir) / "bin" / "toolkit"
    words = help_words(finding)
    parts = ["# Toolkit break %s" % finding["fingerprint"], "",
             "- toolkit release: %s" % version, "- tier: %s" % finding["tier"],
             "- plugin: %s (toolkit.json range: %s)" % (plugin, rng),
             "- command or step: `%s`" % finding["key"], "- kind: %s" % finding["kind"],
             "- message: %s" % finding["message"]]
    if finding["suggestions"]:
        parts.append("- the release's closest names: %s" % ", ".join(finding["suggestions"]))
    parts += ["", "## Where the plugin relies on it", ""]
    for at in finding["at"]:
        parts += ["%s" % at, "```", source_lines(at, root), "```", ""]
    if finding["tier"] == 2 and finding["at"]:  # the whole case: its prompt and graders
        case_yaml = finding["at"][0].partition(":")[0]
        try:
            text = (root / case_yaml).read_text(encoding="utf-8")
        except OSError:
            text = "(not found)"
        parts += ["## The eval case (%s)" % case_yaml, "", "```yaml", text.rstrip(), "```", ""]
    if finding["output"]:
        parts += ["## Output of the failing step (last lines)", "", "```", finding["output"], "```", ""]
    if words:
        parts += ["## `toolkit %s --help` (%s)" % (" ".join(words), version), "", "```",
                  run_help(toolkit, words), "```", ""]
    for name, ver in (("new", version), ("old", toolkit_range.lower_bound(rng) if rng else None)):
        text = fetch_surface(ver, toolkit_dir if name == "new" else None)
        if text:
            (out / ("cli-surface-%s.json" % name)).write_text(text, encoding="utf-8")
            parts.append("- CLI surface of %s (%s): .toolkit-fix/cli-surface-%s.json" % (ver, name, name))
        else:
            parts.append("- CLI surface of %s (%s): not published" % (ver, name))
    (out / "finding.md").write_text("\n".join(parts) + "\n", encoding="utf-8")
    (out / "finding.json").write_text(json.dumps(finding, indent=2) + "\n", encoding="utf-8")
    return out / "finding.md"


def plugin_dirs(root=REPO):
    data = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    return {re.sub(r"^\./", "", p["source"]).rstrip("/") for p in data["plugins"]}


def path_problems(paths, plugins):
    problems = []
    for p in paths:
        p = re.sub(r"^(\./)+", "", p.replace("\\", "/"))
        if p.startswith("../") or p.startswith("/") or "/../" in p:
            problems.append("%s: outside the repository" % p)
        elif any(rx.search(p) for rx in FORBIDDEN):
            problems.append("%s: a fix PR may not change .github/, CODEOWNERS, allowlists, "
                            "Claude settings or the marketplace manifest" % p)
        elif p.split("/", 1)[0] not in plugins or "/" not in p:
            problems.append("%s: only files inside a plugin directory may change" % p)
    return problems


def range_problems(plugins_changed, release, raise_minimum, root=REPO):
    """Every touched toolkit.json range must admit the release the fix was made against; a fix
    that needs that release must have raised the minimum to it."""
    problems = []
    for plugin in sorted(plugins_changed):
        path = root / plugin / "toolkit.json"
        if not path.is_file():
            continue
        spec = json.loads(path.read_text(encoding="utf-8")).get("version", "")
        ok, err = toolkit_range.satisfies(toolkit_range.parse_version(release), spec)
        if err or not ok:
            problems.append("%s/toolkit.json: range %r does not admit %s%s" % (plugin, spec, release,
                            " (%s)" % err if err else ""))
        low = toolkit_range.lower_bound(spec)
        if raise_minimum and (not low or toolkit_range.parse_version(low) < toolkit_range.parse_version(release)):
            problems.append("%s/toolkit.json: the fix needs %s, so the range's minimum must be %s "
                            "(it is %s)" % (plugin, release, release, low))
    return problems


def git_lines(args, root=REPO):
    done = subprocess.run(["git"] + args, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        raise SystemExit("git %s: %s" % (" ".join(args), done.stderr.decode("utf-8", "replace")))
    return [l for l in done.stdout.decode("utf-8").splitlines() if l]


def changed_paths(base=None, head=None, root=REPO):
    """Files a change touches: base...head, or the working tree (untracked files included)."""
    if base:
        return git_lines(["diff", "--name-only", "--no-renames", "%s...%s" % (base, head or "HEAD")], root)
    lines = git_lines(["status", "--porcelain", "--untracked-files=all", "--no-renames"], root)
    return sorted({l[3:].strip('"') for l in lines})


def guard_change(paths, release=None, raise_minimum=False, root=REPO):
    plugins = plugin_dirs(root)
    problems = path_problems(paths, plugins)
    if release:
        changed = {p.split("/", 1)[0] for p in paths if p.split("/", 1)[0] in plugins}
        problems += range_problems(changed, release, raise_minimum, root)
    if not paths:
        problems.append("the change is empty")
    return problems


def hook_decision(event, root=REPO):
    """None to let an edit through, else why it is blocked (PreToolUse; exit 2 blocks)."""
    args = event.get("tool_input") or {}
    target = args.get("file_path") or args.get("notebook_path")
    if not target:
        return None
    try:
        rel = Path(os.path.realpath(target)).relative_to(os.path.realpath(str(root))).as_posix()
    except ValueError:
        return "%s is outside the repository" % target
    problems = path_problems([rel], plugin_dirs(root))
    return problems[0] if problems else None


def render(kind, finding, run_url, extra=""):
    fp = finding["fingerprint"]
    head = ("Toolkit %s, tier %s, plugin `%s`: %s `%s`" %
            (finding["toolkitVersion"], finding["tier"], finding["plugin"], finding["kind"], finding["key"]))
    at = "\n".join("- `%s`" % a for a in finding["at"])
    if kind == "issue":
        return {"title": "Toolkit %s breaks %s (%s)" % (finding["toolkitVersion"], finding["plugin"], fp),
                "body": "%s\n\n%s\n\nThe fix loop made %d attempts and none was merged; this needs a "
                        "person. Run: %s\n\ntoolkit-fix-fingerprint: %s\n" % (head, at, MAX_ATTEMPTS, run_url, fp)}
    if kind == "repeat":
        return {"body": "Still failing on toolkit %s: %s\n\ntoolkit-fix-fingerprint: %s\n"
                        % (finding["toolkitVersion"], run_url, fp)}
    if kind == "verify":
        return {"body": "Fix-loop check on toolkit %s: %s\n\n%s\n\ntoolkit-fix-fingerprint: %s\n"
                        % (finding["toolkitVersion"], extra, run_url, fp)}
    if kind == "slack":  # private channel only: may carry the agent's evidence
        return {"text": "Possible toolkit bug (%s)\n%s\n%s\nRun: %s\n\n%s" % (fp, head, finding["message"],
                                                                         run_url, redact(extra))}
    raise SystemExit("unknown render kind %s" % kind)


def load_finding(path, fp):
    for f in json.loads(Path(path).read_text(encoding="utf-8"))["findings"]:
        if f["fingerprint"] == fp:
            return f
    raise SystemExit("no finding %s in %s" % (fp, path))


def main(argv=None):
    p = argparse.ArgumentParser(prog="toolkit_fix.py", description=__doc__.split("\n\n")[1])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("findings"); s.add_argument("report"); s.add_argument("--out", required=True)
    s.add_argument("--tier2-report")
    s = sub.add_parser("plan"); s.add_argument("findings"); s.add_argument("--repo", required=True)
    s.add_argument("--out", required=True); s.add_argument("--today")
    s.add_argument("--github-output")
    s = sub.add_parser("bundle"); s.add_argument("findings"); s.add_argument("--fingerprint", required=True)
    s.add_argument("--toolkit-dir", required=True); s.add_argument("--out", required=True)
    s = sub.add_parser("guard"); s.add_argument("--base"); s.add_argument("--head")
    s.add_argument("--hook", action="store_true"); s.add_argument("--release")
    s.add_argument("--raise-minimum", action="store_true")
    s = sub.add_parser("render"); s.add_argument("kind", choices=["issue", "repeat", "slack", "verify"])
    s.add_argument("findings"); s.add_argument("--fingerprint", required=True)
    s.add_argument("--run-url", default=""); s.add_argument("--extra-file")
    args = p.parse_args(argv)

    if args.cmd == "findings":
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        if args.tier2_report and Path(args.tier2_report).is_file():
            report["tier2"] = json.loads(Path(args.tier2_report).read_text(encoding="utf-8")).get("tier2")
        found = findings_from_report(report)
        Path(args.out).write_text(json.dumps({"findings": found}, indent=2) + "\n", encoding="utf-8")
        for f in found:
            print("%s tier%s %s [%s] %s" % (f["fingerprint"], f["tier"], f["plugin"], f["kind"], f["key"]))
        return 0
    if args.cmd == "plan":
        found = json.loads(Path(args.findings).read_text(encoding="utf-8"))["findings"]
        today = args.today or datetime.date.today().isoformat()
        plan = make_plan(found, args.repo, today)
        Path(args.out).write_text(json.dumps({"date": today, "plan": plan}, indent=2) + "\n", encoding="utf-8")
        for step in plan:
            print("%s %s: %s (%s)" % (step["fingerprint"], step["plugin"], step["action"], step["reason"]))
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as f:
                f.write("fix=%s\n" % json.dumps([s for s in plan if s["action"] == "fix"]))
                f.write("notify=%s\n" % json.dumps([s for s in plan if s["action"] in ("comment", "issue")]))
                f.write("date=%s\n" % today)
        return 0
    if args.cmd == "bundle":
        print(make_bundle(load_finding(args.findings, args.fingerprint), args.toolkit_dir, Path(args.out)))
        return 0
    if args.cmd == "guard":
        if args.hook:
            reason = hook_decision(json.load(sys.stdin))
            if reason:
                sys.stderr.write("Blocked by the fix-loop guard: %s\n" % reason)
                return 2
            return 0
        paths = changed_paths(args.base, args.head)
        problems = guard_change(paths, args.release, args.raise_minimum)
        print("changed: %s" % (", ".join(paths) or "nothing"))
        for problem in problems:
            print("GUARD %s" % problem)
        return 1 if problems else 0
    if args.cmd == "render":
        extra = Path(args.extra_file).read_text(encoding="utf-8") if args.extra_file else ""
        print(json.dumps(render(args.kind, load_finding(args.findings, args.fingerprint), args.run_url, extra)))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())

"""
Unit tests for .github/scripts/toolkit_fix.py: fingerprints, the dedupe plan (with `gh` mocked)
and the path guard. Standard library only:

    python3 -m unittest discover -s .github/tests
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolkit_fix as tf  # noqa: E402

REPORT = {
    "reportVersion": 1, "ok": False, "toolkit": {"dir": "/t", "version": "0.123.0"},
    "tier0": {"status": "breaks", "report": {"breaks": [
        {"plugin": "toolkit-datagen", "kind": "unknown-flag", "command": "datagen scan",
         "flag": "--filter", "value": None, "at": ["toolkit-datagen/skills/scan/SKILL.md:12"],
         "suggestions": ["--filters"], "message": "unknown option --filter"}]}},
    "tier1": {"status": "breaks", "flows": [], "skipped": [], "breaks": [
        {"tier": 1, "plugin": "sql-migration-assessment", "kind": "toolkit-failed",
         "step": "ds lineage --offline", "message": "exited 1",
         "at": ["sql-migration-assessment/skills/lineage/SKILL.md:40"],
         "output": "Error: token sekrit-token-123 rejected"},
        {"tier": 1, "plugin": "sql-migration-assessment", "kind": "toolkit-failed",
         "step": "ds lineage --offline", "message": "exited 1", "at": [], "output": ""}]},
}


class Fingerprints(unittest.TestCase):
    def test_stable_and_ignores_message_and_lines(self):
        a = tf.findings_from_report(REPORT)
        moved = json.loads(json.dumps(REPORT))
        moved["tier1"]["breaks"][0]["at"] = ["sql-migration-assessment/skills/lineage/SKILL.md:99"]
        moved["tier1"]["breaks"][0]["message"] = "exited 2"
        b = tf.findings_from_report(moved)
        self.assertEqual([f["fingerprint"] for f in a], [f["fingerprint"] for f in b])

    def test_shape_and_dedupe(self):
        found = tf.findings_from_report(REPORT)
        self.assertEqual(len(found), 2)  # the repeated tier 1 break collapses
        t0, t1 = found
        self.assertEqual((t0["tier"], t0["key"], t0["kind"]), (0, "datagen scan --filter", "unknown-flag"))
        self.assertEqual(t1["key"], "ds lineage --offline")
        self.assertRegex(t0["fingerprint"], r"^tkfix-[0-9a-f]{12}$")
        self.assertEqual(t0["toolkitVersion"], "0.123.0")

    def test_each_part_changes_it(self):
        base = tf.fingerprint(1, "p", "ds scan", "toolkit-failed")
        for other in ((0, "p", "ds scan", "toolkit-failed"), (1, "q", "ds scan", "toolkit-failed"),
                      (1, "p", "ds list", "toolkit-failed"), (1, "p", "ds scan", "output-mismatch")):
            self.assertNotEqual(base, tf.fingerprint(*other))

    def test_token_is_masked(self):
        with mock.patch.dict(os.environ, {"TOOLKIT_AUTH_TOKEN": "sekrit-token-123"}):
            found = tf.findings_from_report(REPORT)
        self.assertNotIn("sekrit", json.dumps(found))
        self.assertIn("***", found[1]["output"])

    def test_runner_masks_token_in_output(self):
        import toolkit_smoke
        with mock.patch.dict(os.environ, {"TOOLKIT_AUTH_TOKEN": "sekrit-token-123"}):
            self.assertEqual(toolkit_smoke.tail("a\nkey=sekrit-token-123"), "a\nkey=***")

    def test_tier2_regressions_are_findings(self):
        tier2 = {"tier2": {"status": "regressed", "cases": [], "regressions": [
            {"plugin": "toolkit-datagen", "case": "tier2-csv-from-existing-spec",
             "kind": "case-regressed", "previousVersion": "0.122.1", "score": 0.6,
             "at": ["toolkit-datagen/evals/tier2-csv-from-existing-spec/case.yaml:1"],
             "message": "tier 2 case passed on 0.122.1 and fails on 0.123.0 (customer-rows)"}]}}
        found = tf.findings_from_report(dict(REPORT, **tier2))
        t2 = [f for f in found if f["tier"] == 2]
        self.assertEqual(len(t2), 1)
        self.assertEqual((t2[0]["plugin"], t2[0]["key"], t2[0]["kind"]),
                         ("toolkit-datagen", "tier2-csv-from-existing-spec", "case-regressed"))
        self.assertEqual(t2[0]["toolkitVersion"], "0.123.0")
        self.assertEqual(tf.help_words(t2[0]), [])  # a case name is not a toolkit command
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "t1.json").write_text(json.dumps(REPORT))
            (Path(d) / "t2.json").write_text(json.dumps(tier2))
            with mock.patch("sys.stdout"):
                tf.main(["findings", str(Path(d) / "t1.json"), "--tier2-report", str(Path(d) / "t2.json"),
                         "--out", str(Path(d) / "f.json")])
            tiers = [f["tier"] for f in json.loads((Path(d) / "f.json").read_text())["findings"]]
        self.assertEqual(sorted(tiers), [0, 1, 2])

    def test_help_words(self):
        self.assertEqual(tf.help_words({"key": "ds lineage --offline"}), ["ds", "lineage"])
        self.assertEqual(tf.help_words({"key": "toolkit init"}), ["init"])
        self.assertEqual(tf.help_words({"key": "plan.py summary"}), [])


class FakeGh:
    """Answers `gh` calls from canned data and records them."""

    def __init__(self, caches=(), prs=(), issues=()):
        self.caches, self.prs, self.issues, self.calls = list(caches), list(prs), list(issues), []

    def __call__(self, args):
        self.calls.append(args)
        if args[:2] == ["cache", "list"]:
            key = args[args.index("--key") + 1]
            return [{"key": k} for k in self.caches if k.startswith(key)]
        if args[:2] == ["pr", "list"]:
            return self.prs
        if args[:2] == ["issue", "list"]:
            return self.issues
        raise AssertionError(args)


class Plan(unittest.TestCase):
    F = {"fingerprint": "tkfix-aaaaaaaaaaaa", "plugin": "p", "kind": "toolkit-failed"}

    def plan(self, gh, finding=None):
        return tf.plan_finding(finding or self.F, "o/r", "2026-12-21", gh)

    def test_new_finding_is_fixed(self):
        gh = FakeGh()
        self.assertEqual(self.plan(gh)["action"], "fix")
        pr_search = [c for c in gh.calls if c[:2] == ["pr", "list"]][0]
        self.assertIn("tkfix-aaaaaaaaaaaa in:body", pr_search)
        self.assertIn("all", pr_search)

    def test_once_a_day(self):
        gh = FakeGh(caches=["toolkit-fix-tkfix-aaaaaaaaaaaa-2026-12-21"])
        self.assertEqual(self.plan(gh)["action"], "skip")
        self.assertEqual(len(gh.calls), 1)
        self.assertEqual(self.plan(FakeGh(caches=["toolkit-fix-tkfix-aaaaaaaaaaaa-2026-12-20"]))["action"], "fix")

    def test_repeat_comments_on_open_pr(self):
        step = self.plan(FakeGh(prs=[{"number": 7, "state": "CLOSED"}, {"number": 9, "state": "OPEN"}]))
        self.assertEqual((step["action"], step["pr"]), ("comment", 9))

    def test_second_attempt_then_issue(self):
        self.assertEqual(self.plan(FakeGh(prs=[{"number": 7, "state": "CLOSED"}]))["action"], "fix")
        closed = [{"number": n, "state": "CLOSED"} for n in (7, 8)]
        self.assertEqual(self.plan(FakeGh(prs=closed))["action"], "issue")
        self.assertEqual(self.plan(FakeGh(prs=closed, issues=[{"number": 3}]))["action"], "skip")

    def test_merged_pr_is_not_an_attempt(self):
        prs = [{"number": 7, "state": "MERGED"}, {"number": 8, "state": "CLOSED"}]
        self.assertEqual(self.plan(FakeGh(prs=prs))["action"], "fix")

    def test_stale_flow_is_not_for_the_agent(self):
        gh = FakeGh()
        self.assertEqual(self.plan(gh, dict(self.F, kind="stale-flow"))["action"], "skip")
        self.assertEqual(gh.calls, [])

    def test_fix_limit_per_run(self):
        found = [dict(self.F, fingerprint="tkfix-%012d" % i) for i in range(5)]
        actions = [s["action"] for s in tf.make_plan(found, "o/r", "d", FakeGh(), max_fixes=3)]
        self.assertEqual(actions, ["fix"] * 3 + ["skip"] * 2)


class Guard(unittest.TestCase):
    PLUGINS = {"toolkit-core", "toolkit-datagen"}

    def test_paths(self):
        ok = ["toolkit-core/skills/connect/SKILL.md", "./toolkit-datagen/toolkit.json",
              "toolkit-core/.claude-plugin/plugin.json"]
        self.assertEqual(tf.path_problems(ok, self.PLUGINS), [])
        for bad in (".github/scripts/check_toolkit_contract.py", ".github/workflows/x.yml",
                    "CODEOWNERS", "toolkit-core/CODEOWNERS", "toolkit-core/usage-allowlist.json",
                    ".claude-plugin/marketplace.json", "toolkit-core/.claude/settings.json",
                    "README.md", "other-dir/x.md", "../escape/x", "toolkit-core/../.github/x",
                    "toolkit-core"):
            self.assertEqual(len(tf.path_problems([bad], self.PLUGINS)), 1, bad)

    def test_real_plugin_list(self):
        self.assertIn("toolkit-core", tf.plugin_dirs())


def _remove_tree(path):
    """shutil.rmtree that also removes read-only files: git writes its objects read-only, and
    on Windows rmtree cannot delete those."""
    def retry(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


class GuardRepo(unittest.TestCase):
    """changed_paths, ranges and the hook on a scratch git repository."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(_remove_tree, str(self.root))
        (self.root / ".claude-plugin").mkdir()
        (self.root / ".claude-plugin" / "marketplace.json").write_text(
            json.dumps({"plugins": [{"name": "p", "source": "./p"}]}), encoding="utf-8")
        (self.root / "p").mkdir()
        (self.root / "p" / "toolkit.json").write_text('{"version": ">=0.122.0 <1.0.0"}', encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")

    def git(self, *args):
        subprocess.run(["git"] + list(args), cwd=str(self.root), check=True)

    def test_worktree_and_ranges(self):
        (self.root / "p" / "SKILL.md").write_text("x", encoding="utf-8")
        (self.root / ".github").mkdir()
        (self.root / ".github" / "x").write_text("x", encoding="utf-8")
        paths = tf.changed_paths(root=self.root)
        self.assertEqual(paths, [".github/x", "p/SKILL.md"])
        problems = tf.guard_change(paths, "0.123.0", root=self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn(".github/x", problems[0])
        # A fix that needs 0.123.0 must raise the minimum.
        raised = tf.guard_change(["p/SKILL.md"], "0.123.0", raise_minimum=True, root=self.root)
        self.assertIn("minimum", raised[0])
        (self.root / "p" / "toolkit.json").write_text('{"version": ">=0.123.0 <1.0.0"}', encoding="utf-8")
        self.assertEqual(tf.guard_change(["p/toolkit.json"], "0.123.0", True, root=self.root), [])
        # The range must still admit the release the fix was made against.
        (self.root / "p" / "toolkit.json").write_text('{"version": ">=0.124.0"}', encoding="utf-8")
        self.assertIn("does not admit", tf.guard_change(["p/toolkit.json"], "0.123.0", root=self.root)[0])
        self.assertEqual(tf.guard_change([], None, root=self.root), ["the change is empty"])

    def test_hook(self):
        def decide(tool, path):
            return tf.hook_decision({"tool_name": tool, "tool_input": {"file_path": path}}, self.root)
        self.assertIsNone(decide("Edit", str(self.root / "p" / "SKILL.md")))
        self.assertIsNotNone(decide("Write", str(self.root / ".github" / "workflows" / "x.yml")))
        self.assertIsNotNone(decide("Edit", str(self.root / "p" / ".." / ".github" / "x")))
        self.assertIsNotNone(decide("Edit", "/etc/passwd"))
        self.assertIsNone(tf.hook_decision({"tool_name": "Read", "tool_input": {}}, self.root))


class Render(unittest.TestCase):
    def test_public_texts_carry_no_output(self):
        finding = tf.findings_from_report(REPORT)[1]
        for kind in ("issue", "repeat", "verify"):
            text = json.dumps(tf.render(kind, finding, "https://run", "passed"))
            self.assertIn(finding["fingerprint"], text)
            self.assertNotIn("rejected", text)
        with mock.patch.dict(os.environ, {"TOOLKIT_AUTH_TOKEN": "sekrit-token-123"}):
            slack = tf.render("slack", finding, "https://run", "evidence sekrit-token-123")
        self.assertNotIn("sekrit", slack["text"])


if __name__ == "__main__":
    unittest.main()

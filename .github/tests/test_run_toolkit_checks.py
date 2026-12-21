"""
Unit tests for .github/scripts/run-toolkit-checks and toolkit_smoke.py, using a fake `toolkit`
(a small Python program) instead of a real release. The real flows run against a real release in
the toolkit-tier1 workflow. Standard library only:

    python3 -m unittest discover -s .github/tests
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
import toolkit_smoke  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("run_toolkit_checks", str(SCRIPTS / "run-toolkit-checks"))
_spec = importlib.util.spec_from_loader("run_toolkit_checks", _loader)
rtc = importlib.util.module_from_spec(_spec)
_loader.exec_module(rtc)

# FAKE_TOOLKIT picks the behaviour: "noauth" answers like a release with no token; otherwise
# --version prints FAKE_VERSION and every command succeeds, echoing its arguments.
FAKE = textwrap.dedent("""\
    import os, sys
    args = sys.argv[1:]
    if args == ["--version"]:
        print(os.environ.get("FAKE_VERSION", "0.122.1")); sys.exit(0)
    if os.environ.get("FAKE_TOOLKIT") == "noauth":
        print("Auth token was not found in the config setting `authToken`"); sys.exit(1)
    if os.environ.get("FAKE_TOOLKIT") == "fail" and "plan" in args:
        print("boom"); sys.exit(4)
    print("ran: " + " ".join(args))
""")


def make_toolkit(root):
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True)
    (root / "fake_toolkit.py").write_text(FAKE, encoding="utf-8")
    if os.name == "nt":
        launcher = bin_dir / "toolkit.bat"
        launcher.write_text('@"%s" "%%~dp0..\\fake_toolkit.py" %%*\r\n' % sys.executable, encoding="utf-8")
    else:
        launcher = bin_dir / "toolkit"
        launcher.write_text('#!/bin/sh\nexec "%s" "$(dirname "$0")/../fake_toolkit.py" "$@"\n'
                            % sys.executable, encoding="utf-8")
        os.chmod(str(launcher), 0o755)
    return launcher


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.root))
        self.toolkit = make_toolkit(self.root / "dist")
        self.work = self.root / "work"

    def env(self, **values):
        patch = mock.patch.dict(os.environ, values)
        patch.start()
        self.addCleanup(patch.stop)


class FlowMechanics(Base):
    def flow(self):
        return toolkit_smoke.Flow(toolkit_smoke.Runner(self.toolkit, self.work), "toolkit-datagen")

    def test_anchor_reports_file_and_line(self):
        flow = self.flow()
        at = flow.anchor("skills/generate/SKILL.md", "toolkit datagen validate datagen/")
        self.assertRegex(at, r"^toolkit-datagen/skills/generate/SKILL\.md:\d+$")
        self.assertEqual(flow.findings, [])

    def test_missing_anchor_is_a_stale_flow_finding(self):
        flow = self.flow()
        self.assertEqual(flow.anchor("skills/generate/SKILL.md", "no such text"),
                         "toolkit-datagen/skills/generate/SKILL.md")
        self.assertEqual([f["kind"] for f in flow.findings], ["stale-flow"])

    def test_toolkit_step_checks_exit_code_and_output(self):
        flow = self.flow()
        project = flow.project("p", toolkit_smoke.stub_conf("x", "jdbc:sqlite:x.db"))
        self.assertIn("ran: ds list x", flow.toolkit("ds list", ["ds", "list", "x"], project, ["a:1"]))
        with self.assertRaises(toolkit_smoke.FlowStop):
            flow.toolkit("ds list", ["ds", "list"], project, ["a:2"], [r"^Rows generated"])
        self.env(FAKE_TOOLKIT="fail")
        with self.assertRaises(toolkit_smoke.FlowStop):
            flow.toolkit("migration plan", ["migration", "plan", "x"], project, ["a:3"])
        kinds = [(f["kind"], f["at"], f["message"]) for f in flow.findings]
        self.assertEqual(kinds[0][:2], ("output-mismatch", ["a:2"]))
        self.assertEqual(kinds[1], ("toolkit-failed", ["a:3"], "exited 4"))
        self.assertEqual(flow.findings[1]["output"], "boom")
        self.assertEqual(flow.steps, 3)

    def test_output_tail_drops_token_advisories(self):
        text = "⚠️\tYour auth token expires in 26 days\nSee https://x#auth-token for details.\nreal"
        self.assertEqual(toolkit_smoke.tail(text), "real")


class RunAll(Base):
    def test_no_token_skips_every_flow(self):
        self.env(FAKE_TOOLKIT="noauth")
        report = toolkit_smoke.Runner(self.toolkit, self.work, ["toolkit-datagen"]).run_all()
        self.assertEqual(report["flows"], [])
        self.assertEqual(len(report["skipped"]), 1)
        self.assertIn("TOOLKIT_AUTH_TOKEN", report["skipped"][0]["reason"])

    def test_pending_flows_are_listed_as_skipped(self):
        with mock.patch.dict(toolkit_smoke.PENDING, {"some-plugin": "flow not written yet"}):
            report = toolkit_smoke.Runner(self.toolkit, self.work, ["some-plugin"]).run_all()
        self.assertEqual(report["skipped"], [{"plugin": "some-plugin",
                                              "reason": "flow not written yet"}])


class EntryPoint(Base):
    def main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = rtc.main([str(self.root / "dist")] + list(argv))
        return code, out.getvalue()

    def test_version_and_toolkit_lookup(self):
        self.assertEqual(rtc.find_toolkit(self.root / "dist"), self.toolkit)
        self.assertIsNone(rtc.find_toolkit(self.root))
        self.assertEqual(rtc.toolkit_version(self.toolkit)[0], "0.122.1")
        self.env(FAKE_VERSION="bf6d8f8ebf")
        self.assertEqual(rtc.toolkit_version(self.toolkit)[0], "bf6d8f8ebf")

    def test_tier0_skips_without_a_surface_to_check(self):
        self.assertEqual(rtc.tier0(self.root / "dist", "bf6d8f8ebf", None)["status"], "skipped")
        done = mock.Mock(returncode=3, stdout=b"ERROR not published\n")
        with mock.patch.object(rtc.subprocess, "run", return_value=done) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(rtc.tier0(self.root / "dist", "0.122.1", ["toolkit-core"])["status"], "skipped")
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--surface") + 1], "0.122.1")
        self.assertEqual(argv[argv.index("--plugin") + 1], "toolkit-core")

    def test_tier0_prefers_the_builds_own_surface_and_reports_errors(self):
        (self.root / "dist" / "cli-surface.json").write_text("{}", encoding="utf-8")
        done = mock.Mock(returncode=2, stdout=b"ERROR bad schema\n")
        with mock.patch.object(rtc.subprocess, "run", return_value=done) as run, redirect_stdout(io.StringIO()):
            result = rtc.tier0(self.root / "dist", "0.122.1", None)
        self.assertEqual((result["status"], result["note"]), ("error", "ERROR bad schema"))
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--surface") + 1], str(self.root / "dist" / "cli-surface.json"))

    def test_no_token_exits_0_or_2_with_require_auth(self):
        self.env(FAKE_TOOLKIT="noauth")
        report, summary = self.root / "r.json", self.root / "summary.md"
        code, out = self.main("--tier", "1", "--plugin", "toolkit-datagen", "--json-report", str(report),
                              "--summary", str(summary))
        self.assertEqual(code, 0)
        self.assertIn("tier1: skipped", out)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual((data["reportVersion"], data["ok"], data["tier0"]["status"]), (1, True, "not-run"))
        self.assertIn("skipped toolkit-datagen", summary.read_text(encoding="utf-8"))
        self.assertEqual(self.main("--tier", "1", "--plugin", "toolkit-datagen", "--require-auth")[0], 2)

    def test_breaks_exit_1_and_name_the_skill_line(self):
        def broken(flow):
            flow.finding("toolkit-failed", "step", "exited 1", ["p/skills/x/SKILL.md:7"])
        with mock.patch.dict(toolkit_smoke.FLOWS, {"toolkit-datagen": broken}):
            code, out = self.main("--tier", "1", "--plugin", "toolkit-datagen")
        self.assertEqual(code, 1)
        self.assertIn("BREAK tier1 toolkit-datagen [toolkit-failed] step: exited 1 (p/skills/x/SKILL.md:7)", out)

    def test_missing_toolkit_is_a_usage_error(self):
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(rtc.main([str(self.root)]), 2)


if __name__ == "__main__":
    unittest.main()

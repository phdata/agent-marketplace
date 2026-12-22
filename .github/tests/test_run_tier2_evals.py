"""
Unit tests for .github/scripts/run-tier2-evals, with a fake `toolkit` and a fake `claude` that
writes a canned `claude plugin eval --json` result. The real cases run on a real release in the
toolkit-tier2 workflow. Standard library only:

    python3 -m unittest discover -s .github/tests
"""

import importlib.machinery
import importlib.util
import io
import json
import os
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
_loader = importlib.machinery.SourceFileLoader("run_tier2_evals", str(SCRIPTS / "run-tier2-evals"))
_spec = importlib.util.spec_from_loader("run_tier2_evals", _loader)
rte = importlib.util.module_from_spec(_spec)
_loader.exec_module(rte)

DATAGEN = "toolkit-datagen/tier2-csv-from-existing-spec"


def eval_result(score, graders=(("customer-rows", True),), partial=False):
    return {"schemaVersion": 1, "partial": partial, "costUsd": 0.25, "cases": [{
        "name": "tier2-csv-from-existing-spec", "aggregates": {"score": score},
        "arms": {"with": [{"score": score, "error": None,
                           "graders": [{"name": n, "passed": p, "scored": True} for n, p in graders]}]}}]}


def executable(path, text):
    path.write_text(text, encoding="utf-8")
    os.chmod(str(path), 0o755)


class Pieces(unittest.TestCase):
    def test_finds_the_repo_cases(self):
        cases = rte.tier2_cases()
        self.assertIn("tier2-csv-from-existing-spec", cases["toolkit-datagen"])
        self.assertIn("tier2-profile-legacy-sqlite", cases["snowflake-iceberg-design"])
        self.assertEqual(rte.tier2_cases(plugins=["toolkit-core"]), {})

    def test_case_rows(self):
        rows = rte.case_results("toolkit-datagen", eval_result(0.8, [("customer-rows", False),
                                                                     ("customer-csv", True)]), 1.0)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["passed"])
        self.assertEqual(rows[0]["failedGraders"], ["customer-rows"])
        self.assertEqual(rows[0]["at"], ["toolkit-datagen/evals/tier2-csv-from-existing-spec/case.yaml:1"])

    def test_previous_release(self):
        history = {"versions": {"0.121.0": {}, "0.122.1": {}, "0.124.0": {}}}
        self.assertEqual(rte.previous_release(history, "0.123.0"), "0.122.1")
        self.assertEqual(rte.previous_release(history, "0.122.1"), "0.121.0")
        self.assertIsNone(rte.previous_release({"versions": {"0.123.0": {}}}, "0.123.0"))

    def test_only_a_case_that_passed_before_regresses(self):
        history = {"versions": {"0.122.1": {"cases": {DATAGEN: {"passed": True},
                                                      "x/never-passed": {"passed": False}}}}}
        cases = [{"plugin": "toolkit-datagen", "case": "tier2-csv-from-existing-spec", "passed": False,
                  "score": 0.6, "failedGraders": ["customer-rows"], "errors": [], "at": ["a:1"]},
                 {"plugin": "x", "case": "never-passed", "passed": False, "score": 0,
                  "failedGraders": [], "errors": [], "at": ["b:1"]}]
        prev, regs = rte.regressions(cases, history, "0.123.0")
        self.assertEqual(prev, "0.122.1")
        self.assertEqual([(r["plugin"], r["kind"]) for r in regs], [("toolkit-datagen", "case-regressed")])
        self.assertIn("customer-rows", regs[0]["message"])

    def test_record_merges(self):
        h = rte.record({}, "0.122.1", [{"plugin": "p", "case": "a", "passed": True, "score": 1}], "m")
        h = rte.record(h, "0.122.1", [{"plugin": "p", "case": "b", "passed": False, "score": 0}], "m")
        self.assertEqual(set(h["versions"]["0.122.1"]["cases"]), {"p/a", "p/b"})


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(str(self.tmp)))
        (self.tmp / "tk" / "bin").mkdir(parents=True)
        executable(self.tmp / "tk" / "bin" / "toolkit", "#!/bin/sh\necho 0.123.0\n")
        (self.tmp / "bin").mkdir()
        # The fake claude writes FAKE_RESULT to the --json path.
        executable(self.tmp / "bin" / "claude", textwrap.dedent("""\
            #!%s
            import os, sys
            args = sys.argv[1:]
            open(args[args.index("--json") + 1], "w").write(os.environ["FAKE_RESULT"])
            """ % sys.executable))
        (self.tmp / "home" / ".toolkit").mkdir(parents=True)
        (self.tmp / "home" / ".toolkit" / "toolkit.conf").write_text('authToken = "x"\n')
        self.env = {"PATH": str(self.tmp / "bin") + os.pathsep + os.environ["PATH"],
                    "HOME": str(self.tmp / "home")}

    def run_main(self, result, *extra):
        env = dict(self.env, FAKE_RESULT=json.dumps(result))
        report = self.tmp / "report.json"
        with mock.patch.dict(os.environ, env), redirect_stdout(io.StringIO()):
            code = rte.main([str(self.tmp / "tk"), "--plugin", "toolkit-datagen", "--json-report",
                             str(report), "--work-dir", str(self.tmp / "work")] + list(extra))
        return code, json.loads(report.read_text())

    def test_regression_exits_1_and_history_is_written(self):
        hist = self.tmp / "h.json"
        hist.write_text(json.dumps({"versions": {"0.122.1": {"cases": {DATAGEN: {"passed": True}}}}}))
        code, report = self.run_main(eval_result(0.6, [("customer-rows", False)]), "--history", str(hist),
                                     "--history-out", str(self.tmp / "h2.json"))
        self.assertEqual(code, 1)
        self.assertEqual(report["toolkit"]["version"], "0.123.0")
        self.assertEqual(report["tier2"]["status"], "regressed")
        self.assertEqual(report["tier2"]["previousVersion"], "0.122.1")
        saved = json.loads((self.tmp / "h2.json").read_text())
        self.assertFalse(saved["versions"]["0.123.0"]["cases"][DATAGEN]["passed"])

    def test_first_failure_is_not_a_regression(self):
        code, report = self.run_main(eval_result(0.6, [("customer-rows", False)]))
        self.assertEqual((code, report["tier2"]["status"]), (0, "failing"))

    def test_partial_run_is_an_error_and_not_recorded(self):
        code, report = self.run_main(eval_result(1.0, partial=True), "--history-out", str(self.tmp / "h2.json"))
        self.assertEqual((code, report["tier2"]["status"]), (2, "error"))
        self.assertFalse((self.tmp / "h2.json").exists())

    def test_no_saved_token_skips(self):
        (self.tmp / "home" / ".toolkit" / "toolkit.conf").write_text("analytics { enabled = false }\n")
        code, report = self.run_main(eval_result(1.0))
        self.assertEqual((code, report["tier2"]["status"]), (2, "skipped"))


if __name__ == "__main__":
    unittest.main()

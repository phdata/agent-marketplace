"""
Unit tests for scripts/toolkit_range.py, the supported-version check in scripts/toolkit_check.py,
and the toolkit.json check in .github/scripts/check_marketplace.py. Standard library only; run
from anywhere with

    python3 -m unittest discover -s toolkit-core/tests
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN / "scripts"
REPO = PLUGIN.parent
CHECK_MARKETPLACE = REPO / ".github" / "scripts" / "check_marketplace.py"

sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
import toolkit_check  # noqa: E402
import toolkit_range  # noqa: E402
from toolkit_range import satisfies, range_problem, read_toolkit_version  # noqa: E402

RANGE = ">=0.122.0 <1.0.0"


class RangeSyntax(unittest.TestCase):
    def assertIn_(self, version, spec, expected=True):
        ok, problem = satisfies(toolkit_range.parse_version(version), spec)
        self.assertIsNone(problem, spec)
        self.assertEqual(ok, expected, "%s in %r" % (version, spec))

    def test_starting_range(self):
        for v in ("0.122.0", "0.122.1", "0.200.5", "0.999.999"):
            self.assertIn_(v, RANGE)
        for v in ("0.121.9", "0.1.0", "1.0.0", "2.3.4"):
            self.assertIn_(v, RANGE, False)

    def test_partial_bounds_mean_zero(self):
        self.assertIn_("0.122.0", ">=0.122 <1.0")
        self.assertIn_("0.121.5", ">=0.122 <1.0", False)
        self.assertIn_("1.0.0", ">=0.122 <1.0", False)

    def test_operator_may_stand_apart(self):
        self.assertIn_("0.130.0", ">= 0.122.0 < 1.0.0")

    def test_dependency_forms_keep_their_meaning(self):
        # The forms plugin.json dependency ranges use, with npm's 0.x caret rules.
        self.assertIn_("0.3.2", "^0.3")
        self.assertIn_("0.4.0", "^0.3", False)
        self.assertIn_("0.3.0", "^0.3.1", False)
        self.assertIn_("0.0.3", "^0.0.3")
        self.assertIn_("0.0.4", "^0.0.3", False)
        self.assertIn_("1.9.0", "^1.2")
        self.assertIn_("2.0.0", "^1.2", False)
        self.assertIn_("1.2.9", "~1.2")
        self.assertIn_("1.3.0", "~1.2", False)
        self.assertIn_("1.2.7", "1.2")
        self.assertIn_("1.3.0", "1.2", False)
        self.assertIn_("1.2.3", "=1.2.3")
        self.assertIn_("5.0.0", "*")
        self.assertIn_("5.0.0", "")

    def test_strict_and_inclusive_comparators(self):
        self.assertIn_("1.2.3", ">1.2.3", False)
        self.assertIn_("1.2.4", ">1.2.3")
        self.assertIn_("1.2.9", ">1.2", False)
        self.assertIn_("1.3.0", ">1.2")
        self.assertIn_("1.2.9", "<=1.2")
        self.assertIn_("1.3.0", "<=1.2", False)

    def test_invalid_ranges(self):
        for spec in ("0.122 || 0.123", "0.122.0 - 0.130.0", ">=abc", "~>1.0", "1.2.3.4",
                     ">=1.0.0 <0.122.0", ">1.0.0 <1.0.0"):
            self.assertIsNotNone(range_problem(spec), spec)
        self.assertIsNotNone(range_problem(None))
        self.assertIsNone(range_problem(RANGE))
        ok, problem = satisfies((0, 122, 0), ">=abc")
        self.assertFalse(ok)
        self.assertIn("unsupported", problem)

    def test_lower_bound(self):
        self.assertEqual(toolkit_range.lower_bound(RANGE), "0.122.0")
        self.assertEqual(toolkit_range.lower_bound("^0.3.1"), "0.3.1")
        self.assertIsNone(toolkit_range.lower_bound("<1.0"))


class VersionOutput(unittest.TestCase):
    def test_release(self):
        self.assertEqual(read_toolkit_version("0.122.1\n"), ("release", (0, 122, 1)))
        self.assertEqual(read_toolkit_version("Toolkit CLI 0.122.1"), ("release", (0, 122, 1)))

    def test_dev_build_prints_a_hash(self):
        self.assertEqual(read_toolkit_version("12a4818aa7\n"), ("dev", "12a4818aa7"))

    def test_unknown(self):
        self.assertEqual(read_toolkit_version(""), ("unknown", ""))
        self.assertEqual(read_toolkit_version("Picked up JAVA_TOOL_OPTIONS\n"),
                         ("unknown", "Picked up JAVA_TOOL_OPTIONS"))

    def test_jvm_noise_before_the_version(self):
        self.assertEqual(read_toolkit_version("Picked up JAVA_TOOL_OPTIONS: -Xmx1g\n0.130.2\n"),
                         ("release", (0, 130, 2)))


class CheckVersion(unittest.TestCase):
    """toolkit_check.check_version, with the ok/fail/hint/note lines it prints."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.json = self.tmp / "toolkit.json"
        self.json.write_text(json.dumps({"version": RANGE}), encoding="utf-8")

    def run_check(self, output, toolkit_json=None):
        buf = io.StringIO()
        code = 0
        with redirect_stdout(buf):
            try:
                toolkit_check.check_version(toolkit_check.Reporter(False), output,
                                            toolkit_json or self.json)
            except SystemExit as e:
                code = e.code
        return code, buf.getvalue()

    def test_in_range(self):
        code, out = self.run_check("0.122.1\n")
        self.assertEqual(code, 0)
        self.assertIn("ok version: toolkit 0.122.1 (supported: >=0.122.0 <1.0.0)", out)

    def test_too_old_says_admin_upgrade(self):
        code, out = self.run_check("0.110.0\n")
        self.assertEqual(code, toolkit_check.EXIT_TOOLKIT_VERSION)
        self.assertIn("fail version: toolkit 0.110.0 is older", out)
        self.assertIn("hint: run 'toolkit admin upgrade'", out)

    def test_too_new_says_update_plugins(self):
        code, out = self.run_check("1.0.0\n")
        self.assertEqual(code, toolkit_check.EXIT_TOOLKIT_VERSION)
        self.assertIn("fail version: toolkit 1.0.0 is newer", out)
        self.assertIn("/plugin marketplace update phdata", out)
        self.assertNotIn("admin upgrade", out)

    def test_dev_build_only_warns(self):
        code, out = self.run_check("12a4818aa7\n")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("note: toolkit reports 12a4818aa7 - a dev build"), out)

    def test_unreadable_version_only_warns(self):
        code, out = self.run_check("")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("note: could not read a version"), out)

    def test_no_toolkit_json_skips(self):
        self.assertEqual(self.run_check("0.1.0\n", self.tmp / "missing.json"), (0, ""))

    def test_bad_toolkit_json_only_warns(self):
        self.json.write_text('{"version": "0.122 || 0.123"}', encoding="utf-8")
        code, out = self.run_check("0.1.0\n")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("note: toolkit version not checked"), out)

    def test_output_is_ascii(self):
        # cp1252 consoles: the lines this check authors must encode anywhere.
        for output in ("0.122.1", "0.1.0", "1.0.0", "12a4818aa7", ""):
            self.run_check(output)[1].encode("ascii")


class BinaryLevelEndToEnd(unittest.TestCase):
    """toolkit_check.py --level binary against a fake toolkit on PATH."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def fake_toolkit(self, prints):
        if os.name == "nt":
            (self.tmp / "toolkit.bat").write_text("@echo off\r\necho %s\r\n" % prints)
        else:
            script = self.tmp / "toolkit"
            script.write_text("#!/bin/sh\necho '%s'\n" % prints)
            script.chmod(0o755)

    def run_binary_level(self):
        env = dict(os.environ, PATH=str(self.tmp) + os.pathsep + os.environ.get("PATH", ""))
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "toolkit_check.py"), "--level", "binary"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, env=env,
        )

    def test_release_in_range(self):
        self.fake_toolkit("0.122.1")
        result = self.run_binary_level()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("ok version: toolkit 0.122.1", result.stdout)

    def test_release_too_old(self):
        self.fake_toolkit("0.100.0")
        result = self.run_binary_level()
        self.assertEqual(result.returncode, 16, result.stdout)
        self.assertIn("toolkit admin upgrade", result.stdout)


@unittest.skipUnless(CHECK_MARKETPLACE.is_file(), "check_marketplace.py ships only in the repo")
class MarketplaceCheck(unittest.TestCase):
    """check_marketplace.py's toolkit.json requirement, on a two-plugin scratch marketplace."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.root), True)
        plugins = [("toolkit-core", None), ("toolkit-thing", "toolkit-core")]
        market = {"name": "t", "plugins": [{"name": n, "source": "./" + n} for n, _ in plugins]}
        (self.root / ".claude-plugin").mkdir()
        (self.root / ".claude-plugin" / "marketplace.json").write_text(json.dumps(market))
        readme = ""
        for name, dep in plugins:
            manifest = {"name": name, "version": "0.3.0"}
            if dep:
                manifest["dependencies"] = [{"name": dep, "version": "^0.3"}]
            (self.root / name / ".claude-plugin").mkdir(parents=True)
            (self.root / name / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest))
            self.write_range(name, RANGE)
            readme += "/plugin install %s@t\n" % name
        (self.root / "README.md").write_text(readme)
        subprocess.run([sys.executable, str(CHECK_MARKETPLACE.parent / "toolkit_usage.py"),
                        "--root", str(self.root)], stdout=subprocess.DEVNULL, check=True)

    def write_range(self, plugin, spec):
        (self.root / plugin / "toolkit.json").write_text(json.dumps({"version": spec}))

    def run_check(self):
        return subprocess.run(
            [sys.executable, str(CHECK_MARKETPLACE), "--root", str(self.root)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
        )

    def test_valid(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("2 toolkit ranges valid", result.stdout)

    def test_missing_toolkit_json(self):
        (self.root / "toolkit-thing" / "toolkit.json").unlink()
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("toolkit-thing: calls the Toolkit CLI but has no toolkit.json",
                      result.stdout)

    def test_invalid_range(self):
        self.write_range("toolkit-core", ">=1.0.0 <0.122.0")
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("toolkit-core: toolkit.json: range", result.stdout)
        self.assertIn("matches no version", result.stdout)

    def test_unsupported_syntax(self):
        self.write_range("toolkit-thing", "0.122 || 0.123")
        result = self.run_check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("unsupported range syntax", result.stdout)


if __name__ == "__main__":
    unittest.main()

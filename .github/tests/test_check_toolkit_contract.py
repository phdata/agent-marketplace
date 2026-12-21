"""
Unit tests for .github/scripts/check_toolkit_contract.py against the hand-written
fixtures/cli-surface.json. Standard library only; run from anywhere with

    python3 -m unittest discover -s .github/tests
"""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SURFACE = HERE / "fixtures" / "cli-surface.json"

sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "scripts"))
import check_toolkit_contract as ctc  # noqa: E402


def kinds(breaks):
    return [(b["kind"], b["command"], b["flag"], b["value"]) for b in breaks]


class CheckUse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.surface = ctc.Surface(json.loads(SURFACE.read_text()))

    def check(self, command, *args):
        return kinds(ctc.check_use(self.surface, command, list(args)))

    def test_clean_uses(self):
        self.assertEqual(self.check("ds exec prod", "--file", "q.sql", "--format=yaml"), [])
        self.assertEqual(self.check("ds exec", "<ds>", "-o", "--no-dry-run", "--help"), [])
        self.assertEqual(self.check("ds s prod", "--filter", "A.*", "B.*"), [])  # alias
        self.assertEqual(self.check("", "--version"), [])
        self.assertEqual(self.check("agent", "*"), [])

    def test_positional_words_are_not_subcommands(self):
        # `prod` is ds exec's <datasource>, not a subcommand: longest match stops at `ds exec`.
        self.assertEqual(self.check("ds exec prod staging"), [])

    def test_unknown_commands(self):
        self.assertEqual(self.check("auth"), [("unknown-command", "auth", None, None)])
        self.assertEqual(self.check("ds show", "x"), [("unknown-command", "ds show", None, None)])
        broken = ctc.check_use(self.surface, "ds exce", [])
        self.assertEqual(broken[0]["suggestions"], ["ds exec"])

    def test_unknown_flags(self):
        self.assertEqual(self.check("ds exec", "prod", "--fiel", "q.sql"),
                         [("unknown-flag", "ds exec", "--fiel", None)])
        self.assertEqual(self.check("ds exec", "--no-file", "x"),
                         [("unknown-flag", "ds exec", "--no-file", None)])
        self.assertEqual(self.check("", "--nope"), [("unknown-flag", "", "--nope", None)])

    def test_enum_values(self):
        self.assertEqual(self.check("ds exec", "--format", "html"),
                         [("unknown-enum-value", "ds exec", "--format", "html")])
        self.assertEqual(self.check("ds exec", "--format=json|xml"),
                         [("unknown-enum-value", "ds exec", "--format", "xml")])
        self.assertEqual(self.check("ds exec", "--format", "<fmt>"), [])
        self.assertEqual(self.check("ds exec", "--format", "$FMT"), [])


class Run(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.plugin("good", ">=0.200.0 <1.0.0", {"ds exec": [["prod", "--format", "json"]]})
        self.plugin("bad", ">=0.200.0 <1.0.0", {"ds exec": [["--fiel", "x"], ["--fiel", "y"]],
                                                "auth": [[]]})
        self.plugin("old", "<0.150.0", {"gone": [[]]})

    def plugin(self, name, spec, commands):
        (self.root / name).mkdir()
        (self.root / name / "toolkit.json").write_text(json.dumps({"version": spec}))
        usage = {"commands": {c: {"flags": [], "uses": [
            {"args": a, "at": "skills/s/SKILL.md:%d" % n} for n, a in enumerate(uses, 1)]}
            for c, uses in commands.items()}, "schemaVersion": 1}
        (self.root / name / "toolkit-usage.json").write_text(json.dumps(usage))

    def main(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = ctc.main(["--root", str(self.root)] + list(args))
        return code, out.getvalue()

    def test_report(self):
        report_path = self.root / "report.json"
        code, out = self.main("--surface", str(SURFACE), "--json-report", str(report_path))
        self.assertEqual(code, 1, out)
        self.assertIn("BREAK bad unknown-flag: `toolkit ds exec` has no option --fiel", out)
        self.assertIn("skipped old: 0.200.0 is outside its range <0.150.0", out)
        report = json.loads(report_path.read_text())
        self.assertFalse(report["ok"])
        self.assertEqual(report["surface"]["version"], "0.200.0")
        self.assertEqual(report["checked"], {"plugins": ["bad", "good"], "uses": 4})
        self.assertEqual([(b["plugin"], b["kind"], b["at"]) for b in report["breaks"]], [
            ("bad", "unknown-command", ["bad/skills/s/SKILL.md:1"]),
            ("bad", "unknown-flag", ["bad/skills/s/SKILL.md:1", "bad/skills/s/SKILL.md:2"]),
        ])

    def test_clean_plugin_passes(self):
        code, out = self.main("--surface", str(SURFACE), "--plugin", "good")
        self.assertEqual(code, 0, out)

    def test_unknown_schema_version(self):
        surface = json.loads(SURFACE.read_text())
        surface["schemaVersion"] = 2
        path = self.root / "v2.json"
        path.write_text(json.dumps(surface))
        code, out = self.main("--surface", str(path))
        self.assertEqual(code, 2)
        self.assertIn("schemaVersion 2; this checker understands only 1", out)

    def test_release_without_surface(self):
        def missing(url):
            raise ctc.Stop(ctc.EXIT_NOT_PUBLISHED, "not published: %s (HTTP 404)" % url)
        with mock.patch.object(ctc, "fetch", missing):
            code, out = self.main("--surface", "0.122.1")
        self.assertEqual(code, 3)
        self.assertIn("toolkit 0.122.1 publishes no cli-surface.json", out)

    def test_latest_outside_a_range(self):
        with mock.patch.object(ctc, "fetch", lambda url: "0.200.0\n"):
            code, out = self.main("--surface", "latest")
        self.assertEqual(code, 2)
        self.assertIn("outside the toolkit.json range of: old", out)


if __name__ == "__main__":
    unittest.main()

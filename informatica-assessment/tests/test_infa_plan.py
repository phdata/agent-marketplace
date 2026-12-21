"""
Tests for scripts/infa_plan.py against a real migration-plan snapshot: the one Toolkit CLI
0.122.1 wrote after `collect etl` imported the three synthetic PowerCenter mappings in
.github/tier1/informatica-assessment/informatica-xml/ (the tier 1 smoke run's own fixture), stored
on one line. Its waves start at 1, not 0, and its wave 1 group has no `processes` key at all: two
of the shapes the script exists to handle. Standard library only:

    python3 -m unittest discover -s informatica-assessment/tests
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "fixtures" / "migration-plan-legacy_dw.json"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "scripts"))
import infa_plan  # noqa: E402


class InfaPlanOnRealSnapshot(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.project))
        self.directory = self.project / "tools" / "ds" / "snapshots" / "migration-plan"
        self.directory.mkdir(parents=True)
        shutil.copy(str(SNAPSHOT), str(self.directory / "2026-12-21T184952.164Z_legacy_dw.json"))
        env = mock.patch.dict(os.environ, {"TOOLKIT_PROJECT_HOME": str(self.project)})
        env.start()
        self.addCleanup(env.stop)

    def run_plan(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = infa_plan.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_fixture_has_the_shapes_under_test(self):
        plan = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        self.assertEqual(plan["waves"][0]["number"], 1)
        self.assertNotIn("processes", plan["waves"][0]["groups"][0])

    def test_groups_counts_mappings_and_tables(self):
        self.assertEqual(self.run_plan("groups", "legacy_dw")[:2], (0, (
            "1\tORA_SHOP.SHOP\t0\t2\n"
            "2\tDW\t1\t1\n"
            "2\tORA_DW.DW\t1\t1\n"
            "3\t(default)\t1\t1\n")))

    def test_processes_prints_mapping_names_only(self):
        self.assertEqual(self.run_plan("processes", "legacy_dw", "3", "(default)")[:2],
                         (0, "m_fact_orders\n"))
        self.assertEqual(self.run_plan("processes", "legacy_dw", "1", "ORA_SHOP.SHOP")[:2], (0, ""))

    def test_processes_needs_the_group_in_that_wave(self):
        code, _, err = self.run_plan("processes", "legacy_dw", "2", "(default)")
        self.assertEqual(code, 3)
        self.assertIn("no group named '(default)' in wave 2", err)

    def test_summary(self):
        code, out, _ = self.run_plan("summary", "legacy_dw")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^waveCount\s+3$")
        self.assertRegex(out, r"(?m)^unparsedPatternCount\s+0$")

    def test_wave_id_sanitizes_the_group_name(self):
        self.assertEqual(self.run_plan("wave-id", "3", "(default)")[:2], (0, "w3-_default_\n"))

    def test_snapshot_is_the_newest_under_any_tool_directory(self):
        newer = self.project / "tools" / "migration" / "snapshots" / "migration-plan"
        newer.mkdir(parents=True)
        shutil.copy(str(SNAPSHOT), str(newer / "2026-12-22T000000.000Z_legacy_dw.json"))
        code, out, _ = self.run_plan("snapshot", "legacy_dw")
        self.assertEqual((code, Path(out.strip()).parent), (0, newer))

    def test_missing_snapshot(self):
        code, _, err = self.run_plan("groups", "other_ds")
        self.assertEqual(code, 3)
        self.assertIn("toolkit migration plan other_ds", err)


if __name__ == "__main__":
    unittest.main()

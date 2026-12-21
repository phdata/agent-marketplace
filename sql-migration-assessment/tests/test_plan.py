"""
Tests for scripts/plan.py against a real migration-plan snapshot: the one Toolkit CLI 0.122.1
wrote for the synthetic 14-script workload in .github/tier1/sql-migration-assessment/ (the tier 1
smoke run's own fixture), stored on one line with the run's directory replaced by /tier1/project.
Standard library only:

    python3 -m unittest discover -s sql-migration-assessment/tests
"""

import io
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
import plan  # noqa: E402


class PlanOnRealSnapshot(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.project))
        self.place("ds", "2026-12-21T152450.846Z")
        env = mock.patch.dict(os.environ, {"TOOLKIT_PROJECT_HOME": str(self.project)})
        env.start()
        self.addCleanup(env.stop)

    def place(self, tool, stamp, source=SNAPSHOT):
        directory = self.project / "tools" / tool / "snapshots" / "migration-plan"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / "{}_legacy_dw.json".format(stamp)
        shutil.copy(str(source), str(target))
        return target

    def run_plan(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = plan.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_kinds_counts_every_script_that_writes(self):
        code, out, _ = self.run_plan("kinds", "legacy_dw")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^SCRIPT_FILE\s+13\s")
        self.assertRegex(out, r"(?m)^QUERY_PATTERN\s+0\s")
        self.assertIn("4 group(s), 21 table(s), 13 process(es)", out)

    def test_groups_breaks_down_waves_that_start_at_zero(self):
        code, out, _ = self.run_plan("groups", "legacy_dw")
        self.assertEqual(code, 0)
        rows = [line.split("\t") for line in out.splitlines()]
        self.assertEqual(rows[0][:4], ["wave", "group", "processes", "script_file"])
        self.assertEqual(rows[1], ["0", "SHARED_FOUNDATION", "9", "9", "0", "0", "0", "0", "16"])
        self.assertEqual([r[1] for r in rows[1:]], ["SHARED_FOUNDATION", "DW.DBO", "MART.DBO", "MART.DBO-2"])

    def test_processes_are_the_imported_script_paths(self):
        code, out, _ = self.run_plan("processes", "legacy_dw", "1", "DW.DBO")
        self.assertEqual(code, 0)
        self.assertEqual(out.split(), ["/tier1/project/sql-scripts/10_fact_inventory.sql",
                                       "/tier1/project/sql-scripts/13_mart_stock_cover.sql"])
        code, out, _ = self.run_plan("processes", "legacy_dw", "--kind", "QUERY_PATTERN", "1", "DW.DBO")
        self.assertEqual((code, out), (0, ""))

    def test_unknown_group_exits_3(self):
        code, _, err = self.run_plan("processes", "legacy_dw", "0", "DW.DBO")
        self.assertEqual(code, 3)
        self.assertIn("no group named 'DW.DBO' in wave 0", err)

    def test_summary_and_wave_id(self):
        code, out, _ = self.run_plan("summary", "legacy_dw")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^waveCount\s+2$")
        self.assertEqual(self.run_plan("wave-id", "0", "MART.DBO-2")[1].strip(), "w0-MART.DBO-2")

    def test_newest_snapshot_wins_under_any_tool_directory(self):
        newer = self.place("migration", "2026-12-22T000000.000Z")
        self.assertEqual(self.run_plan("snapshot", "legacy_dw")[1].strip(), str(newer))

    def test_missing_snapshot_exits_3_and_invalid_json_exits_5(self):
        self.assertEqual(self.run_plan("kinds", "other_ds")[0], 3)
        broken = self.place("ds", "2026-12-23T000000.000Z")
        broken.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_plan("kinds", "legacy_dw")[0], 5)


if __name__ == "__main__":
    unittest.main()

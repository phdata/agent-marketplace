"""
Tests for scripts/proc_plan.py against a real migration-plan snapshot: the one Toolkit CLI
0.122.1 wrote after `collect script` imported the three synthetic T-SQL procedures in
.github/tier1/procedure-etl-conversion/mssql/ (the tier 1 smoke run's own fixture), stored on one
line with the run's directory replaced by /tier1/project. Standard library only:

    python3 -m unittest discover -s procedure-etl-conversion/tests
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
SNAPSHOT = HERE / "fixtures" / "migration-plan-legacy_mssql.json"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "scripts"))
import proc_plan  # noqa: E402


class ProcPlanOnRealSnapshot(unittest.TestCase):
    def setUp(self):
        project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(project))
        directory = project / "tools" / "ds" / "snapshots" / "migration-plan"
        directory.mkdir(parents=True)
        shutil.copy(str(SNAPSHOT), str(directory / "2026-12-21T152500.570Z_legacy_mssql.json"))
        env = mock.patch.dict(os.environ, {"TOOLKIT_PROJECT_HOME": str(project)})
        env.start()
        self.addCleanup(env.stop)

    def run_plan(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = proc_plan.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_groups_counts_procedures_and_tables(self):
        self.assertEqual(self.run_plan("groups", "legacy_mssql")[:2], (0, "1\tSTAGE.DBO\t3\t6\n"))

    def test_processes_prints_each_procedure_script_path(self):
        code, out, _ = self.run_plan("processes", "legacy_mssql", "1", "STAGE.DBO")
        self.assertEqual(code, 0)
        # The orchestrator is a SCRIPT_FILE process too, though extraction finds no load in it.
        self.assertEqual(out.split(), ["/tier1/project/procedures/usp_load_dim_customer.sql",
                                       "/tier1/project/procedures/usp_load_fact_orders.sql",
                                       "/tier1/project/procedures/usp_nightly_load.sql"])

    def test_summary_and_missing_snapshot(self):
        code, out, _ = self.run_plan("summary", "legacy_mssql")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^tableCount\s+6$")
        self.assertEqual(self.run_plan("groups", "nothing_here")[0], 3)


if __name__ == "__main__":
    unittest.main()

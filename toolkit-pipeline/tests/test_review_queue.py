"""
Tests for scripts/review_queue.py on the tier 1 smoke run's two synthetic data contracts,
.github/tier1/toolkit-pipeline/discovery-out/. They are written by hand in the shape the skills
document, not saved from a discovery run: tier 2, which would run discovery for real, does not
exist yet. Standard library only; run from the repository root:

    python3 -m unittest discover -s toolkit-pipeline/tests
"""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parents[1] / ".github" / "tier1" / "toolkit-pipeline" / "discovery-out"
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "scripts"))
import review_queue  # noqa: E402

LIST = """\
5 review item(s) across 3 distinct question(s)
  3 need a decision
  1 were commented and NOT APPLIED by the last sweep
  1 commented, waiting on the next --resolve

#1  2x  [LOW CONFIDENCE]  Target column signup_dt maps to RAW.CUSTOMER.CREATED_TS via \
TO_DATE(CREATED_TS, 'MM/DD/YYYY') at confidence 0.52
      e.g. above; 2 items differing only in names/values
      contracts: dim_customer, fact_sales

#2  2x  [UNMAPPED]  Target column loyalty_tier has no source candidate
      e.g. above; 2 items differing only in names/values
      contracts: dim_customer, fact_sales
      1/2 already commented

#3  1x  [LOAD STRATEGY]  Inferred INCREMENTAL_MERGE on key order_id; confirm the source never \
deletes rows
      contracts: fact_sales
      1 NOT APPLIED - read the resolver note before recommenting

Read one group before deciding:   review_queue.py show <group>
Answer it everywhere at once:     review_queue.py comment <group> "..."
"""


@unittest.skipUnless(CONTRACTS.is_dir(), "run from a repository checkout")
class ReviewQueue(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(root))
        self.dir = root / "discovery-out"
        shutil.copytree(str(CONTRACTS), str(self.dir))

    def run_queue(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = review_queue.main(list(argv) + ["--dir", str(self.dir)])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def contract(self, name):
        return json.loads((self.dir / name / "data-contract.json").read_text(encoding="utf-8"))

    def test_list_collapses_repeated_questions(self):
        self.assertEqual(self.run_queue("list")[:2], (0, LIST))

    def test_show_prints_every_item_in_a_group(self):
        code, out, _ = self.run_queue("show", "2")
        self.assertEqual(code, 0)
        self.assertIn("  dim_customer (item 2)\n", out)
        self.assertIn("  fact_sales (item 2)\n    [UNMAPPED] Target column promo_code", out)
        self.assertIn("    comment: Leave it NULL: promotions are not migrated.\n", out)

    def test_comment_answers_a_group_everywhere_and_keeps_existing_comments(self):
        before = (self.dir / "fact_sales" / "data-contract.json").read_bytes()
        self.assertEqual(self.run_queue("comment", "2", "Default to NULL.", "--dry-run")[0], 0)
        self.assertEqual((self.dir / "fact_sales" / "data-contract.json").read_bytes(), before)

        code, out, _ = self.run_queue("comment", "2", "Default to NULL.")
        self.assertEqual(code, 0)
        self.assertIn("left 1 item(s) with an existing comment alone", out)
        self.assertEqual(self.contract("dim_customer")["sourceToTarget"]["humanReviewItems"][1]
                         ["comment"], "Default to NULL.")
        self.assertEqual((self.dir / "fact_sales" / "data-contract.json").read_bytes(), before)
        # Rewritten as 2-space JSON with its trailing newline: only the comment changes.
        original = (CONTRACTS / "dim_customer" / "data-contract.json").read_text(encoding="utf-8")
        expected = original.replace('"comment": ""\n      }\n    ]',
                                    '"comment": "Default to NULL."\n      }\n    ]')
        self.assertNotEqual(expected, original)
        self.assertEqual((self.dir / "dim_customer" / "data-contract.json")
                         .read_text(encoding="utf-8"), expected)

    def test_status_counts_per_contract(self):
        code, out, _ = self.run_queue("status")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^dim_customer\s+no\s+2\s+0\s+0$")
        self.assertRegex(out, r"(?m)^fact_sales\s+no\s+3\s+2\s+1$")
        self.assertIn("0/2 contract(s) approved; 5 open item(s)", out)

    def test_no_such_group(self):
        code, _, err = self.run_queue("show", "4")
        self.assertEqual(code, 4)
        self.assertIn("no group 4 (there are 3)", err)


if __name__ == "__main__":
    unittest.main()

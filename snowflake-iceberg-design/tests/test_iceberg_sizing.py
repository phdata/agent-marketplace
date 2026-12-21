"""
Unit tests for scripts/iceberg_sizing.py. Standard library only; run from anywhere with

    python3 -m unittest discover -s snowflake-iceberg-design/tests

fixtures/sqlite-legacy-facts.json is real output: a SQLite "legacy" database (customers, 600k
orders over four years) profiled with this plugin's grain overlay and rendered by
`toolkit ds codegen --target snowflake --templates templates/facts`. Tests that need a large
table scale its counts in memory rather than shipping a second fixture.
"""

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "iceberg_sizing.py")
FIXTURE = os.path.join(HERE, "fixtures", "sqlite-legacy-facts.json")
TODAY = "2026-12-01"

sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import iceberg_sizing  # noqa: E402


def load_facts():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


def table(facts, name):
    return next(t for t in facts["tables"] if t["name"] == name)


def scale_orders(facts, factor):
    """Multiply the orders table's row-like counts, as if it were `factor` times bigger."""
    t = table(facts, "orders")
    for g in t["profile"]["gauges"]:
        if g["name"] == "row_count":
            g["value"] *= factor
    for c in t["columns"]:
        for g in (c.get("profile") or {}).get("gauges", []):
            if g["name"] in ("null_count", "iceberg_rows_last_365d") and g["value"]:
                g["value"] *= factor
            if g["name"] == "distinct_count" and c["name"] == "order_id":
                g["value"] *= factor
    return facts


def run(facts, *extra):
    """Run main() on a facts dict; return the parsed JSON report."""
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(facts, f)
    try:
        out = io.StringIO()
        with redirect_stdout(out):
            code = iceberg_sizing.main([path, "--today", TODAY] + list(extra))
        assert code == 0
        return json.loads(out.getvalue())
    finally:
        os.remove(path)


def by_name(items, key, value):
    return next(i for i in items if i[key] == value)


class SmallTables(unittest.TestCase):
    def setUp(self):
        self.report = run(load_facts())

    def test_real_fixture_is_small_with_no_fitting_grain(self):
        orders = by_name(self.report["tables"], "table", "orders")
        self.assertEqual(orders["rows"], 600000)
        self.assertEqual(orders["size_class"], "small")
        for col in orders["time_columns"]:
            self.assertIsNone(col["finest_fitting_grain"], col["column"])

    def test_grain_metrics_are_read(self):
        orders = by_name(self.report["tables"], "table", "orders")
        ts = by_name(orders["time_columns"], "column", "order_ts")
        self.assertEqual(ts["distinct_days"], 1424)
        self.assertEqual(ts["span_days"], 1424)
        self.assertEqual(ts["rows_last_365d"], 151508)
        self.assertTrue(ts["rate_basis"].startswith("last "))

    def test_date_column_has_no_hour_grain(self):
        orders = by_name(self.report["tables"], "table", "orders")
        load_date = by_name(orders["time_columns"], "column", "load_date")
        self.assertNotIn("HOUR", [g["grain"] for g in load_date["grains"]])
        ts = by_name(orders["time_columns"], "column", "order_ts")
        self.assertIn("HOUR", [g["grain"] for g in ts["grains"]])

    def test_stale_column_falls_back_to_lifetime_average(self):
        customers = by_name(self.report["tables"], "table", "customers")
        created = by_name(customers["time_columns"], "column", "created_at")
        self.assertEqual(created["rows_last_365d"], 0)
        self.assertEqual(created["rate_basis"], "lifetime average")
        self.assertTrue(any("last 365 days" in n for n in created["notes"]))


class LargeTable(unittest.TestCase):
    def setUp(self):
        self.report = run(scale_orders(load_facts(), 20000), "--table", "orders")
        self.orders = self.report["tables"][0]

    def test_large_and_month_is_the_finest_fitting_grain(self):
        self.assertEqual(self.orders["size_class"], "large")
        ts = by_name(self.orders["time_columns"], "column", "order_ts")
        self.assertEqual(ts["finest_fitting_grain"], "MONTH")
        day = by_name(ts["grains"], "grain", "DAY")
        month = by_name(ts["grains"], "grain", "MONTH")
        self.assertLess(day["partition_mb"], 128)
        self.assertGreaterEqual(month["partition_mb"], 128)

    def test_target_file_size_moves_the_grain(self):
        report = run(scale_orders(load_facts(), 20000), "--table", "orders", "--target-file-mb", "64")
        ts = by_name(report["tables"][0]["time_columns"], "column", "order_ts")
        self.assertEqual(ts["finest_fitting_grain"], "DAY")

    def test_max_partitions_rules_out_fine_grains(self):
        report = run(scale_orders(load_facts(), 20000), "--table", "orders",
                     "--target-file-mb", "64", "--max-partitions", "100")
        ts = by_name(report["tables"][0]["time_columns"], "column", "order_ts")
        self.assertEqual(ts["finest_fitting_grain"], "MONTH")

    def test_bucket_count_is_a_power_of_two_sized_to_files(self):
        key = by_name(self.orders["key_columns"], "column", "order_id")
        n = key["bucket_n"]
        self.assertIsNotNone(n)
        self.assertEqual(n & (n - 1), 0)
        self.assertGreaterEqual(n, self.orders["estimated_mb"] / 128)
        self.assertLess(n / 2, self.orders["estimated_mb"] / 128)

    def test_low_cardinality_identity_fits_and_flags_unmeasured_skew(self):
        status = by_name(self.orders["key_columns"], "column", "status")
        self.assertTrue(status["identity_fits"])
        self.assertTrue(any("skew" in n for n in status["notes"]))


class MissingMetrics(unittest.TestCase):
    def test_without_grain_metrics_days_are_assumed_contiguous(self):
        facts = load_facts()
        for c in table(facts, "orders")["columns"]:
            if c.get("profile"):
                c["profile"]["gauges"] = [g for g in c["profile"]["gauges"]
                                          if not g["name"].startswith("iceberg_")]
        report = run(facts, "--table", "orders")
        ts = by_name(report["tables"][0]["time_columns"], "column", "order_ts")
        self.assertIsNone(ts["distinct_days"])
        self.assertEqual(ts["rate_basis"], "lifetime average")
        self.assertTrue(any("iceberg_distinct_days" in n for n in ts["notes"]))

    def test_unprofiled_table_is_reported_not_guessed(self):
        facts = load_facts()
        table(facts, "orders")["profile"] = None
        report = run(facts, "--table", "orders")
        self.assertNotIn("rows", report["tables"][0])
        self.assertTrue(any("row_count" in n for n in report["tables"][0]["notes"]))


class IcebergTypes(unittest.TestCase):
    def setUp(self):
        self.types = {t["column"]: t for t in
                      by_name(run(load_facts())["tables"], "table", "orders")["types"]}

    def test_timestamp_tz_becomes_ltz_with_a_decision_note(self):
        t = self.types["order_ts"]
        self.assertEqual(t["snowflake_type"], "TIMESTAMP_TZ")
        self.assertEqual(t["iceberg_type"], "TIMESTAMP_LTZ(6)")
        self.assertTrue(t["notes"])

    def test_integer_source_maps_to_long_without_a_note(self):
        t = self.types["order_id"]
        self.assertEqual(t["iceberg_type"], "NUMBER(19,0)")
        self.assertEqual(t["notes"], [])

    def test_decimal_without_precision_is_flagged(self):
        t = self.types["amount"]
        self.assertEqual(t["iceberg_type"], "NUMBER(38,0)")
        self.assertTrue(any("drops decimals" in n for n in t["notes"]))

    def test_strings_become_unbounded_varchar(self):
        self.assertEqual(self.types["status"]["iceberg_type"], "VARCHAR")

    def test_column_shapes(self):
        col = {"type": {"name": "NUMBER", "precision": 40, "scale": 2},
               "mappedType": {"name": "NUMBER", "precision": 40, "scale": 2}}
        ice, notes = iceberg_sizing.iceberg_type(col)
        self.assertEqual(ice, "NUMBER(38,2)")
        self.assertTrue(notes)
        variant = {"type": {"name": "JSON"}, "mappedType": {"name": "VARIANT"}}
        self.assertTrue(any("ICEBERG_VERSION = 3" in n for n in iceberg_sizing.iceberg_type(variant)[1]))


class CommandLine(unittest.TestCase):
    """Runs the script as a subprocess, the way the skills do."""

    def call(self, *args, env=None):
        return subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True,
                              env=env, timeout=60)

    def test_text_output_is_ascii(self):
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        proc = self.call(FIXTURE, "--format", "text", "--today", TODAY, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc.stdout.decode("ascii")  # raises if any non-ASCII byte slipped in

    def test_unknown_table_exits_3(self):
        proc = self.call(FIXTURE, "--table", "nope")
        self.assertEqual(proc.returncode, 3)
        self.assertIn(b"nope", proc.stderr)

    def test_missing_file_exits_3(self):
        self.assertEqual(self.call(os.path.join(HERE, "no-such-file.json")).returncode, 3)

    def test_bad_today_exits_2(self):
        self.assertEqual(self.call(FIXTURE, "--today", "2026-13-40").returncode, 2)

    def test_table_filter_is_case_insensitive(self):
        proc = self.call(FIXTURE, "--table", "ORDERS", "--today", TODAY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([t["table"] for t in json.loads(proc.stdout)["tables"]], ["orders"])



class ReleaseFacts(unittest.TestCase):
    """fixtures/release-0.122.1-sqlite-facts.json is what the published Toolkit CLI 0.122.1
    rendered in the tier 1 smoke run on 2026-12-21: .github/tier1/snowflake-iceberg-design/
    legacy.sql profiled with config/iceberg-profile.conf. It pins the release's snapshot shape,
    where the fixture above came from a development build."""

    def setUp(self):
        path = os.path.join(HERE, "fixtures", "release-0.122.1-sqlite-facts.json")
        with open(path, encoding="utf-8") as f:
            report = run(json.load(f), "--today", "2026-12-21")
        self.tables = {t["table"]: t for t in report["tables"]}

    def test_every_table_is_sized(self):
        self.assertEqual({n: t["rows"] for n, t in self.tables.items()},
                         {"customer": 200, "orders": 5000, "region": 3})
        self.assertEqual({t["size_class"] for t in self.tables.values()}, {"small"})

    def test_grain_metrics_come_through_the_release(self):
        order_date = by_name(self.tables["orders"]["time_columns"], "column", "order_date")
        self.assertEqual((order_date["distinct_days"], order_date["rows_last_365d"]), (942, 1440))
        self.assertLess(order_date["distinct_days"], order_date["span_days"])
        self.assertEqual(order_date["rate_basis"], "last 365 days")

    def test_types_and_notes(self):
        types = {c["column"]: c["iceberg_type"] for c in self.tables["orders"]["types"]}
        self.assertEqual(types["shipped_at"], "TIMESTAMP_LTZ(6)")
        self.assertEqual(types["amount"], "NUMBER(38,0)")
        self.assertIn("no DATE/TIMESTAMP column: no time partition possible",
                      self.tables["region"]["notes"])

if __name__ == "__main__":
    unittest.main()

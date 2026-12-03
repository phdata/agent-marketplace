#!/usr/bin/env python3
"""
iceberg_sizing.py - turn a legacy-table profile into the numbers an Iceberg layout is chosen from.

Usage (run with whichever Python 3 is on PATH - `python3` on macOS/Linux, `python` or `py -3` on
Windows; standard library only):

    python3 iceberg_sizing.py <facts.json> [--table NAME ...] [--format json|text]
        [--compression 4] [--target-file-mb 128] [--min-files-per-partition 1]
        [--small-table-mb 1024] [--max-partitions 10000] [--today YYYY-MM-DD]

<facts.json> is what `toolkit ds codegen <ds>:profile:<ts> --target snowflake` renders from this
plugin's templates/facts template: the profile snapshot as the toolkit wrote it, plus each
column's Snowflake `mappedType`. Nothing here re-reads the legacy database or re-parses its DDL;
this script only does arithmetic on what the toolkit measured, so the agent does not do it in
its head.

For each table it reports:

  size       rows, an estimated row width, and an estimated compressed size. The width comes
             from the mapped types and the profiled string lengths; the compressed size divides
             by --compression (raw-to-Parquet ratio, default 4). Both are ESTIMATES: the legacy
             database's own storage size says little about Parquet size, so the ratio is an
             assumption to show the user, not a fact.
  time       for every DATE/TIMESTAMP column: span, distinct days (iceberg_distinct_days, from
             config/iceberg-profile.conf), recent load rate (iceberg_rows_last_365d), and the
             estimated size and count of HOUR/DAY/MONTH/YEAR partitions, plus the finest grain
             whose partitions still fill --min-files-per-partition files of --target-file-mb.
  keys       for every other profiled column: cardinality, nulls, and whether an identity
             partition or a BUCKET(n) transform would produce files of a sensible size.
  types      the Snowflake type each column maps to, the type to declare on a Snowflake-managed
             Iceberg table, and why the two differ. The toolkit's type-info has no Iceberg target
             yet (legacy sources map only to `snowflake`), so this is the narrow post-processing
             step from the Snowflake type to the Iceberg subset of it.

A missing metric is reported as null with a note, never guessed: a column whose type name the
overlay does not list has no distinct-day count, and the time analysis falls back to min/max.

Exit codes: 0 ok, 2 usage, 3 facts file missing/unreadable or a --table not found.
"""

import argparse
import datetime
import json
import math
import re
import sys

MB = 1024.0 * 1024.0
DAYS_PER_MONTH = 365.25 / 12.0
DAYS_PER_YEAR = 365.25

TIME_TYPES = {"DATE", "DATETIME", "TIMESTAMP", "TIMESTAMP_NTZ", "TIMESTAMP_LTZ", "TIMESTAMP_TZ",
              "TIMESTAMPNTZ", "TIMESTAMPLTZ", "TIMESTAMPTZ"}
NUMERIC_TYPES = {"NUMBER", "DECIMAL", "NUMERIC", "INT", "INTEGER", "BIGINT", "SMALLINT",
                 "TINYINT", "BYTEINT"}
INTEGER_SOURCE_TYPES = {"INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT", "BYTEINT", "INT2",
                        "INT4", "INT8", "INT UNSIGNED", "MEDIUMINT", "LONG"}
FLOAT_TYPES = {"FLOAT", "FLOAT4", "FLOAT8", "DOUBLE", "DOUBLE PRECISION", "REAL"}
TEXT_TYPES = {"TEXT", "VARCHAR", "CHAR", "CHARACTER", "STRING", "NCHAR", "NVARCHAR", "NVARCHAR2"}
BINARY_TYPES = {"BINARY", "VARBINARY"}
SEMI_TYPES = {"VARIANT", "OBJECT", "ARRAY"}
GEO_TYPES = {"GEOGRAPHY", "GEOMETRY"}
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def fail(code, message):
    sys.stderr.write("iceberg_sizing: " + message + "\n")
    sys.exit(code)


def gauges(obj):
    profile = (obj or {}).get("profile") or {}
    return {g.get("name"): g.get("value") for g in profile.get("gauges") or []}


def histograms(obj):
    profile = (obj or {}).get("profile") or {}
    return {h.get("name"): h.get("value") for h in profile.get("histograms") or []}


def num(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_date(value):
    if value is None:
        return None
    m = DATE_RE.search(str(value))
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def type_name(column):
    t = column.get("mappedType") or column.get("type") or {}
    return str(t.get("name") or "").upper().strip(), t


def source_type(column):
    t = column.get("type") or {}
    name = str(t.get("name") or "")
    p, s, l = t.get("precision") or 0, t.get("scale") or 0, t.get("length") or 0
    if p:
        return "%s(%d,%d)" % (name, p, s)
    if l:
        return "%s(%d)" % (name, l)
    return name


def column_width(column, g):
    """Estimated uncompressed bytes per non-null value."""
    name, t = type_name(column)
    precision = t.get("precision") or 0
    if name in NUMERIC_TYPES:
        return 16.0 if precision > 18 else 8.0, None
    if name in FLOAT_TYPES:
        return 8.0, None
    if name == "BOOLEAN":
        return 1.0, None
    if name == "DATE":
        return 4.0, None
    if name in TIME_TYPES or name == "TIME":
        return 8.0, None
    if name in TEXT_TYPES or name in BINARY_TYPES:
        mean = num(g.get("mean_length"))
        if mean is not None:
            return max(mean, 1.0), None
        lo, hi = num(g.get("min_length")), num(g.get("max_length"))
        if lo is not None and hi is not None:
            return max((lo + hi) / 2.0, 1.0), "width from (min_length+max_length)/2"
        length = t.get("length") or 0
        if 0 < length <= 256:
            return float(length) / 2.0, "width guessed as half the declared length"
        return 32.0, "width guessed (no length metrics)"
    if name in SEMI_TYPES or name in GEO_TYPES:
        return 256.0, "width guessed for semi-structured/geo"
    return 16.0, "width guessed for type " + name


def iceberg_type(column):
    """Type to declare on a Snowflake-managed Iceberg table, and the notes behind it."""
    name, t = type_name(column)
    precision, scale = t.get("precision") or 0, t.get("scale") or 0
    notes = []
    if name in NUMERIC_TYPES:
        if precision > 38:
            notes.append("precision %d exceeds 38: Iceberg decimals stop at 38" % precision)
            return "NUMBER(38,%d)" % min(scale, 37), notes
        if precision <= 0:
            src = str((column.get("type") or {}).get("name") or "").upper()
            if src in INTEGER_SOURCE_TYPES:
                # Snowflake documents NUMBER(19,0) as the counterpart of Iceberg `long`, and
                # NUMBER(10,0) of `int`; which Iceberg type NUMBER(38,0) writes is not stated.
                # 19 digits holds every signed 64-bit source integer, so it never overflows.
                return "NUMBER(19,0)", notes
            notes.append("precision/scale not captured by the scan (source type %s): "
                         "NUMBER alone means NUMBER(38,0) and drops decimals - "
                         "confirm the real precision and scale" % source_type(column))
            return "NUMBER(38,0)", notes
        return "NUMBER(%d,%d)" % (precision, scale), notes
    if name in FLOAT_TYPES:
        return "FLOAT", notes
    if name == "BOOLEAN":
        return "BOOLEAN", notes
    if name in TEXT_TYPES:
        if t.get("length") and t.get("length") != 134217728:
            notes.append("length dropped: Iceberg strings are unbounded, and 134217728 is the "
                         "only length Snowflake accepts on an Iceberg VARCHAR")
        return "VARCHAR", notes
    if name in BINARY_TYPES:
        return "BINARY", notes
    if name == "DATE":
        return "DATE", notes
    if name == "TIME":
        return "TIME(6)", notes
    if name in ("TIMESTAMP_TZ", "TIMESTAMPTZ"):
        notes.append("Iceberg has no TIMESTAMP_TZ: TIMESTAMP_LTZ(6) keeps the instant and drops "
                     "the offset; TIMESTAMP_NTZ(6) keeps wall-clock time - pick per column")
        return "TIMESTAMP_LTZ(6)", notes
    if name in ("TIMESTAMP_LTZ", "TIMESTAMPLTZ"):
        return "TIMESTAMP_LTZ(6)", notes
    if name in TIME_TYPES:
        return "TIMESTAMP_NTZ(6)", notes
    if name in SEMI_TYPES:
        notes.append("semi-structured: VARIANT needs ICEBERG_VERSION = 3 (and Spark 4+ to read); "
                     "prefer a structured OBJECT/ARRAY type when the shape is known")
        return name, notes
    if name in GEO_TYPES:
        notes.append("%s needs ICEBERG_VERSION = 3" % name)
        return name, notes
    notes.append("no Iceberg rule for Snowflake type %s: check the Iceberg data types page" % name)
    return name or "UNKNOWN", notes


def skew(hist):
    """max/mean of the equal-width distribution histogram, when the profiler collected one."""
    for name, values in hist.items():
        if name and str(name).startswith("distribution") and values:
            counts = [num(v) or 0.0 for v in values]
            mean = sum(counts) / len(counts)
            if mean > 0:
                return round(max(counts) / mean, 2)
    return None


def finest_grain(grains, target_mb, min_files, max_partitions):
    for g in grains:
        if g["partition_mb"] is None:
            continue
        if g["partition_mb"] >= target_mb * min_files and g["partitions_over_span"] <= max_partitions:
            return g["grain"]
    return None


def analyse_time(column, g, rows, mb_per_row, args, today):
    name, _ = type_name(column)
    notes = []
    nulls = num(g.get("null_count")) or 0.0
    non_null = max(rows - nulls, 0.0)
    lo, hi = parse_date(g.get("min")), parse_date(g.get("max"))
    span = (hi - lo).days + 1 if lo and hi else None
    distinct_days = num(g.get("iceberg_distinct_days"))
    recent = num(g.get("iceberg_rows_last_365d"))
    if distinct_days is None:
        notes.append("no iceberg_distinct_days metric (type not listed in the overlay, or the "
                     "overlay was not installed): days assumed contiguous between min and max")
    if span is None:
        notes.append("min/max not parseable as dates")

    days_with_data = distinct_days if distinct_days else span
    lifetime_rate = non_null / days_with_data if days_with_data else None
    rate, basis = lifetime_rate, "lifetime average"
    if recent and recent > 0 and lo:
        window = max(min(365, (today - lo).days + 1), 1)
        rate, basis = recent / float(window), "last %d days" % window
    elif recent == 0:
        notes.append("no rows dated in the last 365 days: sized on the lifetime average; if the "
                     "table is still loaded, the date column may not be the load date")

    future = hi is not None and hi > today
    if future:
        notes.append("max date is in the future (%s): an end/expiry date, not an event date?" % hi)

    grains = []
    if rate is not None and span:
        per_day_mb = rate * mb_per_row
        partitions_day = days_with_data
        defs = []
        if name != "DATE":
            defs.append(("HOUR", per_day_mb / 24.0, partitions_day * 24))
        defs += [("DAY", per_day_mb, partitions_day),
                 ("MONTH", per_day_mb * DAYS_PER_MONTH, max(span / DAYS_PER_MONTH, 1.0)),
                 ("YEAR", per_day_mb * DAYS_PER_YEAR, max(span / DAYS_PER_YEAR, 1.0))]
        for grain, part_mb, count in defs:
            grains.append({
                "grain": grain,
                "partition_mb": round(part_mb, 2),
                "files_per_partition": round(part_mb / args.target_file_mb, 2),
                "partitions_over_span": int(math.ceil(count)),
                "partitions_per_year": int(math.ceil(DAYS_PER_YEAR * {"HOUR": 24.0, "DAY": 1.0,
                                           "MONTH": 1 / DAYS_PER_MONTH, "YEAR": 1 / DAYS_PER_YEAR}[grain]
                                           * (days_with_data / span if span else 1.0))),
            })
        if name != "DATE":
            notes.append("HOUR assumes rows spread evenly across the day")

    return {
        "column": column.get("name"),
        "source_type": source_type(column),
        "mapped_type": name,
        "nullable": column.get("nullable"),
        "null_fraction": round(nulls / rows, 4) if rows else None,
        "min": g.get("min"),
        "max": g.get("max"),
        "span_days": span,
        "distinct_days": int(distinct_days) if distinct_days is not None else None,
        "day_coverage": round(distinct_days / span, 3) if distinct_days and span else None,
        "rows_last_365d": int(recent) if recent is not None else None,
        "rows_per_day": round(rate, 1) if rate is not None else None,
        "rate_basis": basis,
        "skew_max_over_mean": skew(histograms(column)),
        "grains": grains,
        "finest_fitting_grain": finest_grain(grains, args.target_file_mb,
                                             args.min_files_per_partition, args.max_partitions),
        "notes": notes,
    }


def analyse_key(column, g, rows, est_mb, args):
    name, _ = type_name(column)
    distinct = num(g.get("distinct_count"))
    if distinct is None:
        return None
    nulls = num(g.get("null_count")) or 0.0
    out = {
        "column": column.get("name"),
        "source_type": source_type(column),
        "mapped_type": name,
        "primary_key": bool(column.get("primaryKey")),
        "source_partition_key": bool(column.get("partitionKey")),
        "distinct": int(distinct),
        "distinct_ratio": round(distinct / rows, 4) if rows else None,
        "null_fraction": round(nulls / rows, 4) if rows else None,
        "max_length": g.get("max_length"),
        "skew_max_over_mean": skew(histograms(column)),
        "identity_partition_mb": None,
        "identity_fits": False,
        "bucket_n": None,
        "bucket_mb": None,
        "notes": [],
    }
    if distinct > 0:
        per_value = est_mb / distinct
        out["identity_partition_mb"] = round(per_value, 2)
        out["identity_fits"] = (per_value >= args.target_file_mb * args.min_files_per_partition
                                and distinct <= args.max_partitions)
        if out["identity_fits"] and name in TEXT_TYPES:
            out["notes"].append("top_values has no counts: identity-partition skew on this text "
                                "column is unmeasured")
    if name in FLOAT_TYPES:
        out["notes"].append("float column: a poor partition source (identity on floats behaves "
                            "differently across engines with hierarchical layout)")
    files = est_mb / args.target_file_mb
    if files >= 2:
        n = 2 ** int(math.ceil(math.log(files, 2)))
        if distinct >= 10 * n:
            out["bucket_n"] = n
            out["bucket_mb"] = round(est_mb / n, 2)
    ml = num(g.get("max_length"))
    if ml is not None and ml > 1024:
        out["notes"].append("values up to %d bytes: identity/truncate output must stay under "
                            "Snowflake's 1024-byte per-row partition limit" % ml)
    return out


def analyse_table(table, args, today):
    tg = gauges(table)
    rows = num(tg.get("row_count"))
    name = table.get("qualifiedName") or table.get("name")
    result = {"table": name, "notes": []}
    if rows is None:
        result["notes"].append("no row_count: the table was scanned but not profiled")
        return result
    width_notes = []
    row_width = 0.0
    types = []
    for column in table.get("columns") or []:
        g = gauges(column)
        width, note = column_width(column, g)
        nulls = num(g.get("null_count")) or 0.0
        frac = (1.0 - nulls / rows) if rows else 1.0
        row_width += width * frac
        if note:
            width_notes.append("%s: %s" % (column.get("name"), note))
        ice, notes = iceberg_type(column)
        types.append({"column": column.get("name"), "source_type": source_type(column),
                      "snowflake_type": type_name(column)[0], "iceberg_type": ice,
                      "nullable": column.get("nullable"), "notes": notes})
    raw_mb = rows * row_width / MB
    est_mb = raw_mb / args.compression
    mb_per_row = est_mb / rows if rows else 0.0

    if est_mb < args.small_table_mb:
        size_class = "small"
    elif est_mb < 100 * 1024:
        size_class = "medium"
    else:
        size_class = "large"

    time_cols, key_cols = [], []
    for column in table.get("columns") or []:
        g = gauges(column)
        tname, _ = type_name(column)
        if tname in TIME_TYPES:
            time_cols.append(analyse_time(column, g, rows, mb_per_row, args, today))
        else:
            k = analyse_key(column, g, rows, est_mb, args)
            if k:
                key_cols.append(k)

    pk = [c for c in (table.get("constraints") or []) if c.get("type") == "PRIMARY_KEY"]
    result.update({
        "rows": int(rows),
        "row_width_bytes": round(row_width, 1),
        "raw_mb": round(raw_mb, 1),
        "estimated_mb": round(est_mb, 1),
        "estimated_files": int(math.ceil(est_mb / args.target_file_mb)) if est_mb else 0,
        "size_class": size_class,
        "primary_key": pk[0].get("columns") if pk else None,
        "time_columns": time_cols,
        "key_columns": key_cols,
        "types": types,
        "width_notes": width_notes,
    })
    if not time_cols:
        result["notes"].append("no DATE/TIMESTAMP column: no time partition possible")
    return result


def text_report(report):
    a = report["assumptions"]
    lines = ["assumptions: compression %.1fx, target file %d MB, >= %s file(s) per partition, "
             "small < %d MB, max %d partitions, today %s"
             % (a["compression"], a["target_file_mb"], a["min_files_per_partition"],
                a["small_table_mb"], a["max_partitions"], a["today"]), ""]
    for t in report["tables"]:
        if "rows" not in t:
            lines.append("%s: %s" % (t["table"], "; ".join(t["notes"])))
            continue
        lines.append("%s  rows=%d  width~%.0fB  est=%.1f MB (%s, ~%d files)  pk=%s"
                     % (t["table"], t["rows"], t["row_width_bytes"], t["estimated_mb"],
                        t["size_class"], t["estimated_files"], t["primary_key"]))
        for c in t["time_columns"]:
            lines.append("  time %-24s days=%s/%s rows/day=%s (%s) -> finest fitting grain: %s"
                         % (c["column"], c["distinct_days"], c["span_days"], c["rows_per_day"],
                            c["rate_basis"], c["finest_fitting_grain"]))
            for gr in c["grains"]:
                lines.append("       %-5s %10.2f MB/partition  %8.2f files  %7d partitions"
                             % (gr["grain"], gr["partition_mb"], gr["files_per_partition"],
                                gr["partitions_over_span"]))
            for n in c["notes"]:
                lines.append("       note: " + n)
        for k in t["key_columns"]:
            flags = []
            if k["primary_key"]:
                flags.append("pk")
            if k["source_partition_key"]:
                flags.append("legacy partition key")
            if k["identity_fits"]:
                flags.append("identity fits (%.1f MB/value)" % k["identity_partition_mb"])
            if k["bucket_n"]:
                flags.append("BUCKET(%d) ~%.1f MB" % (k["bucket_n"], k["bucket_mb"]))
            lines.append("  key  %-24s distinct=%d ratio=%s nulls=%s %s"
                         % (k["column"], k["distinct"], k["distinct_ratio"], k["null_fraction"],
                            " ".join(flags)))
            for n in k["notes"]:
                lines.append("       note: " + n)
        changed = [x for x in t["types"] if x["notes"]]
        for x in changed:
            lines.append("  type %-24s %s -> %s: %s" % (x["column"], x["snowflake_type"],
                                                       x["iceberg_type"], "; ".join(x["notes"])))
        for n in t["notes"]:
            lines.append("  note: " + n)
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description="Size legacy tables for Snowflake-managed Iceberg.")
    p.add_argument("facts")
    p.add_argument("--table", action="append", default=[],
                   help="limit to this table (name or qualified name, case-insensitive); repeatable")
    p.add_argument("--format", choices=["json", "text"], default="json")
    p.add_argument("--compression", type=float, default=4.0,
                   help="raw-to-Parquet size ratio (default 4)")
    p.add_argument("--target-file-mb", type=float, default=128.0,
                   help="data file size to size partitions for (Snowflake allows up to 128)")
    p.add_argument("--min-files-per-partition", type=float, default=1.0)
    p.add_argument("--small-table-mb", type=float, default=1024.0)
    p.add_argument("--max-partitions", type=int, default=10000)
    p.add_argument("--today", help="YYYY-MM-DD; defaults to the current date")
    args = p.parse_args(argv)
    if args.compression <= 0 or args.target_file_mb <= 0:
        fail(2, "--compression and --target-file-mb must be positive")

    try:
        with open(args.facts, encoding="utf-8") as f:
            facts = json.load(f)
    except (OSError, ValueError) as e:
        fail(3, "cannot read %s: %s" % (args.facts, e))

    today = parse_date(args.today) if args.today else datetime.date.today()
    if today is None:
        fail(2, "--today must be YYYY-MM-DD")

    tables = facts.get("tables") or []
    if args.table:
        wanted = {w.lower() for w in args.table}
        tables = [t for t in tables
                  if str(t.get("name", "")).lower() in wanted
                  or str(t.get("qualifiedName", "")).lower() in wanted]
        found = {str(t.get("name", "")).lower() for t in tables} | \
                {str(t.get("qualifiedName", "")).lower() for t in tables}
        missing = sorted(wanted - found)
        if missing:
            fail(3, "table(s) not in the facts file: " + ", ".join(missing))

    report = {
        "source_datasource": facts.get("source_datasource"),
        "assumptions": {
            "compression": args.compression,
            "target_file_mb": args.target_file_mb,
            "min_files_per_partition": args.min_files_per_partition,
            "small_table_mb": args.small_table_mb,
            "max_partitions": args.max_partitions,
            "today": today.isoformat(),
        },
        "tables": [analyse_table(t, args, today) for t in tables],
    }
    if args.format == "text":
        sys.stdout.write(text_report(report) + "\n")
    else:
        sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

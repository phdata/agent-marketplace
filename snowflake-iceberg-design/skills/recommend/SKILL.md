---
name: recommend
description: Recommend the layout of Snowflake-managed Iceberg tables for legacy tables being migrated, from a toolkit profile snapshot plus lineage when there is one. Chooses partition (a DAY/MONTH/YEAR/HOUR, BUCKET, TRUNCATE or identity transform), CLUSTER BY, or neither for each table, a permanent choice in Snowflake. Also sets the target file size and Iceberg-safe column types, writes a report with the evidence, and renders CREATE ICEBERG TABLE DDL. Use after /snowflake-iceberg-design:profile, when asked how to partition or cluster an Iceberg table in Snowflake, when the user shares iceberg_sizing output or a table profile and asks what layout to use, or when they want CREATE ICEBERG TABLE DDL for migrated tables.
---

# Recommend: profile + lineage → layouts, report and DDL

Second half of the design; `/snowflake-iceberg-design:profile` makes the snapshot it reads.
Snowflake-managed Iceberg tables only (`CATALOG = 'SNOWFLAKE'`). Glue-catalog tables need DDL in
another dialect and a type mapping the toolkit does not have yet; say so if asked.

Read `references/partitioning-rubric.md` before deciding anything. The facts it relies on, with
sources, are in `references/snowflake-iceberg-facts.md`. This plugin's files sit two levels up
from this skill's directory.

## The rule that shapes this skill

A Snowflake Iceberg table is **partitioned, clustered, or neither**, and a table that has ever
been partitioned can never be clustered. So the user confirms every partitioned layout,
table by table, before its DDL exists. The DDL template enforces this: it refuses to render a
partitioned table whose recommendation lacks `decision.confirmed_by_user: true`.

## Step 0: preflight

```bash
TOOLKIT_CHECK="<absolute path from the toolkit-core SessionStart hook>"
python3 "$TOOLKIT_CHECK" --level project || exit
PROJ="$(python3 "$TOOLKIT_CHECK" --project-dir)"
OUT="$PROJ/iceberg-design/<ds>"
```

A profile snapshot must exist (`ls "$PROJ/tools/ds/snapshots/profile/" | grep _<ds>.json`). If
there is none, or it predates the grain metrics, go to `/snowflake-iceberg-design:profile`.

## Step 1: facts and sizing

```bash
toolkit ds codegen <ds>:profile:latest --target snowflake \
  --templates <plugin>/templates/facts -o "$OUT/facts"
python3 <plugin>/scripts/iceberg_sizing.py "$OUT/facts/iceberg-facts.json" > "$OUT/sizing.json"
python3 <plugin>/scripts/iceberg_sizing.py "$OUT/facts/iceberg-facts.json" --format text
```

`ds codegen` reads the snapshot without connecting, but every `${ENV_VAR}` in `toolkit.conf`
must still resolve (placeholders are fine). `--target snowflake` adds each column's Snowflake
type next to its legacy type. The sizing script does the arithmetic so you don't: estimated
compressed size, per-grain partition sizes, bucket counts, and the Iceberg type for each column.
Limit it with `--table NAME`. Its defaults are a 4x raw-to-Parquet ratio and 128 MB files
(Snowflake's maximum), with at least one file per partition. Show the user these assumptions; the
flags change them.

Read the text output to the user grouped by `size_class`. Small tables get no layout (rubric
section 1), so list them and move on: most of the conversation belongs to the large ones.

## Step 2: lineage evidence (when there is any)

If a lineage store already exists for the legacy datasource (built by `ds lineage`), for each
medium or large table:

```bash
toolkit ds lineage <ds> --table <qualified table>
```

Read three sections:
- **Column Usage**: per-column counts of select, filter, join, group and order. Filter and join
  counts are the strongest signal for which column the layout should serve.
- **Reader Queries**: the SQL itself. Read the WHERE clauses for range filters (the shape that
  suits partitions) versus equality filters (identity, bucket or cluster).
- **Writer Queries**: how the table is loaded: append by date, MERGE, truncate-and-reload.

How much the counts mean depends on where the SQL came from (rubric section 5). Counts from
SQL scripts count the queries that mention a column, not how often they run. Only
Snowflake and Databricks have live query history. No lineage store: say so and rely on Step 3.

## Step 3: ask the questions only the user can answer

Ask once, for all the medium and large tables together. Do not ask table by table.

1. **Who reads each table after migration**: Snowflake only, or also Spark, Trino, Athena or Glue
   jobs (including a planned move to the Glue catalog)? This decides partition versus cluster.
2. **How is it loaded**: nightly append, MERGE/upsert, full reload, streaming? By which date
   column? Through `COPY INTO` or Snowpipe? Both have limited support on partitioned tables.
3. **Is data purged or restated by period**: retention windows, month-end restatements?
4. **Main filters**, where lineage did not show them.
5. **Target names**: database, schema, external volume, and a base-location convention.
6. **Type decisions** the sizing script flagged:
   - `TIMESTAMP_TZ` → `LTZ` (keep the instant) or `NTZ` (keep the wall-clock time)
   - decimals whose precision the scan did not capture
   - semi-structured columns that would need `ICEBERG_VERSION = 3`

The sizing output flags any column the scan reports as a legacy partition key
(`source_partition_key`). No DDL is collected: everything else about the legacy layout comes
from the user. Rubric section 6 says how to read a legacy scheme either way.

## Step 4: decide, then confirm

Apply the rubric to each table and present one table to the user:

| table | est. size | layout | spec / key | why | alternative | confidence |
|---|---|---|---|---|---|---|

- Every **partition** row needs its positive reason (rubric section 2), and the sentence "can
  never be clustered afterwards". Get an explicit yes for each partitioned table. A yes for the
  batch is fine only if the user gives it knowingly.
- Every **cluster** row says Automatic Clustering is billed and has to be enabled.
- Every **neither** row says why: small, no selective filter, or evidence too thin.
- When the evidence is thin, say so in the confidence column. Do not invent certainty.

The user may change any row. Re-check a changed row against the rubric limits: fitting grain,
the 1024-byte limit, and bucket counts.

## Step 5: write the recommendations and render the DDL

Write one `"$OUT/recommendations/<table>.json"` per table, in the format of
`references/recommendation-format.md`:
- column types from the sizing output's `iceberg_type`, overridden by the user's Step 3 decisions
- the `decision` block filled in: reasons, evidence with numbers, rejected alternatives,
  assumptions, confidence, `confirmed_by_user`, open questions

Then:

```bash
toolkit codegen template "$OUT/recommendations" <plugin>/templates/ddl "$OUT/ddl"
```

**The output directory must be its own.** `codegen template` defaults to REPLACE mode and clears
its output path first, so never point it at `recommendations/` or anything that holds inputs.
It writes `<table>-create_iceberg_table.sql` per file.

If a render fails, the template is enforcing a rule: partition and cluster together, a
partitioned table without confirmation, a bad `TARGET_FILE_SIZE`, or a strategy that disagrees
with its lists. Fix the recommendation, not the template.

## Step 6: the report

Write `"$OUT/report.md"` for the people who will review and run this:
- the assumptions
- one section per table: legacy table → target, layout, reasons with numbers, alternatives,
  confidence, column type changes, open questions
- a closing caveats list:
  - `GET_DDL` omits `PARTITION BY`, so verify partitioning another way
  - `COPY INTO`/Snowpipe limits on partitioned tables
  - Automatic Clustering cost
  - partition evolution changes only new data
  - the date the Snowflake facts were checked (in `references/snowflake-iceberg-facts.md`)

This is a document for others. Offer to publish it as a page when the user is going to share it.

## Step 7: running the DDL (only when asked)

Creating tables is the user's call. If they ask, run each file through a Snowflake datasource
with `toolkit ds exec`, one table at a time, after showing which account, database and schema it
will hit. Never run it as part of producing the recommendation.

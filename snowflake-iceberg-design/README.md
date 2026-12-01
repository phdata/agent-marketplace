# snowflake-iceberg-design

Design **Snowflake-managed Apache Iceberg tables** for data migrating out of a legacy database.
It profiles the legacy tables with the phData Toolkit, sizes them, and recommends one of three
layouts for each table:

- a `PARTITION BY` transform
- `CLUSTER BY`
- neither

It also sets each table's target file size and Iceberg-safe column types. Every choice comes with
its evidence, and the plugin renders ready-to-run `CREATE ICEBERG TABLE` DDL.

Free path: no LLM call inside the toolkit and no agent license. Profiling queries the legacy
database once per table; everything after that works off the snapshot on disk.

## Why the layout needs care

On a Snowflake Iceberg table, partitioning and clustering exclude each other **permanently**. A
table that has ever had partition transforms can never be clustered, even after the partition
fields are dropped. So the plugin treats partitioning as a decision the user confirms table by
table, and its DDL template refuses to render a partitioned table without that confirmation, or
with both `PARTITION BY` and `CLUSTER BY`.

## Skills

| Skill | What it does |
|---|---|
| `/snowflake-iceberg-design:profile` | Adds two time-grain metrics to the project's profile config (distinct days and rows in the last 365 days, per date/timestamp column) and runs `ds profile` on the chosen tables. |
| `/snowflake-iceberg-design:recommend` | Renders the snapshot to JSON with `ds codegen`, sizes it, reads lineage evidence (`ds lineage --table`) when there is any, interviews the user on readers and load patterns, applies the rubric, then writes per-table recommendation files, DDL (`codegen template`) and a report. |

## What is in the box

| Path | Role |
|---|---|
| `config/iceberg-profile.conf` | Profile metric overlay. Per-dialect date expressions for Oracle, SQL Server, Teradata, Db2, Netezza, PostgreSQL, Redshift, Vertica, Snowflake and SQLite. **Tested on SQLite only.** |
| `templates/facts/` | `ds codegen` template: the profile snapshot plus each column's Snowflake-mapped type, as JSON. |
| `scripts/iceberg_sizing.py` | Arithmetic over that JSON (Python 3 standard library only): estimated compressed size, partition size per HOUR/DAY/MONTH/YEAR, bucket counts, and the Iceberg type for each column. |
| `templates/ddl/` | `codegen template` template: one recommendation JSON per table in, one `CREATE ICEBERG TABLE` out, with guards. |
| `references/partitioning-rubric.md` | The decision procedure. |
| `references/snowflake-iceberg-facts.md` | The Snowflake/Iceberg facts it rests on, with links. Snapshot dated 2026-12-01. |
| `references/recommendation-format.md` | The recommendation file contract. |

Outputs land in the toolkit project under `iceberg-design/<datasource>/`:
`facts/`, `sizing.json`, `recommendations/`, `ddl/`, `report.md`.

## Limits

- **Snowflake-managed (`CATALOG = 'SNOWFLAKE'`) only.** Glue-catalog Iceberg tables need
  Spark/Athena DDL and a legacy-to-Spark type mapping the toolkit's type-info does not have yet.
- **Sizes are estimates.** Row width comes from mapped types and profiled string lengths, and
  compressed size assumes a 4x raw-to-Parquet ratio. Both are shown in every report and can be
  tuned.
- **Usage evidence is only as good as the lineage.**
  - Only Snowflake and Databricks have live query history.
  - Lineage from collected DDL or scripts counts the queries that mention a column, not how often
    they run.
  - Lineage does not record whether a filter is a range or an equality.
  - The interview fills those gaps.
- **Legacy physical design.** Only Oracle's collected DDL carries partition clauses. SQL Server
  collects no table DDL, and Teradata has no `collect remote`.

Requires `toolkit-core` (installed automatically from this marketplace).

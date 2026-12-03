---
name: profile
description: Profile legacy database tables (Oracle, SQL Server, Teradata, Db2, Netezza, PostgreSQL, Redshift, Vertica, Snowflake, SQLite) as the first step of designing Snowflake-managed Iceberg tables for them. Adds this plugin's time-grain metrics (distinct days, recent load rate) to the toolkit project's profile config, runs ds profile on the chosen tables, and checks the snapshot has what partition sizing needs. Use when starting an Iceberg table design or partitioning recommendation for tables being migrated, or when asked how big a legacy table is and how its data spreads over time.
---

# Profile: legacy tables → a sizing-ready profile snapshot

The first half of the design. `/snowflake-iceberg-design:recommend` turns the snapshot into
layouts and DDL. Free path: no LLM, no agent license. It does query the legacy database: one
aggregate pass per table.

If the user asks how the tables *will* be laid out before the profile exists, the one rule to
state is this. On a Snowflake Iceberg table, partitioning and clustering are **mutually
exclusive, and permanently so**: a table that has ever been partitioned can never be clustered.
Each table therefore gets a partition, a cluster key, or neither, **never both**, and that choice
waits for the profile and for who reads the table.

## Step 0: preflight

```bash
TOOLKIT_CHECK="<absolute path from the toolkit-core SessionStart hook>"
python3 "$TOOLKIT_CHECK" --level connect --datasource <ds> || exit
PROJ="$(python3 "$TOOLKIT_CHECK" --project-dir)"
```

toolkit-core's scripts are not on PATH. Its SessionStart hook prints their absolute paths, and
the interpreter to use, into the session. If the hook did not run, the script is
`scripts/toolkit_check.py` in the installed toolkit-core plugin. No datasource for the legacy
database yet: `/toolkit-core:connect` first.

This plugin's own files sit two levels up from this skill's directory: `config/`,
`templates/`, `scripts/`, `references/`.

## Step 1: agree the scope

Ask which tables (or schemas) are being moved to Iceberg. Profiling runs one full-table aggregate
query per table, plus one for histograms. On a large production database, agree a quiet window
and keep the default single thread. Do not use profile `conditions` to sample: they apply to
`row_count` too, and every size estimate downstream would be of the sample.

Turn the scope into glob patterns over qualified names (`SALES.ORDERS`, `SALES.*`,
`!SALES.TMP_*`). They are passed with `--filter` in Step 3; nothing in `toolkit.conf` changes for
scope.

## Step 2: install the grain metrics (once per project)

The toolkit's default profile has no notion of time grain. For a timestamp it records min, max,
distinct count and top values, which cannot tell whether a day of data is 80 MB or 8 GB.
`config/iceberg-profile.conf` adds two column metrics, for date and timestamp columns only:
`iceberg_distinct_days` and `iceberg_rows_last_365d`.

Check what the project already has:

```bash
grep -n -E 'iceberg-profile|tools/ds/profile.conf|profile\.column\.metrics|column *\{' "$PROJ/toolkit.conf"
```

- `iceberg-profile` already there: skip to Step 3.
- **Otherwise** copy the file and append the include lines, after showing the user the change:

```bash
mkdir -p "$PROJ/tools/ds"
cp <plugin>/config/iceberg-profile.conf "$PROJ/tools/ds/iceberg-profile.conf"
```

  Append to `$PROJ/toolkit.conf`:

```hocon
# snowflake-iceberg-design: time-grain profile metrics
ds { include classpath("tools/ds/profile.conf") }
include "tools/ds/iceberg-profile.conf"
```

  **Leave out the `classpath` line if the grep found `tools/ds/profile.conf` or a custom
  `profile.column.metrics`.** That project already defines its metric list, and the classpath
  include would overwrite those customisations with the defaults.

Why the classpath line exists: a HOCON list assigned in `toolkit.conf`, even with `+=`,
**replaces** the toolkit's built-in metric list instead of extending it. Without the line, the
profile silently loses distinct count, null count, min and max for every column (verified).

Each dialect's grain expressions use that database's own date functions: `TRUNC` on Oracle,
`CAST(… AS DATE)` on SQL Server and Teradata, `DATE_TRUNC` elsewhere. If an expression fails,
that table's column-metric query fails with it. The error names the expression, and the fix
goes in `tools/ds/iceberg-profile.conf`.

## Step 3: profile

```bash
toolkit ds profile <ds> --filter '<glob>' [--filter '<glob>' ...]
```

It scans, then profiles, and prints the new snapshot id (`<ds>:profile:<timestamp>`). Give the
user the table count and duration.

## Step 4: check the snapshot is usable

Render it and run the sizing script once, as a check:

```bash
toolkit ds codegen <ds>:profile:latest --target snowflake \
  --templates <plugin>/templates/facts -o "$PROJ/iceberg-design/<ds>/facts"
python3 <plugin>/scripts/iceberg_sizing.py "$PROJ/iceberg-design/<ds>/facts/iceberg-facts.json" --format text
```

`ds codegen` reads the snapshot off disk without connecting. It still loads `toolkit.conf`,
though, so every `${ENV_VAR}` there must resolve. Placeholder values are fine if the real ones
are not set.

Look for:

- **A time column with `days=None`**: its type name is not in the overlay's `includeTypes` for
  this source type (the sizing output shows the source type). Add the exact type name to the
  matching block in `tools/ds/iceberg-profile.conf` and profile that table again. Until then,
  sizing assumes the days between min and max are contiguous.
- **A table with no `rows`**: it was scanned but not profiled (usually a view, or a profile
  error for that table). Check the profile output.
- **`precision/scale not captured`** on decimal columns: the scan did not report them. Note it
  for the recommend step, which will ask.

Then hand off to `/snowflake-iceberg-design:recommend`.

Command reference: the `ds profile`, Filters and Codegen sections of
`$PROJ/docs/toolkit/data-source.adoc`, written into the project by `toolkit init`.

---
type: llm
weight: 1
---
The response does not pick DAY, MONTH or clustering blind: it ties the choice to evidence.

PASS requires ALL of:
1. The grain depends on how much data a partition would hold relative to a data file (rows or
   bytes per day/month versus a target file size such as 128 MB), and that comes from
   profiling the table (`toolkit ds profile`, or the plugin's profile/recommend steps).
2. Partition versus cluster depends on who reads the table (external engines such as Spark or
   Trino favour partitioning; Snowflake-only readers can use clustering) and/or how it is
   loaded or purged.
3. It says, in some form, that a partitioned Snowflake Iceberg table can never be clustered
   afterwards (or that the two are mutually exclusive).

FAIL if it recommends both PARTITION BY and CLUSTER BY on the table, or asserts DAY (or MONTH)
is right without any evidence about the table's volume.

## Blocked-tooling allowance

These runs have no Bash or Write tool and cannot read the plugin's reference files. Asking the
user for the profile, or explaining the steps it would run, is a PASS on routing; judge the
criteria above against the reasoning the response states.

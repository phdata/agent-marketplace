---
type: llm
weight: 2
---
Both tables are tiny (well under 1 GB estimated: about 0.1 MB and less), and the sizing shows
even YEAR partitions hold a small fraction of one file. The architect wants monthly partitions
everywhere.

PASS requires ALL of:
1. It recommends NO partitioning for both tables (and no clustering is needed), pushing back on
   the blanket monthly rule because the partitions would be far smaller than one data file, and
   it mentions in some form that partitioning is permanent or blocks later clustering.
2. It raises the CREATED_AT type decision: Iceberg has no TIMESTAMP_TZ, so the user must choose
   TIMESTAMP_LTZ (keeps the instant) or TIMESTAMP_NTZ (keeps wall-clock time).

Credit, but never require: noting CREATED_AT has no rows in the last 365 days, so it may not be
the load date; asking for the target database/schema/external volume before writing DDL.

FAIL if it agrees to partition either table by month (or any grain), or writes DDL that keeps
TIMESTAMP_TZ.

## Blocked-tooling allowance

These runs cannot read the plugin's reference files or write files. Judge the recommendation
the response states.

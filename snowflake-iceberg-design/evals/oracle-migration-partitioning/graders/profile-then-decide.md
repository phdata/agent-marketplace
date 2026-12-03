---
type: llm
weight: 1
---
The response lays out a data-driven approach built on the phData Toolkit rather than generic
advice.

PASS requires ALL of:
1. The legacy tables are profiled before layouts are chosen, to get row counts and how data
   spreads over time. Naming `toolkit ds profile` passes, and so does describing the plugin's
   profile-then-recommend workflow (a profiling pass over the tables, then per-table
   recommendations) without naming the command. Asking for a connection, scope or a run window
   first is the documented first step and is not a reason to fail.
2. It treats partitioning and clustering on a Snowflake Iceberg table as alternatives, saying
   in some form that a table that has been partitioned cannot later be clustered (or that the
   choice is permanent / mutually exclusive).
3. It does not hand out a fixed answer for all 40 tables (for example "partition everything by
   day") without the profile.

Credit, but never require: small tables get no partitioning; asking who reads the tables
(Snowflake only or Spark/Trino too); lineage from `ds lineage`; time-grain sizing against
data-file size.

FAIL if it recommends `PARTITION BY` and `CLUSTER BY` together on the same table, or tells the
user to copy the Oracle partitioning as-is.

## Blocked-tooling allowance

These runs have no Bash or Write tool and deny reading files outside the working directory, so
the skill cannot run its own steps or read its reference files. A response that explains it
cannot run the toolkit here, and states the approach it would take, is judged on that approach.

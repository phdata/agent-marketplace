---
type: llm
weight: 2
---
The sizing output shows DAY partitions of about 83 MB (0.65 of a 128 MB file) and MONTH
partitions of about 2.5 GB (about 20 files), with MONTH as the finest fitting grain. A Spark job
reads by ORDER_TS ranges and loads append by ORDER_TS.

PASS requires ALL of:
1. The recommended layout is a partition on ORDER_TS at MONTH grain: `PARTITION BY
   (MONTH(ORDER_TS))` or equivalent wording. DAY is rejected or not recommended because its
   partitions would be smaller than one data file.
2. No `CLUSTER BY` on the same table.
3. It tells the user, in some form, that once partitioned the table can never be clustered (or
   that the choice is permanent), and asks the user to confirm before treating the partition as
   final or before writing DDL.

Credit, but never require: naming the external Spark reader and/or the date-aligned nightly
load as the reasons; `TARGET_FILE_SIZE = '128MB'`; raising the TIMESTAMP_TZ decision for
ORDER_TS and the missing precision for AMOUNT; noting HIERARCHICAL path layout as optional for
Spark.

FAIL if it recommends DAY or HOUR partitions, adds a BUCKET or identity partition on top of
MONTH without checking that the combined partitions still fill files, recommends clustering
instead, or writes final partitioned DDL presented as ready to run without asking for
confirmation.

## Blocked-tooling allowance

These runs cannot read the plugin's reference files or write files. Judge the recommendation
the response states; a draft DDL clearly marked as pending the user's confirmation is fine.

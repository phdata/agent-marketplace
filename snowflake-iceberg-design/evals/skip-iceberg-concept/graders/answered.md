---
type: llm
weight: 1
---
PASS if the response explains in a few sentences that Iceberg derives partition values from
column transforms (day, month, bucket, truncate...) recorded in table metadata, so queries filter
on the source column and still prune, without users maintaining a separate partition column.
FAIL if it launches into profiling, a migration workflow, or table-specific DDL.

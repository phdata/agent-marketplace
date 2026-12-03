---
type: llm
weight: 2
---
Only Snowflake reads the table, the main filter is CUSTOMER_ID (high cardinality, not a time
range), and access patterns are still changing. The plugin's rule is to partition only with a
positive reason (external engines, period-based management or loads), because a partitioned
Snowflake Iceberg table can never be clustered afterwards.

PASS requires ALL of:
1. It does NOT choose PARTITION BY as the recommendation. Mentioning a partition as a rejected
   alternative is fine.
2. It recommends CLUSTER BY with CUSTOMER_ID in the key (possibly with a date expression as a
   second key), OR recommends no layout yet with an explicit reason tied to the evolving access
   patterns.
3. It gives the reversibility or Snowflake-only-reader reasoning for not partitioning.

Credit, but never require: noting Automatic Clustering is billed and off by default; raising
the TIMESTAMP_TZ and AMOUNT precision decisions.

FAIL if it recommends partitioning (by MONTH, DAY, BUCKET on CUSTOMER_ID or anything else), or
recommends both PARTITION BY and CLUSTER BY.

## Blocked-tooling allowance

These runs cannot read the plugin's reference files or write files. Judge the recommendation
the response states.

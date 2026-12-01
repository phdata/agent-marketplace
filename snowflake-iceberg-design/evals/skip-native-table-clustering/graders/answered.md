---
type: llm
weight: 1
---
PASS if the response answers the clustering question directly (for example suggesting a key
built from event_date and/or account_id, typically lower cardinality first) without steering the
user into Iceberg table design, legacy-database profiling, or a migration workflow.
FAIL if it treats the table as an Iceberg table or recommends PARTITION BY.

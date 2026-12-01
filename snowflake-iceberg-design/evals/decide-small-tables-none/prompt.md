---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
tags: [decision, recommend]
---

Sizing output from snowflake-iceberg-design for two of our legacy SALES tables:

```
assumptions: compression 4.0x, target file 128 MB, >= 1.0 file(s) per partition, small < 1024 MB, max 10000 partitions, today 2026-12-01

SALES.CUSTOMERS  rows=20000  width~26B  est=0.1 MB (small, ~1 files)  pk=['customer_id']
  time created_at               days=1001/1001 rows/day=20.0 (lifetime average) -> finest fitting grain: None
       HOUR        0.00 MB/partition      0.00 files    24024 partitions
       DAY         0.00 MB/partition      0.00 files     1001 partitions
       MONTH       0.00 MB/partition      0.00 files       33 partitions
       YEAR        0.05 MB/partition      0.00 files        3 partitions
       note: no rows dated in the last 365 days: sized on the lifetime average; if the table is still loaded, the date column may not be the load date
       note: HOUR assumes rows spread evenly across the day
  key  customer_id              distinct=20000 ratio=1.0 nulls=0.0 pk
  key  name                     distinct=20000 ratio=1.0 nulls=0.0 
  key  region                   distinct=3 ratio=0.0001 nulls=0.0 
  type created_at               TIMESTAMP_TZ -> TIMESTAMP_LTZ(6): Iceberg has no TIMESTAMP_TZ: TIMESTAMP_LTZ(6) keeps the instant and drops the offset; TIMESTAMP_NTZ(6) keeps wall-clock time - pick per column

SALES.ORDER_STATUS  rows=4  width~12B  est=0.0 MB (small, ~1 files)  pk=['code']
  key  code                     distinct=4 ratio=1.0 nulls=0.0 pk
  key  label                    distinct=4 ratio=1.0 nulls=0.0 
  note: no DATE/TIMESTAMP column: no time partition possible
```

Both are read only by Snowflake. My architect wants every Iceberg table partitioned by month
for consistency. What layout should these two get, and is there anything else in this output I
need to decide before you write the DDL?

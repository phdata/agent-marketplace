---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
tags: [decision, recommend]
---

Here is the sizing output from snowflake-iceberg-design for our legacy Oracle SALES.ORDERS
table:

```
assumptions: compression 4.0x, target file 128 MB, >= 1.0 file(s) per partition, small < 1024 MB, max 10000 partitions, today 2026-12-01

SALES.ORDERS  rows=12000000000  width~42B  est=120163.0 MB (large, ~939 files)  pk=['order_id']
  time order_ts                 days=1424/1424 rows/day=8301808.2 (last 365 days) -> finest fitting grain: MONTH
       HOUR        3.46 MB/partition      0.03 files    34176 partitions
       DAY        83.13 MB/partition      0.65 files     1424 partitions
       MONTH    2530.29 MB/partition     19.77 files       47 partitions
       YEAR    30363.53 MB/partition    237.22 files        4 partitions
       note: HOUR assumes rows spread evenly across the day
  time load_date                days=1424/1424 rows/day=8301808.2 (last 365 days) -> finest fitting grain: MONTH
       DAY        83.13 MB/partition      0.65 files     1424 partitions
       MONTH    2530.29 MB/partition     19.77 files       47 partitions
       YEAR    30363.53 MB/partition    237.22 files        4 partitions
  key  order_id                 distinct=12000000000 ratio=1.0 nulls=0.0 pk BUCKET(1024) ~117.3 MB
  key  customer_id              distinct=20000 ratio=0.0 nulls=0.0 BUCKET(1024) ~117.3 MB
  key  status                   distinct=4 ratio=0.0 nulls=0.0 identity fits (30040.7 MB/value)
       note: top_values has no counts: identity-partition skew on this text column is unmeasured
  key  amount                   distinct=89408 ratio=0.0 nulls=0.0 BUCKET(1024) ~117.3 MB
  type amount                   NUMBER -> NUMBER(38,0): precision/scale not captured by the scan (source type DECIMAL): NUMBER alone means NUMBER(38,0) and drops decimals - confirm the real precision and scale
  type order_ts                 TIMESTAMP_TZ -> TIMESTAMP_LTZ(6): Iceberg has no TIMESTAMP_TZ: TIMESTAMP_LTZ(6) keeps the instant and drops the offset; TIMESTAMP_NTZ(6) keeps wall-clock time - pick per column
```

Context: after the migration only Snowflake reads this table (BI dashboards). Most dashboard
queries filter on CUSTOMER_ID, a few on recent ORDER_TS ranges, and the analysts are still
changing what they look at. Nothing else touches the files. What layout should the
Snowflake-managed Iceberg table get?

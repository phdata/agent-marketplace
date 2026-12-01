# Snowflake-managed Iceberg tables: the facts the layout depends on

*Snapshot 2026-12-01, read from docs.snowflake.com, iceberg.apache.org and AWS docs that day.
Snowflake changes this area often: when a fact decides a recommendation, re-check the linked
page before telling the user something is impossible.*

## Partitioning (`PARTITION BY`)

- **GA** since 2025-10-17, for Snowflake-managed and externally managed tables
  ([release note](https://docs.snowflake.com/en/release-notes/2025/other/2025-10-17-iceberg-partitioned-writes-ga)).
- Transforms: identity (`<col>`), `BUCKET(n, col)`, `TRUNCATE(w, col)`, `YEAR`, `MONTH`, `DAY`,
  `HOUR` ([CREATE ICEBERG TABLE](https://docs.snowflake.com/en/sql-reference/sql/create-iceberg-table-snowflake)).
  `HOUR` needs a timestamp; `YEAR`/`MONTH`/`DAY` take a date or timestamp. Count/width comes first.
- Per row, the combined output of all partition transforms must stay **under 1024 bytes**
  ([Iceberg metadata and partitioning](https://docs.snowflake.com/en/user-guide/tables-iceberg-metadata)).
- `PATH_LAYOUT = HIERARCHICAL` writes Hive-style `col=value/` directories (GA 2026-06-08);
  float partition values may behave differently across engines in that layout.
- **`GET_DDL` does not include the `PARTITION BY` clause.** Never use it to check a created
  table's partitioning.
- `COPY INTO` and Snowpipe have "limited support" on partitioned tables. Snowpipe Streaming into
  partitioned Snowflake-managed tables went GA on 2026-09-24, though the support matrix on the
  metadata page still shows it unsupported. Check the load path before recommending a partition.

## Partitioning and clustering exclude each other permanently

- A partitioned table cannot be clustered, and Snowflake refuses clustering on a table that has
  *ever* had partition transforms, even after every partition field has been dropped
  ([ALTER … PARTITION BY](https://docs.snowflake.com/en/sql-reference/sql/alter-iceberg-table-partition-evolution)).
  Sorting within partitions is not supported either.
- So for each table the choice is **partition, cluster, or neither**, and choosing partition
  rules clustering out for the life of the table. Going back means creating a new table and
  reloading it.
- Clustering (`CLUSTER BY`) works only when Snowflake is the catalog. Automatic Clustering is
  **billed and off by default**
  ([manage Iceberg tables](https://docs.snowflake.com/en/user-guide/tables-iceberg-manage)).

## Partition evolution

- `ALTER ICEBERG TABLE … ADD | DROP | REPLACE PARTITION BY`, GA 2026-09-18, **Snowflake catalog
  only**. One partition field per command; existing data is not rewritten (only new writes use
  the new spec); a column in any current or past spec cannot be dropped.
- So a time grain that turns out too fine or too coarse can be changed later, and only new data
  follows the change. This does not lift the clustering restriction above.

## File size

- `TARGET_FILE_SIZE = '{ AUTO | 16MB | 32MB | 64MB | 128MB }'`, default `AUTO`; on
  Snowflake-managed tables AUTO starts at 16 MB and adjusts. Snowflake's maximum is **128 MB**.
- Data compaction is on by default and merges small files.
- For comparison: Iceberg's own default `write.target-file-size-bytes` is 512 MB
  ([Iceberg configuration](https://iceberg.apache.org/docs/latest/configuration/)); AWS
  recommends keeping Parquet files above 100 MB
  ([AWS prescriptive guidance](https://docs.aws.amazon.com/prescriptive-guidance/latest/apache-iceberg-on-aws/optimizing-read-and-write-performance.html)).
  Neither Snowflake nor Iceberg publishes a partition-size rule; the rubric's thresholds are
  this plugin's defaults, derived from file size.

## Types ([Iceberg data types](https://docs.snowflake.com/en/user-guide/tables-iceberg-data-types))

- Timestamps: microseconds (`TIMESTAMP_NTZ(6)` / `TIMESTAMP_LTZ(6)`) by default; nanoseconds need
  `ICEBERG_VERSION = 3`. **There is no `TIMESTAMP_TZ`**: it becomes `LTZ` (keeps the instant,
  drops the offset) or `NTZ` (keeps the wall-clock time).
- `VARIANT`, `GEOGRAPHY`, `GEOMETRY` need `ICEBERG_VERSION = 3` (Spark readers need Spark 4+ for
  variant). Prefer structured `OBJECT`/`ARRAY` when the shape is known.
- `VARCHAR`: the only length that may be stated is 134217728, so declare plain `VARCHAR`.
- Integers: Iceberg `int` corresponds to `NUMBER(10,0)` and `long` to `NUMBER(19,0)`; values
  outside the 32/64-bit range fail with an out-of-range error. The page notes that declaring
  `decimal(10,0)` instead of `int` creates an Iceberg decimal. It does **not** say which Iceberg
  type `NUMBER(38,0)` (Snowflake's `INT`/`BIGINT`) writes, so `iceberg_sizing.py` declares
  integer-typed source columns as `NUMBER(19,0)`: it holds any signed 64-bit value and is the
  documented `long` counterpart. Decimals stop at precision 38.
- Iceberg `float` is 32-bit and narrowing from 64-bit loses precision. The page does not say
  whether a Snowflake `FLOAT` column is written as Iceberg `float` or `double`; where precision
  matters, check before migrating.
- `FLOAT`/`DOUBLE` cannot be primary keys. Collation applies to Snowflake-managed tables only.

## DDL clause order

`CREATE [OR REPLACE] ICEBERG TABLE [IF NOT EXISTS] <name> (<columns>)`, then `PARTITION BY`,
`PATH_LAYOUT`, `CLUSTER BY`, `EXTERNAL_VOLUME = '…'`, `CATALOG = 'SNOWFLAKE'`,
`BASE_LOCATION = '…'`, `TARGET_FILE_SIZE = '…'`, …, `COMMENT = '…'`, `ICEBERG_VERSION = <n>`
(unquoted). Columns take `NOT NULL` and `COMMENT '…'`. `templates/ddl` follows this order.

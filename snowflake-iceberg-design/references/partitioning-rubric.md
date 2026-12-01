# Rubric: choosing a Snowflake-managed Iceberg table's layout

Input: one table's entry from `iceberg_sizing.py` (size, time columns, key columns, types), the
lineage evidence for it when there is any, and the user's answers about how the table is loaded
and read. Output: one recommendation per `references/recommendation-format.md`.

Facts this rests on, with sources: `references/snowflake-iceberg-facts.md`. The numbers below are
**this plugin's defaults**, not Snowflake guidance. Snowflake publishes no partition-size rule, so
every threshold here comes from data-file size and can be tuned with the sizing script's flags.

## 0. The one decision that cannot be undone

On a Snowflake-managed Iceberg table the layout is **partition, cluster, or neither**. A table
that has *ever* been partitioned can never be clustered. A partition spec can evolve, but
partitioning cannot be undone except by creating a new table and reloading it.

So:

- **Partition only with a positive reason** from section 2. Without one, choose cluster or
  neither: both can be changed or added later.
- **Never write partitioned DDL without the user's explicit yes for that table.** Show the
  evidence, the alternative, and the sentence "this table can never be clustered afterwards".

## 1. Size first

| `size_class` (estimated compressed size) | Layout |
|---|---|
| `small` (< 1 GB) | **neither**. A few files; partitions would only create small files, and Snowflake's per-file min/max pruning plus compaction already covers it. |
| `medium` (1 GB to 100 GB) | Partition only with a strong reason from section 2; cluster only for a hot, selective filter. Neither is often right. |
| `large` (> 100 GB) | Layout matters. Work through sections 2 to 4. |

The estimate assumes a 4x raw-to-Parquet ratio (`--compression`). For a table near a boundary,
re-run with 3 and 6 and say whether the answer changes.

## 2. Partition, cluster, or neither

**Reasons to partition** (each needs a time or key column that fits; see section 3):

1. **Engines other than Snowflake read the table**: Spark, Trino, Athena, Glue jobs, or a
   planned move to the Glue catalog. They prune on the partition spec and cannot use Snowflake's
   clustering. This is the strongest reason.
2. **Data is managed by period**: retention purges, or restating a whole day or month. Partitions
   line those operations up with whole files.
3. **Loads arrive by period**: a daily append, or a MERGE limited to recent dates. If the load
   date and the partition column are the same, each load touches few partitions.
4. **The legacy table was partitioned on this column for the same reason** (see section 6).
   That supports reasons 2 and 3; on its own it is not enough.

**Reasons to cluster instead**:

1. **Only Snowflake reads it.** Clustering co-locates rows for Snowflake's file pruning, and the
   key can be changed later.
2. **The selective filter is not a time range**, or it is high-cardinality (`customer_id`) or
   spans several columns. Those make poor partitions but are typical cluster keys.
3. **Access patterns are not settled yet.** Clustering is the reversible choice.

Automatic Clustering is billed and off by default. Recommending `CLUSTER BY` means recommending
that cost too, so say so.

**Reasons for neither**: small tables; tables read only by full scan or by primary-key lookup;
any table where the evidence in section 5 is too thin to choose.

**If the evidence is mixed and only Snowflake reads the table, prefer cluster or neither.**
Write down which reason decided it.

## 3. Choosing the partition spec

### Time transforms (most tables)

- **Column.** Use the column that filters actually use and that loads arrive by. If the event date
  (`order_ts`) and the load date (`load_date`) differ, partition on the one the main queries
  filter on, and note that late-arriving rows land in old partitions. A column with
  `rows_last_365d = 0` on a table that is still loaded is probably not the load date. A `max` in
  the future suggests an expiry or end date, not an event date.
- **Grain.** Start from `finest_fitting_grain`: the finest of HOUR / DAY / MONTH / YEAR whose
  partitions still fill at least one target file and stay under `--max-partitions` over the
  data's span. Never pick a finer grain than that; a coarser one is fine when queries filter by
  month anyway. If `finest_fitting_grain` is null, even yearly partitions would hold less than one
  file, so do not time-partition (go back to section 2 and choose cluster or neither).
- **DATE columns** take `DAY` / `MONTH` / `YEAR`, never `HOUR`. HOUR on a timestamp assumes rows
  are spread evenly across the day; check that with the user before relying on it.
- **Gaps.** `day_coverage` below about 0.5 means the data is lumpy (weekday-only loads, seasonal
  data). Partitions are then larger than the average suggests, which is safe: it only means the
  fitting grain is conservative.
- **Skew.** A large `skew_max_over_mean` on the time column (above about 3) means some periods
  hold far more data. Size for the busy periods: the average-based grain may produce oversized
  partitions there.
- **Nulls.** All null rows go into one partition. Above about 20% nulls, the column is a poor
  partition source unless queries never touch the null rows.

### Identity partitions on a low-cardinality column

Only when all of these hold: `identity_fits` (each value still fills files), the column is a
dominant **equality** filter, and skew is acceptable. `top_values` carries no counts, so skew on a
text column is unmeasured; ask the user, or profile with a `GROUP BY` before committing. To
combine it with a time transform, estimate partition size as `time partition_mb / distinct`, and
both must still fill files. That rarely holds below the large-table range.

### BUCKET(n, col)

For a high-cardinality equality or join key, mainly when external engines join on it. If only
Snowflake reads the table, clustering on the key does the job without a permanent partition.

- On its own: `bucket_n` from the sizing script (a power of two, giving buckets of about one
  target file).
- Combined with a time transform: per partition, `n = floor(time partition_mb / target_file_mb)`,
  rounded down to a power of two, and at least 2. If that comes out below 2, drop the bucket.
- `distinct` should be at least 10 × n, or buckets come out uneven.

### TRUNCATE(w, col)

For range filters on a non-date numeric column, or prefix filters on a string. Pick `w` so the
resulting ranges fill files: estimate `est_mb × w / (max − min)` for numerics. It is rare in
migrated warehouse tables; recommend it only on direct evidence of such filters.

### Limits

- Keep to one or two partition fields.
- Snowflake caps the combined partition-transform output at **1024 bytes per row**. Long string
  identity or truncate values can exceed it; the sizing script flags columns whose values go past
  1024 bytes.
- Avoid float columns as partition sources.

## 4. Settings that go with the layout

- **`TARGET_FILE_SIZE`**: leave `AUTO` (unset) unless there is a reason. Set `'128MB'` for large
  tables read by external engines, which prefer fewer, larger files. Snowflake's maximum is 128 MB,
  so the sizing script defaults `--target-file-mb` to 128.
- **`PATH_LAYOUT = HIERARCHICAL`** only on partitioned tables that external tools read by path
  (Hive-style directories). It makes no difference to Snowflake's own reads.
- **Loading.** `COPY INTO` and Snowpipe have limited support on partitioned tables. Before
  recommending a partition, ask how the table will be loaded. An `INSERT … SELECT` from a staging
  table is the safe path.

## 5. Evidence, and how much it is worth

| Evidence | Where it comes from | Weight |
|---|---|---|
| Who reads the table: Snowflake only, or external engines too | The user | Decides section 2 |
| How the table is loaded: append, MERGE, full reload; by which date | The user; writer queries in `ds lineage --table` | High |
| Filter and join counts per column | `ds lineage --table` "Column Usage" (filter, join, group, order) | High when lineage came from query history. Counts from SQL scripts count *queries that mention the column*, not how often they run. |
| Reader queries' WHERE clauses (range or equality) | Top reader queries printed by `ds lineage --table` | Medium: read the SQL; the counts do not say which operator was used |
| The legacy partition or index scheme | The scan's partition-key flag (`source_partition_key` in the sizing output); otherwise the user | Medium (section 6) |
| Size, span, cardinality, nulls | `iceberg_sizing.py` | Decides the grain and bucket counts |

When the only evidence is the profile, recommend neither or a time partition backed by a
positive reason, and record the recommendation's confidence as low.

## 6. Reading the legacy layout

The legacy layout hints at access patterns, but do not copy it: it was built for a different
engine.

| Legacy scheme | What it suggests |
|---|---|
| Oracle `PARTITION BY RANGE (date) INTERVAL (month)` | The data is managed by month: supports a `MONTH` transform if it fits |
| Oracle `PARTITION BY LIST (region)` | Equality filters on that column: an identity candidate only if it fits and skew is low |
| Oracle / SQL Server hash partitioning | Spreads load in the old engine. Ignore unless external engines join on the key (then BUCKET) |
| SQL Server partition function on a date | Same as Oracle range partitioning |
| Teradata PRIMARY INDEX | How rows are distributed across nodes, not a partition. Ignore for layout; if the PI is the join key, consider clustering on it |
| Teradata PPI `RANGE_N(date …)` | Same as Oracle range partitioning |

Everything here comes from the scan and profile; no DDL is collected. A column the source's
scanner reports as a partition key shows `source_partition_key: true` in the sizing output. For
anything the scan does not record (the scheme, its interval, a Teradata primary index), ask the
user.

## 7. Worked example

`ORDERS`: 12 billion rows, about 42 bytes per row, so about 120 GB estimated (`large`).
`order_ts` spans 1424 days with no gaps, at 8.3 million rows per day. The grains come out as:
- DAY: 83 MB per partition, 0.65 files: does not fill one file
- MONTH: 2.5 GB per partition, about 20 files

So `finest_fitting_grain = MONTH`. The user says a Spark job also reads `ORDERS` by date range,
and loads append nightly by `order_ts`.

Recommendation: `PARTITION BY (MONTH(order_ts))` with `TARGET_FILE_SIZE = '128MB'`, because an
external reader plus period-aligned loads make two positive reasons. Alternative considered:
`CLUSTER BY (order_ts)`, rejected because Spark cannot use it. Confidence: medium. The filter
operators were confirmed by the user, not by lineage. Write in the report that this table can
never be clustered afterwards.

The same table read only by Snowflake BI would get `CLUSTER BY (TO_DATE(order_ts))`, or nothing
until query history shows a need.

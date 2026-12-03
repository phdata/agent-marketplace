# Recommendation file format

One JSON file per table, `iceberg-design/<ds>/recommendations/<table>.json`. It is the contract
between the `recommend` skill and `templates/ddl/create_iceberg_table.sql.j2`, which renders it
with `toolkit codegen template`. The template reads only the fields marked **DDL**. The rest is
the record of why, which the report is written from and the next person reads.

```json
{
  "source": { "datasource": "legacy_ora", "table": "SALES.ORDERS" },
  "target": { "database": "LAKE", "schema": "SALES", "table": "ORDERS" },
  "external_volume": "ICEBERG_VOL",
  "base_location": "sales/orders",
  "layout": {
    "strategy": "partition",
    "partition_by": ["MONTH(ORDER_TS)"],
    "cluster_by": []
  },
  "path_layout": null,
  "target_file_size": "128MB",
  "iceberg_version": null,
  "comment": "Migrated from legacy_ora SALES.ORDERS",
  "columns": [
    { "name": "ORDER_ID", "type": "NUMBER(19,0)", "nullable": false },
    { "name": "AMOUNT", "type": "NUMBER(12,2)", "nullable": true },
    { "name": "ORDER_TS", "type": "TIMESTAMP_NTZ(6)", "nullable": true,
      "comment": "was TIMESTAMP WITH TIME ZONE; stored as wall-clock UTC" }
  ],
  "decision": {
    "reasons": ["Spark reads ORDERS by date range", "nightly append by order_ts"],
    "evidence": ["order_ts: 1424/1424 days, 8.3M rows/day, MONTH = 2.5 GB/partition (~20 files)",
                 "ds lineage --table: order_ts filter=14 join=0"],
    "alternatives": [{ "layout": "CLUSTER BY (ORDER_TS)", "rejected_because": "Spark cannot use clustering" }],
    "assumptions": { "compression": 4, "target_file_mb": 128 },
    "confidence": "medium",
    "confirmed_by_user": true,
    "open_questions": []
  }
}
```

| Field | DDL | Notes |
|---|---|---|
| `source.datasource`, `source.table` | header comment | The toolkit datasource and the legacy table's qualified name |
| `target.database`, `target.schema`, `target.table` | **DDL** | `table` is required; the others are optional and fall back to the session's context |
| `external_volume` | **DDL** | Optional when the account, database or schema sets a default |
| `base_location` | **DDL** | Optional; the path under the external volume |
| `layout.strategy` | **DDL** | `partition`, `cluster` or `none`. The template fails the render if it disagrees with the lists |
| `layout.partition_by` | **DDL** | Transform expressions written as Snowflake spells them: `DAY(col)`, `BUCKET(16, col)`, `TRUNCATE(10, col)`, or a bare `col` |
| `layout.cluster_by` | **DDL** | Cluster key expressions. **Never together with `partition_by`**: the render fails |
| `path_layout` | **DDL** | `FLAT` or `HIERARCHICAL`, partitioned tables only; null to omit |
| `target_file_size` | **DDL** | `AUTO`, `16MB`, `32MB`, `64MB` or `128MB`; null to omit (Snowflake's default is AUTO) |
| `iceberg_version` | **DDL** | `3` only for nanosecond timestamps, VARIANT or geospatial types; null otherwise |
| `comment` | **DDL** | Table comment |
| `columns[].name`, `type`, `nullable`, `comment` | **DDL** | In legacy column order. `type` is the *Iceberg* type: start from `iceberg_type` in the sizing output, then apply the user's decisions on the types it flagged |
| `decision.*` | no | Reasons, evidence (with numbers), rejected alternatives, the sizing assumptions, confidence (`high`/`medium`/`low`), whether the user confirmed this table's layout, and open questions |

**Writing a partitioned file requires `decision.confirmed_by_user: true`.** The skill does not
render a partitioned table's DDL otherwise; see `partitioning-rubric.md` section 0.

**Identifiers.** Names are emitted exactly as written. Snowflake folds unquoted names to upper
case, so write them in upper case unless the user wants quoted mixed-case names, and then write
the quotes into `name` and the transform expressions.

---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, recommend]
---

Our Teradata ORDERS table is moving to a Snowflake-managed Iceberg table. Should the Iceberg
table be partitioned by DAY(order_ts) or MONTH(order_ts), or should I cluster it instead?

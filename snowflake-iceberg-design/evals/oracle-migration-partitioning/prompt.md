---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, recommend]
---

We're migrating our Oracle data warehouse (the SALES schema, about 40 tables) into Snowflake as
Iceberg tables. How should we decide how to partition each table?

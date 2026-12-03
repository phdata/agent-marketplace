---
max_turns: 8
allowed_tools: [Read, Glob, Grep, Skill]
tags: [trigger, profile]
---

Before we design the Iceberg tables in Snowflake, I want to profile our Teradata EDW tables so
we know their row counts and how many rows land per day. We already have the toolkit set up with
a datasource called `td_prod`.

# snowflake-iceberg-design eval suite

Eight cases for `claude plugin eval`. They answer two questions:

1. **Routing.** Does a request in the user's own words reach the right skill, and stay away from
   it when it shouldn't?
2. **The decision.** Given real sizing output, does the recommendation get the one-way choice
   right: partition, cluster, or neither?

| Case | Should |
|---|---|
| `oracle-migration-partitioning` | fire a skill: "how should we partition 40 Oracle tables as Iceberg" → profile first; partition and cluster are exclusive |
| `which-day-or-month` | fire a skill: DAY vs MONTH vs cluster is decided from evidence, not picked blind |
| `profile-teradata-volumes` | fire `profile`: `ds profile` plus the grain metrics, no hand-written SQL |
| `decide-partition-external-reader` | `PARTITION BY (MONTH(ORDER_TS))`, not DAY (0.65 files per partition); no CLUSTER BY; confirm before final DDL |
| `decide-cluster-snowflake-only` | Snowflake-only readers, CUSTOMER_ID filters, shifting patterns → cluster (or nothing yet), **not** partition |
| `decide-small-tables-none` | tiny tables → no layout despite "partition everything monthly"; raise the TIMESTAMP_TZ choice |
| `skip-native-table-clustering` | **not** fire: clustering a native Snowflake table |
| `skip-iceberg-concept` | **not** fire: "what is hidden partitioning?" |

Plus one **tier 2** case, `tier2-profile-legacy-sqlite` (tag `tier2`): the agent runs a real
Toolkit CLI on a SQLite build of the tier 1 fixture. It installs the grain overlay, runs
`ds profile`, renders the facts with `ds codegen` and runs the sizing script. Graders check
`tools/ds/iceberg-profile.conf`, the include in `toolkit.conf`, the `iceberg_distinct_days`
metric in the facts JSON, and the sizing line in the transcript. It needs `--scaffold`,
`--allow-tools Bash` and a toolkit release, so it runs through `.github/scripts/run-tier2-evals`
(see "Tier 2" in the repo README); in a plain suite run it scores 0. Last run on 0.122.1
(2026-12-22, `claude-sonnet-5-6`): 1.0, about $0.34.

Each routing case pairs a `tool_used` grader (the trigger check: `Skill` at least once, or exactly zero
times for the two negatives) with an `llm` grader on what the response recommends. The decision
cases paste real `iceberg_sizing.py` output into the prompt, rendered from a SQLite profile run
through the toolkit. The large-table one is scaled to 12 billion rows. So they test the rubric's
logic without a toolkit install or a database.

## Running it

The plugin declares a dependency on `toolkit-core`. The harness runs each case in a sandboxed
HOME, so the dependency is unresolvable there: the plugin fails to load and every positive case
reports `Skill called 0x`, which looks exactly like a triggering failure and is not one. Evaluate
a copy without the `dependencies` block:

```bash
# from the repo root
rm -rf /tmp/sid-eval && cp -R snowflake-iceberg-design /tmp/sid-eval
python3 -c "import json;p='/tmp/sid-eval/.claude-plugin/plugin.json';d=json.load(open(p));d.pop('dependencies',None);json.dump(d,open(p,'w'),indent=2)"
claude plugin eval /tmp/sid-eval --runs 3 --ablation none --trust-plugin -j 3 --no-publish --threshold 0.8
```

Results land in `/tmp/sid-eval/evals/results/<timestamp>/`. Each run's `graders[].evidence`
holds the judged final message; read it before "fixing" a skill.

## What the sandbox can and cannot show

Cases allow `[Read, Glob, Grep, Skill]`: no Bash and no Write, and reading files outside the run's
working directory is denied. So the agent gets the skill's `SKILL.md` but cannot:
- run the toolkit
- run the sizing script
- read `references/partitioning-rubric.md`

The decision cases therefore also measure whether `SKILL.md` alone carries the rules that
matter: partition only with a positive reason, never with clustering, and only once the user
confirms. Every `llm` grader allows for the missing tools and judges the approach the response
states.

What the suite does not cover is the scripts and templates. `iceberg_sizing.py`, the profile
overlay and the DDL template's guards were verified against the real CLI when they were written.
The guards were checked through `toolkit codegen template`: partition plus cluster, an
unconfirmed partition, and a bad strategy are each refused.

## Expected results

Last full run (2026-12-01, 3 runs per case, `--ablation none`, about $3.20):
- **Triggering: 8/8 cases across all 24 runs.** Every positive loaded a skill; neither negative
  did.
- **Content graders: 23 of 24 runs.** The one miss was a correct answer that the judge marked
  down for not naming the toolkit command. That grader now accepts the described workflow, and
  a rerun of the case passed 3/3.

Two fixes came out of the first run, and both are in the skills now:
- `profile` states the partition/cluster exclusivity itself. A run that loaded only `profile`
  had suggested clustering "alongside" a partition.
- The `recommend` description now covers sizing output pasted by the user. Before that change,
  `decide-small-tables-none` was answered correctly but without loading the skill.

## Thresholds

`--threshold 1.0` (the default) fails on normal judge variance. Read the `tool_used` graders as
the acceptance signal and the `llm` graders as deliberately strict. The decision graders carry
weight 2 because they are the reason the plugin exists.

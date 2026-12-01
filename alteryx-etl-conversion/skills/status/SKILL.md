---
name: status
description: Report Alteryx conversion progress from the artifacts on disk — workflows read, targets extracted, composed versus free-text targets, contracts approved, open review items and pending auto-resolve proposals, pipelines built — and name the next command to run. Use when the user asks how far along an Alteryx migration is, what is left, or what to do next.
---

# Status: where the Alteryx conversion stands

Read-only. Nothing is tracked in a state file: progress is derived from the corpus, the logs the
toolkit wrote, and the artifacts each stage leaves behind, so it stays true even when the work
happened in another session.

There is no migration plan to report against — the toolkit has no Alteryx analyzer, so no
lineage and no waves exist for this platform. The denominator is the dry run's task list.

## Step 0 — preflight

```bash
TOOLKIT_CHECK="<absolute path from the toolkit-core SessionStart hook>"
python3 "$TOOLKIT_CHECK" --level project || exit
```

toolkit-core's scripts are not on PATH (plugin `bin/` directories aren't permitted, and
`CLAUDE_PLUGIN_ROOT` isn't set for Bash) — its SessionStart hook prints their absolute paths
into the session at startup. Use that path; if the hook didn't run, the script is
`scripts/toolkit_check.py` in the installed toolkit-core plugin directory.

Then establish which shape this is in:

- **An `alteryx-out/` directory** — a conversion is under way; report from Step 1.
- **A corpus but no `alteryx-out/`** — nothing converted yet. Count the documents (Step 1's
  first command) and point at `/alteryx-etl-conversion:convert`, whose dry run is the real
  inventory.
- **Neither** — point at `/alteryx-etl-conversion:convert`, and note it needs the workflows in
  `alteryx-workflows/` first: `.yxmd`/`.yxwz` documents plus the `.yxmc` macros they call, with
  any `.yxzp` package unzipped.

## Step 1 — what the toolkit said about the corpus

```bash
find alteryx-workflows -name '*.yxmd' -o -name '*.yxwz' | wc -l     # workflows and apps
grep "^  - " alteryx-out/etl-extract-dryrun.log                    # the task list: workflow -> target
grep "filtered out" alteryx-out/etl-extract-dryrun.log
```

The task list is the denominator: one line per (workflow, target) pair that becomes a spec. The
filtered-out count is enabled Outputs that won't — mostly file outputs, which convert only with
`--include-flat-files` or a matching `--include-target`. That is a decision, not pending work, so
report it as such. Disabled Outputs aren't counted anywhere, correctly: they never run in Alteryx
either.

The composed/free-text split and parse failures come from the extraction log, which is their
only record; macro problems are in each affected spec's ambiguities:

```bash
grep -c "resolved as one statement" alteryx-out/etl-extract.log
grep -c "stays a free-text spec"    alteryx-out/etl-extract.log
grep -H "macro.* at tool"           alteryx-out/etl-specs/*.discovery.yaml
grep -i "does not parse"            alteryx-out/etl-extract.log
```

The first two lines only exist when extraction ran with `-v`, as the convert skill does it. If
both counts are zero but specs exist, extraction ran without `-v` and the split is unknown — say
so rather than inferring it, and re-running Step 2 of convert with `-v` recovers it cheaply
(translations are cached). If the log is gone entirely, the same applies.

## Step 2 — the artifact side

```bash
ls alteryx-out/etl-specs/*.discovery.yaml 2>/dev/null | wc -l
python3 <plugin>/scripts/review_queue.py status --dir alteryx-out/discovery-out
python3 <plugin>/scripts/review_queue.py drafts --dir alteryx-out/discovery-out
ls alteryx-out/pipeline-out/*/build-report.txt 2>/dev/null | wc -l
```

Invoke `review_queue.py` by path from this plugin's `scripts/` directory; Python 3 standard
library only, so it behaves the same on Windows, macOS and Linux.

`review_queue.py status` prints one row per contract — approved yes/no, open items, how many are
commented, and how many the last resolve sweep refused — plus the approved count. For the
distinct open questions rather than the per-contract view, `review_queue.py list`.

`review_queue.py drafts` is the auto-resolve lane: proposals an agent wrote that **nobody has
accepted yet**. These are not progress — the contracts are untouched until `accept` runs — so
report them as work waiting on a person, and flag any marked `STALE` (discovery re-ran
underneath them, so they will never be promoted and those items need answering again).

## Step 3 — report

One table, one row per task-list line (workflow → table), since there are no waves or groups to
order by:

| Workflow | Target table | Spec | Composed | Contract approved | Open items | Built | Next action |

Then, below it, only what applies:

- **Documents that failed to parse** — from `alteryx-out/etl-extract.log`, the only record.
- **Free-text targets and why** — each log line carries its reason (an Output that updates by
  key, pre- or post-SQL, a tool whose configuration isn't modelled, a join by record position…).
  These converted; they just carried more review.
- **Macro calls that didn't inline** — and which targets they left partly opaque. Copying the
  macro into the corpus and re-extracting fixes it.
- **Unaccepted auto-resolve proposals** — how many, in which contracts, and how many are stale.
- **NOT APPLIED review items** — comments the resolver refused, which need a different answer
  rather than the same one again.
- **Judge failures** — builds that finished with failing verdicts, from `build-report.txt`, and
  any `EXECUTION: SKIPPED` on a dbt or pyspark build, which means nothing was actually run.
- **Unsequenced cutover** — nothing analyzed deployment order between these pipelines, and for
  Alteryx nothing can: there is no migration plan. Repeat it once pipelines are built, because
  it is the part most likely to be assumed done.
- **Orchestration and scheduling** — extraction works inside a workflow and never follows one
  workflow running another; Alteryx schedules live in the Gallery, which nothing here reads.
  Both are rebuilt by hand on the target side.

Finish with a single recommended next command. Usually `/alteryx-etl-conversion:convert`, which
resumes by skipping stages whose artifacts are present; when every contract is approved and
built, it is the deployment follow-ups in `/toolkit-pipeline:build`.

---
name: status
description: Report Alteryx conversion progress from the artifacts on disk — workflows read, Output tools found, specs emitted, composed versus free-text targets, contracts approved, open review items and pending auto-resolve proposals, pipelines built — and name the next command to run. Use when the user asks how far along an Alteryx migration is, what is left, or what to do next.
---

# Status: where the Alteryx conversion stands

Read-only. Nothing is tracked in a state file: progress is derived from the corpus and the
artifacts each stage leaves behind, so it stays true even when the work happened in another
session.

There is no migration plan to report against — the toolkit has no Alteryx analyzer, so no
lineage and no waves exist for this platform. The denominator is the corpus itself.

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
- **A corpus but no `alteryx-out/`** — nothing converted yet. Report the inventory from Step 1's
  first command alone and point at `/alteryx-etl-conversion:convert`.
- **Neither** — point at `/alteryx-etl-conversion:convert`, and note it needs the workflows in
  `alteryx-workflows/` first: `.yxmd`/`.yxwz` documents plus the `.yxmc` macros they call, with
  any `.yxzp` package unzipped.

## Step 1 — the corpus side

```bash
python3 <plugin>/scripts/alteryx_corpus.py count   alteryx-workflows
python3 <plugin>/scripts/alteryx_corpus.py targets alteryx-workflows
python3 <plugin>/scripts/alteryx_corpus.py macros  alteryx-workflows
```

Invoke by path from this plugin's `scripts/` directory; Python 3 standard library only, so it
behaves the same on Windows, macOS and Linux.

This gives the denominator: the enabled Outputs writing database tables are what extraction
emits specs for. Three things are easy to misreport:

- **Outputs writing files** are skipped by default, not pending. They convert only with
  `--include-flat-files` or a matching `--include-target`, and that is a decision, not a step.
- **Disabled Outputs**, and Outputs inside a disabled container, never run in Alteryx either.
  Count them as out of scope, not as untouched work.
- **Macro calls that don't inline** are a quality limit on targets that *did* convert, not a
  count of missing ones. Report them as a caveat beside the targets they affect.

## Step 2 — the artifact side

```bash
ls alteryx-out/etl-specs/*.discovery.yaml 2>/dev/null | wc -l
python3 <plugin>/scripts/review_queue.py status --dir alteryx-out/discovery-out
python3 <plugin>/scripts/review_queue.py drafts --dir alteryx-out/discovery-out
ls alteryx-out/pipeline-out/*/build-report.txt 2>/dev/null | wc -l
```

`review_queue.py status` prints one row per contract — approved yes/no, open items, how many are
commented, and how many the last resolve sweep refused — plus the approved count. For the
distinct open questions rather than the per-contract view, `review_queue.py list`.

`review_queue.py drafts` is the auto-resolve lane: proposals an agent wrote that **nobody has
accepted yet**. These are not progress — the contracts are untouched until `accept` runs — so
report them as work waiting on a person, and flag any marked `STALE` (discovery re-ran
underneath them, so they will never be promoted and those items need answering again).

The composed/free-text split comes out of the extraction log, which is its only record:

```bash
grep -c "resolved as one statement" alteryx-out/etl-extract.log 2>/dev/null
grep -c "stays a free-text spec"    alteryx-out/etl-extract.log 2>/dev/null
grep -i "does not parse"            alteryx-out/etl-extract.log 2>/dev/null
```

If the log is gone, say the split is unknown rather than inferring it — the contracts don't
record which way they came out in a form worth guessing from.

## Step 3 — report

One table, one row per target (workflow → table), since there are no waves or groups to order
by:

| Workflow | Target table | Spec | Composed | Contract approved | Open items | Built | Next action |

Then, below it, only what applies:

- **Documents that failed to parse** — from `alteryx-out/etl-extract.log`, the only record.
- **Free-text targets and why** — each log line carries its reason (an Output that updates by
  key, pre- or post-SQL, a tool whose configuration isn't modelled, a join by record position…).
  These converted; they just carried more review.
- **Macro calls that didn't inline** — and which targets they left partly opaque.
- **Unaccepted auto-resolve proposals** — how many, in which contracts, and how many are stale.
- **NOT APPLIED review items** — comments the resolver refused, which need a different answer
  rather than the same one again.
- **Judge failures** — builds that finished with failing verdicts, from `build-report.txt`, and
  any `EXECUTION: SKIPPED` on a dbt or pyspark build, which means nothing was actually run.
- **Unknown write modes** — an Output whose mode the toolkit doesn't recognise fails the run;
  from `alteryx_corpus.py count`.
- **Unsequenced cutover** — nothing analyzed deployment order between these pipelines, and for
  Alteryx nothing can: there is no migration plan. Repeat it once pipelines are built, because
  it is the part most likely to be assumed done.
- **Orchestration and scheduling** — extraction works inside a workflow and never follows one
  workflow running another; Alteryx schedules live in the Gallery, which nothing here reads.
  Both are rebuilt by hand on the target side.

Finish with a single recommended next command. Usually `/alteryx-etl-conversion:convert`, which
resumes by skipping stages whose artifacts are present; when every contract is approved and
built, it is the deployment follow-ups in `/toolkit-pipeline:build`.

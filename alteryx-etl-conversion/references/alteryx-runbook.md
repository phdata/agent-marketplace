# Alteryx conversion runbook

The details behind `/alteryx-etl-conversion:convert`. Everything here was read out of the
toolkit's own extractor rather than inferred from behaviour; where this file and a run's log
disagree, believe the log.

## Directory layout

```
alteryx-workflows/                    the corpus, structure as exported
  finance/month_end.yxmd
  finance/macros/fx_rate.yxmc
  sales/pipeline_app.yxwz
alteryx-out/
  etl-extract-dryrun.log              the scope gate, and the only cost signal
  etl-extract.log                     parse failures + the composed/free-text split
  etl-specs/
    month_end__gl_summary.discovery.yaml
  discovery-out/
    month_end__gl_summary/
      data-contract.json
      discovery-report.txt
      review-drafts.json              auto-resolve proposals, if any (not a toolkit artifact)
  pipeline-out/
    month_end__gl_summary/
      build-report.txt
  conversion-report.md
```

Spec and contract names are `<workflow>__<target>` — the workflow's file name without its
extension, and the target table without its schema. That is how you get from a contract back to
the document it came from: `<workflow>.yxmd` or `<workflow>.yxwz`, somewhere under
`alteryx-workflows/`.

## What becomes a spec

One spec per **enabled Output tool that writes a database table**. Precisely:

- An Output's `Configuration/File` is `<location>|||<table>`. A location with a driver prefix of
  two or more letters (`odbc:`, `aka:`, `oci:`) names a database. A bare path, or a one-letter
  prefix — a Windows drive — names a file.
- Database targets are kept by default. File targets need `--include-flat-files`, or an
  `--include-target <regex>` matching the path.
- `--exclude-target <regex>` wins over everything, matching the whole name case-insensitively,
  and is repeatable.
- A tool carrying `<Disable>True</Disable>`, or sitting anywhere inside a container configured
  `<Disabled value="True"/>`, does not run. An Output fed **only** by disabled tools receives no
  rows, so extraction drops it.

**The staging and audit heuristics do not apply to Alteryx.** `--include-staging` and
`--include-audit` exist on the command for the Informatica and procedure platforms; the Alteryx
extractor never consults them. A table named `STG_ORDERS` or `BATCH_AUDIT` is converted like any
other, and `--exclude-target` is the only lever. This is the opposite default from the sibling
plugins, so don't carry the assumption across.

## Composed versus free-text

Each target comes out one of two ways, and the extraction log is the only record of which.

A **composed** target has its whole load as one `INSERT ... SELECT`, with column derivations,
filters and source tables attached, and `specFormat: RESOLVED`. Discovery consumes that verbatim
instead of re-reading prose, so review is about whether the translation is faithful.

A **free-text** target describes itself and discovery reads it with a model, the way Informatica
specs are read. Four things cause it:

| Reason in the log | What it means |
|---|---|
| `it updates rows by key, which one INSERT does not` | the Output's mode is Update or Upsert |
| `it runs pre- or post-SQL, which the composed load does not carry` | the Output has pre-SQL or post-SQL |
| `N step(s) not composed, such as <tool> (<reason>)` | a tool in the sub-graph didn't compose; the reason names it |
| (composer error text) | the composition failed outright |

Per-step reasons worth recognising, because each points at a different fix:

- `its configuration is not modelled` — a tool type the extractor doesn't model (see below), or a
  macro that didn't inline. Fixable by supplying the macro; otherwise inherent.
- `it calls macro X, which was not inlined` — the macro isn't in the corpus. Copy it in.
- `it joins by record position` — an Alteryx Join configured by position, which has no SQL
  equivalent. A person has to say what the join key really is.
- `it reads the files or tables a field lists` — a Dynamic Input driven by a field's values.
- `it runs its template once per row it reads` — a Dynamic Input looping per row.
- `it samples by <mode>`, `it maps its fields by hand`, `it writes copies, named by settings this
  composer does not read`, `a tool after its Sort drops or recomputes a sort key` — shapes that
  don't reduce to one statement.

A corpus that comes out mostly free-text usually has one dominant cause. Find it before pressing
on; it's often a single uninlined macro used everywhere.

## Tools the extractor models

Input, Text Input, Dynamic Input, Select, Formula, Multi-Row Formula, Multi-Field Formula,
Filter, Join, Join Multiple, Union, Append Fields, Summarize, Sort, Unique, Sample, Cross Tab,
Transpose, Record ID, Blob Convert, Running Total, Text To Columns, RegEx, Find Replace,
Generate Rows, Dynamic Rename, DateTime, Output, macros and their input/output anchors,
containers, Browse and Block Until Done (pass-through), text boxes (ignored), and app/macro
interface tools (recognised as asking questions rather than moving rows).

Anything else — R, Python, Predictive, Spatial, Reporting, Email, third-party tools — is carried
as "described by kind only". The target still converts, but as a free-text spec whose
contribution from that tool is opaque. That is the single biggest predictor of review effort in
an Alteryx corpus.

## Write mode decides the load strategy

The Output's `FormatSpecificOptions/OutputOption` alone determines the load, deterministically:

| Output mode | Load strategy | sql | dbt | pyspark |
|---|---|---|---|---|
| `Append*` | `INCREMENTAL_APPEND` | `INSERT` | `incremental` | `append` |
| `Overwrite`, `Create`, `Delete` (Delete Data & Append), `RemoveFile` | `FULL_REFRESH` | `CTAS` | `table` | `overwrite` |
| `Update*`, `Upsert*` | `INCREMENTAL_MERGE` | `MERGE` | `incremental` | `merge` |
| blank (a format without the option) | `FULL_REFRESH` | `CTAS` | `table` | `overwrite` |

A mode outside those buckets **fails extraction** with "Unknown Alteryx Output mode". The dry
run doesn't catch it — modes are read when a target's spec is built — so it shows up at the
real run: exclude that target with `--exclude-target`, or fix the workflow, and run again.

Note the interaction worth flagging to a user: an `Update`/`Upsert` Output gets the right load
strategy *and* is the one shape that can never compose, so merge targets always arrive as
free-text specs.

## Macro inlining

A macro call is resolved in this order:

1. **Relative to its caller** — `..\macros\fx_rate.yxmc` from the calling document's directory,
   if that path exists. Windows-absolute references skip this step.
2. **By file name across the corpus** — and where several match, the one sharing the deepest
   directory path with the caller. Several equally close matches are **ambiguous** and the macro
   is not inlined.
3. Otherwise **not inlined**: "X is not among the inputs".

A macro call on a disabled tool is left alone. Recursion is guarded, so a macro that calls itself
doesn't hang the run.

`.yxmc` files are read **only where a workflow calls one** — a macro sitting in the corpus that
nothing calls produces no specs, which is correct, not a miss.

A macro that can't be inlined is reported in the ambiguities of each spec whose target it feeds,
as `<kind> at tool <id>: <detail>`. The kinds are `unresolved_macro` (not in the corpus),
`ambiguous_macro`, `non_standard_macro` (batch and iterative macros are never inlined),
`recursive_macro`, `unparseable_macro`, `unresolved_macro_anchor` and
`macro_actions_not_applied`. A macro that feeds no Output is never mentioned, because it
affects nothing. The dry run inlines but does not report these:

```bash
grep -H "macro.* at tool" alteryx-out/etl-specs/*.discovery.yaml
```

## Analytic apps

`.yxwz` apps are read as workflows. Their interface tools — the questions an app asks at run
time — are recognised and skipped, because they answer questions rather than move rows. So an app
is converted as its graph reads statically, and anything whose behaviour depends on what a user
types at launch is worth confirming with whoever runs it.

`--parameter-file` and `--parameter` are PowerCenter and IICS features. They do nothing for
Alteryx.

## Review-queue tags

What discovery is asking, for the tags that can appear on an Alteryx run:

| Tag | What it means |
|---|---|
| `[LOW CONFIDENCE]` | it found a source column but isn't sure it's the right one |
| `[UNMAPPED]` | it found no source for a target column |
| `[MULTIPLE CANDIDATES]` | several plausible sources; confirm the one it picked is authoritative |
| `[COMPLEX TRANSFORM]` | business logic it won't guess at — verify the expression |
| `[JOIN FAILED]` | a join path it couldn't validate against real data (match rates are in the description) |
| `[ASSERTION FAILED]` | its proposed mapping contradicts the spec's example records |
| `[LOAD STRATEGY]` | an incremental load with no change-detection method chosen |
| `[SPEC AMBIGUITY]` | an ambiguity carried from the spec — a question about intent, not the warehouse |

`[PROCEDURAL LOOP]` and `[LOOP REWRITE HINT]` **cannot appear** on an Alteryx run: they are
emitted only for stored-procedure extraction. If you see one, something is wrong with the run,
not the workflow.

Which of these an agent can answer from the workflow, and which need a person, is in
`references/auto-resolve.md` in the toolkit-pipeline plugin.

## Resume and redo

Every stage is resumable because every stage leaves artifacts:

- **Extraction** — rerun it; it rewrites `etl-specs/`. Expression translations are cached on
  disk by content hash, so a rerun after a corpus fix is much cheaper than the first.
- **Discovery** — the loop skips a spec whose `data-contract.json` exists. Delete that one
  directory to redo one target.
- **Review** — `review_queue.py status` is the state. Nothing else tracks it.
- **Build** — the loop skips a contract whose `build-report.txt` exists, and skips any contract
  that isn't approved.

Never delete `alteryx-out/` to start over on a user's behalf; a clean redo is their own `rm`.

One rerun hazard: a `--resolve` sweep rewrites `humanReviewItems` and renumbers them. Auto-resolve
proposals are keyed to an item's number **and** its description, so a renumbered queue marks them
`STALE` and `accept` refuses to promote them. That is the guard working — re-run the agents for
those items rather than editing anything by hand.

## Cost

Extraction's model use is **only** the expressions whose deterministic translation fails:
Formula, Filter and Multi-Row Formula expressions go through the function table first, and those
that come back with an error (not a fatal one) are sent to a model in batches cached by content
hash. A fatal one is carried as its original text at low confidence with no model call.

The dry run cannot tell you that number. For Alteryx it prints `0 expression requests` and
`Expected LLM calls: up to 0 expression batch(es)`, because the Alteryx extractor translates its
own expressions internally rather than handing them to the service that prints the line. Use the
extractor's own line instead — `N Alteryx target(s) in M workflow(s), K expression(s)`, logged
at INFO and so visible only with `-v` — where `K` is the upper bound, and the real figure is whatever fraction of `K` the function table
couldn't handle. Discovery and pipeline-build costs are unchanged from any other platform: one
discovery run per spec, plus the build's judge retries.

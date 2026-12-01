# alteryx-etl-conversion

Convert Alteryx Designer workflows into Snowflake pipelines with the
[phData Toolkit](https://toolkit.phdata.io/docs) CLI.

An Alteryx workflow is already a dataflow graph, which is why this path looks less like
reading code and more like reading a DAG: `agent etl-extract --etl-platform=alteryx` inlines
the macros a workflow calls, walks back from each Output tool to the inputs that feed it, and
translates the Formula, Filter and Multi-Row Formula expressions on the way through its own
function table — no LLM where the table covers the function. Input queries go through
`sql-translation-next`.

```
alteryx-workflows/*.yxmd, *.yxwz        .yxmc macros inlined where called
   │   /alteryx-etl-conversion:convert
   ▼
toolkit agent etl-extract --etl-platform=alteryx   (dry run first — see the cost caveat)
   │   one <workflow>__<target>.discovery.yaml per Output writing a table
   ▼
toolkit agent discovery <snowflake-ds> per spec
   │   a composed target is consumed verbatim; a free-text one is read by the model
   ▼
grouped review queue → optional agent auto-resolve → --resolve sweep → approvedByHuman
   ▼
toolkit agent pipeline-build per approved contract
   ▼
alteryx-out/conversion-report.md       /alteryx-etl-conversion:status
```

## Two things to know before starting

**There is no Alteryx assessment.** The toolkit's analyzer reads Informatica, SSIS, DataStage,
SAP HANA and Tableau — not Alteryx — so there is no `collect etl`, no lineage, and **no
migration plan** for an Alteryx estate. This plugin therefore has one mode: convert the corpus
in a single pass. Nothing sequences the cutover for you, and deployment order across the
converted workflows stays a manual exercise. That is a real gap, not an omission here: the
Informatica plugins read a plan off disk because one exists for Informatica.

**The dry run tells you the scope, not the cost.** `--dry-run` reports the (workflow, target)
pairs it would run — which is the number that matters — but for Alteryx it reports
`0 expression requests` and `Expected LLM calls: up to 0 expression batch(es)`. That is not
Alteryx being free: the Alteryx extractor translates its own expressions inside itself rather
than handing them to the service that prints that line. The honest signal is the extractor's
own line, `N Alteryx target(s) in M workflow(s), K expression(s)`, where `K` is the upper
bound — only the expressions its function table fails on go to a model. That line is logged at
INFO, so it appears only with `-v`; the skills pass `-v` to every `etl-extract` run for that
reason, and for the per-target composed/free-text lines, which are INFO too.

## Scope

| | Supported | Not supported |
|---|---|---|
| Input | `.yxmd` workflows, `.yxwz` analytic apps, with `.yxmc` macros inlined where called | `.yxzp` packages (a zip — unzip it first), `.yxdb` data files |
| Target platform | **Snowflake** | Databricks — not refused, but the only Alteryx translation module targets Snowflake, so formulas and column types fall through untranslated |
| Source dialect | whatever the databases the workflows read are: `--source-dialect` names that, and it is required | — |

`--source-dialect` is the dialect of the **databases the workflow reads**, not of Alteryx
itself. An Input tool carrying `odbc:DSN=sales_dw|||orders` reads a database whose SQL has a
dialect, and that is what gets translated.

## Skills

| Skill | Purpose |
|---|---|
| `/alteryx-etl-conversion:convert` | Workflows → generated pipelines end to end: dry run (the inventory), extract, discovery, review queue, build, report |
| `/alteryx-etl-conversion:status` | Progress across the conversion, and what to run next |

Which Alteryx tools are modelled, why a target comes out composed or free-text, the write-mode
to load-strategy table, macro inlining, and the resume rules are in
[references/alteryx-runbook.md](references/alteryx-runbook.md).

## Getting the workflows

Alteryx has no server-side export command the toolkit can call, so the corpus is collected by
hand from Designer or from the Gallery:

- **Designer**: the `.yxmd` files as they sit on disk, plus every `.yxmc` macro they call.
- **Gallery/Server**: export each workflow as a `.yxzp` package and **unzip it** — the
  extractor reads documents, not packages. A package is the better source because it brings the
  macros along.

Copy it all into `alteryx-workflows/` in the toolkit project, preserving the directory
structure. Structure matters for macros: a call is resolved relative to its caller first, and
only then by file name across the corpus, so a flattened export can make a macro ambiguous.

The macros that ship with Alteryx rather than being authored in-house will not be in any
export. One that feeds a target keeps that target's spec free-text and leaves its tools
described by kind only; the spec's ambiguities name it (`unresolved_macro at tool N: …`), and
copying it in and re-extracting is cheap, because expression translations are cached.

## Bundled scripts

[scripts/](scripts/) is invoked by path from the plugin directory — plugin scripts are not on
PATH, and `CLAUDE_PLUGIN_ROOT` is not set for the Bash tool. Run them with whichever Python 3
is on PATH; standard library only, so they behave the same on Windows, macOS and Linux.

| Command | Purpose |
|---|---|
| `review_queue.py list \| show \| comment \| status --dir alteryx-out/discovery-out` | Every contract's human-review items collapsed into distinct questions, and one decision written across a whole group |
| `review_queue.py items \| draft \| drafts \| accept \| discard` | The auto-resolve lane: proposals recorded beside a contract, promoted into it only by `accept` |

`review_queue.py` is shared with toolkit-pipeline, informatica-etl-conversion and
procedure-etl-conversion.

Everything the skills know about the corpus itself — which Outputs become specs, what was
filtered, the expression count, which targets composed and why not, which macros didn't inline —
comes from the toolkit's own output: the `-v` dry run, the `-v` extraction log, and the specs.
This plugin deliberately carries no second reader of the workflow format.

## Prerequisites

- **toolkit-core** and **toolkit-pipeline** (installed automatically as dependencies): the
  toolkit binary, a project, and configured datasources. Skills preflight with `toolkit_check.py`.
- **The corpus** in `alteryx-workflows/` — see above.
- **A Snowflake target datasource**, distinct from the databases the workflows read, with those
  workflows' source data already landed there (that is what discovery validates against) and a
  scoped `filters` block in `toolkit.conf`.
- **dbt or PySpark tooling**, if the run emits either: `pipeline-build` executes the generated
  code, so `dbt` (with a matching `profiles.yml`) or `databricks-connect` must be on the PATH of
  the shell running `toolkit` — an activated virtualenv, not just an installed package. Without
  it the build silently skips execution and the judge loop never runs. `sql` needs nothing extra.
- **LLM access + license.** `toolkit agent *` is license-gated, and extraction calls a model for
  the expressions its function table cannot translate. `status` needs neither.

## Scope notes

Orchestration is not converted. Extraction works inside a workflow, following the tools that
feed each Output; it never follows one workflow running another, and Alteryx scheduling lives in
the Gallery where nothing here can read it. Rebuilding the schedule is manual work, and with no
migration plan there is no dependency order to rebuild it from either — the dry run's `workflow -> target` task
list is the closest thing to a map.

Analytic apps (`.yxwz`) are read like workflows. Their interface tools — the questions an app
asks when it runs — answer questions rather than move rows, so they are recognised and skipped;
an app whose behaviour depends on what a user types is converted as the graph reads statically,
and that is worth confirming against whoever runs it. `--parameter-file` is a PowerCenter and
IICS feature and does nothing here.

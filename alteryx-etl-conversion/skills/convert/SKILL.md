---
name: convert
description: Convert Alteryx Designer workflows and analytic apps into Snowflake pipelines end to end — agent etl-extract --etl-platform=alteryx inlines the macros, walks back from each Output tool and emits one dataspec per target table, agent discovery resolves them against the warehouse, a review queue (optionally pre-answered by agents reading the original workflow) drives the contracts to approved, then agent pipeline-build generates the code. Use when the user wants to migrate, convert or rewrite Alteryx workflows, .yxmd or .yxwz files, an Alteryx app, or an Alteryx-based warehouse load.
---

# Convert: Alteryx workflows → generated pipelines

An Alteryx workflow is already a dataflow graph, so extraction reads a DAG rather than parsing
code. `agent etl-extract --etl-platform=alteryx` inlines the `.yxmc` macros a workflow calls,
walks back from each Output tool to the inputs feeding it, and translates the Formula, Filter
and Multi-Row Formula expressions through its own function table — no model where the table
covers the function. Input queries go through `sql-translation-next`.

Each target comes out one of two ways, and which one it is decides how much review it needs:

- **Composed** — every tool in its sub-graph composed, so the spec carries the whole load as
  one `INSERT ... SELECT` plus its column derivations. Discovery consumes that verbatim instead
  of re-reading prose.
- **Free text** — something in the sub-graph would not compose, so the spec describes the
  target and discovery reads it with a model, Informatica-style.

There is **one mode**: convert the corpus in a single pass. There is no Alteryx analyzer, no
lineage and no migration plan, so nothing sequences the cutover — say that out loud at the end
rather than letting someone assume a plan exists.

**Everything this skill knows about the corpus comes from the toolkit's own output.** Two
habits make that output complete:

- **Pass `-v` to every `etl-extract` run.** The console shows WARN and above by default. The
  extractor reports its expression count, and whether each target composed and why not, at INFO
  — so without `-v` those lines never reach the log you `tee`, and every `grep` below finds
  nothing. `-v` raises only the toolkit's own logs to INFO; it adds a handful of lines, not a
  flood.
- **`tee` every run.** `etl-extract` writes no manifest. Its console is the only record of what
  was skipped, what composed, and why.

## Step 0 — preflight and gates

```bash
TOOLKIT_CHECK="<absolute path from the toolkit-core SessionStart hook>"
python3 "$TOOLKIT_CHECK" || exit
python3 "$TOOLKIT_CHECK" --list-datasources
```

toolkit-core's scripts are not on PATH (plugin `bin/` directories aren't permitted, and
`CLAUDE_PLUGIN_ROOT` isn't set for Bash) — its SessionStart hook prints their absolute paths
into the session at startup. Use that path; if the hook didn't run, the script is
`scripts/toolkit_check.py` in the installed toolkit-core plugin directory. If it prints a
`note:` about the project directory, run every `toolkit` command below from that directory.

- **The corpus**: everything below reads from `alteryx-workflows/` in the toolkit project. If it
  isn't there, ask for the directory of exported workflows and copy it in, **preserving the
  directory structure**:

  ```bash
  cp -R <export-dir>/ alteryx-workflows/
  ```

  Structure matters for macros: a call resolves relative to its caller first and only then by
  file name across the corpus, so flattening an export can make a macro ambiguous and stop it
  inlining. An Alteryx **package** (`.yxzp`) is a zip — unzip it; the extractor reads documents,
  not packages, and skips a `.yxzp` without a word. Gallery packages are the better source
  anyway, because they bring the macros a workflow calls.
- **Target platform**: Snowflake. Databricks is not refused by this extractor, but the only
  Alteryx translation module targets Snowflake, so against Databricks the formula and column-type
  translations fall through untranslated and the result is far worse than the clean failure you
  would want. Treat Snowflake as the supported target and say so if asked for anything else.
- **Target datasource**: the Snowflake warehouse the pipelines are built against — a *different*
  datasource from the databases the workflows read. Confirm which one with the user rather than
  inferring it from the list. If none is configured, stop and hand off to `/toolkit-core:connect`.
  Then probe it: `toolkit_check.py --level connect --datasource <target-ds>`.
- **Target datasource filters**: discovery scans and profiles live on *every* spec, so an
  unscoped datasource makes each run slow and lets unrelated tables compete as candidates:

  ```bash
  grep -A 4 'filters' toolkit.conf
  ```

  Missing or too broad, fix it before extracting — `/toolkit-core:connect` writes the block:
  `filters { patterns = [ "LANDING_DB.RAW.*" ] }`.
- **Source dialect**: `--source-dialect` names the dialect of **the databases the workflows
  read**, not Alteryx itself. An Input tool carrying `odbc:DSN=sales_dw|||orders` reads some
  database, and that database's dialect is the answer. It is required, and the run fails without
  it. Ask; don't infer it from the DSN name.
- **Tooling environment**, if the answer to tooling is dbt or pyspark: `pipeline-build` (Step 6)
  executes the generated code and resolves the tool on the PATH of the shell running `toolkit`,
  so the virtualenv has to be **activated in that shell**. Check now, because tooling is locked
  into every spec at Step 2 and changing it later means re-extracting:

  ```bash
  which dbt                  # dbt: also needs a profiles.yml matching --dbt-profile
  which databricks-connect    # pyspark: also needs its cluster/workspace config
  ```

  Missing, the build still "succeeds" — execution is marked `SKIPPED` and the judge retry loop
  never engages, leaving unexecuted code under a clean-looking report.
- **LLM access**: with no `llmClient` block in `toolkit.conf`, the toolkit falls back to Amazon
  Bedrock via the phData auth flow (works out of the box for phData consultants). Others
  configure a provider with `/toolkit-core:llm`.
- **License**: `toolkit agent *` is license-gated, the dry run included; an authorization error
  means the user's token doesn't include agent access — a licensing conversation, not a config
  bug.
- **Resume**: if `alteryx-out/` already exists, resume by skipping stages whose artifacts are
  present. Never delete it; a clean redo is the user's own `rm`.

## Step 1 — dry run: the inventory

The dry run parses every document, inlines the macros and isolates each target's sub-graph,
then reports what it would extract and stops. It calls no model and writes no specs, so it is
the inventory of the corpus:

```bash
mkdir -p alteryx-out

toolkit agent etl-extract alteryx-workflows \
    --etl-platform=alteryx \
    --source-dialect=<the dialect of the databases the workflows read> \
    --target-platform=snowflake \
    --dry-run -v 2>&1 | tee alteryx-out/etl-extract-dryrun.log
```

Read three things out of it and show them to the user:

1. **The task list** — every (workflow, target) pair that will become a spec, printed as
   `- <workflow> -> <target>` under `Tasks that would run:`. A workflow's name is its file name
   without the extension, so each line names the document it came from.
2. **What was left out.** The summary line reports `N filtered out by platform heuristics`. For
   Alteryx that counts the *enabled* Outputs that won't become a spec: one writing a **file**
   (kept only with `--include-flat-files`, or a matching `--include-target`), one an
   `--exclude-target` matched, and one fed by nothing that runs. A **disabled** Output, or one
   inside a disabled container, is not in that count or any other — the toolkit never treats it
   as a target, which matches Alteryx, where it never runs. The count is all the toolkit reports;
   if it is larger than the user expects, the usual cause is file outputs. Note the
   difference from the other conversion plugins: the staging- and audit-name heuristics **do not
   apply to Alteryx**, so a table called `STG_ORDERS` is converted like any other, and
   `--include-staging` / `--include-audit` change nothing here. `--exclude-target <regex>` is the
   lever for tables the user doesn't want.
3. **The cost.** The summary line's LLM projection reads `0 expression requests` and `Expected
   LLM calls: up to 0 expression batch(es)` for every Alteryx corpus, because the Alteryx
   extractor translates expressions inside itself rather than handing them to the service that
   prints that line. **Do not present it as "this run is free".** The real figure is the
   extractor's own line, visible because of `-v`:

   ```bash
   grep "Alteryx target(s)" alteryx-out/etl-extract-dryrun.log
   ```

   `N Alteryx target(s) in M workflow(s), K expression(s)` — `K` is the **upper bound** on model
   calls: only expressions the function table fails on go to a model, batched, and cached on disk
   by content hash. Give the user `K`, say the true number is some fraction of it that is only
   known after the run, and get an explicit go-ahead.

Two things the dry run does **not** report, and where they turn up instead — say so now, so
nobody is surprised at Step 2:

- **Macros that won't inline.** The dry run inlines them but reports no failures. A problem
  macro surfaces after extraction, in the ambiguities of each spec whose target it feeds — and
  only those: a missing macro that feeds no Output affects nothing and is correctly never
  mentioned. The usual cause is a macro that ships with Alteryx rather than being authored
  in-house, so it was never in the export; batch and iterative macros are never inlined at all. Copying it in and
  re-extracting is cheap: translations are cached, so a second run pays only for expressions it
  hasn't seen.
- **Write modes.** Each Output's write mode decides its load strategy (the table is in the
  runbook), and it appears in each spec's `loadStrategy` after extraction. A mode the toolkit
  doesn't recognise fails extraction with `Unknown Alteryx Output mode: <mode>` — exclude that
  target, or fix the workflow, and run again.

## Step 2 — extract the specs

```bash
toolkit agent etl-extract alteryx-workflows \
    --etl-platform=alteryx \
    --source-dialect=<d> --target-platform=snowflake \
    [--tool=SQL|DBT|PYSPARK] [--dbt-profile <name>] \
    [--include-flat-files] [--exclude-target '<regex>'] \
    --output alteryx-out/etl-specs -v 2>&1 | tee alteryx-out/etl-extract.log
```

`--tool=dbt` requires `--dbt-profile`; ask before running, and confirm the tooling environment
from Step 0 is still the active one — the choice is written into every spec and carried through
to the contracts.

Read the log for three things, all of which exist nowhere else:

```bash
grep -i "does not parse"            alteryx-out/etl-extract.log   # documents skipped entirely
grep "resolved as one statement"    alteryx-out/etl-extract.log   # composed targets
grep "stays a free-text spec"       alteryx-out/etl-extract.log   # free-text targets, with why
grep -H "macro.* at tool"           alteryx-out/etl-specs/*.discovery.yaml   # macro problems
```

The last one reads the specs rather than the log, because each spec lists every macro finding
for its own target (`unresolved_macro at tool 4: Cleanse.yxmc is not among the inputs`), while
the log's free-text line names only the first three steps that didn't compose.

The last two are the composed/free-text split, and each free-text line carries **why**. Four
reasons produce it:

- the Output **updates rows by key** (Update or Upsert) — one INSERT can't express that
- the Output runs **pre- or post-SQL**, which a composed load doesn't carry
- the composer **failed** on the sub-graph — for example `DbFileInput (tool 1) has no schema`,
  an Input saved without its field list
- one or more **steps didn't compose**, and the line names the tool and the reason ("its
  configuration is not modelled", "it calls macro X, which was not inlined", "it joins by record
  position", …)

Report the split to the user, because it predicts the review effort: composed targets arrive
with their transformation settled, free-text ones arrive as questions. A corpus that comes out
mostly free-text usually has one fixable cause — an uninlined macro, or a tool type the
extractor doesn't model — and it's worth naming that before pressing on. If it's a missing macro,
copy it in and re-run this step.

Then **review the specs with the user**, one per target table: the `loadStrategy` and
`materialization` (derived from the Output's write mode, deterministically — no guessing), any
low-confidence column derivations, and the `Ambiguities / human review` section. Each spec keeps
the original Alteryx expression beside its translation, which is what to read when a derivation
looks wrong.

Two things to note once, not repeatedly: a workflow saved without its output schema yields a
target whose columns are unknown (the DDL says so), and workflow orchestration is not in these
specs at all.

## Step 3 — discovery

Discovery resolves each spec against real data in the target warehouse and emits a data
contract. One output subdirectory per spec — it always writes `<output-dir>/data-contract.json`,
so a shared directory clobbers:

```bash
for f in alteryx-out/etl-specs/*.discovery.yaml; do
  name=$(basename "$f" .discovery.yaml)
  [ -f "alteryx-out/discovery-out/$name/data-contract.json" ] && continue   # resume
  toolkit agent discovery <target-ds> "$f" --output "alteryx-out/discovery-out/$name"
done
```

Each run scans and profiles live, bounded by the datasource `filters` confirmed at Step 0.

A spec whose sources aren't landed in Snowflake yet won't fail loudly — it comes back with
failed assertions and low-confidence mappings that read like problems with the workflow. If a
contract looks inexplicably bad, check whether its sources actually arrived before spending
review time on it.

## Step 4 — the review queue

```bash
python3 <plugin>/scripts/review_queue.py list --dir alteryx-out/discovery-out
```

Bundled in this plugin's `scripts/` directory (two levels up from this skill's directory);
invoke by path, since plugin scripts aren't on PATH. Python 3 standard library only.

It collapses every contract's `humanReviewItems` into one numbered list of distinct questions,
biggest group first, bucketing by tag plus the shape of the description — so the same question
about different columns lands in one group. Tell the user the ratio of raw items to distinct
questions; that ratio is what makes a long queue workable in one sitting. The tag table is in
the runbook. `[PROCEDURAL LOOP]` and `[LOOP REWRITE HINT]` cannot appear on an Alteryx run —
they're emitted only for stored procedures.

Also read each `discovery-report.txt` for the targets the user cares most about: the
`ITEMS REQUIRING YOUR REVIEW` section states each item in prose, and CRITICAL warnings don't
appear in the queue at all.

### Step 4a — offer auto-resolve

Most of these questions are already answered in the workflow the spec came from — and discovery
never read it. So before working the list by hand, **ask**:

> 38 review items across 9 distinct questions. I can work through them with you one at a time,
> or start one agent per contract to read the original `.yxmd` each spec came from and propose
> an answer for every open item — you'd review the proposals before any of them is applied.
> Which do you want?

Only offer it when the queue is big enough to be worth briefing agents for (roughly five
distinct questions or more). Never start them unasked.

If the user says yes: one agent per contract **with open items**, at most about six in flight.
Each agent's brief names the contract, its open items verbatim from
`review_queue.py items --json --contract <name> --dir alteryx-out/discovery-out`, the spec path,
and **the workflow file the spec came from**. The spec stem is `<workflow>__<target>`, and a
workflow's name is its file name, so the document is `<workflow>.yxmd` or `<workflow>.yxwz`
somewhere under `alteryx-workflows/`:

```bash
find alteryx-workflows -name '<workflow>.yxmd' -o -name '<workflow>.yxwz'
```

The agent reads the macros the workflow calls from its `EngineSettings Macro="…"` attributes. The
spec's ambiguities say which of those did not inline — a limit on what the agent can see, and it
should say so rather than guess.

Each agent writes proposals only:

```bash
python3 <plugin>/scripts/review_queue.py draft --contract <name> --item <n> \
    "<the answer>" --source "<the tool and field it came from>" \
    --dir alteryx-out/discovery-out
```

and must be told, in the brief: never edit `data-contract.json`, the spec, or any workflow file;
never run `toolkit`; never set `approvedByHuman`; always cite the source; and leave an item
alone when the workflow doesn't answer it. For Alteryx the citation is a tool — "Formula tool 12,
field `order_dt`" — which is what makes a proposal checkable.

Then review before anything is applied:

```bash
python3 <plugin>/scripts/review_queue.py drafts --dir alteryx-out/discovery-out
python3 <plugin>/scripts/review_queue.py accept --dir alteryx-out/discovery-out
```

Read every proposal that cites nothing, and the repeated question where one wrong reading does
the most damage. `accept` promotes proposals into the contracts' `comment` fields — which is
what `--resolve` reads — and refuses any marked `STALE`. `discard` throws a bad batch away and
leaves every contract exactly as it was. **Don't run the group-level `comment` while agents are
in flight**: it writes across contracts an agent is drafting against.

The full mechanics, including what each agent's brief must contain, are in
`references/auto-resolve.md` in the **toolkit-pipeline** plugin (installed as a dependency).

### Step 4b — decide, by hand or over the proposals

Work the list in order, biggest group first:

```bash
python3 <plugin>/scripts/review_queue.py show <n> --dir alteryx-out/discovery-out
```

**Always `show` before deciding** — it prints every item in a group with its contract and full
description, which is how you confirm the group is one question and not two that share a shape.
Then put one proposal to the user in concrete terms and capture the answer in their own words.

Write the decision across the whole group at once:

```bash
python3 <plugin>/scripts/review_queue.py comment <n> "<the user's decision>" \
    --dir alteryx-out/discovery-out
```

It writes the `comment` field of every member item in every affected contract, preserving key
order and formatting (`--dry-run` previews, `--overwrite` replaces). Leave groups the user had
no opinion on uncommented — they stay queued rather than guessed at. Consistency matters: the
resolver applies items asking for the same change, but leaves an item open when its amendments
contradict how an earlier item changed the same mapping or join.

### Step 4c — sweep, re-queue, repeat

```bash
for f in alteryx-out/etl-specs/*.discovery.yaml; do
  name=$(basename "$f" .discovery.yaml)
  contract="alteryx-out/discovery-out/$name/data-contract.json"
  [ -f "$contract" ] || continue
  toolkit agent discovery <target-ds> "$f" --resolve "$contract"
done
```

The positional datasource and spec are required by the CLI but ignored on the resolve path. The
resolver applies each comment, drops resolved items, and sets `approvedByHuman: true` when none
remain. Contracts without comments pass through unchanged, so sweeping them all is safe.

Repeat 4b–4c until every contract is approved
(`review_queue.py status --dir alteryx-out/discovery-out` gives the per-contract view). Each
commented item is all-or-nothing: one the resolver refused comes back flagged `NOT APPLIED` with
its reason, and the next comment has to address that reason rather than restate the decision.
Target tooling, platform and columns are structurally locked — a comment can't change the target
schema, so a genuinely wrong target means going back to Step 2, not commenting harder.

Note for a re-run: a sweep rewrites `humanReviewItems`, which renumbers them. Proposals written
against the old numbering are marked `STALE` and never promoted, so re-run the agents for those
rather than hand-editing anything.

## Step 5 — build

```bash
for d in alteryx-out/discovery-out/*/; do
  name=$(basename "$d")
  contract="$d/data-contract.json"
  [ -f "alteryx-out/pipeline-out/$name/build-report.txt" ] && continue      # already built
  python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("approvedByHuman") else 1)' \
      "$contract" || continue                                               # unapproved
  toolkit agent pipeline-build <target-ds> \
      --contract "$contract" --output "alteryx-out/pipeline-out/$name"
done
```

The approval guard is the loop's, not a matter of remembering: anything it skips goes back
through Step 4. `--force-unresolved` overrides it only with the user's explicit OK, and produces
code embedding unreviewed guesses. Read every `build-report.txt` — judge failures and exhausted
retries go into the report, not glossed over. For dbt and pyspark runs, check each report's
`EXECUTION` section too: `SKIPPED` means the tool wasn't on PATH and nothing was executed, so fix
the environment and rebuild rather than recording the work as converted.

For reading the generated output, the `--max-retries` / `--llm-effort` knobs, and the optional
apply / seed / test follow-ups, use `/toolkit-pipeline:build` — the mechanics are identical.

## Step 6 — conversion report

Write `alteryx-out/conversion-report.md` for the user: the task list and the filtered-out count
from the dry run, documents that didn't parse, the **composed/free-text split with the reasons**,
macros that didn't inline, contracts approved, how many items the agents proposed versus how
many a person accepted (if auto-resolve ran), pipelines built, and judge failures.

Finish with the two things nobody else will say: deployment order across these pipelines was
never analyzed, because there is no Alteryx migration plan — so someone has to sequence the
cutover by hand, and the dry run's `workflow -> target` task list is the closest thing to a map.
And Alteryx scheduling lives in the Gallery, which nothing here reads, so the schedule is rebuilt
by hand too.

Command reference for `etl-extract`, `discovery` and `pipeline-build`: `docs/toolkit/agent.adoc`,
written into the project by `toolkit init`. Its etl-extract "Supported Platforms" table does not
list `alteryx` yet even where the CLI supports it — `toolkit agent etl-extract --help` is the
authority on disk.

Then `/alteryx-etl-conversion:status` for the whole picture.

## Guardrails

- **Never present the dry run's LLM projection as the cost.** It reads zero for Alteryx by
  construction. Quote the expression count from the `-v` line and say the real number is a
  fraction of it.
- **Never drop `-v`** from an `etl-extract` run. Without it the expression count and the
  composed/free-text reasons are not in the log, and the report has nothing to say.
- **Don't claim a migration plan.** There is no Alteryx assessment path; if the user wants waves
  and dependency order, that honestly doesn't exist for this platform today.
- **Don't let a free-text target pass as a converted one.** The split is in the log and belongs
  in the report.
- **Don't skip `--source-dialect`** or guess it from a DSN name. It is required, and it decides
  how every input query and column type is translated.
- **An agent's proposal is not a decision.** `accept` is where the person says yes; never run it
  without having shown them what they're accepting.

# phData Agent Marketplace

Claude Code plugin marketplace for phData's coding-agent extensions — plugins that package
[phData Toolkit](https://toolkit.phdata.io/docs) CLI workflows (skills, preflight scripts, hooks)
so engineering repos don't each carry their own `.claude/skills/`.

## Plugins

| Plugin | Description |
|---|---|
| [toolkit-core](toolkit-core/) | Toolkit CLI foundation: install, PATH setup, project init, JDBC connection/datasource configuration. Required by all other toolkit plugins. |
| [toolkit-pipeline](toolkit-pipeline/) | Dataspec-driven pipeline generation via `toolkit agent discovery` and `toolkit agent pipeline-build`: SQL, dbt, or PySpark transforms plus data-quality tests and a synthetic-data spec. |
| [toolkit-datagen](toolkit-datagen/) | Synthetic, fake, mock, and test data via `toolkit datagen`: the agent writes a data spec, the toolkit generates related tables at any volume to CSV or straight into a database, reproducibly via a seed. Also clones the shape of an existing database without copying rows. |
| [sql-migration-assessment](sql-migration-assessment/) | Assess a SQL database estate before migrating it: collect object DDL, script files (including Teradata BTEQ), or live query history; extract lineage; then cut dependency-ordered scored migration waves with `migration plan`. SQL Server, Oracle, Teradata, Snowflake, Databricks and more. Offline-capable; no LLM or agent license. |
| [informatica-assessment](informatica-assessment/) | Assess an Informatica PowerCenter estate: export completeness, `collect etl`, `ds lineage`, and `migration plan` into dependency-ordered scored waves with an inventory. Offline-capable; no LLM or agent license. |
| [informatica-etl-conversion](informatica-etl-conversion/) | Convert Informatica PowerCenter mappings into Snowflake or Databricks pipelines: `agent etl-extract` behind a dry-run cost gate, discovery with a grouped human-review queue, and pipeline-build — one migration-plan group at a time, or a small corpus in a single pass. |
| [procedure-etl-conversion](procedure-etl-conversion/) | Convert SQL Server (T-SQL), Oracle (PL/SQL) and Amazon Redshift (PL/pgSQL) stored-procedure ETL into Snowflake pipelines: `agent etl-extract --etl-platform=procedure` parses and dialect-translates each procedure **deterministically, with no LLM**, then discovery with a grouped review queue and pipeline-build. Snowflake target only. |
| [alteryx-etl-conversion](alteryx-etl-conversion/) | Convert Alteryx Designer workflows (`.yxmd`) and analytic apps (`.yxwz`) into Snowflake pipelines: `agent etl-extract --etl-platform=alteryx` inlines the `.yxmc` macros and walks back from each Output tool, then discovery with a grouped review queue and pipeline-build. One pass over the corpus — there is no Alteryx assessment or migration plan. |
| [snowflake-iceberg-design](snowflake-iceberg-design/) | Design Snowflake-managed Iceberg tables for data leaving a legacy database: `ds profile` with time-grain metrics, a sizing pass, then per-table `PARTITION BY` / `CLUSTER BY` / neither — permanent alternatives in Snowflake, so partitioning is confirmed table by table — plus target file size, Iceberg-safe column types, a report and `CREATE ICEBERG TABLE` DDL. No LLM or agent license. |

The plugins split along the line where the cost does. **Assessment** —
`sql-migration-assessment` for databases and SQL scripts, `informatica-assessment` for a
PowerCenter XML corpus — is free, needs no LLM, and often needs no database access either.
**Conversion** — `informatica-etl-conversion`, `procedure-etl-conversion`,
`alteryx-etl-conversion` — is license-gated and spends tokens. Each side installs and runs
without the other: a conversion plugin reads a plan off disk when there is one, and converts
everything in one pass when there isn't.

What converts, and what only assesses, is worth knowing before starting: a `migration plan` holds
stored procedures and scripts, Informatica mappings, SSIS packages and bare query patterns, and
only the first two have a converter today — procedures for SQL Server, Oracle and Redshift only.
Teradata, including BTEQ, is fully assessable and not convertible by any current plugin. Alteryx
is the reverse: convertible, but with no assessment path at all — the toolkit's analyzer doesn't
read it, so an Alteryx estate gets no lineage and no plan, and its cutover order stays manual.

Every conversion plugin's review queue can be **auto-resolved**: on request, one agent per
data contract reads the original mapping, procedure or workflow and proposes an answer to each
open review item. Proposals sit beside the contract until a person accepts them, so nothing an
agent writes reaches `--resolve` unreviewed.

## Install — Claude Code

Inside Claude Code:

```
/plugin marketplace add phdata/agent-marketplace
/plugin install toolkit-core@phdata
/plugin install toolkit-pipeline@phdata
/plugin install toolkit-datagen@phdata
/plugin install sql-migration-assessment@phdata
/plugin install informatica-assessment@phdata
/plugin install informatica-etl-conversion@phdata
/plugin install procedure-etl-conversion@phdata
/plugin install alteryx-etl-conversion@phdata
/plugin install snowflake-iceberg-design@phdata
```

Dependencies install automatically from this marketplace: `toolkit-pipeline`,
`toolkit-datagen`, `sql-migration-assessment`, `informatica-assessment` and
`snowflake-iceberg-design` each pull in
`toolkit-core`, and
`informatica-etl-conversion`, `procedure-etl-conversion` and `alteryx-etl-conversion` each pull in
`toolkit-core` and `toolkit-pipeline`.

For team/repo-wide auto-install, check a `.claude/settings.json` into the consuming repo —
see [docs/team-setup.md](docs/team-setup.md).

## Install — Cortex Code

Cortex Code consumes the same plugin format but not the marketplace catalog, so install each
plugin by its subdirectory:

```
cortex plugin install github:phdata/agent-marketplace/toolkit-core
cortex plugin install github:phdata/agent-marketplace/toolkit-pipeline
cortex plugin install github:phdata/agent-marketplace/toolkit-datagen
cortex plugin install github:phdata/agent-marketplace/sql-migration-assessment
cortex plugin install github:phdata/agent-marketplace/informatica-assessment
cortex plugin install github:phdata/agent-marketplace/informatica-etl-conversion
cortex plugin install github:phdata/agent-marketplace/procedure-etl-conversion
cortex plugin install github:phdata/agent-marketplace/alteryx-etl-conversion
cortex plugin install github:phdata/agent-marketplace/snowflake-iceberg-design
```

Notes:

- Append `@<branch>` to pin a branch (e.g. `github:phdata/agent-marketplace/toolkit-core@feature/initial_plugin`
  while testing pre-release changes); the subdirectory path goes *before* the `@`.
- Cortex does not auto-install dependencies — install `toolkit-core` explicitly alongside any
  other plugin, plus `toolkit-pipeline` for `informatica-etl-conversion`,
  `procedure-etl-conversion` and `alteryx-etl-conversion`.
- `cortex plugin update` re-fetches from the pinned source; `cortex plugin list` shows what's
  installed and enabled.
- Teams can also ship these via a Snowflake connection profile — see
  [docs/team-setup.md](docs/team-setup.md).

## Prerequisites

The plugins detect a missing or misconfigured Toolkit CLI and fix it with you
(`/toolkit-core:setup`), delegating installation to the official phData install scripts for
macOS, Linux, and Windows — see the
[install docs](https://toolkit.phdata.io/docs/toolkit-cli#installation). Most toolkit commands
also need an auth token (`toolkit auth`); some features are license-tiered (free vs pro).

Each plugin declares the Toolkit CLI releases it supports in a `toolkit.json` beside its
`.claude-plugin/plugin.json`; today every plugin supports `>=0.122.0 <1.0.0`. The preflight check
compares that range with `toolkit --version` and, on an older release, tells you to run
`toolkit admin upgrade`.

## Contributing

- One directory per plugin, manifest at `<plugin>/.claude-plugin/plugin.json`.
- **No top-level `bin/` directory.** Plugins distributed through claude.ai organization settings
  are rejected at sync if they ship one, because `bin/` is added to the Bash `PATH` without
  appearing on the admin approval surface. Put executables in `scripts/` instead. They are then
  not on PATH, and `${CLAUDE_PLUGIN_ROOT}` resolves only in hook commands — never in the Bash
  tool — so a skill must be told the absolute path. `toolkit-core`'s SessionStart hook prints
  its scripts' paths into every session for exactly this reason.
- Every pull request runs [`.github/workflows/pr-checks.yml`](.github/workflows/pr-checks.yml).
  It needs no API key, and any one of these failing fails the PR:
  - `claude plugin validate --strict` on every plugin and on the marketplace. Strict, because a
    SKILL.md with broken frontmatter is otherwise only a warning.
  - [`.github/scripts/check_marketplace.py`](.github/scripts/check_marketplace.py). Every
    dependency range must still resolve against the current versions, so bumping a plugin past
    its dependents' ranges fails here. It also flags plugin directories missing from the
    marketplace, a top-level `bin/`, and plugins with no install line in this README. Every
    plugin that runs the toolkit (`toolkit-core` and everything depending on it) needs a
    `toolkit.json`, `{"version": "<npm-style range>"}`, and the range must parse. Each of
    those plugins also commits a `toolkit-usage.json`: every `toolkit ...` call its skills,
    references and scripts make, with the flags and the file:line of each. The check fails
    when the file no longer matches what
    [`.github/scripts/toolkit_usage.py`](.github/scripts/toolkit_usage.py) extracts; rerun that
    script and commit the result whenever you edit a toolkit call (or a line above one).
  - The current public Toolkit CLI release, installed by
    [`.github/actions/setup-toolkit`](.github/actions/setup-toolkit/action.yml) (Java 25, cached
    by version), must run and fall inside `toolkit-core`'s `toolkit.json` range. A new toolkit
    release outside the range fails this until the ranges are updated.
  - The contract check,
    [`.github/scripts/check_toolkit_contract.py`](.github/scripts/check_toolkit_contract.py):
    every call in every `toolkit-usage.json`, checked against the `cli-surface.json` the
    current release publishes at `https://repo.phdata.io/toolkit-cli/<version>/` (its commands,
    options and enum values). It reports unknown commands, unknown options and enum values the
    release does not accept, with the file:line of each. A release that publishes no
    `cli-surface.json` fails the check (exit 3); releases before the toolkit started publishing
    it have none. Until a release in range carries the file, the job is off on pull requests:
    set the repository variable `TOOLKIT_CONTRACT_CHECK` to `true` to turn it on. A manual
    run of the workflow always includes it.
  - Each `<plugin>/tests/` directory runs as a standard-library `unittest` suite on Linux and
    Windows, under Python 3.9 and the current Python. `.github/tests/`, for the CI scripts,
    runs the same way on Linux only, where those scripts run.

- [`.github/workflows/toolkit-tier1.yml`](.github/workflows/toolkit-tier1.yml) runs the tier 1
  smoke runs: each plugin's deterministic flow, run with a released Toolkit CLI on the synthetic
  fixtures in [`.github/tier1/`](.github/tier1/), then the plugin's own script on what the
  toolkit wrote (for example `collect script`, `ds lineage --offline` and `migration plan`, then
  `plan.py`). Every step runs a command the way the plugin's SKILL.md tells the agent to, and a
  failure names that SKILL.md line; a flow whose skill line has changed fails too, so the flow
  gets updated with it. Nothing connects to a remote database and no LLM is called, but every
  toolkit command needs an auth token, so the workflow uses the `TOOLKIT_AUTH_TOKEN` repository
  secret and fails without it. Fork PRs, which GitHub gives no secrets, skip tier 1 with a
  warning. It runs on PRs that touch skills, scripts, references, templates, configs or
  `toolkit.json`; right after the toolkit's release workflow publishes a release (it dispatches
  this workflow with `toolkit-version` and `new-release: true`); daily when `latest` names a
  release that has not yet passed; and by hand for any version. Flows exist for every plugin except informatica-etl-conversion. Two of them have
  caveats. snowflake-iceberg-design profiles a SQLite database that the run builds from
  `legacy.sql` (the only flow that connects to a database, a local file). toolkit-pipeline runs
  `review_queue.py` on hand-written data contracts and no toolkit command, because contracts come
  from `agent discovery`, which needs a live warehouse and an LLM.

  Tiers 0 and 1 share one entry point that needs nothing from this repository's workflows, so
  the toolkit's deployment can run it on a build before publishing:
  `python3 .github/scripts/run-toolkit-checks <toolkit-dir>` (the directory holding
  `bin/toolkit`; `--tier`, `--plugin`, `--json-report`, `--summary`, `--work-dir`,
  `--require-auth`). Exit 0 means no breaks, 1 at least one break, 2 it could not run. Tier 0
  skips with a note when the build has no `cli-surface.json`, and tier 1 when there is no token.

  Run the same checks locally before opening a PR:
  `claude plugin validate --strict <plugin-dir>`, then
  `python3 .github/scripts/toolkit_usage.py` (if you touched a toolkit call), then
  `python3 .github/scripts/check_marketplace.py`, then
  `python3 -m unittest discover -s <plugin-dir>/tests`. To check the calls against a release's
  CLI: `python3 .github/scripts/check_toolkit_contract.py --surface <version|latest|file>`. To
  run the flows: `python3 .github/scripts/run-toolkit-checks <toolkit-dir>`, signed in with
  `toolkit auth` or with `TOOLKIT_AUTH_TOKEN` set.
- **Tier 2: agent scenarios.**
  [`.github/workflows/toolkit-tier2.yml`](.github/workflows/toolkit-tier2.yml) runs the plugins'
  eval cases tagged `tier2` with `claude plugin eval`: an agent uses the plugin, with a released
  Toolkit CLI on `PATH`, on a tier 1 fixture, and graders check the files the run leaves behind.
  It runs weekly, after each new-release tier 1 run, and by hand with a version (and optionally a
  case glob). It never runs on pull requests, because every case costs model money: the job
  pins `--model` and caps a run with `--max-cost-usd`. Each run's per-case results are kept
  (an Actions cache entry), so a case that passed on the previous release and fails on the new
  one fails the job and starts the fix loop. A case that has never passed is only a warning.
  Without the `ANTHROPIC_API_KEY` or `TOOLKIT_AUTH_TOKEN` secret the job skips
  with a notice. Cases exist in toolkit-datagen (validate, then generate an example spec to CSV)
  and snowflake-iceberg-design (profile, `ds codegen` facts and sizing on the SQLite fixture).

  To add a tier 2 case to a plugin's eval suite:
  - Write `<plugin>/evals/<case>/case.yaml` (`schema_version: "1.1"`) with `tags: [tier2]`,
    `plugins: [../.., ../../../toolkit-core]` (the plugin and the dependency it declares; the
    eval loads only the plugins listed) and `context.scaffold_script: scaffold.sh`. Give it
    `runs: 1` and enough `max_turns` and `timeout_seconds` for the whole flow.
  - The scaffold sources [`.github/tier2/scaffold-lib.sh`](.github/tier2/scaffold-lib.sh), calls
    `tier2_project <ds> <url>` to write the project's `toolkit.conf`, and copies or builds its
    inputs from `.github/tier1/` (`$TIER2_FIXTURES`) or the plugin's own examples. Reuse tier 1
    fixtures; don't copy them.
  - Write the prompt the way a user would ask, saying what they have already agreed to and that
    the agent should not stop to ask, so the run reaches the files.
  - Grade with `file_exists` (it sees only files the run created, never the scaffold's) and
    `regex` on a file's contents (`target: {source: file, path: ...}`) or on the `trace`. Avoid
    `llm` graders here: tier 2 should only fail when the toolkit or the plugin changed. Pin
    anything random (`--seed`) and match only values the fixture fixes.
  - Run it on a release before opening the PR, signed in to Claude Code and with a saved
    toolkit token (`toolkit auth --set`):
    `python3 .github/scripts/run-tier2-evals <toolkit-dir> --plugin <plugin> --case <case> --model <model> --max-cost-usd 2`.
    Each of the two existing cases costs about $0.30 with Sonnet.

  How a case reaches the toolkit, and the catch: the eval runs every Bash command in an OS
  sandbox that withholds secret-looking environment variables (even `EVAL_*` ones) and the
  operator's home, so `TOOLKIT_AUTH_TOKEN` and `~/.toolkit` never reach the agent. The scaffold
  runs outside the sandbox, so `tier2_project` copies the `authToken` line from the operator's
  `~/.toolkit/toolkit.conf` into the run's project `toolkit.conf`. The agent under test can
  therefore read the token, so tier 2 runs only this repository's plugins, and the workflow
  uploads the results JSON only, never traces or workspaces. The sandbox can read a directory
  that is on `PATH`, so `run-tier2-evals` puts the release directory and its `bin/` there (the
  launcher loads the jars in `lib/`). A plain run of a suite also picks up its tier 2 cases,
  which score 0 without `--scaffold`, `--allow-tools Bash` and a toolkit; to leave them out,
  select the routing cases by their tags with `--tag`.
- **Fix PRs for toolkit breaks.**
  [`.github/workflows/toolkit-fix.yml`](.github/workflows/toolkit-fix.yml) runs when tier 1
  fails on `main` for a new release, when tier 2 finds a case that passed on the previous
  release and fails on the new one, or by hand with a version. That tier 1 run is either the
  one the toolkit's release job dispatches or the daily scheduled one. The fix loop never runs
  for a pull request's tier 1, nor for a tier 1 run dispatched by hand. The toolkit is the source of truth, so every fix lands
  here. The workflow reruns tiers 0 and 1 on that release and gives each break a
  fingerprint, `tkfix-<12 hex>`, built from the tier, plugin, command or step, and kind. Then,
  per fingerprint:
  - If an open PR carries the fingerprint, it gets a "still failing" comment.
  - If two PRs with it were closed unmerged, it gets an issue instead, which says only what is
    already public.
  - If it was handled today, it is skipped.
  - Otherwise an agent tries a fix, through `anthropics/claude-code-action@v1` with a pinned
    model, `--max-turns`, `--max-budget-usd` and a strict `--allowedTools` list. The agent
    gets the finding, the plugin lines, the failing output, the new release's `--help` and,
    when the release publishes one, its CLI surface. It may only edit files inside plugin
    directories, and a hook blocks any other edit. It cannot commit, push or open anything,
    and it never has the toolkit token.

  When the agent decides the toolkit itself is broken (a crash, or output that contradicts its
  own help), the evidence goes to the toolkit team's private Slack channel and nothing public
  is opened. Otherwise jobs without an LLM apply the edit to `main` and check it. A change to
  `.github/`, `CODEOWNERS`, an allowlist, `.claude/` or `marketplace.json` is rejected. Every
  touched `toolkit.json` range must still admit the release. A fix that needs the release
  must raise the range's minimum to it. The broken plugin's tiers are rerun on the same
  release, and its tests and `check_marketplace.py` run too. The workflow then opens a
  **draft** PR with the fingerprint in its body. It marks the PR ready only when all of that
  passed. Nothing merges automatically.

  A tier 2 finding is taken from the tier 2 run's report rather than rerun. Its fingerprint uses
  the case name, the agent gets the whole case file, and the verify job reruns that case on the
  patched plugin (with the tier 2 model) as well as the plugin's tiers 0 and 1.

  The rules live in
  [`.github/scripts/toolkit_fix.py`](.github/scripts/toolkit_fix.py), with tests in
  `.github/tests/test_toolkit_fix.py`. Settings:

  | Name | Kind | What for |
  |---|---|---|
  | `ANTHROPIC_API_KEY` | secret | The agent, tier 2 eval runs, and verifying a tier 2 fix. To use Bedrock for the agent instead, see the comment in the workflow. |
  | `TOOLKIT_AUTH_TOKEN` | secret | Already used by tier 1. Never given to the agent's job. |
  | `TOOLKIT_BUG_SLACK_WEBHOOK` | secret | Suspected toolkit bugs. If it is unset, the run only warns. |
  | `TOOLKIT_FIX_APP_ID` | variable | A GitHub App that opens fix PRs, so `pr-checks.yml` runs on them. |
  | `TOOLKIT_FIX_APP_PRIVATE_KEY` | secret | The private key of that GitHub App. |
  | `TOOLKIT_FIX_REVIEWERS` | variable | Optional. Comma-separated reviewers for fix PRs. |

  Without the App, PRs are opened with `GITHUB_TOKEN`, which triggers no workflows, so
  `pr-checks.yml` is dispatched on the PR's branch instead.

  Reviewing a fix PR:
  - Treat it like any contributor's PR. Its description was written by the agent.
  - Closing one unmerged counts as a failed attempt. After two, the loop stops and opens an
    issue.
  - Keep the `toolkit-fix-fingerprint:` line in its body, because that line is how the loop
    finds the PR again.
  - To fix a break by hand, open your own PR and put that line in its body.
- **Eval suites run locally, not in CI.** A `<plugin>/evals/` suite needs an API key, costs a few
  dollars per run, and is graded partly by an LLM judge that varies from run to run. Run it
  before asking for review when a change touches skills; the suite's `evals/README.md` has the
  command, including the step that strips the plugin's dependencies first.
- Local development: `claude --plugin-dir ./<plugin-dir>`, then `/reload-plugins` to pick up edits.
- Releases are git tags of the form `<plugin-name>--v<version>`, pushed with `claude plugin tag --push`.

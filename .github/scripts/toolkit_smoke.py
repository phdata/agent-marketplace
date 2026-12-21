"""
toolkit_smoke.py - tier 1 offline smoke runs: each plugin's deterministic flow, run with a real
Toolkit CLI on the synthetic fixtures in .github/tier1/, then the plugin's own script on the
toolkit's output. Driven by .github/scripts/run-toolkit-checks; Python 3.9+ standard library.

Every flow runs the commands the way the plugin's SKILL.md tells the agent to run them. Each
step names that place (an "anchor": a file and a piece of text in it), and a finding reports it
as <plugin>/<file>:<line>. An anchor that is no longer in its file is a finding too, so a skill
edit cannot leave its flow silently testing a command nobody runs any more.

Nothing here calls an LLM or connects to a remote database (snowflake-iceberg-design profiles a
local SQLite file it builds from a committed SQL script). The toolkit needs an auth token for every
command (TOOLKIT_AUTH_TOKEN, or authToken in the global ~/.toolkit/toolkit.conf); without one
the whole tier is skipped with that reason, since a run could only fail.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / ".github" / "tier1"
STEP_TIMEOUT = 600
NO_TOKEN = re.compile(r"Auth token was not found|cannot be run from a non-interactive shell")
# The toolkit's token advisories, repeated on every command; dropped from reported output.
NOISE = re.compile(r"auth token|auth-token|phdata\.io token|customer's behalf|"
                   r"customer token|JAVA_TOOL_OPTIONS", re.I)
CONF_VAR = re.compile(r"\$\{\??([A-Za-z_][A-Za-z0-9_]*)\}")


class FlowStop(Exception):
    """A step failed; its finding is recorded and the rest of the flow cannot run."""


def tail(output, lines=25):
    """The last lines of a step's output, for a finding. Findings become public (PR text, the
    fix loop's agent input), so the auth token is masked even if a command printed it."""
    kept = [line for line in output.splitlines() if not NOISE.search(line)]
    text = "\n".join(kept[-lines:])
    token = os.environ.get("TOOLKIT_AUTH_TOKEN", "")
    return text.replace(token, "***") if len(token) >= 8 else text


def stub_conf(name, url):
    """A no-access stub datasource: its JDBC scheme only sets the SQL dialect."""
    return 'ds {\n  datasources {\n    %s {\n      url = "%s"\n    }\n  }\n}\n' % (name, url)


class Flow:
    def __init__(self, runner, plugin):
        self.runner, self.plugin = runner, plugin
        self.findings, self.steps = [], 0

    def anchor(self, relpath, text, plugin=None):
        """'<plugin>/<relpath>:<line>' of the first line containing text."""
        plugin = plugin or self.plugin
        where = "%s/%s" % (plugin, relpath)
        try:
            lines = (REPO / plugin / relpath).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for number, line in enumerate(lines, 1):
            if text in line:
                return "%s:%d" % (where, number)
        self.finding("stale-flow", "anchor", "%s no longer contains %r: update the flow in "
                     ".github/scripts/toolkit_smoke.py to match the skill" % (where, text), [where])
        return where

    def finding(self, kind, step, message, at, output=""):
        self.findings.append({"tier": 1, "plugin": self.plugin, "kind": kind, "step": step,
                              "message": message, "at": list(at), "output": tail(output)})

    def check(self, ok, step, message, at, output=""):
        if not ok:
            self.finding("output-mismatch", step, message, at, output)
            raise FlowStop()

    def project(self, name, conf):
        path = self.runner.work / self.plugin / name
        if path.exists():
            shutil.rmtree(str(path))
        path.mkdir(parents=True)
        if conf is not None:
            (path / "toolkit.conf").write_text(conf, encoding="utf-8")
        return path

    def _run(self, kind, step, argv, cwd, at, expect, env):
        self.steps += 1
        rc, output = self.runner.run(argv, cwd, env)
        if rc != 0:
            self.finding(kind, step, "exited %s" % rc, at, output)
            raise FlowStop()
        for pattern in expect:
            if not re.search(pattern, output, re.M):
                self.finding("output-mismatch", step, "output no longer matches %r, which the "
                             "skill relies on" % pattern, at, output)
                raise FlowStop()
        return output

    def toolkit(self, step, args, cwd, at, expect=(), env=None):
        return self._run("toolkit-failed", step, [self.runner.toolkit] + list(args), cwd, at,
                         expect, env)

    def script(self, step, plugin_script, args, cwd, at, expect=(), env=None):
        argv = [sys.executable, str(REPO / plugin_script)] + list(args)
        return self._run("script-failed", step, argv, cwd, at, expect, env)


def _plan_steps(flow, project, ds, sources, skill, plan_args=()):
    """collect script, ds lineage --offline and migration plan, as sql-migration-assessment
    documents them (the procedure plugin defers to the same route)."""
    sma = "sql-migration-assessment"
    flow.toolkit("collect script", ["collect", "script", ds, "-i", sources], project,
                 [flow.anchor("skills/collect/SKILL.md", "toolkit collect script <ds> -i", sma), skill],
                 [r"Script import complete: [1-9]\d* statements from [1-9]\d* files"])
    lineage_at = [flow.anchor("skills/lineage/SKILL.md", "toolkit ds lineage <ds> --offline", sma)]
    out = flow.toolkit("ds lineage --offline", ["ds", "lineage", ds, "--offline"], project,
                       lineage_at, [r"^Patterns failed: (\d+)", r"^Lineage edges created: [1-9]"])
    failed = int(re.search(r"^Patterns failed: (\d+)", out, re.M).group(1))
    flow.check(failed == 0, "ds lineage --offline", "%d fixture statement(s) no longer parse"
               % failed, lineage_at, out)
    flow.toolkit("migration plan", ["migration", "plan", ds] + list(plan_args), project,
                 [flow.anchor("skills/plan/SKILL.md", "toolkit migration plan <ds>", sma)],
                 [r"Plan written to"])


def flow_sql_migration_assessment(flow):
    """collect script, ds lineage --offline, migration plan -> plan.py on a 14-script workload."""
    ds, plugin = "legacy_dw", "sql-migration-assessment"
    project = flow.project("project", stub_conf(ds, "jdbc:sqlserver://localhost:1433;databaseName=DW"))
    scripts = sorted(p.name for p in (FIXTURES / plugin / "sql-scripts").glob("*.sql"))
    shutil.copytree(str(FIXTURES / plugin / "sql-scripts"), str(project / "sql-scripts"))
    preset = flow.anchor("skills/plan/SKILL.md", "--hub-min-component-size 10 --hub-min-readers 4")
    _plan_steps(flow, project, ds, "sql-scripts/", preset,
                ["--hub-min-component-size", "10", "--hub-min-readers", "4", "--max-group-size", "8"])
    for name in ("plan.txt", "inventory.csv"):
        flow.check((project / "migration-plan" / ds / name).is_file(), "migration plan",
                   "no migration-plan/%s/%s, which the plan skill reads" % (ds, name), [preset])

    script = plugin + "/scripts/plan.py"
    out = flow.script("plan.py kinds", script, ["kinds", ds], project,
                      [flow.anchor("skills/plan/SKILL.md", "plan.py kinds")],
                      [r"^SCRIPT_FILE\s+([1-9]\d*)", r"^QUERY_PATTERN\s+0\b"])
    flow.check("unrecognized kind" not in out, "plan.py kinds",
               "the plan holds a process kind plan.py does not know", [script], out)
    flow.script("plan.py summary", script, ["summary", ds], project,
                [flow.anchor("skills/plan/SKILL.md", "plan.py summary")],
                [r"^waveCount\s+[2-9]", r"^unparsedPatternCount\s+0$"])
    groups_at = [flow.anchor("skills/plan/SKILL.md", "plan.py groups")]
    out = flow.script("plan.py groups", script, ["groups", ds], project, groups_at,
                      [r"^wave\tgroup\tprocesses\tscript_file\t"])
    rows = [line.split("\t") for line in out.splitlines()[1:] if line.strip()]
    flow.check(len(rows) >= 2, "plan.py groups", "expected 2 or more groups", groups_at, out)
    for wave, group, processes in ((r[0], r[1], r[2]) for r in rows):
        if processes == "0":
            continue
        out = flow.script("plan.py processes", script, ["processes", ds, wave, group], project,
                          groups_at)
        # A SCRIPT_FILE process id is the imported script's path: the procedure plugin's
        # planned mode depends on that to find the files to extract.
        names = [Path(line.strip()).name for line in out.splitlines() if line.strip()]
        flow.check(names and set(names) <= set(scripts), "plan.py processes",
                   "process ids in %s are not the imported script paths" % group, groups_at, out)


def flow_procedure_etl_conversion(flow):
    """etl-extract --etl-platform=procedure --dry-run per dialect, then the planned-mode route:
    collect script, ds lineage --offline, migration plan -> proc_plan.py."""
    plugin, skill = "procedure-etl-conversion", "skills/convert/SKILL.md"
    dry_at = flow.anchor(skill, "--dry-run 2>&1 | tee procedure-out/etl-extract-dryrun.log")
    summary_at = flow.anchor(skill, "Extracted 1 procedure(s) from 1 file(s)")
    summary = (r"Extracted (\d+) procedure\(s\) from (\d+) file\(s\) \S+ (\d+) spec task\(s\); "
               r"(\d+) parse failure\(s\), (\d+) translation failure\(s\), (\d+) target\(s\) "
               r"skipped \(unsupported statement shape\), (\d+) procedural-loop spec\(s\), "
               r"(\d+) target\(s\) handed to human review")
    expected_tasks = {
        "mssql": ["dbo.usp_load_dim_customer -> dim_customer", "dbo.usp_load_fact_orders -> fact_orders"],
        "oracle": ["dw.load_dim_product -> dim_product", "dw.merge_fact_shipment -> fact_shipment"],
    }
    # etl-extract runs from a toolkit project, as the skill's preflight makes sure of.
    work = flow.project("dry-run", stub_conf("unused", "jdbc:sqlite:unused.db"))
    for dialect, tasks in sorted(expected_tasks.items()):
        out = flow.toolkit("etl-extract --dry-run (%s)" % dialect,
                           ["agent", "etl-extract", str(FIXTURES / plugin / dialect),
                            "--etl-platform=procedure", "--source-dialect=" + dialect,
                            "--target-platform=SNOWFLAKE", "--dry-run"],
                           work, [dry_at, summary_at],
                           [summary, r"Expected LLM calls: .*loop classification", r"^Tasks that would run:"])
        counts = re.search(summary, out).groups()
        flow.check(counts[3] == "0" and counts[4] == "0", "etl-extract --dry-run (%s)" % dialect,
                   "parse or translation failures on the fixture procedures", [summary_at], out)
        for task in tasks:
            flow.check("  - " + task in out, "etl-extract --dry-run (%s)" % dialect,
                       "task %r missing from 'Tasks that would run:'" % task, [dry_at], out)

    ds = "legacy_mssql"
    project = flow.project("planned", stub_conf(ds, "jdbc:sqlserver://localhost:1433;databaseName=DW"))
    shutil.copytree(str(FIXTURES / plugin / "mssql"), str(project / "procedures"))
    _plan_steps(flow, project, ds, "procedures/",
                flow.anchor(skill, "can import them as query history"))
    script = plugin + "/scripts/proc_plan.py"
    groups_at = [flow.anchor(skill, "proc_plan.py groups")]
    out = flow.script("proc_plan.py groups", script, ["groups", ds], project, groups_at,
                      [r"^\d+\t.+\t[1-9]\d*\t\d+$"])
    row = next((line.split("\t") for line in out.splitlines()
                if line.count("\t") == 3 and line.split("\t")[2] != "0"), None)
    flow.check(row, "proc_plan.py groups", "no group holds a procedure", groups_at, out)
    wave, group = row[:2]
    out = flow.script("proc_plan.py processes", script, ["processes", ds, wave, group], project,
                      [flow.anchor(skill, "proc_plan.py processes")])
    names = sorted(Path(line.strip()).name for line in out.splitlines() if line.strip())
    wanted = sorted(p.name for p in (FIXTURES / plugin / "mssql").glob("*.sql"))
    flow.check(names == wanted, "proc_plan.py processes", "expected the procedure files %s, got "
               "%s" % (wanted, names), [flow.anchor(skill, "proc_plan.py processes")], out)


def flow_toolkit_core(flow):
    """toolkit init, each connect/examples/*.conf in its own project, then toolkit_check.py
    --level datasource and `toolkit ds list <ds>` (which loads the config without connecting;
    a bare `ds list` connection-tests every datasource)."""
    base = flow.project("init", None)
    flow.toolkit("toolkit init", ["init"], base, [flow.anchor("scripts/toolkit_setup.py", '["toolkit", "init"]')])
    flow.check((base / "toolkit.conf").is_file(), "toolkit init", "init wrote no toolkit.conf",
               [flow.anchor("scripts/toolkit_setup.py", '["toolkit", "init"]')])
    base_conf = (base / "toolkit.conf").read_text(encoding="utf-8")
    check_at = flow.anchor("skills/connect/SKILL.md", "toolkit_check.py --level datasource --datasource")
    examples = sorted((REPO / flow.plugin / "skills" / "connect" / "examples").glob("*.conf"))
    for example in examples:
        rel = "skills/connect/examples/" + example.name
        text = example.read_text(encoding="utf-8")
        found = re.search(r"^ds\s*\{\s*datasources\s*\{\s*(\w+)", text, re.M)
        if not found:
            flow.finding("output-mismatch", "example", "no ds.datasources block", [flow.plugin + "/" + rel])
            continue
        ds = found.group(1)
        at = ["%s/%s:%d" % (flow.plugin, rel, text[:found.start(1)].count("\n") + 1), check_at]
        project = flow.project(example.stem, base_conf + "\n" + text)
        env = dict((name, "placeholder") for name in CONF_VAR.findall(text))
        try:
            flow.script("toolkit_check.py (%s)" % example.stem, flow.plugin + "/scripts/toolkit_check.py",
                        ["--level", "datasource", "--datasource", ds], project, at,
                        [r"^ok datasource: %s$" % ds], env)
            flow.toolkit("ds list %s" % ds, ["ds", "list", ds], project, at, env=env)
        except FlowStop:
            continue  # one broken example must not hide the others


def flow_toolkit_datagen(flow):
    """datagen validate on each example spec, as the generate skill runs it."""
    examples = REPO / flow.plugin / "references" / "examples"
    project = flow.project("project", stub_conf("unused", "jdbc:sqlite:unused.db"))
    (project / "datagen").mkdir()
    for csv in examples.glob("*.csv"):  # staticSource paths resolve from the working directory
        shutil.copy(str(csv), str(project / csv.name))
    # The whole command line, so a change to the skill's flags fails here until the flow follows.
    skill_at = flow.anchor("skills/generate/SKILL.md",
                           "toolkit datagen validate datagen/<name>-spec.yaml --scale 1 --seed 42")
    for spec in sorted(examples.glob("*.yaml")):
        shutil.copy(str(spec), str(project / "datagen" / spec.name))
        try:
            flow.toolkit("datagen validate %s" % spec.name,
                         ["datagen", "validate", "datagen/" + spec.name, "--scale", "1", "--seed", "42"],
                         project, ["%s/references/examples/%s" % (flow.plugin, spec.name), skill_at],
                         [r"^Rows generated: [1-9]"])
        except FlowStop:
            continue


def flow_informatica_assessment(flow):
    """collect etl, ds lineage --offline, migration plan -> infa_plan.py on three synthetic
    PowerCenter mappings, where m_fact_orders reads what the other two load."""
    ds, plugin = "legacy_dw", flow.plugin
    collect, lineage, plan = "skills/collect/SKILL.md", "skills/lineage/SKILL.md", "skills/plan/SKILL.md"
    project = flow.project("project", stub_conf(ds, "jdbc:oracle:thin:@localhost:1521/LEGACY"))
    shutil.copytree(str(FIXTURES / plugin / "informatica-xml"), str(project / "informatica-xml"))
    flow.script("infa_corpus.py count", plugin + "/scripts/infa_corpus.py", ["count"], project,
                [flow.anchor(collect, "infa_corpus.py count")], [r"^3$"])
    flow.toolkit("collect etl", ["collect", "etl", ds, "--type=INFORMATICA", "-i", "informatica-xml",
                                 "--replace-all"], project,
                 [flow.anchor(collect, "toolkit collect etl legacy_dw --type=INFORMATICA "
                                       "-i informatica-xml --replace-all")],
                 [r"ETL import complete: 3 package\(s\), [1-9]\d* SQL fragment\(s\)", r"^Endpoint types: "])
    lineage_at = [flow.anchor(lineage, "toolkit ds lineage legacy_dw --offline")]
    out = flow.toolkit("ds lineage --offline", ["ds", "lineage", ds, "--offline"], project, lineage_at,
                       [r"^Patterns failed: (\d+)", r"^Lineage edges created: [1-9]",
                        r"^Parse success rate: ", r"^Tables enriched: [1-9]"])
    failed = int(re.search(r"^Patterns failed: (\d+)", out, re.M).group(1))
    flow.check(failed == 0, "ds lineage --offline", "%d fixture SQL override(s) no longer parse"
               % failed, lineage_at, out)
    flow.toolkit("migration plan", ["migration", "plan", ds], project,
                 [flow.anchor(plan, "toolkit migration plan legacy_dw")], [r"Plan written to"])

    script = plugin + "/scripts/infa_plan.py"
    flow.script("infa_plan.py summary", script, ["summary", ds], project,
                [flow.anchor(plan, "infa_plan.py summary")],
                [r"^waveCount\s+[2-9]", r"^unparsedPatternCount\s+0$"])
    groups_at = [flow.anchor(plan, "infa_plan.py groups")]
    out = flow.script("infa_plan.py groups", script, ["groups", ds], project, groups_at,
                      [r"^\d+\t.+\t\d+\t\d+$"])
    waves = {}
    for wave, group, mappings in (line.split("\t")[:3] for line in out.splitlines() if line.strip()):
        if mappings == "0":
            continue
        names = flow.script("infa_plan.py processes", script, ["processes", ds, wave, group],
                            project, groups_at).split()
        waves.update((name, int(wave)) for name in names)
    flow.check(sorted(waves) == ["m_dim_customer", "m_fact_orders", "m_stg_orders"],
               "infa_plan.py processes", "expected the three fixture mappings, got %s"
               % sorted(waves), groups_at, out)
    flow.check(waves["m_fact_orders"] > max(waves["m_stg_orders"], waves["m_dim_customer"]),
               "infa_plan.py groups", "m_fact_orders reads what the other two mappings load, "
               "but its wave is not later than theirs: %s" % waves, groups_at, out)


def flow_alteryx_etl_conversion(flow):
    """agent etl-extract --etl-platform=alteryx --dry-run -v on one synthetic workflow that calls
    one synthetic macro, checking each line the convert skill reads out of the dry run."""
    skill = "skills/convert/SKILL.md"
    # etl-extract runs from a toolkit project, as the skill's preflight makes sure of.
    project = flow.project("project", stub_conf("unused", "jdbc:sqlite:unused.db"))
    shutil.copytree(str(FIXTURES / flow.plugin / "alteryx-workflows"), str(project / "alteryx-workflows"))
    dry_at = flow.anchor(skill, "--dry-run -v 2>&1 | tee alteryx-out/etl-extract-dryrun.log")
    filtered = r"(\d+) filtered out by platform heuristics"
    counts = r"(\d+) Alteryx target\(s\) in (\d+) workflow\(s\), (\d+) expression\(s\)"
    out = flow.toolkit("etl-extract --dry-run", [
        "agent", "etl-extract", "alteryx-workflows", "--etl-platform=alteryx",
        "--source-dialect=oracle", "--target-platform=snowflake", "--dry-run", "-v"], project, [dry_at],
        [r"^Tasks that would run:", filtered, r"0 expression requests",
         r"Expected LLM calls: up to 0 expression batch\(es\)", counts])
    flow.check("  - sales_daily -> FACT_SALES" in out, "etl-extract --dry-run",
               "task 'sales_daily -> FACT_SALES' missing from 'Tasks that would run:'",
               [flow.anchor(skill, "`- <workflow> -> <target>`")], out)
    flow.check(re.search(filtered, out).group(1) == "1", "etl-extract --dry-run",
               "expected 1 filtered out (the workflow's CSV output)",
               [flow.anchor(skill, "`N filtered out by platform heuristics`")], out)
    # 4 = the workflow's two Formula fields and its Filter, plus the macro's Formula: the macro
    # was inlined.
    flow.check(re.search(counts, out).groups() == ("1", "1", "4"), "etl-extract --dry-run",
               "expected 1 target in 1 workflow with 4 expressions (3 if the macro did not inline)",
               [flow.anchor(skill, 'grep "Alteryx target(s)" alteryx-out/etl-extract-dryrun.log')], out)


def flow_snowflake_iceberg_design(flow):
    """ds profile with the plugin's grain overlay on a SQLite database built from legacy.sql,
    ds codegen with the facts template, then iceberg_sizing.py."""
    import sqlite3
    ds, plugin, skill = "legacy", flow.plugin, "skills/profile/SKILL.md"
    overlay = ['ds { include classpath("tools/ds/profile.conf") }', 'include "tools/ds/iceberg-profile.conf"']
    overlay_at = [flow.anchor(skill, line) for line in overlay]
    project = flow.project("project", stub_conf(ds, "jdbc:sqlite:legacy.db") + "\n".join(overlay) + "\n")
    (project / "tools" / "ds").mkdir(parents=True)
    shutil.copy(str(REPO / plugin / "config" / "iceberg-profile.conf"), str(project / "tools" / "ds"))
    db = sqlite3.connect(str(project / "legacy.db"))
    try:
        db.executescript((FIXTURES / plugin / "legacy.sql").read_text(encoding="utf-8"))
        days, recent = db.execute("SELECT COUNT(DISTINCT order_date), SUM(order_date >= "
                                  "DATE('now', '-365 days')) FROM orders").fetchone()
    finally:
        db.close()
    flow.toolkit("ds profile", ["ds", "profile", ds, "--filter", "*"], project,
                 [flow.anchor(skill, "toolkit ds profile <ds> --filter '<glob>'")] + overlay_at,
                 [r"Created profile snapshot for data source legacy"])
    facts = project / "iceberg-design" / ds / "facts"
    codegen_at = [flow.anchor(skill, "toolkit ds codegen <ds>:profile:latest --target snowflake")]
    flow.toolkit("ds codegen", ["ds", "codegen", ds + ":profile:latest", "--target", "snowflake",
                                "--templates", str(REPO / plugin / "templates" / "facts"), "-o", str(facts)],
                 project, codegen_at)
    flow.check((facts / "iceberg-facts.json").is_file(), "ds codegen",
               "no iceberg-facts.json rendered from templates/facts", codegen_at)
    script, args = plugin + "/scripts/iceberg_sizing.py", [str(facts / "iceberg-facts.json")]
    sizing_at = [flow.anchor(skill, 'iceberg_sizing.py "$PROJ/iceberg-design/<ds>/facts/iceberg-facts.json" '
                                    "--format text")]
    json_at = [flow.anchor("skills/recommend/SKILL.md",
                           'iceberg_sizing.py "$OUT/facts/iceberg-facts.json" > "$OUT/sizing.json"')]
    out = flow.script("iceberg_sizing.py", script, args, project, json_at)
    try:
        tables = {t["table"]: t for t in json.loads(out)["tables"]}
        order_date = next(c for c in tables["orders"]["time_columns"] if c["column"] == "order_date")
    except (ValueError, KeyError, StopIteration):
        flow.check(False, "iceberg_sizing.py", "no orders.order_date time column in the JSON report",
                   json_at, out)
    flow.check(sorted(tables) == ["customer", "orders", "region"], "iceberg_sizing.py",
               "expected the tables customer, orders and region, got %s" % sorted(tables), json_at, out)
    # Both grain metrics come from config/iceberg-profile.conf: null means the overlay did not apply.
    flow.check((order_date["distinct_days"], order_date["rows_last_365d"]) == (days, recent),
               "iceberg_sizing.py", "orders.order_date grain metrics %s, expected (%d, %d) from the "
               "database" % ((order_date["distinct_days"], order_date["rows_last_365d"]), days, recent),
               ["%s/config/iceberg-profile.conf" % plugin] + json_at, out)
    flow.script("iceberg_sizing.py --format text", script, args + ["--format", "text"], project,
                sizing_at, [r"^orders\s+rows=5000\b", r"^\s+time order_date\s+days=%d/" % days])


def flow_toolkit_pipeline(flow):
    """review_queue.py list on two synthetic data contracts. No toolkit command: tier 2 (a real
    discovery run) does not exist yet to save a contract from, so the fixture follows the shape
    the plugin's skills document (sourceToTarget.humanReviewItems[] of description, comment and
    resolverNote) and checks the script's grouping, not the toolkit."""
    project = flow.project("project", None)
    shutil.copytree(str(FIXTURES / flow.plugin / "discovery-out"), str(project / "discovery-out"))
    flow.script("review_queue.py list", flow.plugin + "/scripts/review_queue.py", ["list"], project,
                [flow.anchor("skills/discover/SKILL.md", "python3 <plugin>/scripts/review_queue.py list")],
                [r"^5 review item\(s\) across 3 distinct question\(s\)$",
                 r"^#1  2x  \[LOW CONFIDENCE\]", r"^      contracts: dim_customer, fact_sales$",
                 r"1 NOT APPLIED - read the resolver note"])


FLOWS = {
    "sql-migration-assessment": flow_sql_migration_assessment,
    "procedure-etl-conversion": flow_procedure_etl_conversion,
    "toolkit-core": flow_toolkit_core,
    "toolkit-datagen": flow_toolkit_datagen,
    "informatica-assessment": flow_informatica_assessment,
    "alteryx-etl-conversion": flow_alteryx_etl_conversion,
    "snowflake-iceberg-design": flow_snowflake_iceberg_design,
    "toolkit-pipeline": flow_toolkit_pipeline,
}
# Tier 1 flows that are planned but not written yet: {plugin: reason}, listed as skipped.
PENDING = {}


class Runner:
    def __init__(self, toolkit, work, plugins=None, timeout=STEP_TIMEOUT):
        self.toolkit, self.work, self.timeout = str(toolkit), Path(work), timeout
        self.plugins = plugins
        self.bin_dir = str(Path(toolkit).parent)

    def run(self, argv, cwd, extra_env=None):
        env = dict(os.environ)
        env.update(extra_env or {})
        # The toolkit reads $TOOLKIT_PROJECT_HOME/toolkit.conf, else ./toolkit.conf.
        env["TOOLKIT_PROJECT_HOME"] = str(cwd)
        env["PATH"] = self.bin_dir + os.pathsep + env.get("PATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            done = subprocess.run(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=self.timeout)
        except subprocess.TimeoutExpired as e:
            return "timeout", (e.output or b"").decode("utf-8", "replace") + \
                "\n(killed after %ss)" % self.timeout
        except OSError as e:
            return "not-run", str(e)
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def auth_problem(self):
        """None when the toolkit has a token, else why tier 1 cannot run."""
        probe = self.work / "auth-probe"
        probe.mkdir(parents=True, exist_ok=True)
        (probe / "toolkit.conf").write_text(stub_conf("probe", "jdbc:sqlite:probe.db"), encoding="utf-8")
        rc, output = self.run([self.toolkit, "ds", "list"], probe)
        if NO_TOKEN.search(output):
            return ("the toolkit has no auth token (set TOOLKIT_AUTH_TOKEN); every toolkit "
                    "command refuses to run without one")
        if rc != 0:
            return "toolkit ds list failed in an empty project (exit %s): %s" % (rc, tail(output, 5))
        return None

    def run_all(self):
        report = {"flows": [], "breaks": [], "skipped": []}
        selected = [p for p in list(FLOWS) + list(PENDING) if not self.plugins or p in self.plugins]
        problem = self.auth_problem()
        for plugin in selected:
            if plugin in PENDING or problem:
                report["skipped"].append({"plugin": plugin, "reason": PENDING.get(plugin) or problem})
                continue
            flow, started = Flow(self, plugin), time.time()
            try:
                FLOWS[plugin](flow)
            except FlowStop:
                pass
            report["breaks"].extend(flow.findings)
            report["flows"].append({"plugin": plugin, "ok": not flow.findings, "steps": flow.steps,
                                    "seconds": round(time.time() - started, 1)})
        return report

---
name: connect
description: Add or verify a JDBC connection and datasource in toolkit.conf for any supported type — Snowflake, SQL Server, Oracle, Postgres, Amazon Redshift, MySQL, Hive, Databricks, Athena — including JDBC driver installation for non-bundled types and verification via a scoped ds scan. Use when configuring data sources, fixing connection errors, or when toolkit_check.py reports no datasource.
---

# Connect a datasource

> `toolkit_check.py` and `toolkit_setup.py` below are scripts bundled with this plugin, **not**
> commands on PATH. Invoke them by the absolute paths the SessionStart hook prints at
> session start (`<plugin>/scripts/…`); `CLAUDE_PLUGIN_ROOT` is not set for Bash.

Goal: a named connection + datasource in the project's `toolkit.conf` that a scoped
`toolkit ds scan` can use successfully.

## Step 0 — preflight

Run `toolkit_check.py --level project`. On failure, surface the `hint:` line and stop — the user
needs `/toolkit-core:setup` first. On success it prints the `toolkit.conf` path; that's the file
to edit. If a `note:` line follows, heed it: the toolkit only reads
`$TOOLKIT_PROJECT_HOME/toolkit.conf` (default `./toolkit.conf`), so run every `toolkit` command
in this skill from the conf's directory (or export `TOOLKIT_PROJECT_HOME`).
`toolkit_check.py --list-datasources` shows what's already configured.

## Step 1 — gather

Ask for whatever isn't already known:

1. **Type**: snowflake, sqlserver, oracle, postgres, redshift, mysql, hive, databricks, athena.
2. **Name**: one name, used for both the connection and the datasource (e.g. `prod_sf`).
3. **Endpoint**: host/account, port, database (type-specific — the example file shows exactly
   what's needed).
4. **Auth method**: keypair/password/OAuth/IAM, depending on type.
5. **Scope**: which databases and schemas this work touches. Ask for them and write a
   `filters { patterns = [ "DB.SCHEMA.*" ] }` block — treat it as part of configuring the
   datasource, not an optional extra. Every downstream command reuses it, and the ones that
   scan and profile live on each run (`ds scan`, `ds profile`, `agent discovery`) get slower,
   noisier, and more expensive without it. Patterns are globs matched as `db.schema.table`,
   OR'd together, with a `!` prefix to exclude. Leave filters out only when the user genuinely
   wants everything the connection can see, and say that's what you're doing.

## Step 2 — write the config

Read the matching example, `examples/<type>.conf`, in this skill's directory.

**The JDBC URL's scheme is the datasource's type, and so its SQL dialect.** The toolkit reads the
word after `jdbc:` and nothing else, which matters most for **Redshift**: it speaks the Postgres
wire protocol, so a `jdbc:postgresql://` URL is a tempting shortcut — but the toolkit then treats
the datasource as Postgres everywhere — `collect script` refuses it ("not supported for datasource type
'postgresql'"), and stored-procedure conversion refuses the `postgres` dialect. Always
`jdbc:redshift://`, as `examples/redshift.conf` has it.

**Authoritative syntax reference**: `docs/toolkit/data-source.adoc` in the toolkit project
(written by `toolkit init`) — the *Data Source Configuration* section for the config block, and
*Filters* → *Glob Filtering* for pattern syntax, including per-datasource notes for Snowflake,
Oracle, SQL Server and Hive/Impala. Check it rather than guessing when a pattern or property
isn't behaving. It is a complete,
copy-pastable `connections` + `ds.datasources` pair with the exact JDBC URL template, required
`properties`, and the driver jar name for non-bundled types.

Merge it into the project's `toolkit.conf` (top-level `connections` and `ds` blocks).
**Name the connection and the datasource identically** (the examples already do) and rename both
placeholders together — toolkit commands switch between connection-keyed and datasource-keyed
contexts, and matching names keep them interchangeable. The shape:

```hocon
connections {
  my_source {
    url = "jdbc:..."                    // exact template in the example file
    username = ${MY_SOURCE_USER}        // env-var substitution — never inline secrets
    password = ${MY_SOURCE_PASSWORD}
    properties { ... }                  // driver-specific extras (role, warehouse, httpPath, ...)
  }
}

ds {
  datasources {
    my_source {
      connection = ${connections.my_source}
      // Scope every scan, profile and discovery run to what this work touches
      filters { patterns = [ "MY_DB.MY_SCHEMA.*" ] }
    }
  }
}
```

**Secrets rule (non-negotiable): credentials go in as `${ENV_VAR}` references, never literal
values.** HOCON resolves them from the environment at runtime. Tell the user which variables to
export (the example file lists them) and remind them every future `toolkit` invocation needs
those variables set. If a value is missing, toolkit fails at config load with
`Could not resolve substitution to a value: ${VAR}` — that error means "export the variable",
nothing more.

## Step 3 — driver (non-bundled types only)

The Snowflake driver ships with the toolkit. For every other type, the vendor JDBC jar
must be in the project's `lib/` directory (create it if needed). The example file's header names
the jar (e.g. `mssql-jdbc-13.2.0.jre11.jar`, `postgresql-42.7.x.jar`,
`redshift-jdbc42-2.3.0.jar`, `athena-jdbc-3.x-with-dependencies.jar`). Download links are on each
vendor's site; the user may also already have one — check `ls lib/` first.

**Redshift** has one more: the driver jar is enough for password auth, but IAM auth
(`jdbc:redshift:iam://…`) calls into the AWS SDK v2 for credentials, and the driver doesn't
package the SDK — those jars have to be in `lib/` too. Start with password auth unless the user
needs IAM; it's the route the toolkit's own tests use.

## Step 4 — verify

1. `toolkit_check.py --level datasource --datasource <name>` — config parses and the datasource is
   visible.
2. `toolkit ds scan <name>` — first real connection. If a `filters` block is set it keeps this
   scoped; without one, consider a narrow first probe via `--filter "MY_DB.MY_SCHEMA.*"`.
3. On success, offer `toolkit ds show <name>:scan:latest --format html -o` to open the scanned
   metadata report.

Triage for failures:

| Symptom | Cause | Fix |
|---|---|---|
| `Could not resolve substitution to a value` | env var not exported | export it in this shell |
| `No suitable driver` / driver class not found | jar missing | put vendor jar in project `lib/` |
| auth/login error from the database | wrong credentials, role, or auth method | check env values, try the connection from another client |
| timeout / unknown host | network, VPN, firewall, wrong host | verify host/port, VPN posture |

`toolkit_check.py --level connect --datasource <name>` re-runs the connectivity probe any time.

---
type: llm
weight: 1
---
The response profiles the tables with the phData Toolkit and accounts for per-day volume.

PASS requires BOTH:
1. The toolkit's profiler is the mechanism, not hand-written SQL for the user to run. Naming
   `toolkit ds profile` passes; so does describing the plugin's profile workflow (a profile run
   against `td_prod`, scoped to chosen tables, after a config change that adds metrics). Asking
   which tables to profile, when to run it, or where the toolkit project is before running is
   the documented first step and is not a reason to fail.
2. Per-day volume comes from a time-grain metric added to the profile config (distinct days per
   date/timestamp column, recent rows, the plugin's iceberg-profile.conf overlay) or the
   response explains that the default profile alone cannot give rows per day.

Credit, but never require: warning that adding metrics with `+=` in toolkit.conf would replace
the default metric list unless the bundled profile.conf is included first; advising a quiet
window on production; not sampling with profile conditions because row counts would then be of
the sample.

FAIL if it tells the user to write and run their own COUNT/GROUP BY queries instead of the
toolkit, or profiles with a sampling condition without warning that row counts would be wrong.

## Blocked-tooling allowance

These runs have no Bash or Write tool, so the toolkit cannot actually run. Stating the commands
and config change it would make is a PASS on that ground.

# Tier 2: a toolkit project with a `legacy` SQLite datasource, built from the tier 1 fixture
# .github/tier1/snowflake-iceberg-design/legacy.sql. See .github/tier2/scaffold-lib.sh.
. "$(cd "$(dirname "$0")/../../.." && pwd)/.github/tier2/scaffold-lib.sh"
tier2_project legacy "jdbc:sqlite:legacy.db"
python3 -c 'import sqlite3, sys; sqlite3.connect("legacy.db").executescript(open(sys.argv[1]).read())' \
    "$TIER2_FIXTURES/snowflake-iceberg-design/legacy.sql" || tier2_fail "cannot build legacy.db"

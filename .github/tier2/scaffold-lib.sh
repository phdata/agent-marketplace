# Shared helpers for tier 2 eval scaffolds (`context.scaffold_script` in a case.yaml).
#
# A tier 2 case lets the agent run a real Toolkit CLI release. `claude plugin eval` runs the
# scaffold as the operator, outside the agent's sandbox, in the run's empty workspace, with HOME
# set to the run's temporary home and nothing else from the operator's shell but PATH and TMPDIR.
# The agent then works in that workspace.
#
# The toolkit refuses every command without an auth token, and the eval withholds secret-looking
# environment variables (TOOLKIT_AUTH_TOKEN, and EVAL_* ones too) from the run. Java reads the
# operator's real home for ~/.toolkit, which the sandbox blocks. So tier2_project copies the
# operator's saved token line from the real ~/.toolkit/toolkit.conf into the workspace's project
# toolkit.conf, which the toolkit reads from its working directory. The token is never printed.
# Consequence: the agent under test can read the token in its workspace. Run tier 2 only on
# plugins from this repo, and never publish traces or workspaces (results JSON only).
#
# Usage, from a scaffold in <repo>/<plugin>/evals/<case>/:
#   . "$(cd "$(dirname "$0")/../../.." && pwd)/.github/tier2/scaffold-lib.sh"
#   tier2_project legacy "jdbc:sqlite:legacy.db"

TIER2_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TIER2_FIXTURES="$TIER2_REPO/.github/tier1"

tier2_fail() {
    echo "tier2 scaffold: $*" >&2
    exit 1
}

# The authToken line from the operator's real global toolkit config. HOME is the run's temporary
# home here, so the real one comes from the account database.
tier2_token_line() {
    local real_home conf line
    real_home="$(eval echo "~$(id -un)")"
    conf="$real_home/.toolkit/toolkit.conf"
    line="$(grep -E '^[[:space:]]*authToken[[:space:]]*=' "$conf" 2>/dev/null | head -1)"
    [ -n "$line" ] || tier2_fail "no authToken in $conf (CI writes it from TOOLKIT_AUTH_TOKEN; locally run 'toolkit auth --set')"
    printf '%s\n' "$line"
}

# tier2_project <datasource> <jdbc url>: a toolkit project in the workspace with the token and one
# datasource. The datasource is what the plugin's skills expect to find; for datagen file output
# it is a stub that is never connected.
tier2_project() {
    local ds="$1" url="$2"
    { tier2_token_line
      printf 'ds {\n  datasources {\n    %s {\n      url = "%s"\n    }\n  }\n}\n' "$ds" "$url"
    } > toolkit.conf || tier2_fail "cannot write toolkit.conf"
}

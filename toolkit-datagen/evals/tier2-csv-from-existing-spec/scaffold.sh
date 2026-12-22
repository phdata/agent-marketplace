# Tier 2: a toolkit project holding one of the plugin's example specs (the tier 1 fixture for
# this plugin). See .github/tier2/scaffold-lib.sh.
. "$(cd "$(dirname "$0")/../../.." && pwd)/.github/tier2/scaffold-lib.sh"
tier2_project unused "jdbc:sqlite:unused.db"
mkdir -p datagen
cp "$TIER2_REPO/toolkit-datagen/references/examples/parent-child.yaml" datagen/orders-spec.yaml \
    || tier2_fail "example spec missing"

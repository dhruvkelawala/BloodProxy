#!/bin/sh
# Builds the hot-swappable policy in live/live.blood, after proving it.
#
#   tools/policy.sh                     prove live/, build build/policy.dylib
#   tools/policy.sh --adopt [PORT]      ... and ask the proxy on PORT (18317) to adopt it
#   tools/policy.sh --fixtures          build the end-to-end test's five policies, one broken on purpose
set -eu
cd "$(dirname "$0")/.."
mkdir -p build

# build NAME OUT HOUR RULES CONFIG: builds a changed copy of live/ in its own workspace.
variant() {
    dir=$(mktemp -d "${TMPDIR:-/tmp}/blood-policy.XXXXXX")
    cp -R core live package.lock "$dir/"
    rm -f "$dir"/core/*_tests.blood "$dir"/live/*_tests.blood
    printf 'Workspace { members: ["core", "live"] }\n' > "$dir/workspace.blood"
    sed -i.bak -e "s/NAME: str = \"standard\"/NAME: str = \"$1\"/" -e "s/HOUR: u32 = 3600/HOUR: u32 = $3/" \
        -e "s/pub fn rules() -> quota.Strict { quota.Strict {} }/pub fn rules() -> $4 { $4 {} }/" \
        -e "s/quota.Config { \.\.quota/quota.Config { $5..quota/" "$dir/live/live.blood"
    rm "$dir/live/live.blood.bak"
    (cd "$dir" && blood pkg lock >/dev/null 2>&1; blood build live --emit cdylib -o "$dir/out.dylib") && mv "$dir/out.dylib" "$2"
    rm -rf "$dir"
}

if [ "${1:-}" = "--fixtures" ]; then
    variant standard build/policy.dylib 60 quota.Strict "" &
    variant fast build/policy-fast.dylib 60 quota.Strict "cooldown: 3, max_strikes: 2, " &
    variant leaky build/policy-leaky.dylib 60 quota.mutants.LeakyAntigravity "" &
    variant tight build/policy-tight.dylib 60 quota.Strict "cooldown: 600, " &
    variant wide build/policy-wide.dylib 60 quota.Strict "limits: wide(), " &
    wait
    ls build/policy-wide.dylib build/policy.dylib build/policy-fast.dylib build/policy-leaky.dylib build/policy-tight.dylib
    exit
fi

blood test live --release
blood build live --emit cdylib -o build/live.dylib
if [ "${1:-}" = "--adopt" ]; then
    curl -sS --max-time 60 -H 'x-blood-admin: 1' -d "{\"path\": \"$PWD/build/live.dylib\"}" "http://127.0.0.1:${2:-18317}/admin/reload"
    echo
fi

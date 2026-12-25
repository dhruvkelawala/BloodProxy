#!/bin/zsh
# Runs CLIProxyAPI's own tests with `accounts/` answering for the functions it replaces, then compares the
# two on random input. The Go checkout is never edited: `-overlay` swaps files for these runs only.
#
#   parity/accounts/run.sh [compare|tests]      both by default
set -euo pipefail
bad=0
# Go ignores an overlay whose paths go through a link, as build/go is in a worktree, so its real path is used.
root=${0:A:h:h:h}; here=${0:A:h}; src=$root/build/go/src; src=${src:A}; work=$root/build/accounts; ws=$work/pws
mkdir -p $ws/accounts_parity
rsync -a --delete --exclude .blood --exclude '*_tests.blood' $root/accounts/ $ws/accounts/
cp $here/exports.blood.txt $ws/accounts_parity/exports.blood
cp $here/package.blood.txt $ws/accounts_parity/package.blood
print 'Workspace { members: ["accounts", "accounts_parity"] }' > $ws/workspace.blood
[ -f $ws/package.lock ] || cp $root/package.lock $ws/
(cd $ws && blood pkg lock >/dev/null 2>&1 || true; cd $ws && blood build accounts_parity --emit cdylib -o $work/accounts.dylib)

gotest() {
    (cd $src && env -i PATH=$PATH HOME=$root/build/go/home TMPDIR=$root/build/go/tmp GOTMPDIR=$root/build/go/tmp \
        GOMODCACHE="$(go env GOMODCACHE)" GOCACHE="$(go env GOCACHE)" GOFLAGS=-mod=mod GOPROXY=off GOTOOLCHAIN=local \
        CGO_LDFLAGS="$work/accounts.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' BLOOD_CALLS=${BLOOD_CALLS:-} \
        sandbox-exec -f $root/build/go/nonet.sb go test -p 2 -count=1 -vet=off -timeout 30m "$@")
}

if [ "${1:-tests}" = tests ]; then
    echo "== Go's own tests, answered by Blood"
    python3 $here/overlay.py tests $src $work
    rm -f $work/calls.*(N)
    packages=(${=TESTS:-$(<$here/packages.txt) ./internal/auth ./internal/misc ./internal/runtime/executor})
    # Go's exit status counts a test that is meant to differ. report.py knows those, and ended.py whether all ran.
    BLOOD_CALLS=$work/calls gotest -json -overlay $work/tests.json $packages > $work/tests.out || true
    python3 $here/report.py $work/tests.out $work || bad=1
    python3 $here/../ended.py $work/tests.out $packages || bad=1
fi
if [ "${1:-compare}" = compare ]; then
    echo "== random input, Go against Blood"
    python3 $here/overlay.py compare $src $work
    packages=(${=COMPARE:-$(<$here/packages.txt)})
    gotest -overlay $work/compare.json -run TestBlood -v $packages > $work/compare.out 2>&1 || bad=1
    grep -E 'BLOOD-COMPARE|^(---|ok|FAIL|panic)|^ +zz_|^   (go|blood) ' $work/compare.out || bad=1
    python3 $here/../ended.py $work/compare.out $packages || bad=1
fi
(( bad )) && echo "NOT the same" || echo "All the same."
exit $bad

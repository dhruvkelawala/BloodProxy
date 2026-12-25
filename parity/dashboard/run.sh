#!/bin/zsh
# Proves dashboard/ against the Go original. The Go checkout is only read; `-overlay` swaps files.
#
#   parity/dashboard/run.sh [tests] [compare] [server]      all three by default
#
#   tests    CLIProxyAPI's own management tests, unmodified, with Blood answering for what it ports
#   compare  each pure rule on BP_TRIALS (100000) random inputs, Go against Blood
#   server   Go's real binary and Blood behind a test server, sent the same requests (compare.py)
set -euo pipefail
bad=0
here=${0:A:h}; root=${here:h:h}; src=$root/build/go/src; src=${src:A}; work=$root/build/dashboard
parts=($@); (( $#parts )) || parts=(tests compare server)
[[ $parts == server ]] || $here/dylib.sh

gotest() {
    (cd $src && env -i PATH=$PATH HOME=$root/build/go/home TMPDIR=$root/build/go/tmp GOTMPDIR=$root/build/go/tmp \
        GOMODCACHE="$(go env GOMODCACHE)" GOCACHE="$(go env GOCACHE)" GOFLAGS=-mod=mod GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local \
        CGO_LDFLAGS="$work/dashboard.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' BLOOD_CALLS=${BLOOD_CALLS:-} BP_TRIALS=${BP_TRIALS:-100000} BP_SEED=${BP_SEED:-1} \
        sandbox-exec -f $root/build/go/nonet.sb go test -p 2 -count=1 -vet=off -timeout 60m "$@")
}

for part in $parts; do case $part in
tests)
    echo "== Go's own management tests, answered by Blood"
    python3 $here/overlay.py tests $src $work
    rm -f $work/calls.*(N)
    packages=(${=TESTS:-./internal/api/handlers/management ./internal/api/handlers/managementv8 ./internal/api ./internal/managementasset ./sdk/auth})
    BLOOD_CALLS=$work/calls gotest -json -overlay $work/tests.json $packages > $work/tests.out || bad=1
    python3 $here/report.py $work/tests.out $work $src || bad=1
    python3 $here/../ended.py $work/tests.out $packages || bad=1 ;;
compare)
    echo "== random input, Go against Blood"
    python3 $here/overlay.py compare $src $work
    packages=(./internal/api/handlers/management ./internal/managementasset)
    gotest -overlay $work/compare.json -run 'TestBloodCompare' -v $packages > $work/compare.out 2>&1 || bad=1
    grep -E 'BLOOD-COMPARE|^(---|ok|FAIL|panic)|^ +zz_|^ +(input|go|blood) ' $work/compare.out || bad=1
    python3 $here/../ended.py $work/compare.out $packages || bad=1 ;;
server)
    echo "== the same requests to Go's proxy and to Blood"
    $here/build.sh
    python3 $here/compare.py --random ${BP_SEQUENCES:-20} --seed ${BP_SEED:-1} || bad=1 ;;
esac; done
(( bad )) && echo "NOT the same" || echo "All the same."
exit $bad

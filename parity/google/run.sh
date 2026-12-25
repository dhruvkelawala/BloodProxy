#!/bin/zsh
# Checks google/ against CLIProxyAPI: the package's own tests, then Go's tests with the swapped
# functions answered by Blood, then both sides on random input.
#
#   parity/google/run.sh [GO_CHECKOUT]      default build/go/src
#   BLOOD_ROUNDS=1000 parity/google/run.sh  for a quick look; the default is 100000
#
# No Go test is skipped. A failure is accepted only when left_out.tsv names the test and says why, and
# a test named there that passes is reported too. The checkout is never edited: `-overlay` swaps files.
# Go runs with no network but 127.0.0.1 and cannot read real credentials.
set -u
root=${0:A:h:h:h}; src=${${1:-$root/build/go/src}:A}; work=$root/build/google/run; here=$root/parity/google; bad=0
mkdir -p $work/tmp $work/ws
rsync -a --delete $root/google/ $work/ws/google/
rsync -a --delete $root/hush/ $work/ws/hush/
rsync -a --delete --include='*.blood' --exclude='*' $here/ $work/ws/google_parity/
print 'Workspace { members: ["hush", "google", "google_parity"] }' > $work/ws/workspace.blood
echo "== the package's own tests"
cd $work/ws && blood pkg lock > /dev/null && blood check google && blood test google --release || exit 1
rm -f $work/google.dylib
blood build google_parity --emit cdylib -o $work/google.dylib || exit 1

modcache="$(go env GOMODCACHE)"; gocache="$(go env GOCACHE)"
run() { # run tests|compare PACKAGE [go test arguments]
  local mode=$1 pkg=$2; shift 2
  python3 $here/overlay.py $src $work $mode $pkg || return 1
  (cd $src && env -i PATH=$PATH HOME=$root/build/go/home TMPDIR=$work/tmp GOTMPDIR=$work/tmp GOMODCACHE="$modcache" GOCACHE="$gocache" \
    GOFLAGS=-mod=mod GOPROXY=off GOTOOLCHAIN=local BLOOD_ROUNDS=${BLOOD_ROUNDS:-100000} \
    CGO_LDFLAGS="$work/google.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' \
    sandbox-exec -f $root/build/go/nonet.sb go test -count=1 -vet=off -p 2 -timeout 60m -overlay $work/overlay.json "$@" ./$pkg)
}

echo "== Go's own tests, answered by Blood"
suite() { # suite PACKAGE [go test arguments]
  local pkg=$1 log=$work/tests.log; shift
  run tests $pkg -v "$@" > $log 2>&1
  python3 $here/tally.py $pkg $log $here/left_out.tsv || bad=1
}
suite internal/util
suite internal/signature
suite internal/translator/antigravity/gemini
suite internal/translator/antigravity/openai/chat-completions
suite sdk/api/handlers/gemini
suite internal/runtime/executor -run 'Antigravity|Gemini|Retry|429'

echo "== random input, Go against Blood"
for pkg in internal/util internal/signature sdk/api/handlers/gemini internal/runtime/executor sdk/cliproxy; do
  run compare $pkg -run 'TestBloodCompare' -v > $work/compare.log 2>&1
  code=$?
  python3 $here/../ended.py $work/compare.log $pkg || bad=1
  sed -nE 's/^ +blood_compare_test.go:[0-9]+: (.*inputs.*)/\1/p' $work/compare.log
  # Go counts "no tests to run" as a pass.
  grep -qE '^--- (PASS|FAIL): TestBloodCompare' $work/compare.log || { echo "  $pkg: no comparison ran"; bad=1; }
  if (( code )); then grep -A4 -E 'blood_compare_test.go:[0-9]+: ' $work/compare.log | cut -c1-900 | head -40; tail -3 $work/compare.log; bad=1; fi
done
(( bad )) && echo "== something differs" || echo "== all as expected"
exit $bad

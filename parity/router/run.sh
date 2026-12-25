#!/bin/zsh
# Go's own tests on Blood's answers, then random inputs to both, for everything the router package does.
#
#   parity/router/run.sh [TRIALS] [SEED...]      100000 inputs each and story seeds 1 2 3 by default
#
# Fails when a Go test fails that known_failures.txt doesn't name, or when any answer differs.
set -u
here=${0:A:h}; root=${here:h:h}; work=$root/build/router; go=$root/build/go; go=${go:A}
trials=${1:-100000}; (( $# )) && shift
seeds=($@); (( $#seeds )) || seeds=(1 2 3)
bad=0
mkdir -p $work/ws

# The shim as a library, built in a workspace of its own.
rsync -a --delete $root/router/ $work/ws/router/
rsync -a --delete --exclude go --exclude __pycache__ --exclude run.sh $here/ $work/ws/parity/
print 'Workspace { members: ["router", "parity"] }' > $work/ws/workspace.blood
( cd $work/ws && blood pkg lock > /dev/null 2>&1; blood build parity --emit cdylib -o $work/router.dylib ) || exit 1

# Go in its sandbox: no network, a home of its own, the overlay in place of the files it changes.
cat > $work/gorun.sh <<RUN
#!/bin/zsh
parts=(\${=1}); shift
overlay=\$(python3 -I $here/overlay.py $go/src $work/overlay \$parts) || exit 1
cd $go/src
env -i PATH=\$PATH HOME=$go/home TMPDIR=$go/tmp GOTMPDIR=$go/tmp GOMODCACHE="$(go env GOMODCACHE)" GOCACHE="$(go env GOCACHE)" GOFLAGS=-mod=mod GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local \\
  BP_TRIALS=\${BP_TRIALS:-1000} BP_SEED=\${BP_SEED:-0} CGO_LDFLAGS="$work/router.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' \\
  sandbox-exec -f $go/nonet.sb go test -count=1 -p 2 -vet=off -timeout 40m -overlay \$overlay "\$@"
RUN
chmod +x $work/gorun.sh

print "== Go's own tests, on Blood's answers"
gotests() {
  python3 $here/gotests.py $work/gorun.sh "$1" $2 > $work/gotests.out 2>&1
  local code=$?
  head -1 $work/gotests.out
  # 0 and 1 are a run that ended, without and with failures; the failures are judged by name below.
  if (( code > 1 )) || ! grep -qE '^[^ ]+: [1-9][0-9]* passed' $work/gotests.out; then print "   NOT RUN $2 (exit $code)"; tail -5 $work/gotests.out | cut -c1-300; bad=1; return; fi
  for t in $(awk '/^(FAIL|PANIC) /{print $2}' $work/gotests.out | grep -v / | sort -u); do
    why=$(awk -F'\t' -v t=$t '$1==t{print $2}' $here/known_failures.txt)
    if [[ -n $why ]]; then print "   known   $t: $why"; else print "   FAILED  $t"; bad=1; fi
  done
}
gotests session ./sdk/cliproxy/session
gotests "session authshim" ./sdk/cliproxy/auth
gotests client ./internal/clienterror
gotests client ./internal/clientprofiles
gotests "session authshim client" ./sdk/api/handlers

print "== Go and Blood on the same random inputs"
compare() { # PARTS PACKAGE TEST TRIALS SEED
  if BP_TRIALS=$4 BP_SEED=$5 $work/gorun.sh $1 $2 -run "^$3\$" -v > $work/compare.out 2>&1 && grep -q "^--- PASS: $3 " $work/compare.out; then
    print "   same    $3 seed $5: $(grep -oE '_test.go:[0-9]+: .*' $work/compare.out | tail -1 | sed -E 's/_test.go:[0-9]+: //' | cut -c1-150)"
  else
    print "   DIFFERS $3 seed $5"; grep -vE 'duplicate -rpath|^# ' $work/compare.out | cut -c1-600 | head -30; bad=1
  fi
}
count=0
for t in $(grep -hoE '^func TestDifferential[A-Za-z]+' $here/go/session_differential_test.go.txt | cut -c6-); do compare sessioncompare ./sdk/cliproxy/session $t $trials 0; (( count++ )); done
for t in $(grep -hoE '^func TestBlood[A-Za-z]+' $here/go/auth_*_test.go.txt | cut -c6-); do compare auth ./sdk/cliproxy/auth $t $trials 0; (( count++ )); done
(( count > 5 )) || { print "   NOT RUN only $count comparisons were found"; bad=1 }
compare executor ./internal/runtime/executor TestBloodFailure $trials 0
for s in $seeds; do compare loop ./sdk/api/handlers/claude TestBloodStory $trials $s; done
(( bad )) && print "NOT the same" || print "All the same."
exit $bad

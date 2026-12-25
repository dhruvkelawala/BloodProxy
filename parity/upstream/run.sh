#!/bin/zsh
# Checks the `upstream` package against the Go it stands in for, in four steps: its own tests, Go's
# original against Blood on random input, Go's unmodified tests with Blood answering, and conversations
# through both proxies.
#
#   parity/upstream/run.sh [INPUTS]      default 100000 random inputs per comparison
#
# The Go checkout in build/go/src is never written to: `-overlay` swaps files for these runs only.
# Nothing reaches the network: Go runs under sandbox-exec with build/go/nonet.sb, against fakes.
set -eu -o pipefail
setopt null_glob
export LC_ALL=C
root=${0:A:h:h:h}; here=$root/parity/upstream; work=$root/build/upstream; inputs=${1:-100000}
# Go names a file by its real path, so an overlay written with a symlink in it swaps nothing.
src=$root/build/go/src; src=${src:A}
mkdir -p $work/tmp $work/overlay
failed=()

# A workspace holding only the packages named, so that nobody else's half-done work gets in the way.
workspace() {
    local at=$1; shift
    mkdir -p $at/upstream $at/hush; rm -f $at/upstream/*.blood; cp $root/upstream/*.blood $at/upstream/
    cp $root/hush/{package,hush}.blood $at/hush/
    if [[ $* == *upstream_parity* ]]; then
        rm -f $at/upstream/*_tests.blood
        mkdir -p $at/upstream_parity; rm -f $at/upstream_parity/*.blood; cp $here/*.blood $at/upstream_parity/
    fi
    print "Workspace { members: [${(j:, :)${@/(#m)*/\"$MATCH\"}}] }" > $at/workspace.blood
    rm -f $at/package.lock
    (cd $at && blood pkg lock > /dev/null)
}
setopt extended_glob

if [[ -z ${RUNNER_TEST-} ]]; then
    echo "== this runner, with steps that fail and tests that never run"
    python3 $here/runner_test.py || exit 1
fi

echo "== Blood's own tests"
workspace $work/ws2 hush upstream
# Optimised, like scripts/check.sh: unoptimised, the longest proofs come too close to 30 s a test.
(cd $work/ws2 && blood test upstream --release | tail -1) || failed+=("Blood's own tests")

echo "== random input, Go against Blood, $inputs each"
workspace $work/ws hush upstream upstream_parity
(cd $work/ws && blood build upstream_parity --emit cdylib -o $work/upstream.dylib)
python3 - $here/go $src $work <<'PY'
import json, pathlib, sys
tests, src, work = map(pathlib.Path, sys.argv[1:])
swap = {}
for file in sorted(tests.glob("*.go.txt")):
    # `a+b@name.go.txt` belongs in a/b; the rest is the bridge every package shares.
    folder, _, name = file.name.removesuffix(".txt").rpartition("@")
    path = f"{folder.replace('+', '/')}/{name}" if folder else f"internal/buildinfo/blood_{name}"
    out = work / "overlay" / path.replace("/", "__")
    out.write_text(file.read_text())
    swap[str(src / path)] = str(out)
(work / "overlay.json").write_text(json.dumps({"Replace": swap}))
PY
gomods=$(cd $src && go env GOMODCACHE); gocache=$(cd $src && go env GOCACHE)
(cd $src && env -i PATH=$PATH HOME=$root/build/go/home TMPDIR=$work/tmp GOTMPDIR=$work/tmp GOMODCACHE="$gomods" GOCACHE="$gocache" \
    GOFLAGS=-mod=readonly GOPROXY=off GOTOOLCHAIN=local BLOOD_N=$inputs CGO_LDFLAGS="$work/upstream.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' \
    sandbox-exec -f $root/build/go/nonet.sb go test -vet=off -p 2 -count=1 -timeout 120m -overlay $work/overlay.json -v -run '^(TestJSON|TestBlood)' \
    ./internal/buildinfo ./internal/runtime/executor/helps ./internal/runtime/executor ./sdk/api/handlers/claude ./sdk/api/handlers/openai) > $work/random.txt 2>&1 || failed+=("random input")
grep -aE '^(--- |ok|FAIL|panic)|compared:' $work/random.txt | sed 's/ *blood_gen.go:[0-9]*: //' || true
python3 $here/ran.py $here/go $work/random.txt || failed+=("random input: not every comparison ran")

python3 $here/../ended.py $work/random.txt ./internal/buildinfo ./internal/runtime/executor/helps ./internal/runtime/executor ./sdk/api/handlers/claude ./sdk/api/handlers/openai || failed+=("random input: a package never finished")

echo "== Go's own tests, answered by Blood"
$here/own/own.py internal/translator/codex/openai/chat-completions internal/translator/claude/openai/chat-completions internal/translator/codex/claude \
    internal/translator/claude/openai/responses internal/thinking internal/signature internal/client/claude/models internal/client/codex/models \
    internal/runtime/executor/helps 'internal/runtime/executor:claude*_test.go' 'internal/runtime/executor:codex*_test.go' \
    sdk/api/handlers sdk/api/handlers/claude sdk/api/handlers/openai test || failed+=("Go's own tests")

echo "== conversations of several turns, through both proxies"
if [[ -z ${RUNNER_TEST-} ]]; then
    rm -f $root/build/blood-cliproxy
    (cd $root && blood build gateway.main -o build/blood-cliproxy) && python3 $here/turns.py || failed+=("conversations of several turns")
fi

(( $#failed )) && { print -l "== failed: "$^failed; exit 1 }
echo "== all as expected"

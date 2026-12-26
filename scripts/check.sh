#!/usr/bin/env bash
# shellcheck disable=SC2329  # `step` calls the functions by name
# Every check a commit on main has to pass. CI and the pre-push hook both run this.
#
#   scripts/check.sh
#
# With a Go checkout from parity/setup.sh (macOS only) it also judges the proxy against CLIProxyAPI.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# Tests of callers that overlap need threads to overlap on, which a small CI runner has too few of.
export BLOOD_THREADS=16
bad=0
step() { local name=$1; shift; echo "== $name"; "$@" || { echo "FAILED: $name"; bad=1; }; }
# A failed link leaves the old binary in place, so that goes first.
build() { rm -f "build/$2"; blood build "$1" -o "build/$2"; }
all_scripts() { git ls-files '*.sh' | while read -r f; do head -1 "$f" | grep -q zsh || echo "$f"; done | xargs shellcheck; }
python() { git ls-files -z '*.py' | xargs -0 python3 -c 'import sys; [compile(open(f).read(), f, "exec") for f in sys.argv[1:]]'; }

mkdir -p build
# Blood 0.0.21 throws packages out of its own cache once that is over 10 GB, needed or not.
step "packages" blood pkg fetch
step "types and ownership" blood check
# Optimised, as the proxy ships: unoptimised, the router's proofs come too close to Blood's 30 s a test.
# One of core's tests runs only without it.
step "tests: core" blood test core
for p in live flight accounts settings router hush upstream google dashboard pipe gateway; do step "tests: $p" blood test "$p" --release; done
# The demo's window is macOS only: Blood 0.0.21 can't compile its Linux one.
[[ $(uname) != Darwin ]] || step "tests: cockpit" blood test cockpit --release
step "build the proxy" build gateway.main blood-cliproxy
step "build the quota demo" build proxy.main blood-proxy
step "the connection under sign-in and refresh" python3 tools/wire.py
[[ $(uname) != Darwin ]] || step "the same on the Mac's own libcurl" env BLOOD_PROXY_CURL= python3 tools/wire.py
step "log privacy" python3 tools/privacy.py
step "local setup" python3 tools/local_setup.py
step "the config file, as its owner uses it" python3 tools/owner.py
step "idle wakeups" python3 tools/idle.py
step "a rush of requests keeps its connections" python3 tools/many.py
step "a dead connection is told from a slow provider" python3 tools/dead.py
step "updates and crashes cut nobody off" python3 tools/keep.py
step "python" python
step "the judge's own rules" python3 parity/judge_tests.py
step "the runners' own rules" python3 parity/runner_tests.py
step "the push hook" tools/hook.sh
step "shell scripts" all_scripts
step "workflows" actionlint
step "secrets" gitleaks git --no-banner --redact --log-opts HEAD
if [[ $(uname) == Darwin && -x build/go/go-proxy ]]; then
    step "long histories" python3 parity/bench/history.py
    step "model catalogues" python3 parity/catalog_tests.py
    step "the judge" python3 parity/judge.py
else echo "== the judge: skipped, there is no Go proxy here (parity/setup.sh, macOS only)"; fi
((bad == 0)) && echo "all checks passed"
exit $bad

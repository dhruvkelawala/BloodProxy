"""Runs a Go package's tests on Blood's answers and prints what passed and what did not.

A panic ends a whole `go test` process, so a test that panics is noted and the rest are run again without it.

    gotests.py GO_RUNNER PARTS PACKAGE [REGEX]

Exits 1 when a test failed, and 2 when the package didn't run to its end, whatever its tests said.
"""
import json, pathlib, re, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ended import missing

runner, parts, package = sys.argv[1:4]
only = sys.argv[4] if len(sys.argv) > 4 else ""
panicked, results, output = [], {}, {}
while True:
    args = [runner, parts, "-json", package] + (["-run", only] if only else [])
    if panicked:
        args += ["-skip", "^(" + "|".join(panicked) + ")$"]
    run = subprocess.run(args, capture_output=True, text=True)
    results, running, broke = {}, set(), None
    for line in run.stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        test = e.get("Test")
        if e["Action"] == "output" and test:
            output.setdefault(test, []).append(e["Output"])
        if e["Action"] in ("pass", "fail", "skip") and test:
            results[test] = e["Action"]
        if e["Action"] == "output" and "panic:" in e["Output"] or e["Action"] == "output" and "test timed out" in e["Output"]:
            broke = broke or test
    # After a panic the package ends too, and is run again without the test that caused it.
    lost = missing(run.stdout.splitlines(), [package])
    if (lost and not broke) or not results and not broke:
        print(f"{package} DID NOT RUN: {'; '.join(lost) or 'no test ended'}\n" + run.stdout[-3000:] + run.stderr[-3000:])
        sys.exit(2)
    if not broke:
        if run.returncode not in (0, 1) or (run.returncode and "fail" not in results.values()):
            print(f"{package} DID NOT RUN to its end: go test exited {run.returncode} and no test failed\n" + run.stdout[-3000:] + run.stderr[-3000:])
            sys.exit(2)
        break
    broke = broke.split("/")[0]
    if broke in panicked:
        print(f"{package} DID NOT RUN: {broke} panics even when skipped")
        sys.exit(2)
    panicked.append(broke)
top = {t: r for t, r in results.items() if "/" not in t}
count = lambda want: sum(r == want for r in top.values())
print(f"{package}: {count('pass')} passed, {count('fail') + len(panicked)} failed, {count('skip')} skipped (top level); "
      f"{sum(r == 'pass' for r in results.values())} passed with subtests")
for t in panicked:
    print(f"PANIC {t}")
for t, r in results.items():
    if r == "fail":
        why = [l.strip() for l in output.get(t, []) if re.search(r"_test\.go:\d+:", l)]
        print(f"FAIL  {t}  {why[0][:240] if why else ''}")
sys.exit(bool(panicked or "fail" in results.values()))

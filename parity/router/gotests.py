"""Runs a Go package's tests on Blood's answers and prints what passed and what did not.

A panic ends a whole `go test` process, so a test that panics is noted and the rest are run again without it.

    gotests.py GO_RUNNER PARTS PACKAGE [REGEX]
"""
import json, re, subprocess, sys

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
    if not results and not broke:
        sys.exit("no tests ran:\n" + run.stdout[-3000:] + run.stderr[-3000:])
    if not broke:
        break
    broke = broke.split("/")[0]
    if broke in panicked:
        sys.exit(f"{broke} panics even when skipped")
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

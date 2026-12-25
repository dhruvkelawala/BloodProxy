"""Sums up a `go test -json` run: report.py TESTS.OUT WORK_FOLDER

Exits 1 if a test fails that `known_differences.txt` doesn't explain, or if Blood was never asked.
"""
import glob, json, os, sys

out, work = sys.argv[1:3]
result, text, pkg, broke = {}, {}, {}, set()
for line in open(out):
    try:
        e = json.loads(line)
    except ValueError:
        print(line.rstrip()[:300])
        continue
    if "Output" in e and "Test" not in e and ("FAIL" in e["Output"] or ".go:" in e["Output"]):
        print(e["Output"].rstrip()[:300])
    if "Test" not in e:
        if e.get("Action") == "fail": broke.add(e["Package"].split("CLIProxyAPI/v8/")[-1])
        continue
    name = e["Package"].split("CLIProxyAPI/v8/")[-1] + "." + e["Test"]
    pkg[name] = e["Package"].split("CLIProxyAPI/v8/")[-1]
    if e["Action"] == "output":
        text.setdefault(name, []).append(e["Output"])
    if e["Action"] in ("pass", "fail", "skip"):
        result[name] = e["Action"]
asked, functions = {}, set()
for f in glob.glob(work + "/calls.*"):
    for line in open(f):
        op, _, test = line.rstrip("\n").partition(" ")
        functions.add(op)
        if test:
            asked.setdefault(test, set()).add(op)
top = {n: r for n, r in result.items() if "/" not in n[len(pkg[n]):]}
reached = [n for n in top if n.split("/")[-1] in asked]
count = lambda names: {r: sum(1 for n in names if top[n] == r) for r in ("pass", "fail", "skip")}
print("all top-level tests:", count(top))
print("tests on whose own goroutine Blood answered:", count(reached))
print("functions Blood answered for:", len(functions))
here = os.path.dirname(os.path.abspath(__file__))
known = dict(line.rstrip("\n").split("\t", 1) for line in open(here + "/known_differences.txt") if "\t" in line and line[0] != "#")
bad = 0
if not functions:
    print("FAILED: Go never asked Blood anything, so this proves nothing"); bad = 1
for n in sorted(top):
    if top[n] == "fail":
        # A test with parts fails because of its parts.
        parts = [k for k in result if k.startswith(n + "/") and result[k] == "fail"]
        leaves = [k for k in parts if not any(o.startswith(k + "/") for o in parts)] or [n]
        reasons = [known.get(k[len(pkg[n]) + 1:]) for k in leaves]
        if all(reasons):
            for k, why in zip(leaves, reasons): print("meant:", k[len(pkg[n]) + 1:], "-", why)
            continue
        bad = 1
        print("FAILED", n, "(asked Blood)" if n in reached else "(did not ask Blood)")
        if os.environ.get("SHOW"):
            subs = [k for k in text if k == n or k.startswith(n + "/")]
            print("".join("".join(text[k]) for k in subs)[:1500])
# Go fails a package for its failing tests, and those are told apart above. Without any, something else is wrong.
for p in sorted(broke - {pkg[n] for n, r in result.items() if r == "fail"}):
    bad = 1
    print("FAILED", p, "although none of its tests did")
json.dump({"result": result, "asked": {k: sorted(v) for k, v in asked.items()}}, open(work + "/tests.json.sum", "w"), indent=1)
sys.exit(bad)

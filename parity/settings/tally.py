"""Counts the results of `go test -json` and shows what failed, without the passing output.

    tally.py FAILURES_FILE KNOWN_FAILURES PACKAGE...

Exits 1 when a test failed that KNOWN_FAILURES doesn't name with a reason, or when a package didn't run to its end.
"""
import collections, json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from ended import missing
lines = sys.stdin.read().splitlines(keepends=True)
known = dict(l.rstrip("\n").split("\t", 1) for l in open(sys.argv[2]) if l.strip() and l[0] != "#")
top, sub, out, failed = collections.Counter(), collections.Counter(), collections.defaultdict(list), []
for line in lines:
    try:
        e = json.loads(line)
    except ValueError:
        print(line, end="")
        continue
    key = (e.get("Package", ""), e.get("Test", ""))
    if e["Action"] in ("output", "build-output"):
        out[key].append(e.get("Output", ""))
        if "differences:" in e.get("Output", ""):
            print("   " + e["Output"].strip())
    elif e["Action"] in ("pass", "fail", "skip") and e.get("Test"):
        (sub if "/" in e["Test"] else top)[e["Action"]] += 1
        if e["Action"] == "fail":
            failed.append(key)
    elif e["Action"] == "fail" and not any(f[0] == key[0] for f in failed):
        failed.append(key)
    elif e["Action"] == "build-fail":
        print("".join("".join(v) for k, v in out.items() if k[1] == "")[:6000])
print(f"   tests: {top['pass']} passed, {top['fail']} failed, {top['skip']} skipped; subtests: {sub['pass']} passed, {sub['fail']} failed, {sub['skip']} skipped")
full = open(sys.argv[1], "a")
bad = False
for f in failed:
    full.write(f"{f}\n" + "".join(out[f]))
    why = known.get(f[1].split("/")[0]) if f[1] else None
    if why: print(f"   known   {f[1]}: {why}"); continue
    bad = True
    print("   FAILED", *f)
    print("      " + "      ".join(x for x in out[f] if not x.startswith(("=== ", "time=", "ld:")))[:4000])
for m in missing(lines, sys.argv[3:]):
    bad = True
    print("   NOT RUN", m)
sys.exit(bad)

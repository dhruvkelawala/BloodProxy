"""Counts the results of `go test -json` and shows what failed, without the passing output."""
import json, sys, collections
top, sub, out, failed = collections.Counter(), collections.Counter(), collections.defaultdict(list), []
for line in sys.stdin:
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
full = open(sys.argv[1], "a") if len(sys.argv) > 1 else None
for f in failed:
    if full:
        full.write(f"{f}\n" + "".join(out[f]))
    print("   FAILED", *f)
    print("      " + "      ".join(x for x in out[f] if not x.startswith(("=== ", "time=", "ld:")))[:4000])
sys.exit(0)

"""Sums up a `go test -json` run: report.py TESTS.OUT WORK_FOLDER GO_SOURCE

Exits 1 when a test failed, or is left out without a reason.
"""
import glob, json, os, re, sys

out, work, src = sys.argv[1:4]
result, text, pkg = {}, {}, {}
for line in open(out):
    try: e = json.loads(line)
    except ValueError: print(line.rstrip()[:300]); continue
    if "Output" in e and "Test" not in e and ".go:" in e["Output"]: print(e["Output"].rstrip()[:300])
    if "Test" not in e: continue
    p = e["Package"].split("CLIProxyAPI/v8/")[-1]; name = p + "." + e["Test"]
    pkg[name] = p
    if e["Action"] == "output": text.setdefault(name, []).append(e["Output"])
    if e["Action"] in ("pass", "fail", "skip"): result[name] = e["Action"]
asked, functions = {}, set()
for f in glob.glob(work + "/calls.*"):
    for line in open(f):
        op, _, test = line.rstrip("\n").partition(" ")
        functions.add(op)
        if test: asked.setdefault(test, set()).add(op)
top = {n: r for n, r in result.items() if "/" not in n[len(pkg[n]):]}
reached = [n for n in top if n.split("/")[-1] in asked]
count = lambda names: {r: sum(1 for n in names if top[n] == r) for r in ("pass", "fail", "skip")}
print("all top-level tests:", count(top))
print("tests that asked Blood:", count(reached))
print("functions Blood answered for:", len(functions))

# The tests of what this package ports, and why some of them run on Go alone.
where = {}
for p in ("internal/api/handlers/management", "internal/api/handlers/managementv8", "internal/managementasset", "internal/api"):
    for f in glob.glob(f"{src}/{p}/*_test.go"):
        base = os.path.basename(f)
        if p == "internal/api" and not re.match("server_(management|config_v8|client_profile|cors|siwc|kimi|devin|codex_search_siwc)", base): continue
        for t in re.findall(r"^func (Test\w+)", open(f).read(), re.M):
            if t != "TestMain": where[p + "." + t] = base
rules = [l.split(None, 2) for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "left_out.txt")) if l.strip() and l[0] != "#"]
why, bare = {}, []
for n in sorted(where):
    if n not in top or n in reached: continue
    r = next((r[2].strip() for r in rules if r[0] == where[n] and r[1] in ("*", n.rsplit(".", 1)[1])), None)
    if r: why.setdefault(r, []).append(n)
    else: bare.append(n)
print(f"of {len([n for n in where if n in top])} management tests, {len([n for n in where if n in reached])} asked Blood and {sum(map(len, why.values()))} are left out:")
for r in sorted(why, key=lambda r: -len(why[r])): print(f"  {len(why[r]):3} {r}")
for n in bare: print("NO REASON GIVEN for leaving out", n, where[n])
with open(work + "/left-out.txt", "w") as f:
    for r in sorted(why): f.write(r + "\n" + "".join(f"    {n}\n" for n in why[r]))
for n in sorted(top):
    if top[n] == "fail":
        print("FAILED", n, "(asked Blood)" if n in reached else "(did not ask Blood)")
        if os.environ.get("SHOW"): print("".join("".join(text[k]) for k in text if k == n or k.startswith(n + "/"))[:1500])
sys.exit("fail" in top.values() or bool(bare) or not reached)

#!/usr/bin/env python3
"""Runs Go's own, unmodified tests with Blood answering for the functions it replaces.

    own.py [--go] PACKAGE...      --go leaves Go's functions in place, to see what passes anyway

Prints, per package, how many tests Blood answered and passed, and the name of every one that failed.
"""
import collections
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WORK = ROOT / "build/upstream"
# Go names a file by its real path, so an overlay written with a symlink in it swaps nothing.
SRC = (ROOT / "build/go/src").resolve()


def overlay():
    folder = WORK / "own"
    folder.mkdir(parents=True, exist_ok=True)
    swap = {}

    def put(path, text):
        out = folder / path.replace("/", "__")
        out.write_text(text)
        swap[str(SRC / path)] = str(out)

    bridge = (HERE.parent / "go/bridge.go.txt").read_text()
    # Each call leaves a mark in the output, so that a test Blood had no part in isn't counted.
    bridge = bridge.replace('import (\n', 'import (\n\t"os"\n', 1).replace(
        "func Call(name string, args ...[]byte) [][]byte {\n", 'func Call(name string, args ...[]byte) [][]byte {\n\tos.Stdout.WriteString("\\n[[blood " + name + "]]\\n")\n')
    put("internal/buildinfo/blood_bridge.go", bridge)
    for shim in sorted(HERE.glob("*.go.txt")):
        package = shim.name[: -len(".go.txt")].replace("+", "/")
        text = shim.read_text()
        put(f"{package}/blood_shim.go", text)
        names = re.findall(r"^func (\((\w+) \*?(\w+)\) )?(\w+)\(", text, re.M)
        for file in sorted((SRC / package).glob("*.go")):
            if file.name.endswith("_test.go"):
                continue
            was = file.read_text()
            now = was
            for _, _, owner, name in names:
                at = rf"^(func \(\w+ \*?{owner}\) ){name}\(" if owner else rf"^(func ){name}\("
                now = re.sub(at, rf"\g<1>go{name[0].upper()}{name[1:]}(", now, flags=re.M)
            if now != was:
                put(f"{package}/{file.name}", now)
    listing = WORK / "own.json"
    listing.write_text(json.dumps({"Replace": swap}))
    return listing


def sandboxed(command, cwd):
    env = {"PATH": os.environ["PATH"]}
    for k in ("GOMODCACHE", "GOCACHE"):
        env[k] = subprocess.run(["go", "env", k], capture_output=True, text=True, check=True, cwd=SRC).stdout.strip()
    (WORK / "tmp").mkdir(parents=True, exist_ok=True)
    env |= {
        "HOME": str(ROOT / "build/go/home"), "TMPDIR": str(WORK / "tmp"), "GOTMPDIR": str(WORK / "tmp"), "GOFLAGS": "-mod=readonly", "GOPROXY": "off", "GOTOOLCHAIN": "local",
        "CGO_LDFLAGS": f"{WORK}/upstream.dylib -Wl,-rpath,{WORK}", "CGO_LDFLAGS_ALLOW": ".*",
    }
    return subprocess.run(["sandbox-exec", "-f", str(ROOT / "build/go/nonet.sb"), *command], cwd=cwd, env=env, capture_output=True, text=True, errors="replace")


def tests_in(package, pattern):
    names = []
    for file in sorted((SRC / package).glob(pattern)):
        if file.name.endswith("_test.go"):
            names += re.findall(r"^func (Test\w+)\(t \*testing\.T\)", file.read_text(), re.M)
    return [n for n in names if n != "TestMain"]


def run(package, pattern, listing):
    """Runs a package's tests. Answers each one's outcome, output, what Blood did and what it left."""
    binary = WORK / "own-bin" / (package.replace("/", "__") + (".test" if listing else ".go.test"))
    binary.parent.mkdir(exist_ok=True)
    built = sandboxed(["go", "test", "-c", "-vet=off", *(["-overlay", str(listing)] if listing else []), "-o", str(binary), "./" + package], SRC)
    if built.returncode:
        sys.exit(f"{package} does not build:\n{built.stderr[-3000:]}")
    # Some files are only built for other systems. What the binary lists is what must have an outcome.
    there = set(sandboxed([str(binary), "-test.list", "."], SRC / package).stdout.split())
    left = [t for t in tests_in(package, pattern) if t in there]
    ended, said = {}, collections.defaultdict(str)
    while left:
        names = "^(" + "|".join(left[:150]) + ")$"
        done = sandboxed(["go", "tool", "test2json", "-t", str(binary), "-test.v=test2json", "-test.count=1", "-test.parallel=1", "-test.timeout=40s", "-test.run", names], SRC / package)
        crashed, latest = None, left[0]
        for line in done.stdout.splitlines():
            if not line.startswith("{"):
                continue
            e = json.loads(line)
            test = e.get("Test", "").split("/")[0]
            latest = test or latest
            if e["Action"] == "output":
                said[test or latest] += e["Output"]
                if e["Output"].startswith("panic: ") or e["Output"].startswith("fatal error: "):
                    crashed = crashed or latest
            elif e["Action"] in ("pass", "fail", "skip") and test and "/" not in e["Test"]:
                ended[test] = e["Action"]
        # A test that brings the process down takes the ones after it along: those run again.
        if crashed or done.returncode not in (0, 1):
            ended[crashed or latest] = "fail"
            said[crashed or latest] += "\n[[crashed]]\n"
            print(f"  ran again without {crashed or latest}", file=sys.stderr, flush=True)
        before = len(left)
        left = [t for t in left if t not in ended]
        if len(left) == before:
            for t in left[:150]:
                ended[t] = "missing"
            left = left[150:]
    return ended, said


def main():
    go = "--go" in sys.argv
    listing = None if go else overlay()
    expected = {}
    for line in (HERE / "left_out.txt").read_text().splitlines() if (HERE / "left_out.txt").exists() else []:
        if line and not line.startswith("#"):
            names, why = line.split(" | ", 1)
            for name in names.split():
                expected[name] = why
    bad, everything, outcome = 0, {}, {}
    total, reasons = collections.Counter(), set()
    for arg in [a for a in sys.argv[1:] if a != "--go"]:
        package, _, pattern = arg.removeprefix("./").partition(":")
        ended, said = run(package, pattern or "*_test.go", listing)
        everything |= {f"{package} {t}": v for t, v in said.items()}
        outcome |= {f"{package}.{t}": v for t, v in ended.items()}
        if not ended:
            bad += 1
            print(f"{package}{':' + pattern if pattern else ''}: no tests at all")
        asked = {t for t in ended if "[[blood " in said[t]}
        kept = {t for t in ended if "[[left " in said[t]}
        reasons.update({(why, t) for t in kept for why in re.findall(r"\[\[left (.*?)\]\]", said[t])})
        count = collections.Counter(ended[t] for t in asked)
        rest = collections.Counter(ended[t] for t in ended if t not in asked)
        total.update({"tests": len(ended), "asked": len(asked), "passed": count["pass"]})
        print(f"{package}{':' + pattern if pattern else ''}: {len(ended)} tests, {len(asked)} reached Blood, of which {count['pass']} passed and {count['fail']} failed ({len(asked - kept)} without Go's help: {sum(ended[t] == 'pass' for t in asked - kept)} passed); the rest never call it: {rest['pass']} passed, {rest['fail']} failed, {rest['skip']} skipped")
        for t in sorted(ended):
            if ended[t] == "missing":
                bad += 1
                print(f"  NO RESULT {t}")
            if ended[t] != "fail":
                continue
            name = f"{package}.{t}"
            why = expected.get(name)
            total["listed" if why else "unlisted"] += 1
            bad += not why
            print(f"  {'left out' if why else 'FAIL'} {t}{'' if t in asked else ' (Blood not asked)'}{' (panic)' if '[[crashed]]' in said[t] else ''}{': ' + why if why else ''}")
    if total["asked"] == 0 and not go:
        bad += 1
        print("Blood was never asked: Go's own functions were tested")
    # A line in left_out.txt that excuses nothing would hide the next failure of that test.
    for name in sorted(expected) if not go else []:
        package, _, t = name.rpartition(".")
        if package in {a.partition(":")[0] for a in sys.argv[1:]} and outcome.get(name, "fail" if t in tests_in(package, "*_test.go") else "gone") != "fail":
            bad += 1
            print(f"  STALE in left_out.txt, {outcome.get(name, 'no such test')}: {name}")
    # Requests that went to Go's own function, by what Blood leaves out.
    for why, n in collections.Counter(why for why, _ in reasons).most_common():
        print(f"  left with Go in {n} tests: {why}")
    (WORK / "own-output.json").write_text(json.dumps(everything, indent=1))
    print(f"all: {total['tests']} tests, {total['asked']} reached Blood, {total['passed']} passed; {total['listed']} failed as listed in left_out.txt, {total['unlisted']} failed unlisted")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

"""Says whether a `go test` run did what it was started for: every package named was built, ran at least one test
and came to its end. Exits 1 and names what didn't, so that a run that never happened can't pass for a good one.

    ended.py LOG PACKAGE...      the output of `go test -json` or `go test -v`; a package as given to Go, `...` allowed
"""
import json, re, sys


def outcome(lines):
    """The packages that ended, by their full name, and how many tests each ran."""
    ended, ran, loose = {}, {}, 0
    for line in lines:
        try: e = json.loads(line)
        except ValueError: e = None
        if isinstance(e, dict) and "Action" in e:
            p = e.get("Package", "")
            if e.get("Test"): ran[p] = ran.get(p, 0) + (e["Action"] == "run")
            elif e["Action"] in ("pass", "fail"): ended[p] = "build failed" if e.get("FailedBuild") else e["Action"]
            continue
        loose += line.startswith("=== RUN ")
        if m := re.match(r"(ok|FAIL)\s+(\S+)\s+(?:([\d.]+s|\(cached\))|\[(build|setup) failed\])", line):
            ended[m[2]] = "build failed" if m[4] else "pass" if m[1] == "ok" else "fail"
            ran[m[2]] = 0 if "[no tests to run]" in line else loose
            loose = 0
    return ended, ran


def missing(lines, packages):
    ended, ran = outcome(lines)
    out = []
    for p in packages:
        name = p.removeprefix("./").rstrip("/")
        inside = name.removesuffix("/...")
        mine = [k for k in ended if k.endswith("/" + inside) or (name.endswith("/...") and f"/{inside}/" in k)] if name != "." else list(ended)
        if not mine: out.append(f"{p} never came to its end"); continue
        out += [f"{k} wasn't built" for k in mine if ended[k] == "build failed"]
        if not sum(ran.get(k, 0) for k in mine): out.append(f"{p} ran no tests")
    return out


if __name__ == "__main__":
    bad = missing(open(sys.argv[1], errors="replace"), sys.argv[2:]) if len(sys.argv) > 2 else ["no packages were named"]
    for b in bad: print(f"   NOT RUN {b}")
    sys.exit(bool(bad))

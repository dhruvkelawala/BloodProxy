"""The runners' own rules: a Go run that never happened must not pass for one without failures. Run it on its own."""
import json, pathlib, subprocess, sys, tempfile
here = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from ended import missing

P = "github.com/x/y/v8/sdk/a"
ev = lambda action, test=None, **k: json.dumps({"Action": action, "Package": P, **({"Test": test} if test else {}), **k})
good = [ev("start"), ev("run", "TestA"), ev("pass", "TestA"), ev("pass")]
for name, log, packages, want in [
    ("a good run", good, ["./sdk/a"], 0), ("and by pattern", good, ["./sdk/..."], 0), ("nothing at all", [], ["./sdk/a"], 1), ("another package", good, ["./sdk/a", "./sdk/b"], 1),
    ("cut off", good[:3], ["./sdk/a"], 1), ("not built", [ev("fail", FailedBuild=P)], ["./sdk/a"], 2), ("no tests", [ev("start"), ev("pass")], ["./sdk/a"], 1),
    ("plain and good", ["=== RUN   TestA", "--- PASS: TestA (0.00s)", "PASS", f"ok  \t{P}\t0.1s"], ["./sdk/a"], 0), ("plain, no tests", [f"ok  \t{P}\t0.1s [no tests to run]"], ["./sdk/a"], 1),
    ("plain, not built", [f"FAIL\t{P} [build failed]"], ["./sdk/a"], 2), ("only noise", ["sandbox-exec: no such file"], ["./sdk/a"], 1),
]: assert len(missing(log, packages)) == want, (name, missing(log, packages))

with tempfile.TemporaryDirectory() as d:
    def runs(script):
        f = pathlib.Path(d) / "go"; f.write_text("#!/bin/sh\n" + script); f.chmod(0o755)
        return subprocess.run([sys.executable, here / "router/gotests.py", f, "session", "./sdk/a"], capture_output=True, text=True).returncode
    say = lambda lines: "cat <<'E'\n" + "\n".join(lines) + "\nE\n"
    failed = [ev("run", "TestA"), ev("fail", "TestA"), ev("fail")]
    for name, script, want in [("it can't start", "echo no such file >&2; exit 1", 2), ("it ends well", say(good), 0), ("a test fails", say(failed) + "exit 1", 1), ("it fails and no test does", say(good) + "exit 1", 2), ("it is killed", say(good[:3]) + "exit 137", 2)]:
        got = runs(script); assert got == want, (name, got, want)
    for name, text, want in [("nothing came", "", 1), ("a test failed", "\n".join(failed), 1), ("a known one failed", "\n".join(failed).replace("TestA", "TestKnown"), 0), ("a good run", "\n".join(good), 0)]:
        known = pathlib.Path(d) / "known"; known.write_text("# x\nTestKnown\tfor a reason\n")
        got = subprocess.run([sys.executable, here / "settings/tally.py", pathlib.Path(d) / "failures", known, "./sdk/a"], input=text, capture_output=True, text=True).returncode; assert got == want, (name, got, want)
print("a run that never happened doesn't pass")

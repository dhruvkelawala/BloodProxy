#!/usr/bin/env python3
"""Checks that run.sh fails when a step fails or its tests never ran. Stand-ins take the place of Blood and
Go, so this needs neither."""
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
wrong = []


def expect(what, true):
    print(("ok    " if true else "WRONG ") + what)
    if not true:
        wrong.append(what)


def own():
    spec = importlib.util.spec_from_file_location("own", HERE / "own/own.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def suite(events, listed, left_out, code):
    """own.py's verdict and words on one package whose test binary lists `listed` and prints `events`."""
    m = own()
    with tempfile.TemporaryDirectory() as t:
        m.HERE = m.WORK = pathlib.Path(t)
        (m.HERE / "left_out.txt").write_text(left_out)
        m.overlay = lambda: "overlay.json"
        m.tests_in = lambda package, pattern: ["TestOne", "TestTwo"]
        ran = lambda out, status: subprocess.CompletedProcess([], status, out, "")
        m.sandboxed = lambda command, cwd: ran("\n".join(listed), 0) if "-test.list" in command else ran("\n".join(events), code) if "test2json" in command else ran("", 0)
        told, old = [], sys.argv
        m.print = lambda *a, **k: told.append(" ".join(map(str, a)))
        sys.argv = ["own.py", "p"]
        try:
            m.main()
        except SystemExit as e:
            return e.code, "\n".join(told)
        finally:
            sys.argv = old


def event(test, action):
    return f'{{"Action":"output","Test":"{test}","Output":"[[blood x]]\\n"}}\n{{"Action":"{action}","Test":"{test}"}}'


both = ["TestOne", "TestTwo"]
expect("own.py passes when every test passed", suite([event("TestOne", "pass"), event("TestTwo", "pass")], both, "", 0)[0] == 0)
expect("own.py fails when the tests print nothing", suite([], both, "", 1)[0] == 1)
expect("own.py fails when one test has no result", suite([event("TestOne", "pass")], both, "", 0)[0] == 1)
expect("own.py fails when a package has no tests", suite([], [], "", 0)[0] == 1)
expect("own.py fails when Blood was never asked", suite([f'{{"Action":"pass","Test":"{t}"}}' for t in both], both, "", 0)[0] == 1)
expect("own.py takes a listed failure", suite([event("TestOne", "pass"), event("TestTwo", "fail")], both, "p.TestTwo | why\n", 1)[0] == 0)
expect("own.py fails on an unlisted failure", suite([event("TestOne", "pass"), event("TestTwo", "fail")], both, "", 1)[0] == 1)
expect("own.py fails on a line that excuses a passing test", suite([event("TestOne", "pass"), event("TestTwo", "pass")], both, "p.TestTwo | why\n", 0)[0] == 1)
expect("own.py fails on a line that excuses no test at all", suite([event("TestOne", "pass"), event("TestTwo", "pass")], both, "p.TestGone | why\n", 0)[0] == 1)


def whole(blood, compared, own_code):
    """run.sh in a tree of its own. `blood` is the exit status of `blood test`, `compared` what Go prints."""
    with tempfile.TemporaryDirectory() as t:
        root = pathlib.Path(t).resolve()
        (root / "upstream").mkdir()
        (root / "upstream/a.blood").touch()
        (root / "hush").mkdir()
        for name in ("package", "hush"):
            (root / f"hush/{name}.blood").touch()
        shutil.copytree(HERE, root / "parity/upstream")
        shutil.copy(HERE.parent / "ended.py", root / "parity/ended.py")
        (root / "real").mkdir()
        (root / "build/go").mkdir(parents=True)
        (root / "build/go/src").symlink_to(root / "real")
        (root / "parity/upstream/own/own.py").write_text(f"#!/usr/bin/env python3\nraise SystemExit({own_code})\n")
        (root / "said").write_text(compared)
        tools = root / "tools"
        tools.mkdir()
        for name, body in {"blood": f'[ "$1" = test ] && {{ echo ok; exit {blood}; }}; exit 0', "go": "echo /nowhere", "sandbox-exec": f'cat {root}/said'}.items():
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        done = subprocess.run(["zsh", "-f", str(root / "parity/upstream/run.sh"), "1"], capture_output=True, text=True, env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "RUNNER_TEST": "1"})
        swapped = (root / "build/upstream/overlay.json").read_text() if (root / "build/upstream/overlay.json").exists() else ""
        return done.returncode, done.stdout + done.stderr, str(root / "real/") in swapped and "build/go/src" not in swapped


names = {n for f in (HERE / "go").glob("*.go.txt") for n in re.findall(r"^func (Test(?:JSON|Blood)\w*)\(t ", f.read_text(), re.M)}
fine = "".join(f"--- PASS: {n} (0.00s)\n" for n in names)
fine += "".join(f"=== RUN   TestOne\nok  \tgithub.com/router-for-me/CLIProxyAPI/v8/{p}\t0.1s\n" for p in ("internal/buildinfo", "internal/runtime/executor/helps", "internal/runtime/executor", "sdk/api/handlers/claude", "sdk/api/handlers/openai"))
code, said, real = whole(0, fine, 0)
expect("run.sh passes when every step passed", code == 0)
expect("run.sh gives Go real paths, not the symlink's", real)
code, said, _ = whole(1, fine, 0)
expect("run.sh fails when Blood's own tests fail", code != 0 and "== failed: Blood's own tests" in said)
code, said, _ = whole(0, "ok  \tpackage\t0.1s [no tests to run]\n", 0)
expect("run.sh fails when no comparison ran", code != 0 and "never ran: TestJSON" in said)
code, said, _ = whole(0, fine, 1)
expect("run.sh fails when Go's own tests fail", code != 0 and "== failed: Go's own tests" in said)
sys.exit(bool(wrong))

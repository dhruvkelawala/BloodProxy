#!/usr/bin/env python3
"""Crash a disposable gateway under the logged-in user's supervisor. Run after building."""
import contextlib, http.client, json, os, plistlib, re, secrets, shutil, signal, subprocess, sys, threading, time

import owner, pretend

MAC = sys.platform == "darwin"
DOMAIN = f"gui/{os.getuid()}"
DELAY = 10 if MAC else 2
# Record each start, including a process too short-lived for polling. exec preserves the PID.
LAUNCH = """
import os, sys, time
folder, binary, config = sys.argv[1:]
os.chdir(folder)
with open('starts', 'a') as f:
    print(os.getpid(), time.monotonic(), file=f)
with open('output', 'ab') as f:
    os.dup2(f.fileno(), 1)
    os.dup2(f.fileno(), 2)
os.execve(binary, [binary, '--local-model', '--config', config], {'HOME': folder, 'TMPDIR': folder, 'PATH': os.defpath})
"""


def require(ok, reason):
    if not ok: raise SystemExit("FAIL " + reason)


def run(*args):
    # In a session of its own, so that a Ctrl-C meant for this script doesn't end the command that cleans up.
    return subprocess.run(args, capture_output=True, text=True, timeout=20, start_new_session=True)


def available():
    if MAC:
        return run("launchctl", "print", DOMAIN).returncode == 0
    return (sys.platform == "linux" and shutil.which("systemd-run") and shutil.which("systemctl")
            and run("systemctl", "--user", "show", "-p", "Version").returncode == 0)


def starts(p):
    rows = (p.dir / "starts").read_text().splitlines()
    return [(int(pid), float(at)) for pid, at in map(str.split, rows)]


@contextlib.contextmanager
def supervised(p):
    name = "local.blood-rehearsal-" + secrets.token_hex(8)
    args = [sys.executable, "-c", LAUNCH, str(p.dir), str(owner.BIN), str(p.config)]
    if MAC:
        path = p.dir / (name + ".plist")
        path.write_bytes(plistlib.dumps(dict(Label=name, ProgramArguments=args, KeepAlive=True,
                                             RunAtLoad=True, ThrottleInterval=DELAY, Umask=63)))
        start = ["launchctl", "bootstrap", DOMAIN, path]
        stop = ["launchctl", "bootout", DOMAIN + "/" + name]
    else:
        start = ["systemd-run", "--user", "--unit=" + name, "-p", "UMask=0077",
                 "-p", "Restart=on-failure", "-p", f"RestartSec={DELAY}",
                 "-p", "StartLimitBurst=3", "-p", "StartLimitIntervalSec=60", *args]
        stop = ["systemctl", "--user", "stop", name]
    print("Emergency cleanup:", *stop, "then remove", p.dir, flush=True)
    # Defer interruption until the supervisor has accepted the job, or finished unloading it.
    pending = False
    def defer(*_):
        nonlocal pending
        pending = True
    saved = {sig: signal.signal(sig, defer) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        require(run(*start).returncode == 0, "supervisor could not start the temporary job")
        for sig, handler in saved.items(): signal.signal(sig, handler)
        if pending: raise KeyboardInterrupt
        yield name
    finally:
        for sig in saved: signal.signal(sig, defer)
        try:
            stopped = run(*stop)
            if not MAC:
                run("systemctl", "--user", "reset-failed", name)
            require(stopped.returncode == 0, "could not unload " + name)
        finally:
            for sig, handler in saved.items(): signal.signal(sig, handler)
        if pending: raise KeyboardInterrupt


def main_pid(name):
    if MAC:
        output = run("launchctl", "print", DOMAIN + "/" + name).stdout
        match = re.search(r"^\s*pid = (\d+)$", output, re.M)
        return int(match[1]) if match else 0
    return int(run("systemctl", "--user", "show", name, "-p", "MainPID", "--value").stdout or 0)


class Paused(pretend.Claude):
    def stream(self, h, events, cut=False):
        def partial():
            yield events[0]
            self.release.wait(30)
        super().stream(h, partial(), cut=True)


def crash(p, name, headers):
    require(owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 20), "gateway never started")
    require(p.call("GET", "/v1/models", headers={})[0] == 401, "missing key was accepted")
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)) as c:
        c.request("POST", "/v1/messages", json.dumps(pretend.message("first", True)), headers)
        r = c.getresponse()
        require(r.status == 200 and r.chunked and b"message_start" in r.readline(), "stream never opened")
        pid = starts(p)[0][0]
        require(pid > 1 and main_pid(name) == pid, "supervisor PID differs from the one we started")
        before = time.monotonic()
        os.kill(pid, signal.SIGKILL)
        try:
            r.read()
        except (http.client.IncompleteRead, ConnectionResetError) as e:
            print("Stream cut after message_start:", type(e).__name__, flush=True)
        else:
            require(False, "client saw a complete stream")
    require(owner.until(lambda: p.call("GET", "/v1/models", headers=headers)[0] == 200, 30),
            "no authenticated answer after the crash")
    elapsed = time.monotonic() - before
    require(main_pid(name) not in (0, pid) and len(starts(p)) == 2, "expected one restart")
    status, body = p.call("POST", "/v1/messages", pretend.message("fresh"), headers)
    require(status == 200 and b"end_turn" in body, "new provider request failed")
    print(f"Authenticated again in {elapsed:.2f}s, fresh provider request succeeded", flush=True)


def bad_config(p):
    (p.dir / "starts").write_text("")
    (p.dir / "output").write_bytes(b"")
    p.config.write_text(f"config-version: 8\nserver: {{host: 127.0.0.1, port: {p.port}}}\naccess: {{api-keys: []}}\n")
    with supervised(p) as name:
        def failed():
            if MAC: return (p.dir / "output").read_bytes().count(b"access.api-keys") >= 3
            # Some versions keep Result=exit-code even after the start limit is hit.
            state = run("systemctl", "--user", "show", name, "-p", "ActiveState", "-p", "NRestarts").stdout.splitlines()
            return "ActiveState=failed" in state and "NRestarts=3" in state
        require(owner.until(failed, 3 * DELAY + 5), "startup failures did not follow restart policy")
        times = [at for _, at in starts(p)]
        require(len(times) == 3 and (p.dir / "output").read_bytes().count(b"access.api-keys") == 3,
                "expected three refusals of the invalid config")
        gaps = [b - a for a, b in zip(times, times[1:])]
        require(min(gaps) >= DELAY - 0.5, "rapid restart loop")
        print("Bad config, seconds between starts:", *(round(t, 2) for t in gaps),
              "(throttled, no cap)" if MAC else "(start limit reached)")


def main():
    if not available():
        print("SKIP recovery requires a macOS GUI session or a running systemd user manager outside the container")
        return
    require(owner.BIN.is_file(), "build blood-cliproxy first")
    with pretend.gateway(provider=Paused) as (p, net, headers, _):
        net.release = threading.Event()
        try:
            with supervised(p) as name:
                crash(p, name, headers)
        finally:
            net.release.set()
        time.sleep(DELAY + 1)
        require(len(starts(p)) == 2 and p.call("GET", "/healthz")[0] == "ConnectionRefusedError",
                "gateway did not stay stopped")
        work = net.work()
        require(len(work) == 2 and b"first" in work[0]["raw"] and b"fresh" in work[1]["raw"],
                "unexpected provider requests or replay")
        print("Stopped deliberately and stayed down. Provider saw each request once.", flush=True)
        bad_config(p)


if __name__ == "__main__":
    def interrupt(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    try: main()
    except KeyboardInterrupt: sys.exit("Recovery rehearsal interrupted")

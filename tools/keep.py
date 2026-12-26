#!/usr/bin/env python3
"""The keeper: updates, crashes and bad versions, with answers under way. Nobody may be cut off or refused."""
import base64, contextlib, fcntl, http.client, json, os, re, shutil, signal, socket, subprocess, sys, threading, time

import owner, pretend

failed = []


def check(what, ok, more=""):
    print(("ok    " if ok else "WRONG ") + what + ("" if ok else f"  ({str(more)[:400]})"), flush=True)
    if not ok: failed.append(what)


class Slow(pretend.Claude):
    """Takes `gap` seconds before each event."""
    gap = 0.0
    finish = None

    def stream(self, h, events, cut=False):
        def spread():
            for e in events:
                if self.finish and e[0] == "message_stop": self.finish.wait(10)
                time.sleep(self.gap)
                yield e
        super().stream(h, spread(), cut)


class Kept:
    def __init__(self, p, net, headers):
        self.p, self.net, self.headers, self.bin = p, net, headers, p.dir / "proxy"
        self.put(owner.BIN)
        self.start()

    def put(self, version):
        """As an update does it: beside the old one first, and then in its place."""
        shutil.copy2(version, self.p.dir / "next")
        os.replace(self.p.dir / "next", self.bin)

    def start(self):
        with open(self.p.dir / "said", "ab") as out:
            self.proc = subprocess.Popen([self.bin, "--keep", "--config", self.p.config, "--local-model"], stdout=out, stderr=out, cwd=self.p.dir,
                                         env={"HOME": str(self.p.dir), "TMPDIR": str(self.p.dir), "PATH": os.defpath})

    def said(self): return (self.p.dir / "said").read_text(errors="replace")

    def workers(self):
        """The proxies on this config, but for the keeper."""
        rows = [l.split(None, 1) for l in subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines()]
        return [int(pid) for pid, c in rows if c.startswith(f"{self.bin} --config")]

    def update(self, says):
        n = self.said().count(says)
        self.proc.send_signal(signal.SIGHUP)
        return owner.until(lambda: self.said().count(says) > n, 20)

    def answer(self, port=None, timeout=30):
        """One streamed answer on a connection of its own: whole, or what went wrong."""
        try:
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port or self.p.port, timeout=timeout)) as c:
                c.request("POST", "/v1/messages", json.dumps(pretend.message("x", True)), self.headers)
                r = c.getresponse()
                body = r.read()
                return "whole" if r.status == 200 and b"message_stop" in body else f"{r.status} {body[-120:]}"
        except (OSError, http.client.HTTPException) as e: return repr(e)

    def later(self, *a):
        """Begins an answer, and comes back once it's under way."""
        got, n = [], len(self.net.work())
        t = threading.Thread(target=lambda: got.append(self.answer(*a)))
        t.start()
        assert owner.until(lambda: len(self.net.work()) > n, 10)
        return lambda: (t.join(40), got[0] if got else "nothing")[1]


NEW, STAYS = "the new version serves now", "so the old one stays"


def updates(k):
    """Three updates with new and old connections busy all the while."""
    k.net.gap = 0.15
    end, tally, lock = time.monotonic() + 7, [], threading.Lock()

    def note(x):
        with lock: tally.append(x)

    def ones():
        while time.monotonic() < end: note(k.answer())

    def same():
        # A client keeps its connection as long as it's let, and asks on it again and again.
        c = http.client.HTTPConnection("127.0.0.1", k.p.port, timeout=30)
        while time.monotonic() < end:
            try:
                c.request("GET", "/v1/models", headers=k.headers)
                r = c.getresponse()
                r.read()
                note("whole" if r.status == 200 else r.status)
                time.sleep(0.003)
            except (OSError, http.client.HTTPException) as e:
                note("on a kept connection: " + repr(e))
                c.close()
        c.close()
    before = len(k.net.work())
    ts = [threading.Thread(target=f) for f in [ones] * 6 + [same] * 6]
    for t in ts: t.start()
    done = []
    for _ in range(3):
        time.sleep(0.8)
        k.put(owner.BIN)
        done.append(k.update(NEW))
    for t in ts: t.join()
    bad = [x for x in tally if x != "whole"]
    check("three updates cut nobody off and refuse nobody", all(done) and not bad and len(tally) > 100, (done, len(tally), bad[:3]))
    asked = len(k.net.work()) - before
    streamed = asked and sum(1 for w in k.net.work()[before:] if b'"x"' in w["raw"])
    check("and no request is sent twice", asked == streamed and asked < len(tally), (asked, streamed))
    check("the keeper is the same process", k.proc.poll() is None)
    check("the old versions leave once they're done", owner.until(lambda: len(k.workers()) == 1, 10), k.workers())


def long_answer(k):
    k.net.gap = 1.0
    end = k.later()
    k.update(NEW)
    k.net.gap = 0
    check("a new answer is there while the old version still gives one", k.answer() == "whole" and len(k.workers()) == 2, k.workers())
    got = end()
    check("and that one is whole too", got == "whole", got)
    check("then the old version is gone", owner.until(lambda: len(k.workers()) == 1, 10), k.workers())


def unfit(k):
    mine = k.workers()
    bad = k.p.dir / "bad"
    bad.write_text("#!/bin/sh\necho 'unknown option --keep' >&2\nexit 1\n")
    bad.chmod(0o755)
    k.put(bad)
    check("a version that can't keep isn't taken", k.update(STAYS) and k.workers() == mine and k.answer() == "whole", k.said()[-300:])
    k.put(owner.BIN)
    good = k.p.config.read_text()
    k.p.config.write_text(good.replace("port:", "prt:"))
    check("nor is any with a config that can't be used", k.update(STAYS) and k.workers() == mine and k.answer() == "whole", k.said()[-300:])
    k.p.config.write_text(good)
    # Nothing is wrong with these but that a file is where the accounts should be, which shows only when the new one starts.
    auth, away = k.p.dir / "auth", k.p.dir / "away"
    auth.rename(away)
    auth.write_text("")
    stays = k.update(STAYS)
    auth.unlink()
    away.rename(auth)
    check("nor one that turns out not to start", stays and k.workers() == mine and k.answer() == "whole", k.said()[-300:])
    check("and once both are good again, it is", k.update(NEW) and k.answer() == "whole")


def threads(k):
    """Finish two real thread creates together. Hold the same lock as a third writer
    so both watchers have to wait and refresh their snapshots before publishing."""
    state = k.p.dir / "auth/blood-threads.state"
    ids = {"msg_before_update", "msg_after_update"}
    net = k.net
    net.finish = threading.Barrier(2)
    results = []

    def create():
        request = dict(pretend.message("x", True), thread={"type": "create"})
        headers = {**k.headers, "anthropic-beta": "message-threads-2026-08-12"}
        status, body = k.p.call("POST", "/v1/messages", request, headers)
        results.append(status == 200 and b"message_stop" in body)

    def both():
        if not state.exists(): return False
        data = json.loads(state.read_text())
        return {o["message"] for o in data["owners"]} >= ids and len(data["profiles"]) >= 2

    with open(str(state) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = state.read_bytes() if state.exists() else None
        n = len(net.work())
        jobs = []
        for i, mid in enumerate(sorted(ids, reverse=True)):
            net.push(pretend.world.CLAUDE, ("events", pretend.world.claude_events("claude-opus-5-6", mid=mid)))
            t = threading.Thread(target=create)
            jobs.append(t)
            t.start()
            if i == 0:
                assert owner.until(lambda: len(net.work()) > n, 5)
                assert k.update(NEW)
        for t in jobs: t.join(10)
        net.finish = None
        time.sleep(0.65)
        held = (state.read_bytes() if state.exists() else None) == before
    check("both proxies respect the thread file lock", held)
    check("both threads keep their owners and beta profiles", results == [True, True] and owner.until(both, 5))


def crash(k):
    k.net.gap = 0
    owner.until(lambda: len(k.workers()) == 1, 10)
    [w] = k.workers()
    refused, stop = [], threading.Event()

    def ask():
        while not stop.is_set():
            got = k.answer()
            if "Refused" in got: refused.append(got)
    time.sleep(0.2)
    t = threading.Thread(target=ask)
    t.start()
    began = time.monotonic()
    os.kill(w, signal.SIGKILL)
    back = owner.until(lambda: k.workers() and k.workers() != [w] and k.answer() == "whole", 10)
    took = time.monotonic() - began
    stop.set()
    t.join()
    check(f"after a crash it's back ({took:.2f} s), and nobody was refused meanwhile", back and not refused, (back, refused[:2], k.said()[-300:]))


def free(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            s.listen()
            return True
        except OSError: return False


def another_port():
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in owner.HANDS_OFF: return port


def port(k):
    k.net.gap = 0.6
    end, old = k.later(), k.p.port
    new = another_port()
    k.p.config.write_text(k.p.config.read_text().replace(f"port: {old}", f"port: {new}"))
    k.update(NEW)
    k.net.gap = 0
    check("an update takes up a new port", k.answer(new) == "whole", k.said()[-300:])
    got = end()
    check("and an answer from the old one is whole", got == "whole", got)
    k.p.port = new
    check("the previous port is free when the old worker drains", owner.until(lambda: free(old), 5))

    # A good bind and a failed worker must release the candidate, not the original.
    failed = another_port()
    good = k.p.config.read_text()
    k.p.config.write_text(good.replace(f"port: {new}", f"port: {failed}"))
    auth, away = k.p.dir / "auth", k.p.dir / "away"
    auth.rename(away)
    auth.write_text("")
    try: stays = k.update(STAYS)
    finally:
        auth.unlink()
        away.rename(auth)
        k.p.config.write_text(good)
    check("a failed start gives the candidate port back", stays and free(failed) and k.answer() == "whole")


def restrict(k):
    """Test the actual listener. A wildcard socket cannot masquerade as loopback."""
    new = another_port()
    local = k.p.config.read_text().replace(f"port: {k.p.port}", f"port: {new}")
    k.p.config.write_text(local.replace("host: 127.0.0.1", 'host: ""'))
    assert k.update(NEW)
    k.p.port = new
    assert owner.until(lambda: len(k.workers()) == 1, 10)

    def accepts(host):
        try:
            with socket.create_connection((host, new), timeout=1): return True
        except OSError: return False

    other = "::1" if accepts("::1") else "127.0.0.2"
    assert accepts(other)
    k.p.config.write_text(local.replace("host: 127.0.0.1", "host: 0.0.0.0"))
    check("the other wildcard inherits both families", k.update(NEW) and accepts(other) and k.answer() == "whole")
    assert owner.until(lambda: len(k.workers()) == 1, 10)
    mine = k.workers()
    k.p.config.write_text(local)
    at = len(k.said())
    k.proc.send_signal(signal.SIGHUP)
    assert owner.until(lambda: NEW in k.said()[at:] or STAYS in k.said()[at:], 10)
    if NEW in k.said()[at:]:
        ok = owner.until(lambda: not accepts(other), 5) and k.workers() != mine
    else:
        ok = k.workers() == mine and accepts(other)
    check("a loopback update either binds loopback or explicitly keeps the old worker", ok and k.answer() == "whole")


def stop_during_check(k):
    marker = k.p.dir / "checking"
    slow = k.p.dir / "slow-check"
    slow.write_text("#!/bin/sh\necho $$ > checking\nexec sleep 2\n")
    slow.chmod(0o755)
    k.put(slow)
    k.proc.send_signal(signal.SIGHUP)
    assert owner.until(lambda: marker.exists() and marker.read_text().strip(), 5)
    child = int(marker.read_text())
    check("a checker has its own process group", os.getpgid(child) == child)
    k.put(owner.BIN)
    k.proc.terminate()
    stopped = owner.until(lambda: k.proc.poll() is not None, 5)
    if not stopped: k.proc.terminate(); k.proc.wait(10)
    try: os.kill(child, 0); gone = False
    except ProcessLookupError: gone = True
    check("a stop during a passing check survives exec and reaps the checker", stopped and gone and not k.workers())


def orphan(k):
    k.net.gap = 0.6
    end = k.later()
    k.proc.kill()
    k.proc.wait()
    k.start()
    k.net.gap = 0
    back = owner.until(lambda: k.answer() == "whole", 10)
    check("when the keeper itself is killed, another takes its place", back, k.said()[-300:])
    got = end()
    check("and the answer under way is whole all the same", got == "whole", got)
    check("the orphan leaves", owner.until(lambda: len(k.workers()) == 1, 10), k.workers())


def stop(k):
    k.proc.send_signal(signal.SIGTERM)
    check("told to stop, it ends with everything it started", k.proc.wait(20) == 0 and not k.workers(), (k.proc.returncode, k.workers()))


class Codex(pretend.Claude):
    def answer(self, handler, host, raw):
        pretend.world.World.answer(self, handler, pretend.world.CODEX, raw)


def reasoning():
    """An old worker learns a turn after its successor has served another.
    Both must reach the successor and the worker after that."""
    with pretend.gateway(provider=Codex) as (p, net, headers, _):
        auth = p.dir / "auth"
        doc = net.login(auth, "codex-test", "codex")
        doc.update(base_url=net.url, proxy_url="direct")
        (auth / "codex-test.json").write_text(json.dumps(doc))
        k = Kept(p, net, headers)
        model = "gpt-6.1-sol"
        seals = [base64.urlsafe_b64encode(b"\x80" + bytes(8) + os.urandom(64)).decode().rstrip("=") for _ in range(2)]

        def ask(session, first):
            body = dict(pretend.message("begin", True), model=model)
            if not first:
                body["messages"].extend([{"role": "assistant", "content": "hello there"}, {"role": "user", "content": "next"}])
            status, reply = p.call("POST", "/v1/messages", body, dict(headers, **{"X-Claude-Code-Session-Id": str(session)}))
            return status == 200 and b"message_stop" in reply

        def remembered(session):
            if not ask(session, False): return False
            items = json.loads(net.work()[-1]["raw"])["input"]
            return [i["encrypted_content"] for i in items if i.get("type") == "reasoning"] == seals[session:session+1]

        gate = threading.Event()
        try:
            assert owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 10)
            for seal in seals:
                events = pretend.world.codex_events(model)
                events[-1][1]["response"]["output"].insert(0, {"type": "reasoning", "encrypted_content": seal, "summary": []})
                net.push(pretend.world.CODEX, ("events", events))
            net.hangs["/responses"] = gate
            results = []
            job = threading.Thread(target=lambda: results.append(ask(0, True)))
            job.start()
            assert owner.until(lambda: len(net.work()) > 0, 5)
            assert k.update(NEW)
            del net.hangs["/responses"]
            state = auth / "blood-replay.state"
            with open(str(state) + ".lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                results.append(ask(1, True))
                gate.set()
                job.join(10)
                check("both answers finish even while the replay file is locked", results == [True, True] and not state.exists())
            check("the serving worker knows both answers and keeps sessions apart",
                  owner.until(lambda: len(k.workers()) == 1 and remembered(0) and remembered(1), 5) and remembered(2))
            stop(k)
            k.start()
            assert owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 10)
            check("the next start knows both answers too", remembered(0) and remembered(1) and remembered(2))
            check("only the owner can read the file and no seal is logged",
                  state.exists() and state.stat().st_mode & 0o777 == 0o600 and all(s not in k.said() for s in seals))
            # The accounts move to a folder of their own, and then that folder gets another name. What's kept beside them goes along.
            (auth / "blood-models.state").write_text('\n{"claude":[]}')
            for how in ("new", "renamed"):
                old, new = auth, p.dir / how
                if how == "new": new.mkdir(mode=0o700); shutil.copy2(old / "codex-test.json", new)
                else: old.rename(new)
                p.config.write_text(p.config.read_text().replace(str(old), str(new))); auth = new
                assert owner.until(lambda: f"the accounts are now those in {new}: 1" in k.said(), 10), k.said()
                check(f"answers go on in the {how} folder", remembered(0) and remembered(1))
                stop(k)
                k.start()
                assert owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 10)
                check(f"and the next start in the {how} folder knows them, and the lists", remembered(0) and remembered(1) and remembered(2) and (new / "blood-models.state").exists() and "unusable" not in k.said())
            stop(k)
        finally:
            gate.set()
            if k.proc.poll() is None:
                k.proc.terminate()
                k.proc.wait(20)


def main():
    reasoning()
    with pretend.gateway(provider=Slow) as (p, net, headers, _):
        k = Kept(p, net, headers)
        try:
            check("the keeper starts the proxy", owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 20), k.said())
            for part in (updates, long_answer, unfit, threads, crash, port, orphan, stop): part(k)
            k.start()
            assert owner.until(lambda: p.call("GET", "/healthz")[0] == 200, 10)
            restrict(k)
            stop_during_check(k)
            check("no secret is in what they said", not re.search(re.escape(headers["authorization"][7:]), k.said()))
        finally:
            for pid in k.workers():
                with contextlib.suppress(ProcessLookupError): os.kill(pid, signal.SIGKILL)
            if k.proc.poll() is None: k.proc.kill()
    if failed: sys.exit(f"{len(failed)} WRONG")


if __name__ == "__main__": main()

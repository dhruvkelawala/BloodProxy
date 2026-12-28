#!/usr/bin/env python3
"""What becomes of a request when its connection to the provider is dead, or only seems to be.

Each check has a proxy and a provider of its own, which speaks HTTP/2 as the real ones do and counts its connections
and what it was asked. They run at the same time, because most of each is waiting. Everything is on 127.0.0.1.
"""
import concurrent.futures as cf, http.client, json, os, pathlib, re, socket, ssl, subprocess, sys, tempfile, threading, time
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "parity")]
import owner, world


class Provider:
    """Answers with what `acts` says next (see `world.Http2`), or as it should."""
    def __init__(self, dir, acts=(), slow=False):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.tls.load_cert_chain(dir / "c.pem", dir / "k.pem"); self.tls.set_alpn_protocols(["h2"])
        self.door = socket.create_server(("127.0.0.1", 0)); self.port = self.door.getsockname()[1]
        if slow: self.door.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        self.acts, self.slow, self.connections, self.asked = list(acts), slow, 0, []
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            c, _ = self.door.accept(); self.connections += 1
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def talk(self, c):
        try: c = self.tls.wrap_socket(c, server_side=True)
        except OSError: return
        world.Http2(Slow(c) if self.slow else c, lambda _: (world.sse(world.claude_events("m")), self.acts.pop(0) if self.acts else None), self.asked).serve()


class Slow:
    """A socket whose owner takes its time to read."""
    def __init__(self, sock): self.sock = sock
    def recv(self, n): time.sleep(0.2 if n > 1000 else 0); return self.sock.recv(min(n, 4096))
    def sendall(self, b): self.sock.sendall(b)


def ask(p, text="hello"):
    """The status, whether the answer is whole, and the seconds it took."""
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=40); t = time.time()
    try:
        c.request("POST", "/v1/messages", json.dumps({"model": "m", "stream": True, "max_tokens": 9, "messages": [{"role": "user", "content": text}]}), {"authorization": "Bearer client-key", "content-type": "application/json"})
        r = c.getresponse(); return r.status, r.read().endswith(b'{"type": "message_stop"}\n\n'), time.time() - t
    except (OSError, http.client.HTTPException) as e: return type(e).__name__, False, time.time() - t
    finally: c.close()


def fine(r): return r[:2] == (200, True)
def twice(p):
    """A client has its answer a moment before the connection is free for the next one, on a busy machine a long moment."""
    first = ask(p); time.sleep(0.5); return [first, ask(p)]
def can_ping(p):
    """libcurl sends a PING for a request that is under way from 8.10 on. Before that only the kernel's probes find out."""
    major, minor = re.match(r"libcurl/(\d+)\.(\d+)", p.began()[1]).groups(); return (int(major), int(minor)) >= (8, 10)
def with_proxy(f, *acts, slow=False, rounds=0, env={}):
    v = Provider(CERTS, acts, slow)
    # Without `rounds` nothing is tried again after a failure, so that only what the connection does by itself is seen.
    more = f"api-keys:\n  claude:\n    - {{base-url: 'https://localhost:{v.port}', models: [{{name: m, alias: m}}], keys: [{{api-key: k}}]}}\nrouting: {{retry: {{request-retry: {rounds}}}}}\n"
    with owner.proxy(more=more, env={"SSL_CERT_FILE": str(CERTS / "c.pem"), **env}) as p: f(p, v)


def a_healthy_one_is_kept():
    def f(p, v):
        got = []
        for _ in range(6): got.append(ask(p)); time.sleep(0.3)   # see `twice`
        owner.check("a healthy connection serves one request after the other", all(map(fine, got)) and v.connections == 1, (got, v.connections))
    with_proxy(f)
def taken_and_silent():
    def f(p, v):
        if not can_ping(p): return print("--    a provider that has the request and is dead: skipped, this libcurl can't ask it")
        got = twice(p); n = len(v.asked); got.append(ask(p))
        owner.check("a provider that has the request and is dead costs seconds, not minutes", fine(got[0]) and got[1][0] == 504 and got[1][2] < 10, got)
        owner.check("the request isn't sent again, since it may have been served", n == 2, n)
        owner.check("and the account doesn't rest for it", fine(got[2]), got)
    with_proxy(f, None, "mute", rounds=2)
def on_a_low_number():
    def f(p, v):
        if not can_ping(p): return print("--    the same on a socket with a low number: skipped, this libcurl can't ask it")
        # libcurl waits for a pipe of its own as well, mostly with a lower number than the connection. Here some of six
        # connections break, and those that take the place of the wound up ones get their numbers.
        def rush(n):
            with cf.ThreadPoolExecutor(n) as pool: return list(pool.map(ask, [p] * n))
        got = [rush(6)]; time.sleep(0.5); got += [[ask(p) for _ in range(3)], rush(3)]
        owner.check("the same on a socket with a low number", all(map(fine, got[0])) and [r[0] for r in got[1] + got[2]] == [500] * 3 + [504] * 3 and all(r[2] < 10 for r in got[2]), got)
    with_proxy(f, *[1] * 6, *["reset"] * 3, *["goaway"] * 3, *["mute"] * 3)
def long_thought():
    def f(p, v):
        got = twice(p)
        owner.check("a provider that thinks for long is asked, answers, and is waited for", all(map(fine, got)) and got[1][2] >= 12 and v.connections == 1 and len(v.asked) == 2 and v.asked[1]["pings"]() == can_ping(p), (got, v.connections, v.asked[-1]["pings"]()))
    with_proxy(f, None, 12)
def slow_reader():
    def f(p, v):
        got = ask(p, "x" * 220_000)
        owner.check("a long request that is taken slowly gets there", fine(got) and got[2] > 8 and v.connections == 1, (got, v.connections))
    with_proxy(f, slow=True)
def not_looked_at():
    def f(p, v):
        got = twice(p); asked = [a["act"] for a in v.asked]
        owner.check("a request that the provider says it never looked at is sent again at once", all(map(fine, got)) and asked == ["refuse", None, "goaway", None], (got, asked))
    with_proxy(f, "refuse", None, "goaway")
def refused_for_good():
    def f(p, v):
        got = ask(p)
        owner.check("but once, not for ever", got[0] == 500 and len(v.asked) == 2, (got, len(v.asked)))
    with_proxy(f, *["refuse"] * 9)
def looked_at():
    for how in ("closed", "was reset"):
        def f(p, v):
            got = twice(p)
            owner.check(f"one that was taken before the connection {how} isn't", fine(got[0]) and got[1][0] == 500 and len(v.asked) == 2, (got, len(v.asked)))
        with_proxy(f, None, "close" if how == "closed" else "reset")
def moved(what, line):
    def g():
        says = CERTS / f"says-{line.replace(' ', '-')}"; says.write_text("0 1")
        def f(p, v):
            got = twice(p); before = v.connections
            says.write_text(line); time.sleep(1.1); got.append(ask(p))   # addresses are read once a second
            owner.check(f"after {what} no kept connection is used", all(map(fine, got)) and (before, v.connections) == (1, 2), (got, before, v.connections))
        with_proxy(f, env={"LD_PRELOAD": str(CERTS / "dead.so"), "DEAD_SAYS": str(says)})
    return g


with tempfile.TemporaryDirectory(prefix="dead-") as d:
    CERTS = pathlib.Path(d)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", CERTS / "k.pem", "-out", CERTS / "c.pem", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    checks = [a_healthy_one_is_kept, taken_and_silent, on_a_low_number, long_thought, slow_reader, not_looked_at, refused_for_good, looked_at]
    if sys.platform == "linux":   # macOS has no way to do this to a program from outside
        subprocess.run([os.environ.get("BLOOD_CC", "clang"), "-shared", "-fPIC", "-O1", "-Wall", "-Werror", "-o", CERTS / "dead.so", HERE / "dead.c"], check=True)
        checks += [moved("a sleep", "5000 1"), moved("a change of address", "0 2")]
    with cf.ThreadPoolExecutor(len(checks)) as pool:
        for f in [pool.submit(f) for f in checks]: f.result()
sys.exit(bool(owner.bad))

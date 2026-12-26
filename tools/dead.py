#!/usr/bin/env python3
"""What becomes of a request when its connection to the provider is dead, or only seems to be.

Each check has a proxy and a provider of its own, which speaks HTTP/2 as the real ones do and counts its connections
and what it was asked. They run at the same time, because most of each is waiting. Everything is on 127.0.0.1.
"""
import concurrent.futures as cf, http.client, json, os, pathlib, socket, ssl, subprocess, sys, tempfile, threading, time
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "parity")]
import owner, world


class Provider:
    """Answers with what `acts` says next (see `world.Http2`), or as it should."""
    def __init__(self, dir, acts=()):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.tls.load_cert_chain(dir / "c.pem", dir / "k.pem"); self.tls.set_alpn_protocols(["h2"])
        self.door = socket.create_server(("127.0.0.1", 0)); self.port = self.door.getsockname()[1]
        self.acts, self.connections, self.asked = list(acts), 0, []
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            c, _ = self.door.accept(); self.connections += 1
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def talk(self, c):
        try: c = self.tls.wrap_socket(c, server_side=True)
        except OSError: return
        world.Http2(c, lambda _: (world.sse(world.claude_events("m")), self.acts.pop(0) if self.acts else None), self.asked).serve()


def ask(p, text="hello"):
    """The status, whether the answer is whole, and the seconds it took."""
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=40); t = time.time()
    try:
        c.request("POST", "/v1/messages", json.dumps({"model": "m", "stream": True, "max_tokens": 9, "messages": [{"role": "user", "content": text}]}), {"authorization": "Bearer client-key", "content-type": "application/json"})
        r = c.getresponse(); return r.status, r.read().endswith(b'{"type": "message_stop"}\n\n'), time.time() - t
    except (OSError, http.client.HTTPException) as e: return type(e).__name__, False, time.time() - t
    finally: c.close()


def fine(r): return r[:2] == (200, True)
def with_proxy(f, *acts, rounds=0, env={}):
    v = Provider(CERTS, acts)
    # Without `rounds` nothing is tried again after a failure, so that only what the connection does by itself is seen.
    more = f"api-keys:\n  claude:\n    - {{base-url: 'https://localhost:{v.port}', models: [{{name: m, alias: m}}], keys: [{{api-key: k}}]}}\nrouting: {{retry: {{request-retry: {rounds}}}}}\n"
    with owner.proxy(more=more, env={"SSL_CERT_FILE": str(CERTS / "c.pem"), **env}) as p: f(p, v)


def a_healthy_one_is_kept():
    def f(p, v):
        got = []
        for _ in range(6): got.append(ask(p)); time.sleep(0.1)   # a client has its answer a moment before the connection is free
        owner.check("a healthy connection serves one request after the other", all(map(fine, got)) and v.connections == 1, (got, v.connections))
    with_proxy(f)
def moved(what, line):
    def g():
        says = CERTS / f"says-{line.replace(' ', '-')}"; says.write_text("0 1")
        def f(p, v):
            got = [ask(p), ask(p)]; before = v.connections
            says.write_text(line); time.sleep(1.1); got.append(ask(p))   # addresses are read once a second
            owner.check(f"after {what} no kept connection is used", all(map(fine, got)) and (before, v.connections) == (1, 2), (got, before, v.connections))
        with_proxy(f, env={"LD_PRELOAD": str(CERTS / "dead.so"), "DEAD_SAYS": str(says)})
    return g


with tempfile.TemporaryDirectory(prefix="dead-") as d:
    CERTS = pathlib.Path(d)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", CERTS / "k.pem", "-out", CERTS / "c.pem", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    checks = [a_healthy_one_is_kept]
    if sys.platform == "linux":   # macOS has no way to do this to a program from outside
        subprocess.run([os.environ.get("BLOOD_CC", "clang"), "-shared", "-fPIC", "-O1", "-Wall", "-Werror", "-o", CERTS / "dead.so", HERE / "dead.c"], check=True)
        checks += [moved("a sleep", "5000 1"), moved("a change of address", "0 2")]
    with cf.ThreadPoolExecutor(len(checks)) as pool:
        for f in [pool.submit(f) for f in checks]: f.result()
sys.exit(bool(owner.bad))

#!/usr/bin/env python3
"""As many requests at once as a busy day brings, twice: the second time no provider sees a new connection.

A TLS handshake costs both sides more than a whole small request, so the connections of a rush have to be there for the
next one. The provider here speaks just enough HTTP/2 to be asked, and answers nobody before everybody has asked, so
that every request needs a connection of its own. Everything is on 127.0.0.1.
"""
import http.client, json, pathlib, resource, socket, ssl, struct, subprocess, sys, tempfile, threading
import owner

MANY = 150
# The clients and the provider are all in here, two files to a request, and a shell may start with leave for 256.
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
if soft != resource.RLIM_INFINITY and soft < 1024: resource.setrlimit(resource.RLIMIT_NOFILE, (1024 if hard == resource.RLIM_INFINITY else min(1024, hard), hard))
ANSWER = "".join(f"event: {k}\ndata: {json.dumps({'type': k, **more})}\n\n" for k, more in (
    ("message_start", {"message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": [], "usage": {"input_tokens": 1, "output_tokens": 1}}}), ("message_stop", {}))).encode()


class Provider:
    def __init__(self, dir):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", dir / "k.pem", "-out", dir / "c.pem", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.tls.load_cert_chain(dir / "c.pem", dir / "k.pem"); self.tls.set_alpn_protocols(["h2"])
        self.door = socket.create_server(("127.0.0.1", 0), backlog=512); self.port = self.door.getsockname()[1]
        self.seen, self.all_here = 0, threading.Barrier(MANY)
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            try: c, _ = self.door.accept()
            except OSError: return
            self.seen += 1
            threading.Thread(target=self.talk, args=(c,), daemon=True).start()

    def talk(self, c):
        def frame(kind, flags, stream, body=b""): c.sendall(struct.pack(">I", len(body))[1:] + bytes([kind, flags]) + struct.pack(">I", stream) + body)
        def read(n):
            b = b""
            while len(b) < n:
                d = c.recv(n - len(b))
                if not d: raise EOFError
                b += d
            return b
        try:
            c = self.tls.wrap_socket(c, server_side=True)
            read(24); frame(4, 0, 0)
            while True:
                head = read(9); n, kind, flags, stream = int.from_bytes(head[:3], "big"), head[3], head[4], int.from_bytes(head[5:], "big")
                read(n)
                if kind == 4 and not flags & 1: frame(4, 1, 0)      # their settings: noted
                if kind in (0, 1) and flags & 1:                    # the end of a request
                    self.all_here.wait(20)
                    # `:status: 200` from the table every HTTP/2 speaker has, and one header spelt out.
                    frame(1, 4, stream, b"\x88\x00\x0ccontent-type\x11text/event-stream"); frame(0, 1, stream, ANSWER)
        except (OSError, EOFError, threading.BrokenBarrierError): pass
        finally: c.close()


def rush(p):
    """How many of `MANY` requests at once were answered in full."""
    fine = []

    def one(i):
        try:
            c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=30)
            c.request("POST", "/v1/messages", json.dumps({"model": "m", "stream": True, "max_tokens": 9, "messages": [{"role": "user", "content": f"hello {i}"}]}), {"authorization": "Bearer client-key", "content-type": "application/json"})
            r = c.getresponse(); fine.append(r.status == 200 and r.read().endswith(b'{"type": "message_stop"}\n\n')); c.close()
        except (OSError, http.client.HTTPException): fine.append(False)
    all = [threading.Thread(target=one, args=(i,)) for i in range(MANY)]
    for t in all: t.start()
    for t in all: t.join()
    return sum(fine)


with tempfile.TemporaryDirectory(prefix="many-") as d:
    d = pathlib.Path(d); provider = Provider(d)
    keys = f"api-keys:\n  claude:\n    - {{base-url: 'https://localhost:{provider.port}', models: [{{name: m, alias: m}}], keys: [{{api-key: k}}]}}\n"
    with owner.proxy(more=keys, env={"SSL_CERT_FILE": str(d / "c.pem")}) as p:
        for time in ("first", "second"):
            before = provider.seen; got = rush(p); new = provider.seen - before
            owner.check(f"{MANY} requests at once, the {time} time: every one is answered", got == MANY, f"{got} were\n{p.log()[-600:]}")
            owner.check(f"and {'each opens a connection' if time == 'first' else 'none has to open a connection'}", new == (MANY if time == "first" else 0), f"{new} new ones")
sys.exit(bool(owner.bad))

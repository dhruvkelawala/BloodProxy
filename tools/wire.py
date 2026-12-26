#!/usr/bin/env python3
"""Checks the connection under sign-in and refresh against servers that fail at each awkward moment.

A refresh token works once, so a request must leave once, and only "not one byte left" may be called
"not sent". Everything here is on 127.0.0.1.
"""
import gzip, pathlib, socket, ssl, subprocess, sys, tempfile, threading, time

BIN = pathlib.Path(__file__).resolve().parent.parent / "build/blood-proxy"
bad = 0


def serve(act, tls=None):
    s = socket.create_server(("127.0.0.1", 0))
    hits = []

    def loop():
        while True:
            try: c, _ = s.accept()
            except OSError: return
            def one(c=c):
                got = b""
                try:
                    if tls: c = tls.wrap_socket(c, server_side=True)
                    act(c, hits)
                except (OSError, ssl.SSLError): pass
                finally: c.close()
            threading.Thread(target=one, daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return s, s.getsockname()[1], hits


def read(c, hits):
    b = b""
    while b"\r\n\r\n" not in b or (b"ontent-Length: 14" in b and not b.endswith(b"}")):
        d = c.recv(65536)
        if not d: break
        b += d
    hits.append(b)
    return b


def answer(c, body=b"{}", head=b"", status=b"200 OK"):
    c.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Length: %d\r\n" % len(body) + head + b"\r\n" + body)


def check(name, url, want, hits=None, count=1, extra=(), method="POST"):
    global bad
    t = time.time()
    r = subprocess.run([BIN, "fetch", url, "--once", method, *extra], capture_output=True, text=True, timeout=30).stdout.strip()
    ok = want in r and (hits is None or len(hits) == count)
    bad += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name}: {r!r}" + ("" if hits is None else f", request seen {len(hits)}x") + f", {time.time() - t:.1f}s")


def case(name, act, want, count=1, **k):
    s, port, hits = serve(act)
    check(name, f"http://127.0.0.1:{port}/token", want, hits, count, **k)
    s.close()
    return hits


h = case("a normal answer", lambda c, h: (read(c, h), answer(c, b'{"a":1}', b"X-One: 1\r\nX-Two: 2\r\n")), 'status 200, 3 headers, body {"a":1}')
assert h[0].startswith(b"POST /token HTTP/1.1") and h[0].endswith(b'{"probe":true}') and b"User-Agent: blood-proxy" in h[0]
# The headers are read into a small buffer first, a larger one when they don't fit, and are given up past 64 KB.
pad = lambda n: b"".join(b"X-Pad-%d: %s\r\n" % (i, b"x" * 50) for i in range(n))
case("headers that fit the small buffer", lambda c, h: (read(c, h), answer(c, head=pad(30))), "status 200, 31 headers")
case("headers too long for the small buffer", lambda c, h: (read(c, h), answer(c, head=pad(100))), "status 200, 101 headers")
case("headers of nearly 64 KB", lambda c, h: (read(c, h), answer(c, head=pad(1000))), "status 200, 1001 headers")
case("headers past 64 KB are left out", lambda c, h: (read(c, h), answer(c, head=pad(1200))), "status 200, 0 headers")
case("a compressed answer", lambda c, h: (read(c, h), answer(c, gzip.compress(b'{"zip":1}'), b"Content-Encoding: gzip\r\n")), 'body {"zip":1}')
case("a refusal keeps its body", lambda c, h: (read(c, h), answer(c, b'{"error":"invalid_grant"}', status=b"400 Bad Request")), 'status 400, 1 headers, body {"error":"invalid_grant"}')
# Neither port ever listens. On Linux a closed listener still accepts while a thread waits in accept(), so closing
# one wouldn't do. Linux refuses at a port that is only bound, and macOS never answers there.
with socket.socket() as freed:
    freed.bind(("127.0.0.1", 0))
    port = freed.getsockname()[1]
check("the connection is refused", f"http://127.0.0.1:{port}/token", "not sent")
with socket.socket() as held:
    held.bind(("127.0.0.1", 0))
    check("the connection is never made", f"http://127.0.0.1:{held.getsockname()[1]}/token", "not sent", extra=("--ms", "1000"))
check("no such host", "http://nowhere.invalid/token", "not sent")
case("closed after reading the request", lambda c, h: read(c, h), "outcome unknown")
case("closed in the middle of the answer", lambda c, h: (read(c, h), c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n{")), "outcome unknown")
case("never answers", lambda c, h: (read(c, h), time.sleep(8)), "outcome unknown", extra=("--ms", "1000"))
case("answer stalls half way", lambda c, h: (read(c, h), c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\n{"), time.sleep(8)), "outcome unknown", extra=("--ms", "1000"))
target = case("a redirect isn't followed", lambda c, h: (read(c, h), answer(c, b"", b"Location: /elsewhere\r\n", b"307 Temporary Redirect")), "status 307")
with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                    "-keyout", d / "k.pem", "-out", d / "c.pem"], check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(d / "c.pem", d / "k.pem")
    s, port, hits = serve(lambda c, h: (read(c, h), answer(c)), ctx)
    check("a certificate nobody vouches for", f"https://localhost:{port}/token", "not sent", hits, 0)
    check("the same one, trusted", f"https://localhost:{port}/token", "status 200", hits, 1, ("--ca", str(d / "c.pem")))
    # The Mac's own libcurl looks at the name once the handshake is over, so there the server sees a caller who says nothing.
    check("trusted, but for another name", f"https://127.0.0.1:{port}/token", "not sent", extra=("--ca", str(d / "c.pem")))
    time.sleep(0.2)
    said = sum(map(len, hits[1:])); bad += said > 0
    print(f"  {'FAIL' if said else 'ok  '} and that server was told nothing: {said} bytes")
    hits.clear()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    check("a server that speaks only TLS 1.3", f"https://localhost:{port}/token", "status 200", hits, 1, ("--ca", str(d / "c.pem")))
print("PASS" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))

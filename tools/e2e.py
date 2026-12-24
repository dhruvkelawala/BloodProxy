#!/usr/bin/env python3
"""End-to-end proof of the real blood-proxy binary, judged from outside.

It starts mock providers that stream, stall, answer 429 and 503, and record what they were sent;
runs the proxy against them; and checks bytes, routes, policy refusals, a live policy swap during
open streams, and the recording. Nothing here talks to a real provider or reads a real key.

    tools/e2e.py [--keep DIR]
"""
import collections, concurrent.futures as cf, hashlib, http.client, http.server, json, os, pathlib
import shutil, signal, socket, sqlite3, subprocess, sys, tempfile, threading, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
FAILED = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{f'  ({detail})' if detail else ''}", flush=True)
    if not ok:
        FAILED.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Provider:
    """One mock account. `script` holds answers to give before it goes back to streaming."""

    def __init__(self, name):
        self.name, self.script, self.seen, self.sent = name, collections.deque(), [], {}
        self.lock = threading.Lock()
        me = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                body = json.loads(raw)
                with me.lock:
                    me.seen.append({"path": self.path, "model": body["model"], "headers": {k.lower(): v for k, v in self.headers.items()}, "raw": raw})
                    act = me.script.popleft() if me.script else None
                if act and act[0] == "status":
                    out = json.dumps({"error": {"type": "mock", "message": act[0]}}).encode()
                    self.send_response(act[1])
                    for k, v in act[2].items():
                        self.send_header(k, v)
                    self.send_header("content-length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                tag = body.get("metadata", {}).get("tag", "")
                n, gap = body.get("metadata", {}).get("chunks", 5), body.get("metadata", {}).get("gap", 0.0)
                if not body.get("stream"):
                    out = json.dumps({"model": body["model"], "from": me.name, "text": "é" * 2000, "usage": {"input_tokens": 1200, "output_tokens": 900}}).encode()
                    me.sent[tag] = hashlib.sha256(out).hexdigest()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                digest = hashlib.sha256()
                try:
                    for i in range(n):
                        if act and act[0] == "cut" and i == act[1]:
                            self.connection.shutdown(socket.SHUT_RDWR)
                            self.close_connection = True
                            return
                        ev = me.event(self.path, body["model"], tag, i, n)
                        digest.update(ev)
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(ev), ev))
                        self.wfile.flush()
                        if gap:
                            time.sleep(gap)
                    me.sent[tag] = digest.hexdigest()  # before the last byte, or a quick client could look first
                    self.wfile.write(b"0\r\n\r\n")
                except OSError:
                    self.close_connection = True

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 256

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def event(path, model, tag, i, n):
        last = i == n - 1
        if path == "/v1/messages":
            kind = "message_stop" if last else "content_block_delta"
            data = {"type": kind, "index": 0, "delta": {"type": "text_delta", "text": f"{tag}:{i} ünïcode \n"}, "usage": {"input_tokens": 800, "output_tokens": 40 * (i + 1)}}
            return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
        if path == "/v1/responses":
            kind = "response.completed" if last else "response.output_text.delta"
            return f"event: {kind}\ndata: {json.dumps({'type': kind, 'delta': f'{tag}:{i}'})}\n\n".encode()
        if last:
            return b"data: [DONE]\n\n"
        return f"data: {json.dumps({'object': 'chat.completion.chunk', 'model': model, 'choices': [{'delta': {'content': f'{tag}:{i}'}}]})}\n\n".encode()


class Proxy:
    def __init__(self, where, pools, hour=60, workers=96):
        self.port, self.dir, self.db = free_port(), where, str(where / "flight.db")
        conf = {"port": self.port, "db": self.db, "hour": hour, "workers": workers, "pools": pools}
        self.conf = where / "proxy.json"
        self.conf.write_text(json.dumps(conf))
        self.start()

    def start(self):
        env = {**os.environ, "MOCK_CLAUDE_1": "key-one", "MOCK_CLAUDE_2": "key-two", "MOCK_CODEX": "key-codex", "MOCK_GOOGLE": "key-google"}
        self.log = open(self.dir / "proxy.log", "ab")
        self.proc = subprocess.Popen([str(BUILD / "blood-proxy"), "serve", str(self.conf)], stderr=self.log, stdout=self.log, env=env)
        for _ in range(100):
            try:
                if self.get("/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.05)
        raise SystemExit("the proxy didn't start:\n" + (self.dir / "proxy.log").read_text())

    def stop(self, sig=signal.SIGTERM):
        self.proc.send_signal(sig)
        return self.proc.wait(20)

    def request(self, method, path, body=None, headers=None, timeout=60):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request(method, path, body, headers or {})
            r = c.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            c.close()

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def ask(self, path, model, tag, stream=True, chunks=5, gap=0.0, headers=None, **extra):
        body = {"model": model, "stream": stream, "max_tokens": 1000, "metadata": {"tag": tag, "chunks": chunks, "gap": gap}, **extra}
        return self.request("POST", path, json.dumps(body), headers)

    def admin(self, path, body):
        s, _, b = self.request("POST", path, json.dumps(body), {"x-blood-admin": "1"})
        return s, json.loads(b)

    def state(self):
        s = json.loads(self.get("/admin/state")[2])
        s["by"] = {p["pool"]: p for p in s["pools"]}
        return s


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    keep = pathlib.Path(sys.argv[sys.argv.index("--keep") + 1]) if "--keep" in sys.argv else None
    where = keep or pathlib.Path(tempfile.mkdtemp(prefix="blood-e2e-"))
    where.mkdir(parents=True, exist_ok=True)
    c1, c2, cx, gg = (Provider(n) for n in ("claude-1", "claude-2", "codex", "antigravity"))
    url = lambda p: f"http://127.0.0.1:{p.port}"
    px = Proxy(where, [
        {"pool": "claude-1", "base": url(c1), "key_env": "MOCK_CLAUDE_1", "auth": "x-api-key"},
        {"pool": "claude-2", "base": url(c2), "key_env": "MOCK_CLAUDE_2", "auth": "x-api-key"},
        {"pool": "codex", "base": url(cx), "key_env": "MOCK_CODEX"},
        {"pool": "antigravity", "base": url(gg), "key_env": "MOCK_GOOGLE", "chat_path": "/v1beta/openai/chat/completions"},
    ])
    sent = lambda tag: next((p.sent[tag] for p in (c1, c2, cx, gg) if tag in p.sent), None)
    try:
        print("dialects")
        for path, model, tag in [("/v1/messages", "claude-opus-5-6", "m"), ("/v1/responses", "gpt-6.3-astra", "r"), ("/v1/chat/completions", "gemini-4-neon", "g")]:
            s, h, b = px.ask(path, model, tag + "s")
            check(f"{path} streams, byte for byte", s == 200 and sha(b) == sent(tag + "s") and h["content-type"] == "text/event-stream", h.get("x-blood-pool"))
            s, h, b = px.ask(path, model, tag + "n", stream=False)
            check(f"{path} answers whole, byte for byte", s == 200 and sha(b) == sent(tag + "n"))
        ids = [m["id"] for m in json.loads(px.get("/v1/models")[2])["data"]]
        check("/v1/models lists every family", {i.split("-")[0] for i in ids} == {"claude", "gpt", "gemini"}, f"{len(ids)} models")
        req = c1.seen[0]
        check("each pool gets its own key, and the client's key goes nowhere", req["headers"].get("x-api-key") == "key-one" and cx.seen[0]["headers"].get("authorization") == "Bearer key-codex")
        px.ask("/v1/chat/completions", "gpt-6.3-astra", "leak", headers={"Authorization": "Bearer client-secret", "x-api-key": "client-secret"})
        check("Antigravity's requests go to its own path", {r["path"] for r in gg.seen} == {"/v1beta/openai/chat/completions"})
        check("a client's credentials never reach a provider", all("client-secret" not in str(r["headers"]) for p in (c1, c2, cx, gg) for r in p.seen))

        print("failover")
        first = c1 if px.state()["by"]["claude-1"]["week"]["used"] <= px.state()["by"]["claude-2"]["week"]["used"] else c2
        other = c2 if first is c1 else c1
        first.script.append(("status", 429, {"retry-after": "2"}))
        s, h, b = px.ask("/v1/messages", "claude-opus-5-6", "f429")
        check("a 429 moves the request to the other Claude account", s == 200 and h["x-blood-pool"] == other.name and h["x-blood-tries"] == "2" and sha(b) == sent("f429"))
        check("the limited account is cooling", px.state()["by"][first.name]["cooldown"] > 0, f"{px.state()['by'][first.name]['cooldown']} s")
        cx.script.append(("status", 503, {}))
        s, h, b = px.ask("/v1/chat/completions", "gpt-6.3-astra", "f503")
        check("a 503 on codex changes the model along with the pool", s == 200 and h["x-blood-pool"] != "codex" and h["x-blood-model"] != "gpt-6.3-astra" and sha(b) == sent("f503"), f"{h.get('x-blood-pool')} ran {h.get('x-blood-model')}")
        px.admin("/admin/inject", {"pool": "codex", "kind": "reinstate"})

        print("policy")
        before = len(gg.seen)
        s, h, b = px.ask("/v1/chat/completions", "claude-opus-5-6", "bad", headers={"x-blood-only": "antigravity"})
        check("Claude on Antigravity is refused with 403", s == 403 and b"policy_violation" in b, json.loads(b)["error"]["message"])
        s, h, b = px.ask("/v1/chat/completions", "gpt-6.3-astra", "bad2", headers={"x-blood-only": "antigravity"})
        check("GPT on Antigravity is refused with 403", s == 403)
        s, h, b = px.ask("/v1/chat/completions", "claude-opus-5-6", "hint", headers={"x-blood-prefer": "antigravity", "x-blood-strict": "1"})
        check("a mere hint is overridden and reported", s == 200 and h["x-blood-pool"].startswith("claude") and "x-blood-refused-pin" in h)
        check("no refused request reached Antigravity", len(gg.seen) == before)
        s, *_ = px.ask("/v1/messages", "claude-opus-5-6", "origin", headers={"Origin": "https://example.com"})
        check("a web page can't spend quota", s == 403)
        s, _ = px.admin("/admin/inject", {"pool": "nope", "kind": "429"})
        s2, *_ = px.request("POST", "/admin/stop", "{}")
        check("admin refuses bad and unmarked requests", s == 400 and s2 == 403)

        print("lanes")
        with cf.ThreadPoolExecutor(32) as pool:
            low = [pool.submit(px.ask, "/v1/messages", "claude-haiku-5-5", f"u{i}", True, 20, 0.1, {"x-blood-lane": "unattended"}) for i in range(14)]
            time.sleep(0.9)
            held = px.state()
            busy = [held["by"][p]["leases"] for p in ("claude-1", "claude-2")]
            t0 = time.time()
            s, h, b = px.ask("/v1/messages", "claude-opus-5-6", "vip", chunks=2)
            took = time.time() - t0
            waiting = sum(a["lane"].endswith("Unattended") and a["phase"] == "waiting" for a in px.state()["active"])
            check("unattended work leaves two slots per account free", all(n <= 4 for n in busy) and sum(busy) >= 4, f"leases {busy}, {waiting} waiting")
            check("an interactive request goes straight past the queue", s == 200 and took < 0.8 and waiting > 0, f"{took * 1000:.0f} ms")
            check("the queue drains and every stream is whole", all(f.result()[0] == 200 and sha(f.result()[2]) == sent(f"u{i}") for i, f in enumerate(low)))

        print("live policy swap")
        with cf.ThreadPoolExecutor(64) as pool:
            jobs = []
            for i in range(8):
                jobs.append((f"s{i}", pool.submit(px.ask, "/v1/chat/completions", ["claude-opus-5-6", "gpt-6.3-astra", "gemini-4-neon"][i % 3], f"s{i}", True, 60, 0.05)))
            time.sleep(0.8)
            open_now = [a for a in px.state()["active"] if a["phase"] == "streaming"]
            s, bad = px.admin("/admin/reload", {"path": str(BUILD / "policy-leaky.dylib")})
            check("a policy that leaks to Antigravity is refused", s == 422 and px.state()["policy"] == 0, bad["error"]["message"])
            s, _ = px.admin("/admin/reload", {"path": str(BUILD / "blood-proxy")})
            check("a file that isn't a policy is refused", s == 422)
            s, done = px.admin("/admin/reload", {"path": str(BUILD / "policy-fast.dylib")})
            check("a good policy is vetted and adopted while streams are open", s == 200 and done["streams_open"] >= 8, f"{done.get('questions')} answers vetted in {done.get('vet_ms')} ms, {done.get('streams_open')} streams open")
            s, h, b = px.ask("/v1/messages", "claude-opus-5-6", "after", chunks=2)
            check("the next request runs under the new policy", s == 200 and h["x-blood-policy"] == str(done["policy"]))
            s, two = px.admin("/admin/reload", {"path": str(BUILD / "policy.dylib")})
            check("and can be swapped again", s == 200 and px.state()["policy"] == two["policy"] != done["policy"])
            results = [(tag, f.result()) for tag, f in jobs]
        whole = sum(r[0] == 200 and sha(r[2]) == sent(tag) for tag, r in results)
        total = sum(len(r[2]) for _, r in results)
        check("streams open across both swaps lost nothing", whole == 8 and len(open_now) == 8, f"{whole}/8 whole, {total} bytes")

        print("bad streams")
        for p in (c1, c2):
            p.script.append(("cut", 2))
        try:
            r = px.ask("/v1/messages", "claude-opus-5-6", "cut", chunks=6)
            cut_seen = False
        except (http.client.IncompleteRead, ConnectionError):
            cut_seen = True
        check("a stream the provider cuts is never dressed up as finished", cut_seen)
        for p in (c1, c2):
            p.script.clear()
        for p in ("claude-1", "claude-2"):
            px.admin("/admin/inject", {"pool": p, "kind": "reinstate"})
        s = socket.create_connection(("127.0.0.1", px.port))
        body = json.dumps({"model": "gemini-4-neon", "stream": True, "metadata": {"tag": "gone", "chunks": 200, "gap": 0.05}})
        s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
        s.recv(100)
        s.close()
        time.sleep(1.0)
        check("a client that leaves gives its lease back", px.state()["by"]["antigravity"]["leases"] == 0)

        print("many slow streams")
        px.admin("/admin/reload", {"path": str(BUILD / "policy-wide.dylib")})
        with cf.ThreadPoolExecutor(80) as pool:
            slow = {f"w{i}": pool.submit(px.ask, "/v1/chat/completions", ["claude-opus-5-6", "gpt-6.3-astra", "gemini-4-neon"][i % 3], f"w{i}", True, 30, 0.1) for i in range(80)}
            time.sleep(1.5)
            at_once = sum(a["phase"] == "streaming" for a in px.state()["active"])
            whole = sum(f.result()[0] == 200 and sha(f.result()[2]) == sent(t) for t, f in slow.items())
        check("80 slow streams run at the same moment, all whole", at_once == 80 and whole == 80, f"{at_once} at once, {whole} whole")

        print("load")
        t0 = time.time()
        with cf.ThreadPoolExecutor(48) as pool:
            jobs = {f"l{i}": pool.submit(px.ask, "/v1/chat/completions", ["claude-sonnet-5-6", "gpt-6.1-sol", "gemini-helium"][i % 3], f"l{i}", i % 4 != 0, 8, 0.0, {"x-blood-wait": "60"}) for i in range(240)}
            results = {t: f.result() for t, f in jobs.items()}
        wrong = [(t, r[0], r[1].get("x-blood-pool"), len(r[2]), sent(t) is not None) for t, r in results.items() if r[0] != 200 or sha(r[2]) != sent(t)]
        check("240 requests from 48 clients, all whole", not wrong, f"{240 - len(wrong)}/240 in {time.time() - t0:.1f} s {wrong[:3] or ''}")
        end = px.state()
        check("no lease leaked, no foreign model, no veto", all(p["leases"] == 0 and p["foreign"] == 0 for p in end["pools"]) and end["vetoes"] == 0)
        google = [r["model"] for r in gg.seen]
        check("Antigravity only ever saw Gemini models", google and all(m.startswith("gemini-") for m in google), f"{len(google)} requests")

        print("restart and recording")
        with cf.ThreadPoolExecutor(2) as pool:
            last = pool.submit(px.ask, "/v1/chat/completions", "gemini-4-neon", "drain", True, 30, 0.05)
            time.sleep(0.5)
            code = px.stop()
            r = last.result()
        check("SIGTERM lets an open stream finish", code == 0 and r[0] == 200 and sha(r[2]) == sent("drain"))
        px.start()
        px.ask("/v1/messages", "claude-opus-5-6", "again")
        px.admin("/admin/inject", {"pool": "claude-2", "kind": "suspend"})
        was = px.state()
        check("a restart carries on in the same recording", px.stop() == 0)
        px.start()
        now = px.state()
        check("a suspended account is still suspended after a restart", now["by"]["claude-2"]["health"] == "suspended")
        check("and what was spent stays spent", was["by"]["claude-1"]["week"]["used"] > 0 and all(now["by"][p]["week"]["used"] == was["by"][p]["week"]["used"] for p in now["by"]))
        shot = where / "cockpit.png"
        out = subprocess.run([str(BUILD / "cockpit"), "live", px.db, str(px.port), "--headless-render", str(shot), "--frames", "30"], capture_output=True, text=True, timeout=30)
        check("the cockpit draws the live proxy", out.returncode == 0 and shot.stat().st_size > 50_000, str(shot))
        px.stop()
    finally:
        if px.proc.poll() is None:
            px.proc.kill()

    db = sqlite3.connect(f"file:{px.db}?mode=ro", uri=True)  # the real SQLite, not Blood's
    check("SQLite itself finds the recording sound", db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    counts = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("ops", "flights", "events", "policies")}
    kinds = {k for (k,) in db.execute("SELECT DISTINCT kind FROM events")}
    check("it holds the 429, the outage, the refusals and the swaps", {"429", "outage", "forbidden", "policy adopted", "policy refused", "chunk", "cut", "client left"} <= kinds, str(counts))
    lost = db.execute("SELECT count(*) FROM flights f WHERE bytes <> (SELECT coalesce(sum(n), 0) FROM events e WHERE e.flight = f.id AND e.kind = 'chunk')").fetchone()[0]
    check("every flight's bytes match its chunks", lost == 0)
    db.close()

    print("replay")
    t0 = time.time()
    out = subprocess.run([str(BUILD / "blood-proxy"), "replay", px.db], capture_output=True, text=True)
    check("the recording replays with 0 diffs", out.returncode == 0 and " 0 diff(s)" in out.stdout, out.stdout.strip().splitlines()[-1])
    out = subprocess.run([str(BUILD / "blood-proxy"), "replay", px.db, "--policy", str(BUILD / "policy-tight.dylib")], capture_output=True, text=True)
    line = out.stdout.strip().splitlines()[-1]
    check("a stricter policy answers differently", out.returncode == 0 and " 0 diff(s)" not in line, line)
    bad = where / "tampered.db"
    shutil.copy(px.db, bad)
    shutil.copytree(px.db + ".policies", str(bad) + ".policies", dirs_exist_ok=True)
    w = sqlite3.connect(bad)
    w.execute("UPDATE ops SET digest = digest + 1 WHERE seq = (SELECT max(seq) / 2 FROM ops)")
    w.commit(); w.close()
    out = subprocess.run([str(BUILD / "blood-proxy"), "replay", str(bad)], capture_output=True, text=True)
    check("a tampered recording does not replay", out.returncode != 0 and "first differ" in out.stdout)

    print(f"\n{'PASS' if not FAILED else 'FAILED: ' + ', '.join(FAILED)}   recording: {px.db}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())

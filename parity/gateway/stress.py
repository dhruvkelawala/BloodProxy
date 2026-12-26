#!/usr/bin/env python3
"""Drives the built proxy hard in a pretend internet and checks what clients got, what providers saw and what
the process looked like from outside.

    parity/gateway/stress.py [SCENE...] [--soak SECONDS] [--fuzz N]

One proxy runs at a time, in the sandbox that lets nothing past 127.0.0.1. Exits 0 when every check holds.
"""
import argparse, concurrent.futures as cf, gzip, http.client, json, multiprocessing as mp, os, pathlib, random, re, select, shutil, signal, socket, statistics, struct, subprocess, sys, tempfile, threading, time, ssl, urllib.parse, urllib.request
from compression import zstd
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import judge, log_privacy, world as w
from internet import spoil, spoil_json, ODD, VALUES

ROOT = HERE.parent.parent
BIN = ROOT / "build/blood-cliproxy"
BAD = []


def check(ok, what, more=""):
    print(f"  {'ok  ' if ok else 'BAD '} {what}{'  (' + str(more) + ')' if more != '' else ''}", flush=True)
    if not ok: BAD.append(what)


class Rig:
    def __init__(self, server="", more="", logins=(("claude-a", "claude"), ("claude-b", "claude"), ("codex-a", "codex"), ("codex-b", "codex"), ("google-a", "antigravity")), cooling=True):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="stress-"))
        (self.dir / "auth").mkdir()
        self.world = world = object.__new__(w.World)
        world.dir, world.tokens, world.refresh, world.minted = self.dir, {}, {}, w.collections.Counter()
        world.certs()
        for a, p in logins: world.login(self.dir / "auth", a, p)
        self.net = subprocess.Popen([sys.executable, str(HERE / "internet.py"), str(self.dir)], stdout=subprocess.PIPE, text=True)
        self.net_port = int(self.net.stdout.readline())
        with socket.socket() as s: s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
        self.server, self.more, self.cooling = server, more, cooling
        self.config = self.dir / "config.yaml"
        self.write()
        self.start()
        # A new Google account has no models until Google has listed them, here as with Go. After that its file has them.
        t = time.time()
        while b"gemini-4-neon" not in self.get("/v1/models", judge.KEY)[1] and time.time() - t < 10: time.sleep(0.05)

    def text(self, keys="client-key", more=None):
        return f"""config-version: 8
server:
  host: 127.0.0.1
  port: {self.port}
  server-id: 6f1c1a52-3f7e-4a57-9d0e-0a3b8f1f2c11
{self.server}access:
  api-keys: [{keys}]
management:
  secret-key: admin-key
  disable-auto-update-panel: true
oauth:
  auth-dir: {self.dir}/auth
requests:
  proxy-url: "http://127.0.0.1:{self.net_port}"
routing:
  session-affinity: true
  cooldown:
    disable-cooling: {'false' if self.cooling else 'true'}
  retry:
    request-retry: 1
    max-retry-interval: 2
{self.more if more is None else more}"""

    def write(self, text=None):
        t = self.dir / "config.new"; t.write_text(self.text() if text is None else text); os.replace(t, self.config)

    def start(self):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "TMPDIR": str(self.dir), "SSL_CERT_FILE": str(self.dir / "ca.pem")}
        self.out = open(self.dir / "log", "ab")
        self.proc = subprocess.Popen(["sandbox-exec", "-f", str(judge.SANDBOX), str(BIN), "--config", str(self.config)], env=env, stdout=self.out, stderr=self.out, cwd=self.dir)
        t = time.time()
        while time.time() - t < 20:
            if self.proc.poll() is not None: raise RuntimeError(f"it stopped at once; see {self.dir}/log")
            try:
                if self.get("/healthz")[0] == 200: return time.time() - t
            except OSError: time.sleep(0.02)
        raise RuntimeError("it never answered")

    def alive(self): return self.proc.poll() is None
    def log(self): return (self.dir / "log").read_text(errors="replace")
    def counters(self):
        c = http.client.HTTPConnection("127.0.0.1", self.net_port); c.request("GET", "http://control/"); return json.loads(c.getresponse().read())

    def conn(self, timeout=60): return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
    def get(self, path, headers=None):
        c = self.conn(10)
        try: c.request("GET", path, headers=headers or {}); r = c.getresponse(); return r.status, r.read()
        finally: c.close()

    def open(self, kind, text, stream=True, headers=None, session=None, timeout=60, key="client-key"):
        """Sends a request and returns once its head is here."""
        c = self.conn(timeout)
        path, body, head = ask(kind, text, stream, session)
        head["authorization"] = "Bearer " + key
        c.request("POST", path, json.dumps(body), {**head, **(headers or {})})
        return c, c.getresponse()

    def ask(self, *a, **k):
        c = None
        try:
            c, r = self.open(*a, **k)
            return r.status, r.read(), True
        except http.client.IncompleteRead as e: return r.status, e.partial, False
        except (OSError, http.client.HTTPException) as e: return type(e).__name__, b"", False
        finally:
            if c: c.close()

    def size(self):
        """Resident memory in MB and open files, as `ps` and `lsof` see them."""
        pid = self.proc.pid
        rss = int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout or 0) / 1024
        files = subprocess.run(["lsof", "-n", "-P", "-p", str(pid)], capture_output=True, text=True).stdout.count("\n") - 1
        return round(rss, 1), files

    def live(self):
        """MB the program holds on the heap, as `heap` counts them: resident memory also has what the allocator keeps for later."""
        said = subprocess.run(["heap", "-s", str(self.proc.pid)], capture_output=True, text=True).stdout
        m = re.search(r"All zones: (\d+) nodes \((\d+) bytes\)", said)
        return round(int(m[2]) / 1e6, 1) if m else None

    def close(self):
        for p in (self.proc, self.net):
            if p.poll() is None: p.kill()
            p.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


def ask(kind, text, stream=True, session=None):
    s = session or judge.SESSION
    if kind == "claude": return "/v1/messages?beta=true", judge.message(text, s, stream=stream), judge.claude_code(s)
    if kind == "codex": return "/v1/responses", judge.response(text, s, stream=stream), judge.codex_cli(s)
    if kind == "gemini": return "/v1beta/models/gemini-4-neon:" + ("streamGenerateContent?alt=sse" if stream else "generateContent"), {"contents": [{"role": "user", "parts": [{"text": text}]}]}, dict(judge.KEY)
    return "/v1/chat/completions", {"model": {"chat-claude": "claude-opus-5-6", "chat-codex": "gpt-6.1-sol", "chat-gemini": "gemini-4-neon"}[kind], "stream": stream, "messages": [{"role": "user", "content": text}]}, dict(judge.KEY)


KINDS = ["claude", "codex", "gemini", "chat-claude", "chat-codex", "chat-gemini"]
END = {"claude": b"message_stop", "codex": b"response.completed", "gemini": b'"STOP"', "chat-claude": b"[DONE]", "chat-codex": b"[DONE]", "chat-gemini": b"[DONE]"}


def pieces(body):
    """The numbers of the pieces in a stream, in order, from the deltas alone."""
    body = b"\n\n".join(e for e in body.split(b"\n\n") if b"output_item.done" not in e and b"response.completed" not in e and b"output_text.done" not in e and b"content_part.done" not in e)
    return [int(n) for n in re.findall(rb"<(\d+)>|\\u003c(\d+)\\u003e", body) for n in n if n]


def whole(kind, body, n): return pieces(body) == list(range(n)) and END[kind] in body


def session(i): return f"00000000-0000-4000-8000-{i:012d}"

SCENES = {}
def scene(f): SCENES[f.__name__] = f; return f


@scene
def streams(a):
    """Many slow streams at once, with ordinary requests in between."""
    for count in (220, 400):
        rig = Rig()
        try:
            n, gap = 24, 0.25
            with cf.ThreadPoolExecutor(count) as pool:
                t = time.time()
                asked = []
                # Not all in one instant: macOS lets 128 connections wait at a door, the pretend provider's too.
                for i in range(count): asked.append(pool.submit(rig.ask, KINDS[i % 6], f"!slow:{n}:{gap}:200!", session=session(i))); time.sleep(0.004)
                time.sleep(3)
                size = rig.size()
                waits = []
                for _ in range(20):
                    s = time.time(); ok = rig.get("/healthz")[0] == 200; waits.append((time.time() - s) if ok else 99); time.sleep(0.02)
                got = [(KINDS[i % 6], f.result()) for i, f in enumerate(asked)]
                took = time.time() - t
            good = sum(r[0] == 200 and r[2] and whole(k, r[1], n) for k, r in got)
            for i, (k, r) in enumerate(got):
                if not (r[0] == 200 and r[2] and whole(k, r[1], n)): print("       ", i, k, r[0], r[2], len(pieces(r[1])), r[1][-200:])
            c = rig.counters()
            check(good == count, f"{count} slow streams at once arrive whole", f"{good} whole, {c['peak']} at the provider at the same moment, {took:.1f} s for a {n * gap:.0f} s stream, {size[0]} MB, {size[1]} files")
            if count <= 220: check(c["peak"] >= 200 and max(waits) < 1, "and other requests go on beside them", f"slowest of 20: {max(waits) * 1000:.0f} ms")
            else: check(max(waits) < n * gap * 2, "beyond the number of workers requests queue", f"slowest of 20: {max(waits) * 1000:.0f} ms")
            check(rig.alive(), "it is still up")
        finally: rig.close()


@scene
def rude(a):
    """Clients that are silent, slow or never read."""
    rig = Rig()
    try:
        held = []
        for i in range(1500):
            s = socket.create_connection(("127.0.0.1", rig.port)); held.append(s)
            s.sendall([b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuth", b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer client-key\r\nContent-Length: 1000\r\n\r\n{\"mod", b""][i % 3] or b"\r\n")
        # These ask for 40 MB each and never read a byte of it.
        for i in range(60):
            held.append(stuck(rig, i))
        time.sleep(2)
        def one(i): s = time.time(); r = rig.ask(KINDS[i % 6], "!slow:3:0:10!", session=session(i)); return time.time() - s, r[0] == 200 and whole(KINDS[i % 6], r[1], 3)
        with cf.ThreadPoolExecutor(16) as pool: got = list(pool.map(one, range(300)))
        check(all(ok for _, ok in got), "300 requests are answered beside 1500 half-sent ones and 60 clients that don't read", f"median {statistics.median(t for t, _ in got) * 1000:.0f} ms, slowest {max(t for t, _ in got) * 1000:.0f} ms")
        size = rig.size()
        check(size[0] < 600, "clients that don't read cost little memory", f"{size[0]} MB, {size[1]} files")
        # A head that never ends is given up after 10 s.
        time.sleep(10)
        s = held[0]; s.settimeout(3)
        try: closed = s.recv(10) == b""
        except TimeoutError: closed = False
        check(closed, "a head that never ends is given up")
        for s in held: s.close()
        time.sleep(2)
        c = rig.counters()
        check(c["open"] == 0, "and when they all leave, nothing goes on at the provider", c["open"])
        check(rig.alive(), "it is still up")
    finally: rig.close()


@scene
def nested(a):
    """Bodies nested deeper than a worker's stack could follow."""
    rig = Rig()
    try:
        lists, inside = lambda n: b"[" * n + b"]" * n, lambda k, n: b'{"%s":' % k * n + b"1" + b"}" * n
        claude = lambda c: b'{"model":"claude-opus-5-6","max_tokens":5,"messages":[{"role":"user","content":[{"type":"tool_result","tool_use_id":"a","content":' + c + b"}]}]}"
        ways = [("/v1/messages", claude), ("/v1/messages/count_tokens", claude), ("/v1/responses", lambda c: b'{"model":"gpt-6.1-sol","input":' + c + b"}"), ("/v1/chat/completions", lambda c: b'{"model":"gpt-6.1-sol","messages":[{"role":"user","content":' + c + b"}]}"),
                ("/v1beta/models/gemini-4-neon:generateContent", lambda c: b'{"contents":[{"role":"user","parts":[' + c + b"]}]}")]
        def post(path, body, **more):
            c = rig.conn(20)
            try: c.request("POST", path, body, {**w_key, **more}); r = c.getresponse(); r.read(); return r.status
            except (OSError, http.client.HTTPException) as e: return type(e).__name__
            finally: c.close()
        w_key = {"authorization": "Bearer client-key", "content-type": "application/json"}
        got = [post(path, body(shape(n))) for path, body in ways for n in (600, 7_000, 200_000) for shape in (lists, lambda n: inside(b"content", n), lambda n: inside(b"parts", n), lambda n: inside(b"x", n))]
        check(set(got) == {400}, f"{len(got)} bodies nested 600 to 200000 deep are refused", sorted(set(map(str, got))))
        check(post("/v1/messages", gzip.compress(claude(lists(7_000))), **{"content-encoding": "gzip"}) == 400, "and so is a packed one")
        check(post("/v1/messages", claude(lists(400))) == 200, "400 levels are served")
        check(rig.alive() and "trap" not in rig.log(), "it is still up")
    finally: rig.close()


def stuck(rig, i):
    """A client that asks for 40 MB and never reads a byte of it."""
    path, body, head = ask("claude", "!slow:200:0:200000!", True, session(i)); raw = json.dumps(body).encode()
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096); s.connect(("127.0.0.1", rig.port))
    s.sendall(f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(raw)}\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode() + b"\r\n" + raw)
    return s


@scene
def hostages(a):
    """More clients that don't read than there are workers."""
    rig = Rig()
    try:
        held = []
        for i in range(260): held.append(stuck(rig, i)); time.sleep(0.005)
        t = time.time(); r = rig.ask("codex", "!slow:3:0:1!", timeout=60); took = time.time() - t
        check(r[0] == 200 and took < 30, "others are served once the stuck ones have had their 20 s", f"{took:.1f} s")
        for i in range(60): held.append(stuck(rig, i))
        time.sleep(1); t = time.time(); rig.proc.send_signal(signal.SIGTERM); code, took = wait_exit(rig.proc, 20)
        check(code == 0 and took < 2, "and they don't hold up the end", f"exit {code}, {took:.1f} s")
        for s in held: s.close()
    finally: rig.close()


@scene
def leaving(a):
    """A client that leaves frees its upstream at once."""
    rig = Rig()
    try:
        slowest = 0
        for kind in KINDS:
            before = rig.counters()["left"]
            open_ = [rig.open(kind, "!slow:600:0.05:20!", session=session(i)) for i in range(10)]
            for c, r in open_: r.read1(10)
            t = time.time()
            for c, r in open_: r.close(); c.close()
            while rig.counters()["open"] and time.time() - t < 5: time.sleep(0.005)
            took = time.time() - t; slowest = max(slowest, took)
            check(rig.counters()["left"] - before == 10 and took < 1, f"10 {kind} clients leave mid-stream and the provider is let go", f"{took * 1000:.0f} ms, the provider writes every 50 ms")
        # One that leaves before the first byte of the answer.
        path, body, head = ask("claude", "!slow:600:0.05:20!")
        c = rig.conn(); c.request("POST", path, json.dumps(body), head); c.close(); time.sleep(1)
        check(rig.counters()["open"] == 0, "a client that leaves before the answer starts leaves nothing behind")
        check(rig.ask("claude", "!slow:3:0:1!")[0] == 200, "the accounts are still fine")
    finally: rig.close()


@scene
def packed(a):
    """Compressed streams and broken ones say the same as plain ones."""
    rig = Rig(cooling=False)
    try:
        bad = n = 0
        for kind in KINDS:
            for size in (0, 1, 100, 5000, 120_000, 400_000):
                for count in (1, 7, 40):
                    mark = f"!slow:{count}:0:{size}!"
                    r = rig.ask(kind, mark, headers={"accept-encoding": "zstd"}); n += 1
                    try: plain = zstd.decompress(r[1])
                    except zstd.ZstdError: plain = b""
                    bad += not whole(kind, plain, count)
        check(bad == 0, "zstd streams unpack to every piece in order", f"{n} streams up to 16 MB")
        c, r = rig.open("claude", "!slow:20:0.1:50!", headers={"accept-encoding": "zstd"})
        d, t, first = zstd.ZstdDecompressor(), time.time(), None
        while chunk := r.read1(65536):
            if d.decompress(chunk) and first is None: first = time.time() - t
        check(first is not None and first < 0.5, "and each piece can be read as soon as it's sent", f"the first after {first * 1000:.0f} ms of a 2 s stream")
        odd = []
        for kind in KINDS:
            for status in (204, 304, 503):
                path, body, head = ask(kind, f"!status:{status}!"); raw = json.dumps(body).encode()
                c = socket.create_connection(("127.0.0.1", rig.port)); c.settimeout(15); f = c.makefile("rb")
                c.sendall(f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(raw)}\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode() + b"\r\n" + raw)
                first = f.readline(); size = 0
                while (h := f.readline()).strip(): size = int(h.split(b":")[1]) if h.lower().startswith(b"content-length") else size
                f.read(size); c.sendall(b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n"); second = f.readline(); c.close()
                if b" 200 " not in second: odd.append((kind, status, first, second))
        check(not odd, "after an answer without a body, or a refusal, the connection still makes sense", odd[:2] or "")
        rig.close(); rig = Rig()
        cut = [(k, rig.ask(k, "!cut:5!", session=session(9))) for k in KINDS]
        check(all(not (END[k] in r[1] and r[2] and b"error" not in r[1]) for k, r in cut), "a stream the provider breaks off is never passed off as finished")
        check(rig.alive(), "it is still up")
    finally: rig.close()


@scene
def reload(a):
    """The config and the accounts change under load."""
    rig = Rig()
    try:
        began = time.time()
        stop, results, lock = threading.Event(), [], threading.Lock()
        def client(i):
            n = 0
            while not stop.is_set():
                n += 1; k = KINDS[(i + n) % 6]
                r = rig.ask(k, "!slow:6:0.05:100!", session=session(i))
                with lock: results.append(r[0] == 200 and r[2] and whole(k, r[1], 6) or (round(time.time() - began, 2), k, r[0], r[1][:200]))
        ts = [threading.Thread(target=client, args=(i,)) for i in range(40)]
        # A stream that is open the whole time.
        long = cf.ThreadPoolExecutor(1).submit(rig.ask, "claude", "!slow:300:0.1:50!", session=session(99))
        for t in ts: t.start()
        spare = (rig.dir / "auth/claude-b.json").read_text()
        for i in range(24):
            if i % 4 == 0: rig.write(rig.text(keys=f"client-key, key-{i}"))
            if i % 4 == 1: rig.write("server: [this is: not\n  a config")
            if i % 4 == 2: (rig.dir / "auth/claude-c.json").write_text(spare.replace("claude-b", "claude-c"))
            if i % 4 == 3: (rig.dir / "auth/claude-c.json").unlink()
            time.sleep(1.1)
            if i % 4 == 1: check(rig.get("/v1/models", {"authorization": f"Bearer key-{i - 1}"})[0] == 200, f"round {i // 4 + 1}: a new key works, and a broken config after it changes nothing") if i // 4 in (0, 5) else None
        old = rig.get("/v1/models", {"authorization": "Bearer key-0"})[0]
        stop.set()
        for t in ts: t.join()
        wrong = [r for r in results if r is not True]
        check(not wrong and len(results) > 200, "every request under it all came back whole", f"{len(results)} requests, {len(wrong)} wrong {wrong[:2] or ''}")
        r = long.result()
        check(r[0] == 200 and whole("claude", r[1], 300), "a stream that was open throughout lost nothing")
        check(old == 401, "a key that was taken out is refused")
        log = rig.log()
        check("the old one stays" in log, "the log says that the broken config was turned down", re.search(r"the changed config.*", log)[0][:120])
        check("config read again" in log and "accounts read again" in log, "and that the good ones were taken")
    finally: rig.close()


def wait_exit(p, s):
    t = time.time()
    try: return p.wait(s), time.time() - t
    except subprocess.TimeoutExpired: return "still running", s


@scene
def stopping(a):
    """SIGTERM with streams open, a second signal, SIGKILL and a port that is taken."""
    rig = Rig(server="  shutdown-timeout: 20\n")
    try:
        with cf.ThreadPoolExecutor(60) as pool:
            asked = [pool.submit(rig.ask, KINDS[i % 6], "!slow:30:0.1:100!", session=session(i)) for i in range(60)]
            time.sleep(1); idle = socket.create_connection(("127.0.0.1", rig.port)); time.sleep(0.3)
            rig.proc.send_signal(signal.SIGTERM); t = time.time(); time.sleep(0.5)
            try: refused = rig.get("/healthz") and False
            except OSError: refused = True
            idle.settimeout(1)
            check(idle.recv(1) == b"", "told to stop, it lets idle connections go")
            good = [whole(KINDS[i % 6], f.result()[1], 30) for i, f in enumerate(asked)]
        code, _ = wait_exit(rig.proc, 10)
        check(all(good), "told to stop with a grace time, 60 open streams finish", sum(good))
        check(refused, "and nobody new is let in")
        check(code == 0, "then it ends by itself", f"exit {code} after {time.time() - t:.1f} s")
        rig.start()
        c, r = rig.open("claude", "!slow:300:0.1:10!"); r.read1(10)
        rig.proc.send_signal(signal.SIGTERM); time.sleep(0.5); up = rig.alive(); rig.proc.send_signal(signal.SIGTERM)
        code, took = wait_exit(rig.proc, 5)
        check(up and took < 0.5, "a second signal ends it at once", f"exit {code}, {took * 1000:.0f} ms")
        rig.server = ""; rig.write(); rig.start()
        c, r = rig.open("claude", "!slow:300:0.1:10!"); r.read1(10)
        rig.proc.send_signal(signal.SIGINT); code, took = wait_exit(rig.proc, 5)
        check(code == 0 and took < 2, "without a grace time open streams are cut, as Go does", f"exit {code}, {took * 1000:.0f} ms")
        # Killed in the middle of everything.
        ok, slowest = 0, 0
        for i in range(8):
            rig.start()
            with cf.ThreadPoolExecutor(20) as pool:
                asked = [pool.submit(rig.ask, KINDS[j % 6], "!slow:20:0.05:50!", session=session(j)) for j in range(20)]
                time.sleep(random.random() * 0.8); rig.proc.kill(); rig.proc.wait()
                for f in asked: f.result()
            slowest = max(slowest, rig.start())
            files = list((rig.dir / "auth").glob("*.json"))
            tokens, answers = [bool(json.loads(f.read_text()).get("refresh_token")) for f in files], [rig.ask(k, "!slow:3:0:1!") for k in KINDS]
            fine = all(tokens) and len(files) == 5 and all(r[0] == 200 for r in answers); ok += fine
            if not fine: print("       ", tokens, [(r[0], r[1][:150]) for r in answers if r[0] != 200])
            rig.proc.kill(); rig.proc.wait()
        check(ok == 8, "killed under load it comes back with every account intact", f"{ok} of 8, up again within {slowest * 1000:.0f} ms")
        rig.start()
        two = subprocess.run([str(BIN), "--config", str(rig.config)], capture_output=True, text=True, timeout=10, cwd=rig.dir, env={"PATH": os.environ["PATH"], "HOME": str(rig.dir)})
        check(two.returncode == 1 and "is taken" in two.stderr and rig.get("/healthz")[0] == 200, "a second one refuses to start on the same port", two.stderr.strip())
    finally: rig.close()



@scene
def signing_in(a):
    """`login` for each provider, against the pretend ones."""
    rig = Rig()
    try:
        env = {"PATH": os.environ["PATH"], "HOME": str(rig.dir), "SSL_CERT_FILE": str(rig.dir / "ca.pem")}
        files = lambda: {f.name: f.read_text() for f in (rig.dir / "auth").glob("*.json")}
        # The running proxy renews what is due when it starts. Only what `login` changes counts here.
        last = None
        while last != (last := files()): time.sleep(2)
        for name in ("claude", "codex", "antigravity"):
            before = files()
            p = subprocess.Popen(["sandbox-exec", "-f", str(judge.SANDBOX), str(BIN), "login", name, "--config", str(rig.config), "--no-browser"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            said, url = "", ""
            while "Waiting for" not in said and (line := p.stdout.readline()): said += line; url = line.strip() if line.startswith("https://") else url
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)); back = q.get("redirect_uri", "")
            try: page = urllib.request.urlopen(back + "?" + urllib.parse.urlencode({"code": "the-code", "state": q.get("state", "")}), timeout=10).status
            except Exception as e: page = repr(e)
            said += p.communicate(timeout=30)[0]
            fresh = [f for f in (rig.dir / "auth").glob("*.json") if before.get(f.name) != f.read_text()]
            good = p.returncode == 0 and len(fresh) == 1 and json.loads(fresh[0].read_text()).get("type") == name and fresh[0].stat().st_mode & 0o777 == 0o600
            check(good and not re.search("again-|the-code", said), f"login {name} saves the account and shows no secret", f"page {page}, {said.strip().splitlines()[-1]}")
        time.sleep(1.5)
        check("accounts read again: 8" in rig.log(), "the running proxy takes them up by itself")
        fail = subprocess.run([str(BIN), "--config", str(rig.config), "status"], env=env, capture_output=True, text=True)
        check(fail.returncode == 0 and "8 account(s)" in fail.stdout and "again-" not in fail.stdout, "status lists them all without a secret")
    finally: rig.close()


@scene
def logs(a):
    """Logs in files that take turns, and one per failed request."""
    rig = Rig(more="observability:\n  logs:\n    logging-to-file: true\n    logs-max-total-size-mb: 25\n    error-logs-max-files: 3\n", cooling=False)
    try:
        where = rig.dir / "auth/logs"
        for i in range(3):
            f = where / f"main-2026-01-0{i + 1}T00-00-00.000.log"; f.write_bytes(b"x" * 9_000_000); os.utime(f, (1e9 + i, 1e9 + i))
        with open(where / "main.log", "ab") as f: f.write(b"y" * (10_485_700 - f.tell()) + b"\n")
        for _ in range(3): rig.get("/v1/models", judge.KEY)
        time.sleep(0.5)  # a line is written after its answer
        old = sorted(f.name for f in where.glob("main-*"))
        check((where / "main.log").stat().st_size < 10_000 and len(old) == 2 and "2026-01-03" in old[0], "at 10 MB a new file starts and the oldest go", old)
        for i in range(6): rig.ask("claude", "!status:400! my secret words"); time.sleep(0.1)
        failed = list(where.glob("error-*"))
        check(len(failed) == 3, "failed requests are written down, the newest three", failed[0].name if failed else "")
        files = [where / "main.log", *failed]
        leak = log_privacy.leak(files, {"request body": "my secret words", "client key": "client-key", "provider credential": "access-"})
        check(not leak, "without bodies or keys", leak or "")
        if leak: return
        text = "".join(f.read_text() for f in files)
        line = [l for l in text.splitlines() if "model=claude" in l][0]
        check(all(x in line for x in ("400", "127.0.0.1", "POST", "/v1/messages", "model=claude-opus-5-6", "account=claude-")), "a line has time, status, duration, client, method, path, model and account", line)
    finally: rig.close()


@scene
def two(a):
    """A provider that speaks HTTP/2."""
    w.HOSTS.append("localhost")
    rig = Rig()
    node = subprocess.Popen(["node", str(HERE / "h2.mjs"), str(rig.dir)], stdout=subprocess.PIPE, text=True)
    try:
        port = int(node.stdout.readline())
        for f in (rig.dir / "auth").glob("claude-*.json"): d = json.loads(f.read_text()); d["base_url"] = f"https://localhost:{port}"; d["proxy_url"] = "direct"; f.write_text(json.dumps(d))
        time.sleep(1.5)
        tls = ssl.create_default_context(cafile=rig.dir / "ca.pem")
        tls.verify_flags &= ~ssl.VERIFY_X509_STRICT  # this counter is read by Python, which wants more of a certificate
        count = lambda: json.loads(urllib.request.urlopen(f"https://localhost:{port}/count", context=tls).read())
        good = sum(whole("claude", rig.ask("claude", f"!slow:{1 + i % 9}:0:{i * 300}!", session=session(i % 5))[1], 1 + i % 9) for i in range(60))
        c = count()
        check(good == 60 and c["seen"].get("2.0") == 60, "60 streams over HTTP/2 arrive whole", c)
        check(c["sessions"] <= 4, "one after another they share a connection", f"{c['sessions']} connections")
        with cf.ThreadPoolExecutor(50) as pool: good = sum(whole("claude", f[1], 20) for f in pool.map(lambda i: rig.ask("claude", "!slow:20:0.05:500!", session=session(i)), range(50)))
        check(good == 50, "50 at once too", count())
        open_ = [rig.open("claude", "!slow:600:0.05:20!", session=session(i)) for i in range(10)]
        for c, r in open_: r.read1(10)
        for c, r in open_: r.close(); c.close()
        time.sleep(0.6); check(count()["open"] <= 1, "and clients that leave free their streams", count())
    finally: node.kill(); node.wait(); rig.close()


# ---- the fuzz
PATHS = ["/", "/healthz", "/v1/messages", "/v1/messages?beta=true", "/v1/messages/count_tokens", "/v1/responses", "/v1/responses/compact", "/v1/chat/completions", "/v1/completions", "/v1/models", "/v1/models/gpt-6.1-sol", "/v1beta/models", "/v1beta/models/gemini-4-neon:generateContent",
         "/v1beta/models/gemini-4-neon:streamGenerateContent?alt=sse", "/v1beta/models/gemini-4-neon:countTokens", "/backend-api/codex/responses", "/v1/images/generations", "/management.html", "/v0/management/config", "/v0/management/config.yaml", "/v0/management/auth-files", "/v0/management/usage", "/v0/management/logs", "/v0/management/api-keys", "/x", "/v1/", "//v1/messages", "/v1/messages/"]
METHODS = ["GET", "POST", "POST", "POST", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS", "FOO"]


def random_request(r):
    """One request as bytes: well formed, spoiled as a document, or spoiled as bytes."""
    kind = r.choice(KINDS)
    path, body, head = ask(kind, r.choice(["hello", f"!fuzz:{r.randrange(1 << 30)}!", f"!fuzz:{r.randrange(1 << 30)}!", f"!cut:{r.randint(0, 3)}!", f"!status:{r.choice([400, 401, 403, 404, 413, 429, 500, 503, 529])}!", "\ud83d\ude00".encode("utf-16", "surrogatepass").decode("utf-16") + "é"]), r.random() < .7, session(r.randrange(300)))
    method = "POST"
    if r.random() < .3: body = spoil_json(r, body)
    if r.random() < .15: body = spoil_json(r, spoil_json(r, body)) if isinstance(body, dict) else body
    if r.random() < .2: path = r.choice(PATHS)
    if r.random() < .1: method = r.choice(METHODS)
    if "/v0/management" in path: head["x-management-key"] = "admin-key"; method = "GET" if r.random() < .8 else method
    raw = json.dumps(body, ensure_ascii=r.random() < .5).encode("utf-8", "surrogatepass")
    if r.random() < .15: raw = spoil(r, raw)
    if r.random() < .05: head["content-encoding"] = r.choice(["gzip", "zstd", "br", "deflate", "gzip, gzip, zstd"])
    if r.random() < .1: head["accept-encoding"] = r.choice(["zstd", "gzip", "zstd;q=0, *", "*;q=x", ";;,,"])
    if r.random() < .1: head[r.choice(list(head))] = r.choice(["", "x" * 9000, "\"", "Bearer", "{", "-1", "é"])
    if r.random() < .05: head["authorization"] = "Bearer wrong"
    lines = [f"{method} {path} HTTP/1.1", "host: x"] + [f"{k}: {v}" for k, v in head.items()]
    if r.random() < .15:
        size = max(1, len(raw) // r.randint(1, 5)); raw = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in [raw[i:i + size] for i in range(0, len(raw), size)]) + b"0\r\n\r\n"
        lines.append("transfer-encoding: chunked")
    else: lines.append(f"content-length: {len(raw)}")
    out = "\r\n".join(lines).encode("utf-8", "surrogatepass") + b"\r\n\r\n" + raw
    if r.random() < .1:
        cut = out.index(b"\r\n\r\n") + 4
        out = spoil(r, out[:cut]) + out[cut:]
        return out, False
    if r.random() < .03: return out[:r.randrange(len(out))], False
    return out, method != "HEAD"


def read_answer(s):
    """Reads one answer. The status, and whether it ended the way it said it would."""
    f = s.makefile("rb")
    line = f.readline(65536)
    if not line: return 0, False
    status = int(line.split()[1]); length, chunked, close = None, False, False
    while (h := f.readline(65536)).strip():
        k, _, v = h.partition(b":"); k = k.lower(); v = v.strip().lower()
        if k == b"content-length": length = int(v)
        elif k == b"transfer-encoding": chunked = True
        elif k == b"connection": close = v == b"close"
    if chunked:
        while True:
            size = f.readline()
            if not size: return status, False
            n = int(size, 16); f.read(n); f.readline()
            if n == 0: return status, not close
    if status in (204, 304): return status, not close
    if length: f.read(length)
    elif length is None: f.read(); return status, False
    return status, not close


def fuzzer(port, seed, count, back):
    r, seen, silent, slow = random.Random(seed), {}, 0, []
    s = None
    for i in range(count):
        out, sound = random_request(r)
        t = time.time()
        try:
            if s is None: s = socket.create_connection(("127.0.0.1", port), timeout=30)
            s.sendall(out)
            if not sound: s.shutdown(socket.SHUT_WR)
            status, keep = read_answer(s)
        except (ConnectionError, ValueError, IndexError, OSError) as e: status, keep = type(e).__name__, False
        if time.time() - t > 10:
            slow.append((seed, i, round(time.time() - t, 1), status, out[:120])); (ROOT / f"build/gateway/slow-{seed}-{i}.bin").write_bytes(out)
        if sound and (status == 0 or not isinstance(status, int)):
            silent += 1; (ROOT / f"build/gateway/silent-{seed}-{i}.bin").write_bytes(out)
        seen[status] = seen.get(status, 0) + 1
        if not keep or not sound:
            if s: s.close()
            s = None
        if status == "ConnectionRefusedError": back.put(("gone", seed, i, out[:4000])); return
    back.put(("done", seen, silent, slow))


@scene
def fuzz(a):
    """Spoiled requests and spoiled answers."""
    rig = Rig(cooling=False, more="observability:\n  logs:\n    error-logs-max-files: 10\n")
    try:
        workers, back = 24, mp.Queue()
        before = rig.size()
        t = time.time()
        ps = [mp.Process(target=fuzzer, args=(rig.port, a.seed * 100 + i, a.fuzz // workers, back)) for i in range(workers)]
        for p in ps: p.start()
        # A spoiled answer can put an account out of use, so every second the owner signs in again.
        over = threading.Event()
        def sign_in():
            while not over.wait(1):
                for f in (rig.dir / "auth").glob("*.json"):
                    try: d = json.loads(f.read_text())
                    except (OSError, ValueError): continue
                    d["access_token"] = f"access-{f.stem}-{time.time_ns()}"; d["disabled"] = False; d["expired"] = "2036-01-01T00:00:00Z"
                    t = f.with_suffix(".new"); t.write_text(json.dumps(d)); os.replace(t, f)
        threading.Thread(target=sign_in, daemon=True).start()
        seen, silent, slow, gone, n = {}, 0, [], [], 0
        for _ in ps:
            got = back.get()
            if got[0] == "gone": gone.append(got[1:]); continue
            for k, v in got[1].items(): seen[k] = seen.get(k, 0) + v
            silent += got[2]; slow += got[3]
        for p in ps: p.join()
        time.sleep(1.5); over.set()
        took, c = time.time() - t, rig.counters()
        n = sum(seen.values())
        print("       answers:", dict(sorted(seen.items(), key=lambda x: -x[1])))
        if gone: print("       went down near:", gone[:3])
        if slow: print("       slowest:", slow[:3])
        check(rig.alive() and not gone, f"{n} spoiled requests don't bring it down", f"{c['requests']} reached a provider, {took:.0f} s" if rig.alive() else f"exit {rig.proc.poll()}: {rig.log()[-1500:]}")
        check(c["requests"] > n / 4, "enough of them get as far as a spoiled answer", c["requests"])
        check(silent == 0, "every whole request gets an answer", silent)
        check(not slow, "none takes longer than 10 s", len(slow))
        check(c["foreign"] == 0, "Google never saw another maker's model", c.get("foreign_name", ""))
        if rig.alive():
            time.sleep(3); after = rig.size()
            check(after[1] < before[1] + 60, "no files are left open", f"{before} -> {after} (MB, files)")
            check(all(rig.ask(k, "!slow:3:0:1!", session=session(1))[0] == 200 for k in KINDS), "and it answers as before")
            log = rig.log()
            check(not re.search(r"access-|refresh-|again-|client-key|admin-key", log), "no token or key is in the log", f"{len(log.splitlines())} lines")
    finally:
        if BAD: shutil.copy(rig.dir / "log", ROOT / "build/gateway/fuzz.log")
        rig.close()


def quick(port, me, count):
    """As many good requests as one connection takes, one after another."""
    c = None
    for i in range(count):
        path, body, head = ask(KINDS[(me + i) % 6], f"!slow:{4 + i % 5}:0:{(i * 37) % 900}!", session=session((me * 7 + i) % 200)); raw = json.dumps(body).encode()
        if c is None: c = socket.create_connection(("127.0.0.1", port))
        c.sendall(f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(raw)}\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode() + b"\r\n" + raw)
        if not read_answer(c)[1]: c.close(); c = None


@scene
def soak(a):
    """50 requests a second for minutes; memory and open files must stay level."""
    rig = Rig()
    try:
        # Every worker keeps some memory from its first turns on, so all of them get theirs before the measuring starts.
        ps = [mp.Process(target=quick, args=(rig.port, i, 6250)) for i in range(16)]
        for p in ps: p.start()
        for p in ps: p.join()
        print("       after 100000 requests to warm up:", rig.size(), "(MB, files)", flush=True)
        counts, lock, sizes, times, held = {}, threading.Lock(), [], [], []
        def one(i):
            k = KINDS[i % 6]; t = time.time()
            r = rig.ask(k, f"!slow:{4 + i % 5}:0.05:{(i * 37) % 900}!", stream=True, session=session(i % 200), headers={"accept-encoding": "zstd"} if i % 11 == 0 else None)
            ok = r[0] == 200 and r[2] and whole(k, zstd.decompress(r[1]) if i % 11 == 0 else r[1], 4 + i % 5)
            with lock: counts[ok] = counts.get(ok, 0) + 1; times.append(time.time() - t)
        with cf.ThreadPoolExecutor(100) as pool:
            t0, i, mark = time.time(), 0, 0
            while time.time() - t0 < a.soak:
                due = t0 + i / 50
                if due > time.time(): time.sleep(due - time.time())
                pool.submit(one, i); i += 1
                if time.time() - t0 >= mark:
                    sizes.append((round(time.time() - t0), *rig.size())); mark += 10
                    if mark % 60 == 0: threading.Thread(target=lambda: held.append(rig.live())).start()
        time.sleep(2); last = rig.size()
        mid = sizes
        print("       seconds, MB, files:", *sizes[::max(3, len(sizes) // 20)], ("end", *last))
        print("       live heap in MB, once a minute:", held)
        half = len(mid) // 2
        first, second = statistics.mean(s[1] for s in mid[:half]), statistics.mean(s[1] for s in mid[half:])
        check(counts.get(False, 0) == 0, f"{i} requests in {a.soak} s all came back whole", counts)
        check(second < first * 1.05 + 1, "memory stays level", f"mean {first:.1f} MB in the first half, {second:.1f} MB in the second")
        check(max(s[2] for s in mid[half:]) <= max(s[2] for s in mid[:half]) + 5, "open files stay level", f"{min(s[2] for s in mid)} to {max(s[2] for s in mid)}, {last[1]} afterwards")
    finally: rig.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("scenes", nargs="*"); p.add_argument("--soak", type=int, default=300); p.add_argument("--fuzz", type=int, default=200_000); p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    for name in a.scenes or SCENES:
        print(name, "-", SCENES[name].__doc__.strip(), flush=True); t = time.time()
        try: SCENES[name](a)
        except Exception as e:
            import traceback; traceback.print_exc(); BAD.append(f"{name}: {type(e).__name__}")
        print(f"       {time.time() - t:.0f} s", flush=True)
    print("PASS" if not BAD else f"FAIL {BAD}")
    sys.exit(bool(BAD))

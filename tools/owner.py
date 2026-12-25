#!/usr/bin/env python3
"""Runs the proxy as its owner does and checks what it makes of the config file: at the start, on reload and
from the dashboard. It needs only the binary. Everything is on 127.0.0.1 in folders of its own, and no
provider is asked anything.
"""
import concurrent.futures, contextlib, gzip, http.client, json, os, pathlib, signal, socket, subprocess, sys, tempfile, threading, time

BIN = pathlib.Path(__file__).resolve().parent.parent / "build/blood-cliproxy"
HANDS_OFF = (8317, 8318, 18317)
ADMIN = {"authorization": "Bearer admin-key", "content-type": "application/json"}
bad = []


def check(name, ok, what=""):
    print(("ok    " if ok else "WRONG ") + name + ("" if ok else f"  {what}"))
    if not ok: bad.append(name)


def until(f, secs=6):
    end = time.time() + secs
    while time.time() < end:
        if f(): return True
        time.sleep(0.05)
    return bool(f())


class Proxy:
    def __init__(self, dir, more="", secret="management: {secret-key: admin-key, disable-control-panel: true}\n", keys="[client-key]", link=False, encoding="utf-8", mode=None, mask=0o22):
        self.dir, self.mask = dir, mask
        while True:
            with socket.socket() as s: s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
            if self.port not in HANDS_OFF: break
        self.config = self.file = dir / "config.yaml"
        self.text = f"config-version: 8\nserver: {{host: 127.0.0.1, port: {self.port}}}\naccess: {{api-keys: {keys}}}\n{secret}oauth: {{auth-dir: '{dir}/auth'}}\n{more}# café\n"
        if link: self.file = dir / "real.yaml"; self.config.symlink_to(self.file)
        self.file.write_bytes((self.text if encoding == "utf-8" else "\ufeff" + self.text).encode(encoding))
        if mode: self.file.chmod(mode)

    def run(self, *args): return subprocess.run([BIN, "--config", self.config, *args], cwd=self.dir, env=self.env(), capture_output=True, text=True, timeout=20)
    def env(self): return {"HOME": str(self.dir), "PATH": os.environ["PATH"], "TMPDIR": str(self.dir)}

    def start(self, wait=True):
        self.out = open(self.dir / "out", "ab")
        self.proc = subprocess.Popen([BIN, "--config", self.config], cwd=self.dir, env=self.env(), stdout=self.out, stderr=self.out, umask=self.mask)
        if wait: until(lambda: self.proc.poll() is not None or self.call("GET", "/healthz")[0] == 200, 15)
        return self

    def call(self, method, path, body=None, headers=ADMIN):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body if isinstance(body, (bytes, type(None))) else json.dumps(body), headers)
            r = c.getresponse()
            return r.status, r.read()
        except (OSError, http.client.HTTPException) as e: return type(e).__name__, b""
        finally: c.close()

    def get(self, path): return json.loads(self.call("GET", "/v8/management/config/" + path)[1] or b"null")
    def put(self, path, value): return self.call("PUT", "/v8/management/config/" + path, value)[0]
    def log(self): return (self.dir / "out").read_text(errors="replace")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try: self.proc.wait(15)
            except subprocess.TimeoutExpired: self.proc.kill(); self.proc.wait()
        self.out.close()


@contextlib.contextmanager
def proxy(start=True, **how):
    with tempfile.TemporaryDirectory(prefix="owner-") as d:
        p = Proxy(pathlib.Path(d), **how)
        try: yield p.start() if start else p
        finally:
            if hasattr(p, "proc"): p.stop()


def encodings():
    for enc in ("utf-16-le", "utf-16-be"):
        with proxy(encoding=enc, more="routing: {retry: {request-retry: 3}}\n") as p:
            now = p.file.read_bytes()
            check(f"a {enc} config survives the first start", p.proc.poll() is None and now[:2] == "\ufeff".encode(enc) and "server-id" in now.decode(enc) and "# café" in now.decode(enc) and p.run("--check").returncode == 0)


def edited_while_starting():
    # bcrypt takes a while, and that's when the edits come.
    with proxy(start=False) as p:
        p.start(wait=False)
        n, end = 0, time.time() + 0.6
        while time.time() < end:
            n += 1
            with p.file.open("a") as f: f.write(f"# note {n}\n")
            time.sleep(0.02)
        until(lambda: p.call("GET", "/healthz")[0] == 200 and "server-id" in p.file.read_text())
        text = p.file.read_text()
        check(f"{n} edits made while it starts are all kept", n > 0 and all(f"# note {i}\n" in text for i in range(1, n + 1)) and "server-id" in text and p.proc.poll() is None, text[-300:])


def read_only():
    with proxy(mode=0o444) as p:
        ids = {json.loads(p.call("GET", "/v8/management/server/server-id")[1])["server-id"] for _ in range(2)}
        check("a read-only config is left as it is", p.file.read_text() == p.text and p.file.stat().st_mode & 0o777 == 0o444 and p.proc.poll() is None)
        check("and the proxy has one id all the same", len(ids) == 1 and len(ids.pop()) == 36)


def links():
    with proxy(link=True, more="routing: {retry: {request-retry: 1}}\n") as p:
        at = "routing/retry/request-retry"
        p.file.write_text(p.file.read_text().replace("request-retry: 1", "request-retry: 2"))
        check("an edit of what the config links to is taken up", until(lambda: "config read again" in p.log()) and p.get(at) == 2)
        old, new, n = p.file.read_text(), p.dir / "new.yaml", p.log().count("config read again")
        new.write_text(old.replace("request-retry: 2", "request-retry: 3"))
        (p.dir / "next").symlink_to(new); (p.dir / "next").replace(p.config)
        check("and so is a link that leads elsewhere", until(lambda: p.log().count("config read again") > n) and p.get(at) == 3)
        check("the dashboard writes to the file the proxy reads", p.put(at, 4) == 200 and "request-retry: 4" in new.read_text() and p.file.read_text() == old and p.config.is_symlink())


def saved_and_put_back():
    with proxy(more="observability: {logs: {logging-to-file: false}}\n") as p:
        first = p.file.read_bytes()
        check("logging to a file starts when it's switched on", p.put("observability/logs/logging-to-file", True) == 200 and p.call("GET", "/nowhere")[0] == 404 and until(lambda: list(p.dir.rglob("main.log"))))
        p.file.write_bytes(first)
        check("a setting saved and put back at once is back", until(lambda: "config read again" in p.log()))
        p.call("GET", "/after")
        check("and logging goes back to the terminal", until(lambda: '"/after"' in p.log()))
        logs = list(p.dir.rglob("main.log"))
        check("logs and accounts are the owner's alone", all(f.stat().st_mode & 0o777 == 0o600 and f.parent.stat().st_mode & 0o777 == 0o700 for f in logs) and (p.dir / "auth").stat().st_mode & 0o777 == 0o700, [oct(f.stat().st_mode) for f in logs])


def unusable():
    with proxy() as p:
        before = p.file.read_text()
        for path, value in [("server/port", 0), ("server/port", 65536), ("server/host", "example.com"), ("server/tls/enable", True), ("access/api-keys", ["", " "])]:
            check(f"the dashboard won't save {path} = {value}, which the proxy couldn't start with", p.put(path, value) == 422 and p.file.read_text() == before)
        check("the config still starts", p.run("--check").returncode == 0)
    with proxy(start=False, keys="['', ' ']") as p:
        r = p.run("--check"); check("a list of blank keys is refused at the start", r.returncode == 1 and "blank" in r.stderr, r)


def no_keys():
    with proxy(keys="[]") as p:
        said = lambda: p.log().count("ANYONE WHO CAN REACH THIS PROXY")
        check("without keys it runs, as Go does, and says so loudly", p.call("GET", "/v1/models", headers={})[0] == 200 and said() == 1)
        p.file.write_text(p.file.read_text() + "# touched\n")
        check("and again whenever the config is read", until(lambda: said() == 2))


SCENES = [encodings, edited_while_starting, read_only, links, saved_and_put_back, unusable, no_keys]

if __name__ == "__main__":
    wanted = [f for f in SCENES if len(sys.argv) < 2 or f.__name__ in sys.argv[1:]]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for f in [pool.submit(s) for s in wanted]: f.result()
    print(f"{len(bad)} wrong" if bad else "all as it should be")
    sys.exit(bool(bad))

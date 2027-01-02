#!/usr/bin/env python3
"""Runs the proxy as its owner does and checks what it makes of the config file: at the start, on reload and
from the dashboard. It needs only the binary. Everything is on 127.0.0.1 in folders of its own, and no
provider is asked anything.
"""
import concurrent.futures, contextlib, gzip, http.client, http.server, json, os, pathlib, platform, re, signal, socket, subprocess, sys, tempfile, threading, time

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
    def __init__(self, dir, more="", secret="management: {secret-key: admin-key, disable-control-panel: true}\n", keys="[client-key]", link=False, encoding="utf-8", mode=None, mask=0o22, env={}):
        self.dir, self.mask, self.more_env = dir, mask, env
        while True:
            with socket.socket() as s: s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
            if self.port not in HANDS_OFF: break
        self.config = self.file = dir / "config.yaml"
        self.text = f"config-version: 8\nserver: {{host: 127.0.0.1, port: {self.port}}}\naccess: {{api-keys: {keys}}}\n{secret}oauth: {{auth-dir: '{dir}/auth'}}\n{more}# café\n"
        if link: self.file = dir / "real.yaml"; self.config.symlink_to(self.file)
        self.file.write_bytes((self.text if encoding == "utf-8" else "\ufeff" + self.text).encode(encoding))
        if mode: self.file.chmod(mode)

    def run(self, *args): return subprocess.run([BIN, "--local-model", "--config", self.config, *args], cwd=self.dir, env=self.env(), capture_output=True, text=True, timeout=20)
    def env(self): return {"HOME": str(self.dir), "PATH": os.environ["PATH"], "TMPDIR": str(self.dir), **self.more_env}

    def start(self, wait=True):
        self.out = open(self.dir / "out", "ab")
        self.proc = subprocess.Popen([BIN, "--local-model", "--config", self.config], cwd=self.dir, env=self.env(), stdout=self.out, stderr=self.out, umask=self.mask)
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
    def began(self):
        """How many workers it has, and its libcurl. It says so in its log, perhaps a moment after it first answers."""
        line = lambda: re.search(r"(\d+) workers, (libcurl/.*)\n", self.log())
        if not until(line): raise RuntimeError(f"the proxy never said that it started: {self.log()[:300]}")
        return int(line()[1]), line()[2]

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


def edited_while_saving():
    """The owner writes to the file at any moment, also in the one in which the dashboard's change takes its place."""
    with proxy(more="routing: {retry: {request-retry: 3}}\n" + "# a long config takes longer to write\n" * 8000) as p:
        end, notes, saved, untrue = time.time() + 8, [], 0, 0
        def by_hand():
            while time.time() < end:
                notes.append(f"# note {len(notes)}\n")
                with p.file.open("a") as f: f.write(notes[-1])
                # Now and then there's time for a save to go through, however slow the machine.
                time.sleep(0.02 + 0.013 * (len(notes) % 8) + (1.2 if len(notes) % 25 == 0 else 0))
        t = threading.Thread(target=by_hand); t.start()
        while time.time() < end:
            want = 1 + saved % 9
            if p.put("routing/retry/request-retry", want) == 200: saved += 1; untrue += f"request-retry: {want}" not in p.file.read_text()
        t.join()
        # Two edits around the very moment of a swap can't be put together: then one is in a file beside it.
        kept = sorted(p.dir.glob("*.edited-*")); text = "".join(f.read_text() for f in (p.file, *kept)); lost = [n for n in notes if n not in text]
        check("an edit by hand while the dashboard saves is never lost", len(notes) > 20 and not lost, f"{len(lost)} of {len(notes)}")
        check("and what the dashboard was told is saved is there", saved > 0 and not untrue, f"{untrue} of {saved}")
        check("with nothing else left beside the file", not list(p.dir.glob("*.swap")) and len(kept) < 3)


def read_only():
    with proxy(mode=0o444) as p:
        ids = {json.loads(p.call("GET", "/v8/management/server/server-id")[1])["server-id"] for _ in range(2)}
        check("a read-only config is left as it is", p.file.read_text() == p.text and p.file.stat().st_mode & 0o777 == 0o444 and p.proc.poll() is None)
        check("and the proxy has one id all the same", len(ids) == 1 and len(ids.pop()) == 36)


def many_at_once():
    """Each worker is busy with one answer until it ends, so a proxy with a few of them makes everybody wait.
    A system that gives a program one thread per processor, as Linux does, mustn't decide how many there are."""
    with proxy() as p:
        n, _ = p.began()
        check("there are workers enough for a hundred streams, however few processors there are", n >= 100, n)


def which_curl():
    """A Mac's own libcurl is the slower one, so Homebrew's goes first. Whatever is wrong with that, the proxy starts all the same."""
    if sys.platform != "darwin": return
    def named(**env):
        with proxy(env=env) as p: return p.began()[1]
    system = named(BLOOD_PROXY_CURL="")
    check("the Mac's own libcurl can be asked for", "LibreSSL" in system, system)
    # Whether Homebrew's is there and fit is this Mac's affair, so the default only has to do what naming its place does.
    brew = f"/{'opt/homebrew' if platform.machine() == 'arm64' else 'usr/local'}/opt/curl/lib/libcurl.4.dylib"
    check("Homebrew's libcurl is the one tried by itself", (got := named()) == (want := named(BLOOD_PROXY_CURL=brew)), (got, want))
    check("without it, it's the Mac's own", named(BLOOD_PROXY_CURL="/nowhere/libcurl.4.dylib") == system)
    check("a library that isn't libcurl is left alone", named(BLOOD_PROXY_CURL="/usr/lib/libz.1.dylib") == system)
    with tempfile.TemporaryDirectory() as d:
        for what, version, features in (("is newer and can do all of it", "0x7f0000", "~0"), ("is older than the Mac's", "0x070000", "~0"), ("can't do HTTP/2", "0x7f0000", "CURL_VERSION_SSL"), ("can't do TLS", "0x7f0000", "CURL_VERSION_HTTP2")):
            calls = "easy_cleanup easy_getinfo easy_init easy_pause easy_setopt easy_upkeep multi_add_handle multi_cleanup multi_fdset multi_info_read multi_init multi_perform multi_remove_handle multi_timeout slist_append slist_free_all".split()
            c = pathlib.Path(d, "fake.c"); c.write_text("#include <curl/curl.h>\n#include <stdlib.h>\n" + "".join(f"#undef curl_{n}\nvoid fake_{n}(void) __asm__(\"_curl_{n}\"); void fake_{n}(void) {{ abort(); }}\n" for n in calls)
                + 'CURLcode curl_global_init(long f) { (void)f; return CURLE_OK; }\nchar *curl_version(void) { return "libcurl/127.0.0 Pretend"; }\n'
                + f"curl_version_info_data *curl_version_info(CURLversion v) {{ static curl_version_info_data d = {{ .version_num = {version}, .features = (int)({features}) }}; (void)v; return &d; }}\n")
            subprocess.run(["clang", "-dynamiclib", "-o", c.with_suffix(".dylib"), c], check=True)
            fit, got = "newer" in what, named(BLOOD_PROXY_CURL=str(c.with_suffix(".dylib")))
            check(f"a libcurl that {what} is {'used' if fit else 'left alone'}", got == ("libcurl/127.0.0 Pretend" if fit else system), got)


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


def broken_and_edited():
    """A config the proxy can't use isn't in force, so a key taken away there would go on working."""
    with proxy() as p:
        p.file.write_text(p.file.read_text().replace(f"port: {p.port}", "port: 0"))
        until(lambda: "the old one stays" in p.log())
        broken = p.file.read_text()
        check("with a config that can't be used, a change of keys is refused", p.put("access/api-keys", ["new-key"]) == 422 and p.file.read_text() == broken)
        check("another setting may be saved on the way out of it", p.put("observability/logs/debug", True) == 200)
        check("and once it's mended, keys change at once", p.put("server/port", p.port) == 200 and p.put("access/api-keys", ["new-key"]) == 200 and [p.call("GET", "/v1/models", headers={"authorization": "Bearer " + k})[0] for k in ("client-key", "new-key")] == [401, 200])


def put_back_at_once():
    """A file that was in force before is as good as any other, however quickly it comes back."""
    with proxy() as p:
        first = p.file.read_text().replace("[client-key]", "[by-hand]"); p.file.write_text(first)
        works = lambda key: p.call("GET", "/v1/models", headers={"authorization": "Bearer " + key})[0] == 200
        until(lambda: works("by-hand"))
        p.put("access/api-keys", ["from-the-dashboard"]); p.file.write_text(first)
        check("a config put back right after a change from the dashboard is in force again", until(lambda: works("by-hand") and not works("from-the-dashboard"), 3))


def config_in_chunks():
    """The key is checked before a long body is read, and nothing of it is lost by that."""
    with proxy() as p:
        chunk = lambda b: b"%x\r\n%s\r\n" % (len(b), b)
        head = b"PUT /v8/management/config.yaml HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer admin-key\r\nContent-Type: application/yaml\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        first, whole = p.file.read_bytes(), True
        for size in (30_000, 70_000, 300_000):
            with socket.create_connection(("127.0.0.1", p.port), timeout=5) as s:
                s.sendall(head + chunk(b"routing: {session-affinity: true}\n#" + b"x" * size + b"\n")); time.sleep(0.3)
                s.sendall(chunk(first) + b"0\r\n\r\n"); got = s.recv(65536)
            whole = whole and b" 200 " in got.split(b"\r\n")[0] and b"session-affinity: true" in p.file.read_bytes()
        check("a config sent in chunks is saved whole", whole, got[:200])


def odd_account_files():
    """A pipe among the accounts keeps nobody waiting, at the start or later."""
    with proxy(start=False) as p:
        (p.dir / "auth").mkdir(mode=0o700); os.mkfifo(p.dir / "auth/pipe.json"); (p.dir / "auth/long.json").write_bytes(b" " * 5_000_000)
        p.start()
        check("a pipe among the accounts doesn't hold up the start", p.call("GET", "/healthz")[0] == 200 and "pipe.json isn't a usable account" in p.log() and "long.json isn't a usable account" in p.log(), p.log())
        check("nor an upload to its name", p.call("POST", "/v8/management/credentials?name=pipe.json", {})[0] in (200, 500))
        os.mkfifo(p.dir / "auth/later.json")
        check("nor what comes later", until(lambda: "accounts read again" in p.log()))
        t = time.time(); p.stop(); check("nor the stop", time.time() - t < 3, time.time() - t)


ACCOUNT = {"type": "claude", "email": "a@example.com", "access_token": "pretend", "refresh_token": "pretend", "expired": "2099-01-01T00:00:00Z"}
def account_folder(at, *names):
    at.mkdir(mode=0o700)
    for n in names: (at / n).write_text(json.dumps(ACCOUNT))
def listed(p): return {f["name"]: f.get("file_error", "") for f in json.loads(p.call("GET", "/v8/management/credentials")[1])["files"]}


def the_account_folder_goes_away():
    """An account that still serves is listed, whatever has become of the folder."""
    with proxy(start=False) as p:
        folder, aside, model = p.dir / "auth", p.dir / "aside", b"claude-opus-5-6"
        account_folder(folder, "claude-a.json"); p.start()
        check("an account in the folder is listed", listed(p) == {"claude-a.json": ""}, listed(p))
        folder.rename(aside); time.sleep(1.6)
        serves = model in p.call("GET", "/v1/models", headers={"authorization": "Bearer client-key"})[1]
        check("one that serves without its folder is still listed, with what's wrong", serves and listed(p) == {"claude-a.json": "the account folder isn't there"}, (serves, listed(p)))
        check("and the log says so once", p.log().count("the account folder can't be read") == 1, p.log())
        aside.rename(folder)
        check("with the folder back all is well", until(lambda: listed(p) == {"claude-a.json": ""} and "accounts read again: 1" in p.log()), p.log())
        (folder / "claude-a.json").unlink()
        check("and one whose file is gone stops", until(lambda: listed(p) == {}), listed(p))


def another_account_folder():
    """`oauth.auth-dir` names another folder while the proxy runs."""
    with proxy(more="routing: {cooldown: {save-cooldown-status: true}}\n", start=False) as p:
        old, new, blocked = p.dir / "auth", p.dir / "next", p.dir / "blocked"
        account_folder(old, "claude-a.json"); account_folder(new, "claude-b.json", "claude-c.json"); blocked.write_text(""); p.start()
        def move(a, b): text = p.file.read_text(); assert f"'{a}'" in text; p.file.write_text(text.replace(f"'{a}'", f"'{b}'"))
        until(lambda: (old / "blood-cooldowns.state").exists()); move(old, new)
        check("the accounts of a new folder take the old ones' place without a restart", until(lambda: listed(p) == {"claude-b.json": "", "claude-c.json": ""}), listed(p))
        check("nobody is told to restart", "needs a restart" not in p.log() and f"the accounts are now those in {new}: 2" in p.log(), p.log())
        # Edit immediately after the move. Wait for the watcher to report
        # each reload so a dashboard read cannot do its work for it.
        def recalled(action, count):
            line = f"accounts read again: {count}"
            before = p.log().count(line)
            action()
            return until(lambda: p.log().count(line) > before)
        added = new / "claude-now.json"
        check("the first addition after a move reaches the keeper", recalled(lambda: added.write_text(json.dumps(ACCOUNT)), 3) and added.name in listed(p))
        changed = "changed@example.com"
        replacement = p.dir / "replacement"
        replacement.write_text(json.dumps(dict(ACCOUNT, email=changed)))
        check("the moved watch follows an atomic replacement", recalled(lambda: replacement.replace(added), 3) and
              any(f["name"] == added.name and f["label"] == changed for f in json.loads(p.call("GET", "/v8/management/credentials")[1])["files"]))
        check("a removal after the move reaches the keeper", recalled(added.unlink, 2) and added.name not in listed(p))
        check("what's kept beside the accounts goes there too", until(lambda: (new / "blood-cooldowns.state").exists()), list(new.iterdir()))
        (new / "claude-d.json").write_text(json.dumps(ACCOUNT)); (old / "claude-e.json").write_text(json.dumps(ACCOUNT))
        check("it's the new folder that's watched", until(lambda: "claude-d.json" in listed(p)) and "claude-e.json" not in listed(p), listed(p))
        upload = p.call("POST", "/v8/management/credentials?name=claude-f.json", ACCOUNT)[0]
        check("and an upload goes there", upload == 200 and (new / "claude-f.json").exists() and not (old / "claude-f.json").exists(), upload)
        before = listed(p); move(new, blocked); time.sleep(1.6)
        check("a folder that can't be one leaves the accounts as they are", listed(p) == before and len(before) == 4, listed(p))
        check("and the log says so once", p.log().count("the new account folder can't be used") == 1 and str(blocked) in p.log(), p.log())
        move(blocked, p.dir / "deep/er")
        check("one that isn't there is made", until(lambda: listed(p) == {} and (p.dir / "deep/er").is_dir()), listed(p))
        move(p.dir / "deep/er", new); until(lambda: listed(p) == before); p.stop(); p.start()
        check("and a restart reads the same folder", listed(p) == before, listed(p))


def nobody_reads_the_log():
    """Blocked stdout never stops requests, keeps written lines whole and ordered with drop counts, and honors signals."""
    # 1. Requests keep answering on a full pipe; once drained, lines are whole, ordered, and report drops.
    with proxy(start=False) as p:
        r, w = os.pipe()
        p.out = open(p.dir / "out", "ab")
        p.proc = subprocess.Popen([BIN, "--local-model", "--config", p.config], cwd=p.dir, env=p.env(), stdout=w, stderr=p.out)
        os.close(w)
        until(lambda: p.call("GET", "/healthz")[0] == 200)
        sent, timed_out = 0, False
        c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=2)
        try:
            for i in range(2500):
                c.request("GET", f"/order-{i}")
                if c.getresponse().read() is not None: sent += 1
        except (OSError, http.client.HTTPException):
            timed_out = True
        finally:
            c.close()
        health = p.call("GET", "/healthz")[0]
        check("requests keep answering when nobody reads stdout", not timed_out and sent == 2500 and health == 200, (timed_out, sent, health))
        # Drain the pipe while asking one more request and stopping on a single signal.
        chunks = []
        def reader():
            while True:
                b = os.read(r, 65536)
                if not b: break
                chunks.append(b)
        t = threading.Thread(target=reader, daemon=True); t.start()
        time.sleep(0.3)
        p.call("GET", "/order-99999")
        time.sleep(0.2)
        p.proc.send_signal(signal.SIGTERM)
        ended = until(lambda: p.proc.poll() is not None, 3)
        t.join(3); os.close(r)
        text = b"".join(chunks).decode("utf-8", errors="replace")
        lines = text.splitlines()
        whole = bool(lines) and text.endswith("\n") and all(re.match(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] \[[^\]]+\] \[(?:info |warn |error|debug)\] ", l) for l in lines)
        nums = [int(m[1]) for l in lines if (m := re.search(r'"/order-(\d+)"', l))]
        drops = [int(m[1]) for l in lines if (m := re.search(r"dropped (\d+) log line", l))]
        check("lines stay whole and in order, and drops are reported", whole and nums == sorted(nums) and len(nums) == len(set(nums)) and 99999 in nums and sum(drops) > 0, (whole, len(nums), nums[:3], nums[-3:], drops))
        check("one signal ends it cleanly once drained", ended and p.proc.returncode == 0, (ended, p.proc.returncode))

    # 2. While stdout is still blocked: one signal finishes open answers first, and a second signal ends it at once.
    release = threading.Event()
    class Slow(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            ev = b'event: message_start\ndata: {"type":"message_start","message":{"id":"m","type":"message","role":"assistant","model":"claude-opus-5-6","content":[],"usage":{"input_tokens":1,"output_tokens":1}}}\n\n'
            done = b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            try:
                self.wfile.write(ev); self.wfile.flush()
                if release.wait(5): self.wfile.write(done); self.wfile.flush()
            except OSError: self.close_connection = True
        def log_message(self, *a): pass
    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    more = f"api-keys:\n  claude:\n    - {{name: fine, base-url: 'http://127.0.0.1:{up.server_port}', keys: [{{api-key: fine}}]}}\n"
    try:
        for twice in (False, True):
            release.clear()
            with proxy(start=False, more=more) as p:
                p.config.write_text(p.config.read_text().replace(f"port: {p.port}", f"port: {p.port}, shutdown-timeout: 60"))
                r, w = os.pipe(); os.set_blocking(w, False)
                p.out = open(p.dir / "out", "ab")
                p.proc = subprocess.Popen([BIN, "--local-model", "--config", p.config], cwd=p.dir, env=p.env(), stdout=w, stderr=p.out)
                until(lambda: p.call("GET", "/healthz")[0] == 200)
                for size in (512, 1):
                    with contextlib.suppress(BlockingIOError):
                        while True: os.write(w, b" " * size)
                os.set_blocking(w, True)
                c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)
                c.request("POST", "/v1/messages", json.dumps({"model": "claude-opus-5-6", "max_tokens": 9, "stream": True, "messages": [{"role": "user", "content": "hi"}]}), {"authorization": "Bearer client-key", "content-type": "application/json"})
                resp = c.getresponse(); first_chunk = resp.read1(32)
                p.proc.send_signal(signal.SIGTERM); time.sleep(0.3)
                still_up = p.proc.poll() is None
                if not twice:
                    release.set(); rest = resp.read()
                    ended = until(lambda: p.proc.poll() is not None, 3)
                    check("blocked stdout: one signal finishes the open answer then exits", resp.status == 200 and bool(first_chunk) and still_up and b"message_stop" in rest and ended and p.proc.returncode == 0, (resp.status, still_up, b"message_stop" in rest, ended, p.proc.returncode))
                else:
                    t0 = time.time(); p.proc.send_signal(signal.SIGTERM)
                    ended = until(lambda: p.proc.poll() is not None, 2)
                    check("blocked stdout: a second signal ends it at once", still_up and ended and time.time() - t0 < 0.8 and p.proc.returncode == 130, (still_up, ended, time.time() - t0, p.proc.returncode))
                c.close(); os.close(r); os.close(w)
    finally:
        up.shutdown()


def no_keys():
    """Without a client key there is no proxy: not at the start, not from the dashboard and not on reload."""
    for keys in ("[]", ""):
        with proxy(start=False, keys=keys) as p:
            runs = p.run(), p.run("--check")
            check(f"it won't start with api-keys: {keys or 'left blank'}, and says how to add one", all(r.returncode == 1 and "access: {api-keys: [THE-KEY]}" in r.stderr for r in runs), [r.stderr for r in runs])
    with proxy() as p:
        before, open_to_all = p.file.read_text(), lambda: p.call("GET", "/v1/models", headers={})[0] == 200
        whole = p.call("PUT", "/v8/management/config.yaml", before.replace("[client-key]", "[]").encode(), {**ADMIN, "content-type": "application/yaml"})
        check("the dashboard won't save a config without one, piece by piece or whole", p.put("access/api-keys", []) == 422 and p.call("DELETE", "/v8/management/config/access/api-keys")[0] == 422 and whole[0] == 422 and p.file.read_text() == before, whole)
        p.file.write_text(before.replace("[client-key]", "[]"))
        check("a file edited that way isn't taken up, and the log says so", until(lambda: "the old one stays: access.api-keys has no key in it" in p.log()) and not open_to_all() and p.call("GET", "/v1/models", headers={"authorization": "Bearer client-key"})[0] == 200)
        check("nor does another setting save it", p.put("observability/logs/debug", True) == 422)
        check("until it has a key again", p.put("access/api-keys", ["new-key"]) == 200 and p.call("GET", "/v1/models", headers={"authorization": "Bearer new-key"})[0] == 200)


def saved_with_a_warning():
    with proxy() as p:
        check("a port saved from the dashboard is said to need a restart", p.put("server/port", 1 + p.port % 60000) == 200 and until(lambda: "needs a restart" in p.log()))
        check("and so is a setting it doesn't use", p.put("observability/pprof/enable", True) == 200 and until(lambda: "the config sets observability.pprof" in p.log()))


def told_twice():
    """A second signal ends it at once, open answers and all, and what it learned of limits is kept."""
    seen = []

    class Claude(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            spent = "spent" in (self.headers.get("x-api-key") or self.headers.get("authorization") or "")
            seen.append(spent)
            self.send_response(429 if spent else 200)
            if spent: self.send_header("Retry-After", "600"); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}"); return
            self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            try:
                for _ in range(100): self.wfile.write(b'event: message_start\ndata: {"type":"message_start","message":{"id":"m","type":"message","role":"assistant","model":"claude-opus-5-6","content":[],"usage":{"input_tokens":1,"output_tokens":1}}}\n\n'); self.wfile.flush(); time.sleep(0.1)
            except OSError: self.close_connection = True
        def log_message(self, *a): pass

    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Claude)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    keys = "".join(f"\n    - {{name: {n}, base-url: 'http://127.0.0.1:{up.server_port}', priority: {i}, keys: [{{api-key: {n}}}]}}" for i, n in ((2, "spent"), (1, "fine")))
    with proxy(more=f"api-keys:\n  claude:{keys}\nrouting: {{cooldown: {{save-cooldown-status: true}}}}\n") as p:
        p.config.write_text(p.config.read_text().replace(f"port: {p.port}", f"port: {p.port}, shutdown-timeout: 60")); until(lambda: "config read again" in p.log())
        c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=10)
        c.request("POST", "/v1/messages", json.dumps({"model": "claude-opus-5-6", "max_tokens": 9, "stream": True, "messages": [{"role": "user", "content": "hi"}]}), {"authorization": "Bearer client-key", "content-type": "application/json"})
        r = c.getresponse(); r.read1(10)
        p.proc.send_signal(signal.SIGTERM); time.sleep(0.3)
        check("told once, it lets an open answer go on", seen == [True, False] and r.status == 200 and p.proc.poll() is None and r.read1(10), (seen, r.status))
        t = time.time(); p.proc.send_signal(signal.SIGTERM); p.proc.wait(5)
        check("told twice, it's gone at once", time.time() - t < 0.5 and p.proc.returncode == 130, (time.time() - t, p.proc.returncode))
        state = p.dir / "auth/blood-cooldowns.state"
        check("and has written down which account is spent", state.exists() and "claude-opus-5-6" in state.read_text(), state.read_text() if state.exists() else "no file")
        c.close()
    up.shutdown()


def raw(p, head, body=b"", wait=5):
    """Sends a head and maybe a body, and answers what came back and whether all of the body was taken."""
    with socket.create_connection(("127.0.0.1", p.port), timeout=wait) as s:
        s.sendall(head.replace(b"\n", b"\r\n"))
        s.settimeout(0.4)
        try:
            early = s.recv(65536)
            if early and not early.startswith(b"HTTP/1.1 100"): return early
        except TimeoutError: pass
        s.settimeout(wait)
        s.sendall(body)
        return s.recv(65536)


def peak(p):
    """The most memory it ever had, which only Linux tells."""
    return int(re.search(r"VmHWM:\s+(\d+)", pathlib.Path(f"/proc/{p.proc.pid}/status").read_text())[1]) // 1024
def memory(p): return int(subprocess.run(["ps", "-o", "rss=", "-p", str(p.proc.pid)], capture_output=True, text=True).stdout) // 1024


def long_bodies():
    with proxy() as p:
        for path in (b"/v0/management/config", b"/v8/management/credentials"):
            for length in (b"Content-Length: 900000000", b"Transfer-Encoding: chunked"):
                got = raw(p, b"POST " + path + b" HTTP/1.1\nHost: x\nAuthorization: Bearer wrong%d\n" % len(bad) + length + b"\n\n")
                check(f"{path.decode()} without the key is refused before its body is read ({length[:7].decode()})", got.startswith(b"HTTP/1.1 40"), got[:80])
    with proxy() as p:
        text = p.file.read_bytes() + b"# " + b"x" * 3_000_000 + b"\n"
        key = b"Host: x\nAuthorization: Bearer admin-key\nContent-Type: application/yaml\n"
        got = raw(p, b"PUT /v8/management/config.yaml HTTP/1.1\n" + key + b"Expect: 100-continue\nContent-Length: %d\n\n" % len(text), text)
        check("with the key a long body is taken, for a client that waits to be asked", b" 200 " in got and p.file.stat().st_size > 3_000_000, got[:200])
        text = text.replace(b"xxx", b"yyy")
        chunks = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in (text[i:i + 100_000] for i in range(0, len(text), 100_000))) + b"0\r\n\r\n"
        got = raw(p, b"PUT /v8/management/config.yaml HTTP/1.1\n" + key + b"Transfer-Encoding: chunked\n\n", chunks)
        check("and in chunks", b" 200 " in got and b"yyyyy" in p.file.read_bytes(), got[:200])
        before = memory(p)
        packed = gzip.compress(gzip.compress(b" " * 800_000_000, 9), 9)
        got = p.call("POST", "/v1/messages", packed, {"authorization": "Bearer client-key", "content-type": "application/json", "content-encoding": "gzip, gzip"})
        check(f"{len(packed)} bytes that unpack to 800 MB are refused", got[0] == 413 and memory(p) - before < 450, (got, before, memory(p)))


def quiet_after_a_rush():
    """glibc keeps what each thread has freed. The proxy has it give that back once nobody asks for anything."""
    if sys.platform != "linux": return
    with proxy() as p:
        body = json.dumps({"model": "claude-opus-5-6", "max_tokens": 9, "messages": [{"role": "user", "content": 'a "word"\n' * 9} for _ in range(20_000)]}).encode()
        # Their last bytes come together, so that they really are all at work at once, however slow this client is.
        at_once = threading.Barrier(60, timeout=60)
        def ask(_):
            with socket.create_connection(("127.0.0.1", p.port), timeout=60) as c:
                c.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer client-key\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body[:-1])
                at_once.wait(); c.sendall(body[-1:])
                return c.recv(12)
        with concurrent.futures.ThreadPoolExecutor(60) as pool: said = set(pool.map(ask, range(180)))
        most, top = memory(p), peak(p)   # it gives the long bodies back at once
        check("the rush was one, and each of it was answered", top > 400 and all(a.startswith(b"HTTP/1.1 ") for a in said), (top, said))
        # With `malloc_trim` 35 to 60% of it stays, a few MB for each thread that was at work. Without it all of it does.
        check("memory goes back once it's quiet after a rush", until(lambda: memory(p) < most * 3 / 4, 10), (most, memory(p)))


def wrapped_bodies():
    """Chunks that are all wrapping, and long bodies for pages that take none, don't fill the memory."""
    with proxy() as p:
        for path, key in ((b"/healthz", b""), (b"/", b""), (b"/v1/messages", b"Authorization: Bearer client-key\n")):
            before, sent = memory(p), 0
            with socket.create_connection(("127.0.0.1", p.port), timeout=3) as s:
                s.sendall((b"%s %s HTTP/1.1\nHost: x\n%sTransfer-Encoding: chunked\n\n" % (b"POST" if key else b"GET", path, key)).replace(b"\n", b"\r\n"))
                piece = (b"1;" + b"a" * 1000 + b"\r\nx\r\n") * 64
                try:
                    while sent < 60 << 20: s.sendall(piece); sent += len(piece)
                except OSError: pass
            check(f"{path.decode()} stops reading chunks that are all wrapping", sent < 20 << 20 and memory(p) - before < 30, (sent >> 20, memory(p) - before))
        head = b"GET /healthz HTTP/1.1\nHost: x\n"
        check("a page without a body still answers a client that sends one", all(raw(p, head + more, body).startswith(b"HTTP/1.1 200") for more, body in ((b"Content-Length: 5\n\n", b"hello"), (b"Transfer-Encoding: chunked\n\n", b"5\r\nhello\r\n0\r\n\r\n"))))
    # What the lobby holds has a test of its own. This looks at the whole process, where the numbers are steady
    # enough for it: on macOS they differ by tens of MB from run to run. On Linux, glibc maps buffers from 16 MB
    # directly and trims the 8 MB step left behind on growth, so growing a very long body leaves only a small amount
    # behind; comparing 180 MB against 60 MB still measures the body itself (~114 MB, or ~228 if kept twice).
    if sys.platform != "linux": return
    took = []
    for size in (60_000, 180_000):
        with proxy() as p, socket.create_connection(("127.0.0.1", p.port), timeout=5) as s:
            before = memory(p)
            s.sendall(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer client-key\r\nTransfer-Encoding: chunked\r\n\r\n" + b"3e8\r\n%s\r\n" % (b"x" * 1000) * size)
            now, since = memory(p), time.time()
            while time.time() - since < 1:   # until all of it has been read
                time.sleep(0.1)
                if abs(memory(p) - now) > 1: now, since = memory(p), time.time()
            took.append(now - before)
    check("a chunked body is kept once, not as it came and as it is", 85 < took[1] - took[0] < 160, took)


def started(p):
    """Its memory once the start is over, which takes a slow machine a few seconds: when a second adds nothing any more."""
    now = memory(p)
    for _ in range(20):
        time.sleep(1); was, now = now, memory(p)
        if now <= was: break
    return now


def quiet_after_long_bodies():
    """After very long bodies (60 MB and 180 MB, chunked and with a length, alone, in a row and at once), memory returns."""
    if sys.platform != "linux": return
    def send(port, size_mb, chunked):
        payload = b'{"model":"claude-opus-5-6","messages":[{"role":"user","content":"' + b"x" * (size_mb * 1024 * 1024 - 100) + b'"}]}'
        with socket.create_connection(("127.0.0.1", port), timeout=120) as s:
            head = b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer client-key\r\nContent-Type: application/json\r\nConnection: close\r\n"
            if chunked:
                s.sendall(head + b"Transfer-Encoding: chunked\r\n\r\n")
                for i in range(0, len(payload), 65536):
                    c = payload[i:i + 65536]
                    s.sendall(b"%x\r\n" % len(c) + c + b"\r\n")
                s.sendall(b"0\r\n\r\n")
            else:
                s.sendall(head + b"Content-Length: %d\r\n\r\n" % len(payload))
                s.sendall(payload)
            return s.recv(4096).split(b"\r\n")[0]

    with proxy() as p:
        before = started(p)
        for label, size_mb, chunked in (("60 MB chunked", 60, True), ("60 MB with a length", 60, False), ("180 MB chunked", 180, True), ("180 MB with a length", 180, False)):
            got = send(p.port, size_mb, chunked)
            check(f"memory goes back within 5 MB after {label}", got.startswith(b"HTTP/1.1 ") and until(lambda: memory(p) - before <= 5, 10), (got, before, memory(p)))
        seq = [send(p.port, 60, i % 2 == 0) for i in range(3)]
        check("memory goes back within 5 MB after several 60 MB bodies in a row", all(g.startswith(b"HTTP/1.1 ") for g in seq) and until(lambda: memory(p) - before <= 5, 10), (seq, before, memory(p)))
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            con = list(pool.map(lambda i: send(p.port, 60, i % 2 == 0), range(3)))
        check("memory goes back within 5 MB after several 60 MB bodies at once", all(g.startswith(b"HTTP/1.1 ") for g in con) and until(lambda: memory(p) - before <= 5, 10), (con, before, memory(p)))


def redirects():
    seen = {}

    class Web(http.server.BaseHTTPRequestHandler):
        def do_GET(self): self.do_POST()
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.setdefault(self.server.server_port, []).append((self.path, dict(self.headers), body))
            to = {"/away": f"http://127.0.0.1:{two.server_port}/end", "/near": "/end"}.get(self.path)
            self.send_response(307 if to else 200)
            if to: self.send_header("Location", to)
            self.send_header("Content-Length", "0"); self.end_headers()
        def log_message(self, *a): pass

    one, two = (http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web) for _ in range(2))
    for s in (one, two): threading.Thread(target=s.serve_forever, daemon=True).start()
    with proxy(start=False) as p:
        (p.dir / "auth").mkdir()
        (p.dir / "auth/claude-a.json").write_text(json.dumps({"type": "claude", "email": "a@example.com", "access_token": "the-token", "refresh_token": "r", "expired": "2099-01-01T00:00:00Z"}))
        p.start()
        index = json.loads(p.call("GET", "/v8/management/credentials")[1])["files"][0]["auth_index"]
        def ask(path, data=""):
            seen.clear()
            r = p.call("POST", "/v8/management/requests/api-call", {"auth_index": index, "method": "POST", "url": f"http://127.0.0.1:{one.server_port}{path}", "header": {"X-Mine": "$TOKEN$", "X-Plain": "1"}, "data": data})
            return r, seen.get(one.server_port, []), seen.get(two.server_port, [])
        _, first, far = ask("/away")
        check("a header with the token in it stays with its host, whatever it's called", first[0][1].get("X-Mine") == "the-token" and len(far) == 1 and "X-Mine" not in far[0][1] and far[0][1].get("X-Plain") == "1", (first, far))
        _, first, _ = ask("/near")
        check("and goes along within it", [x[1].get("X-Mine") for x in first] == ["the-token"] * 2, first)
        r, _, far = ask("/away", "it is $TOKEN$")
        check("a body with the token in it goes nowhere else", not far and r[0] == 502, (r, far))
    for s in (one, two): s.shutdown()


def callers_behind_a_proxy():
    """A line the caller wrote itself doesn't hide the one the trusted proxy added."""
    with proxy(more="") as p:
        assert p.put("server/trusted-proxies", ["127.0.0.1"]) == 200; time.sleep(1.5)
        ask = lambda *hops: raw(p, b"GET /v8/management/server/server-id HTTP/1.1\nHost: x\nConnection: close\nX-Management-Key: admin-key\n" + b"".join(b"X-Forwarded-For: %s\n" % h for h in hops) + b"\n").split(b"\r\n")[0]
        check("a caller from elsewhere stays one, however many lines say otherwise", b"403" in ask(b"203.0.113.5") and b"403" in ask(b"127.0.0.1", b"203.0.113.5") and b"200" in ask(b"127.0.0.1"), [ask(b"203.0.113.5"), ask(b"127.0.0.1", b"203.0.113.5"), ask(b"127.0.0.1")])


def google_lists():
    """A failed refresh of the model lists says so, and `auto` takes a model that Gemini's own address can serve."""
    broken, asked = [True], []

    class Google(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("content-length") or 0)); asked.append((self.path, raw))
            out = {"models": {"gemini-4-neon": {"displayName": "Neon"}}} if "fetchAvailableModels" in self.path else {"response": {"candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}, "finishReason": "STOP"}]}, "totalTokens": 3}
            out = json.dumps({} if broken[0] else out).encode()
            self.send_response(500 if broken[0] else 200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        def log_message(self, *a): pass
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Google); threading.Thread(target=web.serve_forever, daemon=True).start()
    with proxy(start=False) as p:
        (p.dir / "auth").mkdir()
        login = {"email": "a@example.com", "access_token": "t", "refresh_token": "r", "expired": "2099-01-01T00:00:00Z"}
        (p.dir / "auth/claude-a.json").write_text(json.dumps({"type": "claude", **login}))
        (p.dir / "auth/google-a.json").write_text(json.dumps({"type": "antigravity", **login, "project_id": "p", "base_url": f"http://127.0.0.1:{web.server_port}"}))
        p.start()
        status, said = p.call("POST", "/v8/management/models/refresh", {})
        check("lists that all failed are no success", status == 502 and json.loads(said)["ok"] is False, (status, said))
        broken[0] = False
        status, said = p.call("POST", "/v8/management/models/refresh", {})
        check("and lists that came are", status == 200, (status, said)); time.sleep(0.5)
        status, said = p.call("POST", "/v1beta/models/auto:generateContent", {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}, {"authorization": "Bearer client-key", "content-type": "application/json"})
        check("auto at Gemini's address is a model of Google's", status == 200 and b"gemini-4-neon" in asked[-1][1], (status, said, asked[-1:]))
        for verb in ("generateContent", "countTokens", "streamGenerateContent"):  # Go sends Google an empty request
            asked.clear()
            p.call("POST", "/v1beta/models/gemini-4-neon:" + verb, gzip.compress(b'{"contents":[{"role":"user","parts":[{"text":"packed words"}]}]}'), {"authorization": "Bearer client-key", "content-type": "application/json", "content-encoding": "gzip"})
            check(f"a packed request reaches Google unpacked ({verb})", bool(asked) and b"packed words" in asked[-1][1], asked)
    web.shutdown()


def example_keys():
    with proxy(keys="[your-api-key-1]") as p:
        pages = [p.call(m, "/management.html", headers={})[0] for m in ("GET", "HEAD", "POST")]
        check("the page about example keys is for looking at, not for posting to", pages == [200, 200, 404], pages)


def command_line():
    with proxy(start=False) as p:
        for words in (["bogus"], ["bogus", "--check"], ["status", "--check"], ["status", "extra"], ["login"], ["login", "claude", "codex"], ["--check=false"], ["--no-browser=1"], ["---check"], ["--nope"]):
            r = p.run(*words)
            check(f"refuses {' '.join(words)}", r.returncode == 1 and "is fine" not in r.stdout, r)
        for words in (["--check"], ["-check"]): r = p.run(*words); check(f"takes {words[0]}", r.returncode == 0 and "is fine" in r.stdout, r)
        (p.dir / "auth").mkdir(); (p.dir / "auth/e.json").write_text('{"type": "claude", "email": "a@example.com"}')
        r = p.run("status"); check("an account without a token is listed as one", "no token" in r.stdout, r)
        p.config.write_text(f"config-version: 8\nserver: {{tls: {{enable: true}}}}\noauth: {{auth-dir: '{p.dir}/auth'}}\n")
        r = p.run("status"); check("the accounts are listed without a port, a key or a word about HTTPS", r.returncode == 0 and "1 account(s)" in r.stdout, r)
        p.config.write_text(p.text.replace(f"'{p.dir}/auth'", "~/x"))
        env = p.env(); del env["HOME"]
        r = subprocess.run([BIN, "--config", p.config, "--check"], cwd=p.dir, env=env, capture_output=True, text=True, timeout=20)
        check("~ without a HOME is no folder", r.returncode == 1 and "HOME" in r.stderr, r)
        for host in ("no.such.host.example", "192.0.2.7"):
            p.config.write_text(p.text.replace("host: 127.0.0.1", "host: " + host))
            for words in ([], ["--check"]): r = p.run(*words); check(f"{host} isn't this machine {words}", r.returncode == 1 and "address of this machine" in r.stderr and "taken" not in r.stderr, r)
        with socket.create_server(("127.0.0.1", p.port)):
            p.config.write_text(p.text); r = p.run(); check("a taken port is called one", r.returncode == 1 and "is taken" in r.stderr, r)
        p.config.write_text(p.text + "requests:\n  tls-handshake-timeout-seconds: 5\n  streaming: {bootstrap-retries: 2}\n  payload:\n    default-raw: [{models: [{name: '*'}], params: {a: '{bad'}}, {models: [{name: '*'}], params: {a: '1'}}]\n")
        r = p.run("--check"); check("what does nothing is named", r.returncode == 0 and all(w in r.stdout for w in ("1 rule(s) of requests.payload.default-raw", "tls-handshake-timeout-seconds", "bootstrap-retries")), r)
        p.config.write_text(p.text); r = p.run("--check"); check("and nothing else is", "note:" not in r.stdout, r)


def signing_in_here():
    """`login` holds the port before the browser opens, and takes the address by hand when the browser is elsewhere."""
    with proxy(start=False, more="requests: {proxy-url: 'http://127.0.0.1:9'}\n") as p:
        run = lambda typed="", *more: subprocess.run([BIN, "--config", p.config, "login", "claude", "--no-browser", *more], input=typed, cwd=p.dir, env=p.env(), capture_output=True, text=True, timeout=20)
        with contextlib.suppress(OSError), socket.create_server(("127.0.0.1", 54545)):
            r = run(); check("a taken port ends it before anything is opened", r.returncode == 1 and "is taken" in r.stderr and "Open this page" not in r.stdout, r)
        for console in (True, False):
            p.config.write_text(p.text.replace("oauth: {", "oauth: {" if console else "oauth: {providers: {claude: {oauth-include-create-api-key: false}}, "))
            q = subprocess.Popen([BIN, "--config", p.config, "login", "claude", "--no-browser"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=p.dir, env=p.env(), text=True)
            url = next((line for line in q.stdout if line.startswith("http")), "")
            if not url: check("a sign-in begins", False, q.communicate()); continue
            late = threading.Timer(15, q.kill); late.daemon = True; late.start()
            check(f"leave to make API keys is asked for: {console}", ("create_api_key" in url) == console, url)
            state = url.partition("&state=")[2].partition("&")[0].strip()
            out, err = q.communicate(f"no address\nhttp://localhost:54545/callback?code=the-code&state={state}\n")
            check("a pasted address is taken, and a wrong one asked for again", "That isn't the address" in out and "can't be reached" in err and "the-code" not in out + err, (out, err))
        if sys.platform == "linux":
            # Opener that stays in front, returns at once, fails, or is absent: login must wait right away,
            # never kill the browser, leave no zombie behind while waiting, and not leak the callback port or pipes.
            for mode in ("front", "fast", "fail", "missing"):
                d = p.dir / f"open-{mode}"; d.mkdir()
                pid_file, url_file, stop_file = d / "pid", d / "url", d / "stop"
                if mode != "missing":
                    opener = d / "xdg-open"
                    if mode == "front":
                        opener.write_text(f"#!/bin/sh\necho $$ > '{pid_file}'\nprintf '%s' \"$1\" > '{url_file}'\nwhile [ ! -f '{stop_file}' ]; do sleep 0.05; done\n")
                    elif mode == "fast":
                        opener.write_text(f"#!/bin/sh\necho $$ > '{pid_file}'\nprintf '%s' \"$1\" > '{url_file}'\nexit 0\n")
                    else:
                        opener.write_text(f"#!/bin/sh\necho $$ > '{pid_file}'\nexit 1\n")
                    opener.chmod(0o755)
                env = p.env()
                env["PATH"] = str(d) if mode == "missing" else f"{d}:{env['PATH']}"
                t0 = time.monotonic()
                q = subprocess.Popen([BIN, "--config", p.config, "login", "claude"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=p.dir, env=env, text=True)
                url, waiting = "", False
                late = threading.Timer(15, q.kill); late.daemon = True; late.start()
                try:
                    for line in q.stdout:
                        if line.startswith("http"): url = line.strip()
                        if "Waiting for the browser" in line: waiting = True; break
                    ready_s = time.monotonic() - t0
                    check(f"login starts waiting right away when xdg-open is {mode}", waiting and ready_s < 4.0 and bool(url), (waiting, ready_s))
                    if mode in ("fast", "fail"):
                        until(lambda: pid_file.exists() and pid_file.read_text().strip(), 3)
                        opid = int(pid_file.read_text().strip())
                        def reaped():
                            # A process can go between opening its file and reading it, which is ESRCH.
                            try: return pathlib.Path(f"/proc/{opid}/stat").read_text().split()[2] != "Z"
                            except (FileNotFoundError, ProcessLookupError): return True
                        check(f"no zombie left while waiting when xdg-open is {mode}", until(reaped, 3), opid)
                    if mode == "front":
                        check("xdg-open received the sign-in URL", until(lambda: url_file.exists() and url_file.read_text() == url, 3))
                    state = url.partition("&state=")[2].partition("&")[0].strip()
                    out, err = q.communicate(f"http://localhost:54545/callback?code=the-code&state={state}\n", timeout=10)
                    check(f"login finishes cleanly when xdg-open is {mode}", "can't be reached" in err and "the-code" not in out + err, (out, err))
                    # Callback port must be free right after login exits (not leaked to the browser).
                    port_free = False
                    try:
                        with socket.create_server(("127.0.0.1", 54545)): port_free = True
                    except OSError: pass
                    check(f"callback port is free after login exits ({mode})", port_free)
                    if mode == "front":
                        opid = int(pid_file.read_text().strip())
                        alive = False
                        try: os.kill(opid, 0); alive = True
                        except ProcessLookupError: pass
                        pgid = os.getpgid(opid) if alive else -1
                        check("browser stays alive in its own session after login exits", alive and pgid == opid, (alive, pgid, opid))
                        stop_file.write_text("1")
                        until(lambda: not pathlib.Path(f"/proc/{opid}").exists(), 3)
                finally:
                    late.cancel()
                    stop_file.write_text("1")
                    if q.poll() is None: q.kill(); q.wait()


def flat_config_and_dotenv():
    """Pre-v8 flat configs and .env files work as in Go, while keeping this proxy's key and safety rules."""
    # 1. Flat config with empty/missing/blank api-keys is still refused.
    for keys_line in ("", "api-keys: []\n", "api-keys: ['  ']\n"):
        with proxy(start=False) as p:
            p.file.write_text(f"host: 127.0.0.1\nport: {p.port}\nauth-dir: '{p.dir}/auth'\n{keys_line}")
            r = p.run("--check")
            check(f"flat config without real api-keys is refused ({keys_line.strip() or 'missing'})", r.returncode == 1 and "api-keys" in r.stderr, r)

    # 2. Read-only flat config starts and stays untouched; writable flat config settles in place without losing edits.
    with proxy(start=False) as p:
        flat = f"# flat comment\nhost: 127.0.0.1\nport: {p.port}\nauth-dir: '{p.dir}/auth'\napi-keys: [client-key]\nremote-management: {{secret-key: admin-key, disable-control-panel: true}}\nmystery: 1\ncodex-video: true\n"
        p.file.write_text(flat); p.file.chmod(0o444)
        p.start()
        check("read-only flat config starts and stays untouched", p.proc.poll() is None and p.file.read_text() == flat and p.call("GET", "/v8/management/config")[0] == 200)
        p.file.chmod(0o644)

    with proxy(start=False) as p:
        flat = f"# flat comment\nhost: 127.0.0.1\nport: {p.port}\nauth-dir: '{p.dir}/auth'\napi-keys: [client-key]\nremote-management: {{secret-key: admin-key, disable-control-panel: true}}\nmystery: 1\ncodex-video: true\n"
        p.file.write_text(flat)
        r = p.run("--check")
        check("flat config --check names unused and unknown settings", r.returncode == 0 and "multimedia.codex-video" in r.stdout and "mystery" in r.stdout, r)
        p.start(wait=False)
        n, end = 0, time.time() + 0.5
        while time.time() < end:
            n += 1
            with p.file.open("a") as f: f.write(f"# edit {n}\n")
            time.sleep(0.02)
        until(lambda: p.call("GET", "/healthz")[0] == 200 and "server-id" in p.file.read_text())
        text = p.file.read_text()
        check("flat config settles in place without losing concurrent edits", "config-version:" not in text and "admin-key" not in text and "$2a$10$" in text and "mystery: 1" in text and all(f"# edit {i}\n" in text for i in range(1, n + 1)), text[-300:])
        check("dashboard edit migrates flat config to v8 and archives unknown section", p.put("routing/retry/request-retry", 3) == 200 and "config-version: 8" in p.file.read_text() and "# mystery: 1" in p.file.read_text() and not [f for f in p.dir.glob("config.yaml.*") if not f.name.endswith(".lock")])

    # 3. .env in working directory works, real env (even empty) wins, malformed .env warns without leaking secrets, and .env is never written.
    with proxy(start=False, secret="management: {allow-remote: false, disable-control-panel: false, disable-auto-update-panel: true}\n", more="server: {trusted-proxies: [127.0.0.1]}\nobservability: {logs: {logging-to-file: true}}\n") as p:
        # Remove duplicate server key from proxy() template by writing a clean v8 config.
        p.file.write_text(f"config-version: 8\nserver: {{host: 127.0.0.1, port: {p.port}, trusted-proxies: [127.0.0.1]}}\naccess: {{api-keys: [client-key]}}\nobservability: {{logs: {{logging-to-file: true}}}}\nmanagement: {{allow-remote: false, disable-control-panel: false, disable-auto-update-panel: true}}\noauth: {{auth-dir: '{p.dir}/auth'}}\n")
        static_dir = p.dir / "panel"; static_dir.mkdir(); (static_dir / "management.html").write_text("<html>from-dotenv</html>")
        wp_dir = p.dir / "wp"; wp_dir.mkdir()
        secret = "dotenv-secret-sentinel"
        env_text = f"MANAGEMENT_PASSWORD={secret}\nMANAGEMENT_STATIC_PATH={static_dir}\nWRITABLE_PATH={wp_dir}\n"
        (p.dir / ".env").write_text(env_text)
        p.start()
        ok_local = p.call("GET", "/v8/management/config", headers={"authorization": f"Bearer {secret}"})
        ok_remote = p.call("GET", "/v8/management/config", headers={"authorization": f"Bearer {secret}", "x-forwarded-for": "203.0.113.5"})
        panel = p.call("GET", "/management.html", headers={})
        check(".env sets management password (incl. remote), static path and writable path without leaking",
              ok_local[0] == 200 and ok_remote[0] == 200 and panel[0] == 200 and b"from-dotenv" in panel[1]
              and (wp_dir / "logs/main.log").exists() and secret.encode() not in ok_local[1]
              and secret not in p.log() and secret not in (wp_dir / "logs/main.log").read_text(errors="replace")
              and (p.dir / ".env").read_text() == env_text)
        p.stop()
        # Real env (even empty) beats .env.
        p.more_env = {"MANAGEMENT_PASSWORD": ""}
        p.start()
        check("empty real env var overrides .env", p.call("GET", "/v8/management/config", headers={"authorization": f"Bearer {secret}"})[0] == 404)
        p.stop()
        # Malformed .env does not block startup and never leaks secrets into logs.
        p.more_env = {}
        (p.dir / ".env").write_text(f"BADLINE\nMANAGEMENT_PASSWORD={secret}\n")
        p.start()
        all_logs = lambda: p.log() + "\n" + ((p.dir / "auth/logs/main.log").read_text(errors="replace") if (p.dir / "auth/logs/main.log").exists() else "")
        check("malformed .env warns without blocking startup or leaking secrets", p.proc.poll() is None and p.call("GET", "/healthz")[0] == 200 and until(lambda: "could not load .env" in all_logs(), 3) and secret not in all_logs(), all_logs())


SCENES = [command_line, which_curl, signing_in_here, example_keys, callers_behind_a_proxy, google_lists, long_bodies, quiet_after_a_rush, wrapped_bodies, redirects, encodings, edited_while_starting, edited_while_saving, many_at_once, read_only, links, saved_and_put_back, unusable, broken_and_edited, put_back_at_once, config_in_chunks, odd_account_files, another_account_folder, the_account_folder_goes_away, nobody_reads_the_log, no_keys, saved_with_a_warning, told_twice, flat_config_and_dotenv, quiet_after_long_bodies]

if __name__ == "__main__":
    wanted = [f for f in SCENES if len(sys.argv) < 2 or f.__name__ in sys.argv[1:]]
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for f in [pool.submit(s) for s in wanted]: f.result()
    print(f"{len(bad)} wrong" if bad else "all as it should be")
    sys.exit(bool(bad))

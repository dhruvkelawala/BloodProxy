#!/usr/bin/env python3
"""Sends the same management requests to Go's proxy and to Blood's dashboard, and compares what they answer
and what they leave on disk.

    parity/dashboard/compare.py [--random N] [--steps M] [--seed S] [--only TEXT] [-v]

Go runs first, then Blood, each from the same folder at the same path, so that paths, account indexes and
key ids have to agree. Go's binary runs in a sandbox without credentials or internet, with a HOME of its
own. Every account, key and upstream is made up, and everything is on 127.0.0.1.

What is ignored, and only this:
  TIMES     dates and Unix times that say when the test ran, and labels made from them (RECENT keeps the
            counts); a time that comes from an account file is compared
  IDS       ids made at random: new profiles, keys, accounts and sign-in states, and the revisions and
            tags of files that hold them; both sides must give one, and use it the same way
  VERSION   X-CPA-VERSION, -COMMIT, -BUILD-DATE; and X-CPA-SUPPORT-PLUGIN, because Blood runs no plugins
  CHALLENGE the PKCE challenge in a sign-in address
  ORDER     lists Go takes from a map: client profile accounts and the results of refreshing all
            Go also writes the sections under `access:` in the order of a map, so the disk check sorts
            them and an error about them isn't held to its line number
  LOCKS     the `.lock` files `accounts` leaves beside an account file, and Go's kv.db and logs folder
  DISABLED  Go rewrites an account file after a failed refresh, adding `"disabled": false` and nothing else;
            and an edit that changes nothing may respace a file
  VALUES    Go's YAML library quotes the refused value (cannot unmarshal !!int `5`); `settings` leaves it out
  ECHO      api-call puts `$TOKEN$` back where an upstream repeats the token; Go returns the token
  CALLBACK  the callback route is only tried with the key: Blood asks for it and Go doesn't
  PAUSED    `disabled via management API`, which Go shows on a paused account until it rereads the file
  WORDS     the text after a colon in errors that quote Go's network or JSON library, listed in WORDY
"""
import argparse, base64, fcntl, http.client, http.server, json, os, pathlib, random, re, shutil, signal, socket, subprocess, sys, threading, time, urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
WORK = ROOT / "build/dashboard"
GO, SB, BLOOD = ROOT / "build/go/go-proxy", ROOT / "build/go/nonet.sb", WORK / "server"
HOME = WORK / "arena"
V8, V0 = "/v8/management/", "/v0/management/"
FAR = "2030-01-01T00:00:00Z"
ap = argparse.ArgumentParser()
ap.add_argument("--random", type=int, default=20); ap.add_argument("--steps", type=int, default=40)
ap.add_argument("--seed", type=int, default=1); ap.add_argument("--first", type=int, default=0); ap.add_argument("--only", default=""); ap.add_argument("-v", action="store_true")
opt = ap.parse_args()
signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
HOLD = open(WORK / "arena.lock", "w")
fcntl.flock(HOLD, fcntl.LOCK_EX)  # One at a time: they share the arena.


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def jwt(d):
    e = lambda x: base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()
    return f"{e({'alg': 'none'})}.{e(d)}.sig"


class Echo(http.server.BaseHTTPRequestHandler):
    """The upstream for api-call: it says back what it was sent, and keeps it."""
    protocol_version = "HTTP/1.1"
    seen = []

    def log_message(self, *_): pass

    def any(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        h = {k.lower(): v for k, v in self.headers.items()}
        Echo.seen.append((self.command, self.path, {k: v for k, v in h.items() if k not in ("connection", "accept-encoding", "content-length", "user-agent")}, body.decode("utf8", "replace")))
        if self.path.startswith("/registry"):
            out = json.dumps({"schema_version": 1, "plugins": [{"id": "p1", "name": "One <b>", "description": "d", "author": "a", "version": "1.0", "repository": "https://github.com/o/r", "tags": ["x", "y"]}]}).encode()
        elif self.path.startswith("/drop"):
            self.close_connection = True; return
        else: out = json.dumps({"path": self.path, "said": body.decode("utf8", "replace")}).encode() if "bytes" not in self.path else b"\xff\x00raw"
        self.send_response_only(int(self.path[8:11]) if self.path.startswith("/status/") else 200); self.send_header("Date", "Thu, 24 Dec 2026 00:00:00 GMT")
        self.send_header("X-One", "1"); self.send_header("X-One", "2"); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(out)))
        self.end_headers(); self.wfile.write(out)
    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = any


class Srv(http.server.ThreadingHTTPServer): daemon_threads = True


Srv.handle_error = lambda *_: None
echo = Srv(("127.0.0.1", 0), Echo); threading.Thread(target=echo.serve_forever, daemon=True).start()
UP = f"http://127.0.0.1:{echo.server_port}"
PORT = free()
AUTH, CONF, LOGS, PANEL = HOME / "auth", HOME / "config.yaml", HOME / "auth/logs", HOME / "static/management.html"
CL, CL2, CX, AG = "claude-a@example.com.json", "claude-b@example.com.json", "codex-c@example.com-plus.json", "antigravity-d_example_com.json"
FILES = {
    CL: {"type": "claude", "email": "a@example.com", "access_token": "tok-a-secret", "refresh_token": "ref-a-secret", "expired": FAR, "last_refresh": "2026-12-24T00:00:00Z", "account_uuid": "acc-a", "organization_uuid": "org-a", "organization_type": "claude_max", "rate_limit_tier": "t20"},
    CL2: {"type": "claude", "email": "b@example.com", "access_token": "tok-b-secret", "refresh_token": "ref-b-secret", "expired": FAR, "priority": 5, "note": "spare", "disabled": True, "weight": 3},
    CX: {"type": "codex", "email": "c@example.com", "access_token": jwt({"exp": 1893456000}), "refresh_token": "ref-c-secret", "account_id": "acct-c", "expired": FAR,
         "id_token": jwt({"email": "c@example.com", "https://api.openai.com/auth": {"chatgpt_account_id": "acct-c", "chatgpt_plan_type": "plus", "chatgpt_subscription_active_until": "2027-01-01"}})},
    AG: {"type": "antigravity", "email": "d@example.com", "access_token": "tok-d-secret", "refresh_token": "ref-d-secret", "expired": FAR, "project_id": "my-project-1", "expires_in": 3599, "timestamp": 1767225600000},
}
CONFIG = f"""config-version: 8
server:
  host: 127.0.0.1
  port: {PORT}
access:
  api-keys: [client-key, client-key-2] # both keys
management:
  secret-key: admin-key
  disable-auto-update-panel: true
oauth:
  auth-dir: {AUTH}
  excluded-models:
    claude: ["claude-3-*"]
observability:
  logs:
    logging-to-file: true
plugins:
  store-sources: ["{UP}/registry.json", "http://127.0.0.1:1/r.json"]
  store-auth: [{{match: "{UP}/", type: none, allow-insecure: true}}]
# upstream keys
api-keys:
  claude:
    - name: c
      base-url: {UP}
      keys:
        - api-key: ck-1
        - api-key: ck-2
          prefix: x
          proxy-url: direct
  codex:
    - name: x
      base-url: {UP}
      keys:
        - api-key: xk-1
  gemini:
    - name: g
      base-url: {UP}
      headers: {{X-Team: one}}
      keys:
        - api-key: gk-1
          connection-pool: {{enabled: true, idle-conn-timeout: 30s}}
"""


def lay_out():
    shutil.rmtree(HOME, ignore_errors=True)
    for d in (AUTH, HOME / "static"): d.mkdir(parents=True)
    AUTH.chmod(0o700)
    for n, d in FILES.items(): (AUTH / n).write_text(json.dumps(d))
    PANEL.write_text("<!doctype html><title>panel</title>")
    CONF.write_text(CONFIG)


def set_logs():
    """Logs that both sides find the same: Go writes its own while it runs, so these replace them."""
    LOGS.mkdir(exist_ok=True)
    for f in LOGS.iterdir(): f.unlink()
    old = [f"[2026-12-20 10:00:{i:02}] [--------] [info ] line {i}" for i in range(40)]
    (LOGS / "main-2026-12-21T00-00-00.log").write_text("\n".join(old[:25]) + "\n")
    (LOGS / "main-2026-12-22T00-00-00.log").write_text("\n".join(old[25:]) + "\n  more of line 39\n")
    (LOGS / "error-v1-messages-2026-12-22T101112-aaaa1111.log").write_text("bad request\n")
    (LOGS / "error-v1-messages-2026-12-22T101113-bbbb2222.log").write_text("worse request\n")
    (LOGS / "v1-messages-2026-12-22T101112_2-cccc3333.log").write_text("second\n"); (LOGS / "v1-messages-2026-12-22T101112-cccc3333.log").write_text("first\n")
    for i, f in enumerate(sorted(LOGS.iterdir())): os.utime(f, (1798000000 + 10 * (i // 2 if "cccc" in f.name else i),) * 2)


def call(m, path, body=None, h={}, key="admin-key"):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    hh = {"Authorization": "Bearer " + key} if key else {}
    if body is not None and not isinstance(body, (bytes, str)): body = json.dumps(body); hh["Content-Type"] = "application/json"
    hh.update(h)
    c.request(m, path, body.encode() if isinstance(body, str) else body, hh)
    r = c.getresponse(); b = r.read(); c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, b


TIMEY = {"observed_at", "created_at", "updated_at", "modtime", "adopted_at", "retry_at", "next_refresh_after", "occurred_at", "last_refresh", "last_renewal_verified_at", "latest-timestamp", "modified"}
WORDY = [r"(request_failed)", r"(invalid request body: )", r"(plugin_store_registry_failed)", r"(request https?://raw)"]


class Ids:
    """Names each random id by the order it first turned up in, so two runs can be told alike."""
    def __init__(self): self.names = {}
    def sub(self, s):
        def f(m): return self.names.setdefault(m[0], f"<id{len(self.names)}>")
        return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])|(?<=state=)[\w-]{20,}|(?<=\"state\": \")[\w-]{20,}|(?<=\"state\":\")[\w-]{20,}|(?<=\\\"state\\\": \\\")[\w-]{20,}", f, s)


def settle(v, key=""):
    if isinstance(v, dict):
        out = {k: ("<time>" if k in TIMEY and x not in (None, 0) else settle(x, k)) for k, x in v.items()}
        if key == "recent_requests": out.pop("time", None)
        if "error" in out and isinstance(out["error"], str) and "message" in out and re.match("request_failed|plugin_store_registry_failed", out["error"]): out["message"] = "<words>"
        if "source_errors" in out: out["source_errors"] = len(out["source_errors"])
        return out
    if isinstance(v, list):
        out = [settle(x, key) for x in v]
        return sorted(out, key=lambda x: re.sub("[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-f]{64}", "", json.dumps(x, sort_keys=True)) + json.dumps(x, sort_keys=True)) if key in ("accounts", "results") else out
    if isinstance(v, str):
        if key == "status_message" and v == "disabled via management API": return ""
        if key == "message": v = re.sub(r"(cannot unmarshal !!\w+) `[^`]*`", r"\1", v)
        if key == "error":
            if re.search("dial |lookup |refresh was not sent|refresh failed|Failed to exchange", v): return "<words>"
            for w in WORDY:
                m = re.search(w, v)
                if m: return m[1] + "<words>"
        if key == "url" and "code_challenge=" in v: return re.sub(r"(code_challenge=)[^&]+", r"\1<challenge>", v)
        if key == "next-cursor" and v:
            d = json.loads(base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))); return d
    return v


def view(ids, st, h, b):
    kind = h.get("content-type", "")
    if "json" in kind and b:
        try: b = json.dumps(settle(json.loads(b)), sort_keys=True)
        except ValueError: b = b.decode("utf8", "replace")
    else: b = b.decode("utf8", "replace")
    if "yaml" in kind: b = yaml_view(b)
    keep = {k: h[k] for k in ("location", "content-disposition", "etag", "cache-control", "x-cpa-server-id", "access-control-allow-headers", "x-content-type-options") if k in h}
    return ids.sub(json.dumps({"status": st, "type": kind, "headers": keep, "body": b}))


def yaml_view(text):
    """Go adds the sections of a client profile in no fixed order. Everything else must match to the byte."""
    lines = text.split("\n"); out = []; i = 0
    while i < len(lines):
        out.append(lines[i]); i += 1
        if lines[i - 1].rstrip() == "access:":
            blocks = []
            while i < len(lines) and (lines[i].startswith(" ") ):
                if re.match(r"^ {2,4}\S", lines[i]) and not re.match(r"^ {2,4}- ", lines[i]) and (not blocks or len(lines[i]) - len(lines[i].lstrip()) == len(blocks[0][0]) - len(blocks[0][0].lstrip())): blocks.append([])
                if not blocks: blocks.append([])
                blocks[-1].append(lines[i]); i += 1
            out += [x for b in sorted(blocks) for x in b]
    return "\n".join(out)


def untouched(n, raw):
    if n not in FILES: return False
    try: d = json.loads(raw)
    except ValueError: return False
    return d == FILES[n] or "disabled" not in FILES[n] and d == {**FILES[n], "disabled": False}


def disk(ids):
    out = {"config.yaml": ids.sub(yaml_view(CONF.read_text()))}
    for p in sorted(AUTH.rglob("*")):
        n = str(p.relative_to(AUTH))
        if p.is_dir() or n.endswith(".lock") or n.startswith(("logs", "kv.db", ".codex-refresh", ".claude-refresh")) or n.startswith(".oauth"): continue
        raw = p.read_text()
        out[n] = ids.sub(raw) + f" mode {p.stat().st_mode & 0o777:o}" if not untouched(n, raw) else "as it was"
    return out


class Run:
    """One side's run: `do` sends a request and writes down what came back."""
    def __init__(self, go, steps, quiet=True):
        self.go, self.ids, self.log, self.ctx = go, Ids(), [], {}
        lay_out()
        if go: self.start(["sandbox-exec", "-f", str(SB), str(GO), "--config", str(CONF)])
        else:
            # Go gives the file an id and hashes the key when it starts. Blood's proxy does that before this
            # package is asked anything, so its run starts from the file as Go left it.
            CONF.write_text(PREPARED["config"]); (WORK / "catalog.json").write_text(json.dumps(PREPARED["catalog"]))
            self.start([str(BLOOD), str(PORT), str(CONF), str(AUTH), str(LOGS), str(PANEL), str(WORK / "catalog.json")])
        try:
            if go and "catalog" not in PREPARED:
                ch = {c: json.loads(call("GET", V8 + "routing/model-definitions/" + c)[2]).get("models", []) for c in ("claude", "codex", "antigravity", "gemini")}
                PREPARED["catalog"] = {"channels": ch, "served": {n: json.loads(call("GET", V8 + "credentials/models?name=" + n)[2])["models"] for n in FILES}}
            if go: PREPARED["config"] = CONF.read_text()
            set_logs(); Echo.seen.clear()
            for s in steps: s(self)
        finally:
            self.proc.terminate(); self.proc.wait(20)

    def start(self, argv):
        self.out = open(WORK / ("go.log" if self.go else "blood.log"), "w")
        self.proc = subprocess.Popen(argv, env={"PATH": os.environ["PATH"], "HOME": str(HOME), "TMPDIR": str(HOME)}, stdout=self.out, stderr=self.out, cwd=HOME)
        for _ in range(300):
            try:
                if call("GET", V8 + "server/server-id")[0] == 200: break
            except OSError: pass
            if self.proc.poll() is not None: sys.exit(f"it stopped: see {self.out.name}")
            time.sleep(.05)
        time.sleep(.5 if self.go else .05)

    def do(self, m, path, body=None, h={}, key="admin-key", v0=False, raw=False, wait=False):
        full = path if raw else (V0 if v0 else V8) + path
        st, hh, b = call(m, full, body, h, key)
        if "config/access" in full: b = re.sub(rb"line \d+: cannot", b"line: cannot", b)
        if "api-call" in full:
            if self.go: b = b.replace(b"tok-a-secret", b"$TOKEN$")
            elif any(d["access_token"].encode() in b for d in FILES.values()): sys.exit("Blood gave away a token: " + path)
        self.log.append((f"{m} {full} {body if isinstance(body, (str, bytes)) else json.dumps(body) if body is not None else ''}"[:200], view(self.ids, st, hh, b)))
        if wait and self.go: time.sleep(wait)
        return st, hh, b

    def look(self, name):
        if self.go: time.sleep(.35)
        if opt.v: (WORK / f"dump-{'go' if self.go else 'blood'}-{len(self.log)}.yaml").write_text(CONF.read_text())
        for k, v in disk(self.ids).items(): self.log.append((f"disk after {name}: {k}", v))

    def upstream(self, name):
        self.log.append((f"upstream after {name}", json.dumps(sorted(Echo.seen, key=str), sort_keys=True))); Echo.seen.clear()


PREPARED = {}
exec((pathlib.Path(__file__).parent / "steps.py").read_text())


def compare(name, steps):
    a, b = Run(True, steps), Run(False, steps)
    bad = 0
    for (n, x), (n2, y) in zip(a.log, b.log):
        same = x == y or alike(x, y) or meant(x, y)
        TALLY[0] += 1; TALLY[1] += same
        if not same:
            bad += 1
            print(f"\n* {name}: {a.ids.sub(n)}")
            if x[:1] == "{" and y[:1] == "{" and not n.startswith("disk"):
                p, q = json.loads(x), json.loads(y)
                for k in p:
                    if p[k] != q[k]:
                        if opt.v: print("   ", k, p[k], "\n   ", q[k])
                        try: pb, qb = json.loads(p[k]), json.loads(q[k])
                        except (TypeError, ValueError): print(f"    {k}\n      go    {str(p[k])[:1500]}\n      blood {str(q[k])[:1500]}"); continue
                        show_diff(k, pb, qb)
            else: print(f"      go    {x[:1800]}\n      blood {y[:1800]}")
    if len(a.log) != len(b.log): print(f"\n* {name}: {len(a.log)} answers from Go, {len(b.log)} from Blood"); bad += 1
    return bad


def meant(x, y):
    """Where the owner decided on 25 December 2026 to differ from Go: "answers from the management API that hold tokens,
    keys or config carry `Cache-Control: no-store`", and only wrong keys count towards the lockout, not missing ones."""
    try: p, q = json.loads(x), json.loads(y)
    except ValueError: return False
    if not (isinstance(p, dict) and isinstance(q, dict) and "headers" in p and "headers" in q): return False
    if "cache-control" not in p["headers"] and q["headers"].get("cache-control") == "no-store": del q["headers"]["cache-control"]
    return p == q or alike(json.dumps(p), json.dumps(q))


def alike(x, y):
    """Keys that are random ids sort differently on each side."""
    try:
        p, q = json.loads(x), json.loads(y)
        return {**p, "body": json.loads(p["body"])} == {**q, "body": json.loads(q["body"])}
    except (TypeError, ValueError, KeyError): return False


def show_diff(at, p, q):
    if isinstance(p, dict) and isinstance(q, dict):
        for k in sorted(set(p) | set(q)):
            if p.get(k, "(absent)") != q.get(k, "(absent)"): show_diff(f"{at}.{k}", p.get(k, "(absent)"), q.get(k, "(absent)"))
    elif isinstance(p, list) and isinstance(q, list) and len(p) == len(q):
        for i, (x, y) in enumerate(zip(p, q)):
            if x != y: show_diff(f"{at}[{i}]", x, y)
    else: print(f"    {at}\n      go    {json.dumps(p)[:700]}\n      blood {json.dumps(q)[:700]}")


TALLY = [0, 0]
bad = 0
for name, steps in SCENES:
    if opt.only and opt.only not in name: continue
    n = compare(name, steps); bad += n
    print(f"{name}: {'same' if not n else f'{n} different'}", flush=True)
for i in range(opt.first, opt.random):
    if opt.only and opt.only != "random": break
    seed = opt.seed * 1000 + i
    n = compare(f"random {seed}", random_steps(random.Random(seed), opt.steps)); bad += n
    print(f"random {seed}: {'same' if not n else f'{n} different'}", flush=True)
print(f"{TALLY[1]} of {TALLY[0]} answers and files the same")
sys.stdout.flush(); os._exit(bool(bad))  # Not waiting for connections the proxies left open.

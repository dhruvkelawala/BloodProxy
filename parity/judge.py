#!/usr/bin/env python3
"""Runs CLIProxyAPI and another proxy through the same scenes in a pretend internet and compares everything:
what each client got, what each provider was sent, and what is left in the account files.

    parity/judge.py [--other CMD] [--only GLOB] [-v]

Compaction scenes use Python cryptography to authenticate and compare the sealed summaries.
CMD starts the other proxy; {config} stands for the config file. The default is build/blood-cliproxy.
`--other go` judges Go against itself, which has to come out all the same, or the judge is wrong. Only "signed out
token" may differ then: Go sometimes renews twice there, which the other proxy may not.
Exits 0 when every scene matches, apart from the differences `meant` or `compare` gives a reason for.
"""
import argparse, base64, concurrent.futures as cf, fcntl, fnmatch, gzip, hashlib, http.client, json, os, pathlib, random, re, signal, socket, subprocess, sys, tempfile, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from world import *

ROOT = pathlib.Path(__file__).resolve().parent.parent
SANDBOX, GO = ROOT / "build/go/nonet.sb", ROOT / "build/go/go-proxy"

# Differences meant to stay. Codex stays undisguised; Claude OAuth disguises as Claude Code, and Antigravity as Google's desktop app.
OWN_CODEX = "Go calls every client codex-tui; ours keeps the client's own name, or says blood-proxy when it gave none"


def said(blocks): return [b.get("text", "") for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []


def torn(go, other):
    """Whether the only difference between two streams is half an event that Go passed on before the error. If that was
    the first event, nothing had reached the client yet, and ours may have had a whole answer from another try."""
    if not isinstance(go, list) or not isinstance(other, list) or not all(isinstance(e, dict) for e in go + other) or len(go) < 2: return False
    half = [i for i, e in enumerate(go) if e.get("event") != "error" and isinstance(e.get("data"), str)]
    if half != [len(go) - 2] or go[-1].get("event") != "error": return False
    return go[:-2] + go[-1:] == other or (len(go) == 2 and other == shape(as_stream(claude_events("claude-opus-5-6"))))


def reachable_menu(at, go, other):
    """Only the unsupported providers may disappear. Preserve every remaining entry and its order."""
    if not re.fullmatch(r"client\.\d+\.body\.(data|models|last_id)", at): return False
    if at.endswith(".last_id"):
        # Last two display names in the judge's fixed menus, with and without Claude's menu spelling.
        cloak = lambda name: "claude-fable-5-dd-" + name[::-1]
        return any((go, other) == (spell("gemini-helium-high"), spell("gpt-6-chat-thinking")) for spell in (str, cloak))
    if not isinstance(go, list) or not isinstance(other, list) or not other or len(go) <= len(other): return False
    if not all(isinstance(m, dict) for m in go + other): return False
    if at.endswith(".data"):
        if not all("max_input_tokens" in m and "id" in m for m in go): return False
        kept = [m for m in go if m.get("owned_by") != "antigravity"]
    elif all(str(m.get("name")).startswith("models/") for m in go):
        kept = [m for m in go if not m["name"].startswith(("models/claude-", "models/gpt-", "models/codex-"))]
    elif all(isinstance(m.get("slug"), str) and type(m.get("priority")) is int for m in go):
        kept, gap = [], 0
        for m in go:
            if m["slug"].startswith("gemini-"): gap += 100
            else: kept.append({**m, "priority": m["priority"] - gap})
    else: return False
    return not list(differences(kept, other))


def meant(at, go, other):
    """Why a difference is meant to be there, or "" when it isn't. It looks at the values, not only the field."""
    if at.endswith(".headers.user-agent") and at.startswith("provider."):
        if str(go).startswith("codex-tui/"): return OWN_CODEX
        if str(go).startswith("CLIProxyAPI/") and str(other).startswith("blood-proxy/"): return "each proxy says its own name"
    if at.startswith("left.files.") and isinstance(go, str) and re.sub(r'"cpa_signature_cache_grant(_binding)?": "[^"]*", ', "", go) == other: return "Go marks the account file for a signature cache of its own, which nothing else reads"
    if at.endswith(".headers.x-cpa-support-plugin"): return "this proxy has no plugins and says so"
    if at.endswith(".headers.originator") and go == "codex-tui": return OWN_CODEX
    if at.startswith("provider.") and at.endswith(".body.metadata") and go == {"user_id": "<hex>"} and other == "(absent)": return "Go invents a user id for clients that aren't Claude Code"
    # The owner, 2026-12-25: "answers from the management API that hold tokens, keys or config carry `Cache-Control: no-store`".
    if re.fullmatch(r"client\.\d+\.headers\.cache-control", at) and go == "(absent)" and other == "no-store": return "answers that hold tokens, keys or config aren't for a browser to keep"
    # The owner, 2026-12-25: a half event isn't passed on, and the dashboard doesn't offer what this proxy can't do.
    if at.startswith("client.") and at.endswith(".body") and torn(go, other): return "Go passes on half an event when Claude's connection breaks, and a client that reads JSON trips over it"
    if at.startswith("client.") and at.endswith(".siwc_bind_supported") and go is True and other is False: return "a second Codex sign-in can't be added here, so the dashboard doesn't offer it"
    if reachable_menu(at, go, other): return "#11, the owner: leave models out of a list whose clients can't use them"
    return ""


SESSION = "11111111-2222-4333-8444-555555555555"
DEVICE = hashlib.sha256(b"device").hexdigest()


def claude_code(session=SESSION, **extra):
    return {"authorization": "Bearer client-key", "content-type": "application/json", "accept": "application/json", "user-agent": "claude-cli/2.1.354 (external, cli)", "x-app": "cli",
            "anthropic-version": "2023-06-01", "anthropic-dangerous-direct-browser-access": "true", "x-claude-code-session-id": session, "x-client-request-id": "aaaaaaaa-0000-4000-8000-000000000001",
            "anthropic-beta": "claude-code-20250219,interleaved-thinking-2025-05-14,context-management-2025-06-27,prompt-caching-scope-2026-01-05",
            "x-stainless-lang": "js", "x-stainless-package-version": "0.94.0", "x-stainless-os": "MacOS", "x-stainless-arch": "arm64", "x-stainless-runtime": "node", "x-stainless-runtime-version": "v24.3.0",
            "x-stainless-retry-count": "0", "x-stainless-timeout": "600", **extra}


def message(text="hello", session=SESSION, **extra):
    return {"model": "claude-opus-5-6", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
            "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=cli; cch=00000;"}, {"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude.", "cache_control": {"type": "ephemeral"}}],
            "tools": [{"name": "Bash", "description": "Run a command", "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}],
            "metadata": {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": session})}, "max_tokens": 32000, "thinking": {"type": "adaptive"}, "stream": True, **extra}


def codex_cli(session=SESSION, **extra):
    return {"authorization": "Bearer client-key", "content-type": "application/json", "accept": "text/event-stream", "user-agent": "codex_cli_rs/0.152.0 (Mac OS 27.0.0; arm64) ghostty", "originator": "codex_cli_rs",
            "version": "0.152.0", "session_id": session, "session-id": session, "thread-id": session, "x-codex-window-id": session + ":0", "x-codex-turn-metadata": json.dumps({"session_id": session, "turn_id": "t1"}), **extra}


def response(text="hello", session=SESSION, **extra):
    return {"model": "gpt-6.1-sol", "instructions": "You are Codex.", "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}],
            "tools": [{"type": "function", "name": "shell", "description": "Run", "strict": False, "parameters": {"type": "object", "properties": {"command": {"type": "array", "items": {"type": "string"}}}, "required": ["command"]}}],
            "tool_choice": "auto", "parallel_tool_calls": False, "reasoning": {"effort": "high", "summary": "auto"}, "store": False, "stream": True, "include": ["reasoning.encrypted_content"], "prompt_cache_key": session, **extra}


KEY = {"authorization": "Bearer client-key", "content-type": "application/json"}
CHAT = {"messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "hello"}]}
GEMINI = {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]}
GEN = "/v1beta/models/gemini-4-neon:"


PORTS = {}
def free_port():
    """A port nobody listens on, from below the ones the system gives to outgoing connections: one of those could
    take it before the proxy does. Two judges may run at once, so a lock keeps it for this one."""
    while True:
        port = random.SystemRandom().randrange(20_000, 45_000)
        lock = open(pathlib.Path(tempfile.gettempdir()) / f"judge-port-{port}", "w")
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: lock.close(); continue
        with socket.socket() as s:
            try: s.bind(("127.0.0.1", port)); PORTS[port] = lock; return port
            except OSError: lock.close()


class Under:
    """One proxy under test, with a world of its own."""

    def __init__(self, cmd, config="", logins=(("claude-a", "claude"), ("claude-b", "claude"), ("codex-a", "codex"), ("google-a", "antigravity")), lasts=36_000, lead="sk-ant-oat01-", before=None, swap=(), docs={}):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="judge-"))
        (self.dir / "auth").mkdir()
        self.world, self.cmd = World(self.dir, lead), cmd
        self.docs = {a: self.world.login(self.dir / "auth", a, p, lasts) for a, p in logins}
        for a, more in docs.items():   # changes to account files
            f = self.dir / "auth" / f"{a}.json"; f.write_text(json.dumps(json.loads(f.read_text()) | more))
        if before: before(self.world)
        self.port = free_port()
        self.config = self.dir / "config.yaml"
        self.config.write_text(f"""config-version: 8
server:
  host: 127.0.0.1
  port: {self.port}
  server-id: 6f1c1a52-3f7e-4a57-9d0e-0a3b8f1f2c11
access:
  api-keys: [client-key, pinned-key]
{config.replace('REF-B', self.docs.get('claude-b', {}).get('account_ref', ''))}management:
  secret-key: admin-key
  disable-auto-update-panel: true
oauth:
  auth-dir: {self.dir}/auth
requests:
  proxy-url: "{self.world.url}"
routing:
  session-affinity: true
  retry:
    request-retry: 1
    max-retry-interval: 2
""")
        for old, new in swap:   # changes to the config above
            text = self.config.read_text(); assert old in text; self.config.write_text(text.replace(old, new))
        self.start()

    def start(self, env_extra=None):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "TMPDIR": str(self.dir), "SSL_CERT_FILE": str(self.dir / "ca.pem"), "GODEBUG": "x509sslcertoverrideplatform=1"}
        if env_extra: env.update(env_extra)
        self.log = open(self.dir / "log", "ab")
        self.proc = subprocess.Popen(["sandbox-exec", "-f", str(SANDBOX), *[a.replace("{config}", str(self.config)) for a in self.cmd]], env=env, stdout=self.log, stderr=self.log, cwd=self.dir)
        for _ in range(400):
            if self.proc.poll() is not None: raise RuntimeError(f"it stopped at once; see {self.dir}/log")
            if self.call("GET", "/v1/models", headers=KEY, note=False)["status"] == 200: break
            time.sleep(0.05)
        else: raise RuntimeError(f"it never answered; see {self.dir}/log")
        time.sleep(1.0)  # both read their model lists in the background
        if self.proc.poll() is not None: raise RuntimeError(f"it stopped, and something else answers on its port; see {self.dir}/log")

    def call(self, method, path, body=None, headers=None, note=True, leave_after=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        try:
            c.request(method, path, data, KEY if headers is None else headers)
            r = c.getresponse()
            if leave_after:
                got = r.read1(leave_after); c.sock.close()
                return {"status": r.status, "left": len(got) > 0}
            try: out, whole = r.read(), True
            except http.client.IncompleteRead as e: out, whole = e.partial, False
            return {"status": r.status, "headers": {k.lower(): v for k, v in r.getheaders()}, "body": out, "whole": whole}
        except (OSError, http.client.HTTPException) as e: return {"status": type(e).__name__, "headers": {}, "body": b"", "whole": False}
        finally: c.close()

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try: self.proc.wait(15)
            except subprocess.TimeoutExpired: self.proc.kill(); return "had to be killed"
        return "stopped"


# ---- scenes: each drives one proxy and answers what a client saw
SCENES = {}


def scene(**setup):
    def add(f): SCENES[f.__name__.replace("_", " ")] = (f, setup); return f
    return add


@scene()
def small_pages(p): return [p.call(m, path, headers=h) for m, path, h in [("GET", "/", {}), ("HEAD", "/", {}), ("GET", "/healthz", {}), ("HEAD", "/healthz", {}), ("HEAD", "/api/hello", {}), ("GET", "/nowhere", {}), ("PUT", "/v1/messages", KEY),
                                                                       ("OPTIONS", "/v1/messages", {"origin": "http://x.example"})]]
@scene()
def who_may_call(p): return [p.call("POST", path, message(stream=False), {**claude_code(), "authorization": "", **h}) for path, h in [("/v1/messages", {}), ("/v1/messages", {"authorization": "Bearer nope"}), ("/v1/messages", {"x-api-key": "client-key"}),
                             ("/v1/messages", {"x-goog-api-key": "client-key"}), ("/v1/messages?key=client-key", {}), ("/v1/messages?auth_token=client-key", {}), ("/v1/messages", {"authorization": "client-key"}), ("/v1/messages", {"authorization": "Bearer nope", "x-api-key": "client-key"})]]
@scene(only=("client",))
def header_bytes_and_json_signature(p):
    out = []
    value = "caf\xe9\xff\x85"
    for path, body, headers, passed in [
            ("/v1/messages", message(stream=False), claude_code(), "x-client-app"),
            ("/v1/responses", response(), codex_cli(), "x-codex-window-id")]:
        raw = json.dumps(body).encode()
        for data, extra in [(raw, {passed: value, "x-project": value}), (b"\xef\xbb\xbf" + raw, {})]:
            if path == "/v1/messages":
                p.world.push(CLAUDE, ("status", 200, claude_events(body["model"])[0][1]["message"]))
            before = len(p.world.work())
            r = p.call("POST", path, data, {**headers, **extra})
            saw(r["status"] == 200 and len(p.world.work()) > before, "an accepted request")
            if extra:
                sent = [(k.lower(), v) for k, v in p.world.work()[-1]["headers"]]
                saw((passed, value) in sent, "the original header bytes at the provider")
            out.append(r)
    return out


@scene()
def claude_code_stream(p): return [p.call("POST", "/v1/messages?beta=true", message(), claude_code())]
@scene()
def claude_code_whole(p): return [p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code())]
@scene()
def claude_code_parent_session(p):
    parent = "77777777-2222-4333-8444-555555555555"
    body = message(stream=False, metadata={"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION, "parent_session_id": parent, "custom": "drop"})})
    return [p.call("POST", "/v1/messages?beta=true", body, claude_code())]
@scene()
def claude_code_subagent_interleave(p):
    more = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}, {"role": "user", "content": "more"}]
    return [
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code()),
        p.call("POST", "/v1/messages?beta=true", message(text="sub task", stream=False), claude_code(**{"x-claude-code-agent-id": "agent-1"})),
        p.call("POST", "/v1/messages?beta=true", message(stream=False, messages=more), claude_code()),
    ]
@scene()
def claude_code_sdk_entrypoint(p):
    body = message(stream=False)
    body["system"][0]["text"] = "x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=sdk-cli; cch=00000;"
    return [p.call("POST", "/v1/messages?beta=true", body, claude_code())]
@scene()
def claude_code_no_billing(p):
    out = []
    for sys_val in ("You are Claude Code, Anthropic's official CLI for Claude.", [{"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude.", "cache_control": {"type": "ephemeral"}}], [], None):
        body = message(stream=False, system=sys_val)
        if sys_val is None: body.pop("system")
        out.append(p.call("POST", "/v1/messages?beta=true", body, claude_code()))
    return out
@scene()
def claude_code_non_native_ua(p):
    return [
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code(**{"user-agent": "claude-cli/2.1.354 (external, sdk-py)"})),
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code(**{"user-agent": "claude-cli/2.1.354 (external, remote)"})),
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code(**{"user-agent": "claude-cli/2.1.300 (external, cli)"})),
    ]
@scene(lead="sk-ant-api03-", logins=(("claude-a", "claude"),))
def claude_login_api_token(p):
    return [p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 50, "messages": [{"role": "user", "content": "hello"}]}, {**KEY, "user-agent": "pi/1.7.0", "anthropic-version": "2023-06-01"})]
@scene()
def claude_code_side_no_billing(p):
    probe = {"model": "claude-opus-5-6", "max_tokens": 1, "messages": [{"role": "user", "content": "quota"}], "metadata": {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION})}}
    title = {"model": "claude-haiku-4-5-20251001", "max_tokens": 1024, "messages": [{"role": "user", "content": "<session>\nfix bug\n</session>"}], "metadata": probe["metadata"],
             "system": [{"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude."}, {"type": "text", "text": "Return a short title"}],
             "output_config": {"format": {"type": "json_schema", "schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}}}}
    pi_probe = {"model": "claude-opus-5-6", "max_tokens": 1, "messages": [{"role": "user", "content": "test"}]}
    return [
        p.call("POST", "/v1/messages?beta=true", probe, claude_code()),
        p.call("POST", "/v1/messages?beta=true", title, claude_code()),
        p.call("POST", "/v1/messages", pi_probe, {**KEY, "user-agent": "pi/1.7.0", "anthropic-version": "2023-06-01"}),
    ]
@scene()
def claude_code_missing_code_beta(p):
    return [
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code(**{"anthropic-beta": "interleaved-thinking-2025-05-14"})),
        p.call("POST", "/v1/messages?beta=true", message(stream=False), claude_code(**{"anthropic-beta": ""})),
    ]
@scene()
def claude_code_h45_helpers(p):
    core = "oauth-2025-04-20,interleaved-thinking-2025-05-14,redact-thinking-2026-02-12,thinking-token-count-2026-05-13,context-management-2025-06-27,prompt-caching-scope-2026-01-05"
    uid = {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION}, separators=(",", ":"))}
    h_base = lambda beta: claude_code(**{
        "accept": "application/json", "accept-encoding": "gzip, deflate, br, zstd",
        "anthropic-dangerous-direct-browser-access": "true",
        "x-stainless-lang": "js", "x-stainless-runtime": "node", "x-stainless-retry-count": "0",
        "x-stainless-timeout": "600", "x-stainless-package-version": "0.128.0",
        "x-stainless-runtime-version": "v26.12.1", "x-stainless-os": "MacOS", "x-stainless-arch": "arm64",
        "anthropic-beta": beta,
    })
    minimal = {"model": "claude-haiku-4-5-20251001", "max_tokens": 1, "messages": [{"role": "user", "content": "quota"}], "metadata": uid}
    title280 = {"model": "claude-haiku-4-5-20251001", "max_tokens": 80, "messages": [{"role": "user", "content": "title"}], "metadata": uid, "output_config": {"format": {"type": "json_schema", "schema": {"type": "object"}}}}
    return [
        p.call("POST", "/v1/messages?beta=true", minimal, h_base(core)),
        p.call("POST", "/v1/messages?beta=true", title280, h_base(core + ",structured-outputs-2025-12-15,server-side-fallback-2026-06-01,fallback-credit-2026-06-01,cache-diagnosis-2026-04-07")),
    ]
@scene()
def claude_code_h55_helpers(p):
    uid = {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION}, separators=(",", ":"))}
    h55 = lambda beta, ua="claude-cli/2.1.345 (external, sdk-ts, agent-sdk/0.3.276)": claude_code(**{
        "user-agent": ua, "accept": "application/json", "accept-encoding": "gzip, deflate, br, zstd",
        "anthropic-dangerous-direct-browser-access": "true",
        "x-stainless-lang": "js", "x-stainless-runtime": "node", "x-stainless-retry-count": "0",
        "x-stainless-timeout": "600", "x-stainless-package-version": "0.128.0",
        "x-stainless-runtime-version": "v26.12.1", "x-stainless-os": "MacOS", "x-stainless-arch": "arm64",
        "anthropic-beta": beta,
    })
    b_title = "interleaved-thinking-2025-05-14,thinking-token-count-2026-05-13,context-management-2025-06-27,prompt-caching-scope-2026-01-05,per-turn-control-2026-07-01,mid-conversation-tool-changes-2026-07-01,inline-tools-2026-09-15,advisor-tool-2026-03-01,structured-outputs-2025-12-15,extended-cache-ttl-2025-04-11"
    b_search = "interleaved-thinking-2025-05-14,thinking-token-count-2026-05-13,context-management-2025-06-27,prompt-caching-scope-2026-01-05,per-turn-control-2026-07-01,mid-conversation-tool-changes-2026-07-01,inline-tools-2026-09-15,advisor-tool-2026-03-01,effort-2025-11-24,dangerous-tool-use-2026-09-03,extended-cache-ttl-2025-04-11"
    title = {"model": "claude-haiku-5-5", "max_tokens": 80, "messages": [{"role": "user", "content": [{"type": "text", "text": "name session"}]}],
             "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.304.c80; cc_entrypoint=sdk-ts"}, {"type": "text", "text": "You are a Claude agent, built on Anthropic's Claude Agent SDK."}, {"type": "text", "text": "You are naming a coding session so the user can pick it out of a long list of sessions."}],
             "tools": [], "metadata": uid, "output_config": {"format": {"type": "json_schema", "schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"], "additionalProperties": False}}}}
    search = {"model": "claude-haiku-5-5", "max_tokens": 1024, "messages": [{"role": "user", "content": [{"type": "text", "text": "search query"}]}],
              "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.304.2e0; cc_entrypoint=sdk-ts"}, {"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude, running within the Claude Agent SDK."}, {"type": "text", "text": "Perform web search."}],
              "tools": [{"type": "web_search_20250305", "name": "web_search"}], "metadata": uid}
    return [
        p.call("POST", "/v1/messages?beta=true", title, h55(b_title)),
        p.call("POST", "/v1/messages?beta=true", search, h55(b_search)),
    ]
@scene()
def claude_code_helper_near_misses(p):
    core = "oauth-2025-04-20,interleaved-thinking-2025-05-14,redact-thinking-2026-02-12,thinking-token-count-2026-05-13,context-management-2025-06-27,prompt-caching-scope-2026-01-05"
    uid = {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION}, separators=(",", ":"))}
    minimal = {"model": "claude-haiku-4-5-20251001", "max_tokens": 1, "messages": [{"role": "user", "content": "quota"}], "metadata": uid}
    h = lambda **extra: claude_code(**{
        "accept": "application/json", "accept-encoding": "gzip, deflate, br, zstd",
        "anthropic-dangerous-direct-browser-access": "true",
        "x-stainless-lang": "js", "x-stainless-runtime": "node", "x-stainless-retry-count": "0",
        "x-stainless-timeout": "600", "x-stainless-package-version": "0.128.0",
        "x-stainless-runtime-version": "v26.12.1", "x-stainless-os": "MacOS", "x-stainless-arch": "arm64",
        "anthropic-beta": core, **extra,
    })
    return [
        p.call("POST", "/v1/messages?beta=true", minimal, h(**{"x-stainless-runtime-version": "v27.0.0"})),
        p.call("POST", "/v1/messages?beta=true", minimal, h(**{"x-client-request-id": "not-a-uuid"})),
    ]
@scene()
def claude_code_side_unterminated_billing(p):
    uid = {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION}, separators=(",", ":"))}
    title = {"model": "claude-haiku-4-5-20251001", "max_tokens": 1024, "messages": [{"role": "user", "content": "<session>\nfix bug\n</session>"}], "metadata": uid,
             "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=cli"}, {"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude."}, {"type": "text", "text": "Return a short title"}],
             "output_config": {"format": {"type": "json_schema", "schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}}}}
    probe_str_bill = {"model": "claude-opus-5-6", "max_tokens": 1, "messages": [{"role": "user", "content": "quota"}], "metadata": uid,
                      "system": "x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=cli; cch=00000;"}
    return [
        p.call("POST", "/v1/messages?beta=true", title, claude_code()),
        p.call("POST", "/v1/messages?beta=true", probe_str_bill, claude_code()),
    ]
@scene()
def claude_cloaked_probe_with_system(p):
    pi = {**KEY, "user-agent": "pi/1.7.0", "anthropic-version": "2023-06-01"}
    return [
        p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 1, "system": "Be brief.", "messages": [{"role": "user", "content": "test"}]}, pi),
        p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 100, "prompt_cache_options": {"mode": "explicit"}, "messages": [{"role": "user", "content": "hello"}]}, pi),
    ]
@scene()
def claude_code_side_continuity(p):
    uid = {"user_id": json.dumps({"device_id": DEVICE, "account_uuid": "", "session_id": SESSION}, separators=(",", ":"))}
    ans = lambda tag: ("status", 200, {"id": f"msg_{tag}", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 4}}, {"request-id": f"req_{tag}"})
    probe = {"model": "claude-opus-5-6", "max_tokens": 1, "messages": [{"role": "user", "content": "quota"}], "metadata": uid}
    title = {"model": "claude-haiku-5-5", "max_tokens": 80, "messages": [{"role": "user", "content": [{"type": "text", "text": "name session"}]}],
             "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=cli; cch=00000;"}, {"type": "text", "text": "You are Claude Code, Anthropic's official CLI for Claude."}, {"type": "text", "text": "You are naming a coding session so the user can pick it out of a long list of sessions."}],
             "tools": [], "metadata": uid, "output_config": {"format": {"type": "json_schema", "schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"], "additionalProperties": False}}}}
    turn1 = {**message(stream=False, messages=[{"role": "user", "content": "turn 0"}]), "metadata": uid}
    turn2 = {**message(stream=False, messages=[{"role": "user", "content": "turn 0"}, {"role": "assistant", "content": "hi"}, {"role": "user", "content": "turn 1"}]), "metadata": uid}
    p.world.push(CLAUDE, ans("side0"), ans("turn1"), ans("side1"), ans("turn2"))
    return [
        p.call("POST", "/v1/messages?beta=true", probe, claude_code()),
        p.call("POST", "/v1/messages?beta=true", turn1, claude_code()),
        p.call("POST", "/v1/messages?beta=true", title, claude_code()),
        p.call("POST", "/v1/messages?beta=true", turn2, claude_code()),
    ]
@scene()
def claude_count_tokens_haiku45(p):
    pi = {**KEY, "user-agent": "pi/1.7.0", "anthropic-version": "2023-06-01"}
    return [p.call("POST", "/v1/messages/count_tokens", {"model": "claude-haiku-4-5-20251001", "system": "Be brief.", "messages": [{"role": "user", "content": "hello"}]}, pi)]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def half_closed_upload(p):
    p.world.push(CLAUDE, ("slow", .5))
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=4)
    try:
        c.request("POST", "/v1/messages", json.dumps(message(stream=False)), claude_code())
        for _ in range(40):
            if p.world.work(): break
            time.sleep(.01)
        saw(p.world.work(), "the provider before the half-close")
        c.sock.shutdown(socket.SHUT_WR)
        r = c.getresponse()
        r.read()
        saw(r.status == 499, "a cancellation status")
        return [{"status": r.status}]
    finally:
        c.close()


@scene()
def claude_code_count(p): return [p.call("POST", "/v1/messages/count_tokens?beta=true", {k: v for k, v in message().items() if k in ("model", "messages", "system", "tools")}, claude_code())]
@scene()
def claude_code_models(p): return [p.call("POST", "/v1/messages", message(model=m), claude_code()) for m in ("claude-fable-5-2", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-5", "claude-opus-4-8")]
@scene()
def codex_stream(p): return [p.call("POST", "/v1/responses", response(), codex_cli())]
@scene()
def codex_whole(p): return [p.call("POST", "/v1/responses", response(stream=False), codex_cli())]
@scene()
def codex_other_doors(p): return [p.call("POST", "/backend-api/codex/responses", response(), codex_cli()), p.call("POST", "/v1/responses/compact", {k: v for k, v in response().items() if k not in ("stream", "store", "include")}, codex_cli())]


COMPACT_MODEL = "claude-opus-5-6"
TRIGGER = {"type": "compaction_trigger"}


def compact_on_claude(p, stream=False, endpoint=False, **extra):
    body = response(model=COMPACT_MODEL, stream=stream, **extra)
    if not endpoint: body["input"] = [*body["input"], TRIGGER]
    return p.call("POST", "/v1/responses" + ("/compact" if endpoint else ""), body, codex_cli())


@scene()
def gpt_compaction_trigger(p):
    return [p.call("POST", "/v1/responses", response(stream=stream, input=[*response()["input"], TRIGGER]), codex_cli()) for stream in (False, True)]


@scene()
def claude_compaction(p):
    return [compact_on_claude(p), compact_on_claude(p, stream=True), compact_on_claude(p, endpoint=True, input="hello"),
            compact_on_claude(p, endpoint=True, stream=True)]


@scene()
def claude_compaction_with_tool_history(p):
    history = response()["input"] + [{"type": "function_call", "name": "mcp__local__shell", "call_id": "call_1", "arguments": "{}"},
                                    {"type": "function_call_output", "call_id": "call_1", "output": "done"}]
    return [compact_on_claude(p, input=history, tools=tools, tool_choice="required") for tools in ([dict(response()["tools"][0], name="mcp__local__shell")], [])]


@scene()
def claude_compaction_errors(p):
    out = []
    for content in ("cpa-ag-compact-v1:!", "cpa-ag-compact-v1:AA", "cpa-ag-compact-v1:" + "A" * 40, "damaged", "foreign"):
        item = {"type": "compaction", "encrypted_content": content}
        if content == "damaged": item["id"] = "cmp_ag_compact_1"
        out.append(p.call("POST", "/v1/responses", response(model=COMPACT_MODEL, input=[item, *response()["input"]]), codex_cli()))
    saw(len(p.world.work()) == 1, "only the turn with the foreign item reaching Claude")
    saw(within(2, lambda: b"dropped 1 non-CPA compaction item" in (p.dir / "log").read_bytes())["status"] == "in time",
        "a warning for the foreign item")
    p.world.push(CLAUDE, *[("status", 200, {"content": []})] * 6)
    return out + [compact_on_claude(p)]


@scene(swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def claude_compaction_at_a_limit(p):
    p.world.push(CLAUDE, limit(120))
    replies = [compact_on_claude(p, stream=True), compact_on_claude(p, endpoint=True)]
    saw(len({w["account"] for w in p.world.work()}) == 2, "a second account after a limit")
    time.sleep(0.6)
    rows = json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=10", headers=ADMIN)["body"])
    fields = ("model", "provider", "failed", "stream", "reasoning_effort", "tokens", "response_model", "endpoint")
    saw(len(rows) == 3, "a usage record for each attempt")
    return replies + [{"status": [{k: r.get(k) for k in fields} for r in rows]}]


@scene()
def client_leaves_during_claude_compaction(p):
    held = p.world.hangs["/v1/messages"] = threading.Event()
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=5)
    def active():
        r = p.call("GET", "/v8/management/observability/requests/in-flight", headers=ADMIN)
        return json.loads(r["body"])["in_flight"]
    try:
        body = response(model=COMPACT_MODEL, input=[*response()["input"], TRIGGER])
        c.request("POST", "/v1/responses", json.dumps(body), codex_cli())
        saw(within(5, lambda: p.world.work())["status"] == "in time" and active() == 1, "a pending summary")
        c.close()
        released = within(5, lambda: active() == 0)
        saw(released["status"] == "in time", "cancellation before Claude answered")
        return [released]
    finally:
        c.close()
        held.set()


@scene()
def claude_compaction_across_proxies(p):
    """Actually exchange items with another Go process in its own sandbox."""
    import shutil
    peer = Under([str(GO), "--config", "{config}"], logins=(("claude-a", "claude"),))
    try:
        out = []
        for source, reader in ((peer, p), (p, peer)):
            msg = claude_events(COMPACT_MODEL)[0][1]["message"]
            content = [{"type": "text", "text": "one"}, {"type": "thinking", "thinking": "skip"}, {"type": "text", "text": "two"}]
            msg["usage"].update(cache_read_input_tokens=3, cache_creation_input_tokens=7)
            source.world.push(CLAUDE, ("status", 200, {**msg, "content": content, "stop_reason": "end_turn"}))
            r = compact_on_claude(source, endpoint=True)
            saw(r["status"] == 200, "a compaction response")
            item, = json.loads(r["body"])["output"]
            out.append(r)
            turn = response(model=COMPACT_MODEL, instructions="", input=[item, *response()["input"]])
            reply = reader.call("POST", "/v1/responses", turn, codex_cli())
            saw(reply["status"] == 200 and reader.world.work(), "an answer after compaction")
            sent = json.loads(reader.world.work()[-1]["raw"])
            words = said(sent.get("system")) + [t for m in sent["messages"] if m["role"] == "system" for t in said(m["content"])]
            saw("Context summary from previous turns:\none\ntwo" in words, "the other proxy's summary")
            out.append(reply)
            out.append(compact_on_claude(reader, instructions="", input=turn["input"]))
        return out
    finally:
        peer.stop(); peer.world.server.shutdown(); peer.world.server.server_close()
        peer.log.close(); PORTS.pop(peer.port).close(); shutil.rmtree(peer.dir)


@scene()
def codex_models(p): return [p.call("POST", "/v1/responses", response(model=m), codex_cli()) for m in ("gpt-6.2-sol", "gpt-6.3-astra", "gpt-6-luna", "gpt-5.6-sol")]
@scene()
def codex_disabled_summaries(p):
    return [codex(p, model=model, reasoning=reasoning) for model in ("gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-sol")
            for reasoning in ({"summary": "none"}, {"effort": "high", "summary": "none"}, {"summary": "concise"})]
@scene()
def plain_api_clients(p): return [p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 50, "messages": [{"role": "user", "content": "hello"}]}, {**KEY, "anthropic-version": "2023-06-01"}), p.call("POST", "/v1/responses", {"model": "gpt-6.1-sol", "input": "hello"}, KEY)]
@scene()
def gemini(p): return [p.call("POST", GEN + "generateContent", GEMINI), p.call("POST", GEN + "streamGenerateContent?alt=sse", GEMINI), p.call("POST", GEN + "countTokens", GEMINI), p.call("POST", "/v1beta/models/gemini-helium-high:generateContent", GEMINI)]
@scene()
def chat(p): return [p.call("POST", "/v1/chat/completions", {**CHAT, "model": m, "stream": s}) for m in ("gpt-6.1-sol", "claude-opus-5-6", "gemini-4-neon") for s in (False, True)]
@scene()
def responses_at_chat(p):
    simple = {"input": "hello", "instructions": "Be brief.", "tools": [{"type": "function", "name": "shell", "parameters": {}}]}
    parts = {"input": [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}], "max_output_tokens": 512}
    return [p.call("POST", "/v1/chat/completions", {**body, "model": model, "stream": stream})
            for body in (simple, parts, {**CHAT, "input": "ignored", "instructions": "ignored"})
            for model in ("gpt-6.1-sol", "claude-opus-5-6", "gemini-4-neon") for stream in (False, True)]


@scene()
def codex_tool_history_at_chat(p):
    history = [{"role": "user", "content": "hello"}, {"type": "function_call", "name": "shell", "call_id": "call_1", "arguments": "{}"},
               {"type": "function_call_output", "call_id": "call_1", "output": "done"}]
    return [p.call("POST", "/v1/chat/completions", response(input=history, stream=s)) for s in (False, True)]


@scene()
def across_families(p): return [p.call("POST", "/v1/messages", message(model="gpt-6.1-sol"), claude_code()), p.call("POST", "/v1/messages", message(model="gpt-6.1-sol", stream=False), claude_code()),
                                p.call("POST", "/v1/responses", response(model="claude-opus-5-6"), codex_cli()), p.call("POST", "/v1/responses", response(model="claude-opus-5-6", stream=False), codex_cli())]
@scene()
def model_lists(p): return [p.call("GET", "/v1/models", headers=KEY), p.call("GET", "/v1/models", headers=claude_code()), p.call("GET", "/v1/models?client_version=0.152.0", headers=codex_cli()), p.call("GET", "/v1/models/gpt-6.1-sol", headers=KEY),
                            p.call("GET", "/v1beta/models", headers=KEY), p.call("GET", "/v1beta/models/gemini-4-neon", headers=KEY)]
@scene(swap=(("server:", "server:\n  max-request-body-bytes: 5000"),), only=("client",))
def oversized_requests(p):
    body = json.dumps(message(stream=False)).encode().ljust(6000)
    return [p.call("POST", "/v1/messages", body, claude_code()),
            p.call("POST", "/v1/messages", gzip.compress(body), {**claude_code(), "content-encoding": "gzip"})]


@scene()
def bad_requests(p): return [p.call("POST", "/v1/messages", b"{", claude_code()), p.call("POST", "/v1/messages", {"messages": []}, claude_code()), p.call("POST", "/v1/messages", message(model="no-such-model"), claude_code()), p.call("POST", "/v1/responses", b"nope", codex_cli()),
                             p.call("POST", "/v1/responses", response(model="no-such-model"), codex_cli()), p.call("POST", "/v1beta/models/nope:generateContent", GEMINI), p.call("POST", "/v1/chat/completions", {**CHAT, "model": "nope"})]


def refusals(host, send):
    def f(p):
        out = []
        for status, body, extra in [(400, "invalid_request_error", {}), (413, "request_too_large", {}), (422, "invalid_request_error", {})]:
            p.world.push(host, ("status", status, {"type": "error", "error": {"type": body, "message": "no thanks"}}, extra)); out.append(send(p))
        return out
    return f


claude = lambda p, s=SESSION, **k: p.call("POST", "/v1/messages?beta=true", message(session=s, **k), claude_code(s))
codex = lambda p, s=SESSION, **k: p.call("POST", "/v1/responses", response(session=s, **k), codex_cli(s))
limit = lambda secs, **h: ("status", 429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}, {"retry-after": str(secs), **h})
SCENES["claude refuses the request"] = (refusals(CLAUDE, claude), {})
SCENES["codex refuses the request"] = (refusals(CODEX, codex), {})


@scene(claude_limits=True)
def claude_limit_moves_on(p): p.world.push(CLAUDE, limit(120)); return [claude(p), claude(p), claude(p, "22222222-2222-4333-8444-555555555555")]
@scene(claude_limits=True)
def claude_limit_on_both(p): p.world.push(CLAUDE, limit(120), limit(240)); return [claude(p), claude(p)]
@scene(claude_limits=True)
def claude_unified_limit(p):
    reset = str(int(time.time()) + 7200)
    p.world.push(CLAUDE, limit(7200, **{"anthropic-ratelimit-unified-status": "rejected", "anthropic-ratelimit-unified-reset": reset, "anthropic-ratelimit-unified-representative-claim": "five_hour"})); return [claude(p), claude(p, model="claude-haiku-5-5")]
@scene()
def codex_usage_limit(p): p.world.push(CODEX, ("status", 429, {"error": {"type": "usage_limit_reached", "message": "The usage limit has been reached", "resets_in_seconds": 3600}})); return [codex(p), codex(p)]
@scene(logins=(("codex-a", "codex"),))
def far_off_codex_reset(p):
    p.world.push(CODEX, ("status", 429, {"error": {"type": "usage_limit_reached", "resets_at": 1798303596000}}))
    status = codex(p)["status"]
    page = p.call("GET", "/v8/management/credentials", headers=ADMIN)
    account = json.loads(page["body"])["files"][0]
    dates = [account["next_retry_after"], *(c["retry_at"] for c in account["cooldowns"])]
    # In hours from now: the day depends on the time zone that it's written in, and on when midnight is.
    hours = lambda date: round((datetime.datetime.fromisoformat(date) - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 3600)
    return [{"status": [status, page["status"], [hours(date) for date in dates]]}]
@scene(logins=(("codex-a", "codex"),))
def codex_quota_headers_on_the_dashboard(p):
    headers = {"x-codex-primary-used-percent": "100", "x-codex-primary-window-minutes": "300", "x-codex-primary-reset-after-seconds": "3600",
               "x-codex-secondary-used-percent": "41", "x-codex-plan-type": "pro", "x-codex-turn-state": "unrelated", "anthropic-ratelimit-unified-status": "rejected"}
    p.world.push(CODEX, ("status", 429, {"error": {"type": "usage_limit_reached", "message": "spent", "resets_in_seconds": 3600}}, headers))
    out = codex(p)
    saw(out["status"] == 429, "a Codex usage limit")
    account = json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"][0]
    return [out, {"body": json.dumps([account["quota"], account.get("model_quotas", {})]).encode()}]
@scene(logins=(("codex-a", "codex"),))
def two_codex_limits_at_once_and_a_third_model(p):
    # Both limit the whole account, but only the models that were refused were told anything of its quota.
    codex(p, model="gpt-6.3-astra")
    end = int(time.time()) + 3600
    for _ in range(2): p.world.push(CODEX, ("status", 429, {"error": {"type": "usage_limit_reached", "message": "spent", "resets_at": end}}, {"x-codex-primary-used-percent": "100", "x-codex-plan-type": "pro"}))
    held = p.world.hangs["responses"] = threading.Event()
    with cf.ThreadPoolExecutor(2) as pool:
        both = []
        for n, m in enumerate(("gpt-6.1-sol", "gpt-6-luna"), 2):   # one after the other, and neither has its answer yet
            both.append(pool.submit(codex, p, model=m)); within(20, lambda: len(p.world.work()) == n)
        held.set(); got = [r.result()["status"] for r in both]
    saw(got == [429, 429], "two refusals at once")
    account = json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"][0]
    return [{"status": sorted([m, sorted(q.get("signals") or {})] for m, q in account["model_quotas"].items())}]
@scene(logins=(("codex-a", "codex"),))
def codex_search_failure_leaves_responses_alone(p):
    def search(): return p.call("POST", "/v1/alpha/search", {"model": "gpt-6.1-sol", "query": "example"})
    out = [codex(p), search(), codex(p), search()]
    saw(out[0]["status"] == 200 and out[1]["status"] == 404, "a missing search endpoint on a working model")
    searches = sum(s["path"].endswith("/alpha/search") for s in p.world.seen)
    # A 404 on Responses itself still takes that model out of service.
    p.world.push(CODEX, ("status", 404, {"error": {"message": "model unavailable"}}))
    return out + [{"status": searches}, codex(p), codex(p), codex(p, model="gpt-6.2-sol")]
@scene()
def claude_trouble(p):
    out = []
    for act in [("status", 500, {"type": "error", "error": {"type": "api_error", "message": "oops"}}), ("status", 529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}), ("hangup",)]: p.world.push(CLAUDE, act); out.append(claude(p))
    return out
@scene()
def codex_trouble(p):
    out = []
    for act in [("status", 500, {"error": {"message": "oops"}}), ("status", 503, {"error": {"message": "busy"}}), ("hangup",)]: p.world.push(CODEX, act); out.append(codex(p))
    return out
@scene()
def claude_cut_short(p): p.world.push(CLAUDE, ("cut", claude_events("claude-opus-5-6")[:4])); return [claude(p), claude(p)]
@scene()
def codex_cut_short(p): p.world.push(CODEX, ("cut", codex_events("gpt-6.1-sol")[:4])); return [codex(p), codex(p)]
@scene()
def claude_error_in_stream(p):
    e = [("error", {"error": {"type": "overloaded_error", "message": "Overloaded"}})]
    p.world.push(CLAUDE, ("events", e), ("events", claude_events("claude-opus-5-6")[:4] + e)); return [claude(p), claude(p)]
@scene()
def codex_failure_in_stream(p):
    p.world.push(CODEX, ("events", codex_events("gpt-6.1-sol")[:3] + [("response.failed", {"response": {"id": "resp_01", "status": "failed", "error": {"code": "server_error", "message": "it broke"}}})])); return [codex(p), codex(p)]
@scene()
def a_conversation_stays(p): return [claude(p, s, text=f"turn {i}") for i in range(4) for s in (SESSION, "22222222-2222-4333-8444-555555555555", "33333333-2222-4333-8444-555555555555")]
@scene(go_renews_again=True)
def signed_out_token(p):
    for t in list(p.world.tokens): p.world.tokens.pop(t) if "claude-a" in t else None
    return [claude(p), claude(p, "22222222-2222-4333-8444-555555555555"), claude(p)]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), only=("client",))
def refused_model_list(p):
    denial = ("status", 401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}})
    p.world.push(CLAUDE, denial, denial)
    claude(p); claude(p)
    return [p.call("GET", "/v1/models", headers=KEY)]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), only=("client",))
def signed_out_model_list(p):
    p.world.tokens.clear(); p.world.refresh.clear()
    claude(p); claude(p)
    saw(p.world.denied, "a refused refresh")
    return [p.call("GET", "/v1/models", headers=KEY)]
@scene(lasts=-600)
def expired_tokens(p): return [claude(p), codex(p), p.call("POST", GEN + "generateContent", GEMINI)]
@scene(lasts=-600, crowd=True)
def expired_tokens_and_a_crowd(p):
    with cf.ThreadPoolExecutor(20) as pool: return list(pool.map(lambda _i: {k: v for k, v in claude(p).items() if k == "status"}, range(20)))
def saw(what, name):
    """A scene that never comes to what it is about proves nothing, so it fails."""
    if not what: raise RuntimeError(f"the scene never came to {name}")


def refuse_refreshes(w):
    """The refusal leaves out its description, as OAuth allows. Go would repeat one to the client, and this
    proxy never repeats what a login server says."""
    w.refresh.clear(); w.refusal = {"error": "invalid_grant"}


# Refused from the start: both proxies renew an expired token as soon as they run.
@scene(lasts=-600, logins=(("codex-a", "codex"),), before=refuse_refreshes)
def refresh_refused(p): out = [codex(p), codex(p)]; saw(p.world.denied, "a refused refresh"); return out
# The refusal comes while the access token still works. Once that has run out, a client has to hear that somebody must sign in.
@scene(lasts=5, logins=(("codex-a", "codex"),), before=refuse_refreshes, only=("client",))
def refresh_refused_before_the_token_runs_out(p):
    out = [codex(p)]; saw(within(5, lambda: p.world.denied)["status"] == "in time", "a refused refresh")
    time.sleep(6); return out + [codex(p), codex(p)]
def copied_and_slow(w):
    """A copy of the account's file, and a login server that takes half a second."""
    d = w.dir / "auth"; (d / "codex-b.json").write_text((d / "codex-a.json").read_text()); w.main_lasts = 10 * 86_400
    old = w.login_server; w.login_server = lambda *a: (time.sleep(0.5), old(*a))[1]
@scene(lasts=3600, logins=(("codex-a", "codex"),), before=copied_and_slow, only=("client",))
def one_codex_login_in_two_files(p):
    has = lambda: [json.loads((p.dir / "auth" / f).read_text())["access_token"] for f in ("codex-a.json", "codex-b.json")]
    out = [within(5, lambda: has() == ["access-codex-a-2"] * 2), codex(p), codex(p)]
    files = json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"]
    return out + [{"status": [p.world.used, sorted([f["name"], f["status"], f["status_message"]] for f in files)]}]
def without_ids(w):
    """An account file from before its owner's ids were written there. Its first renewal adds them."""
    f = w.dir / "auth/claude-a.json"; f.write_text(json.dumps({k: v for k, v in json.loads(f.read_text()).items() if k not in ("account_uuid", "organization_uuid")}))
@scene(logins=(("claude-a", "claude"),), before=without_ids, only=("client",))
def first_test_of_an_old_claude_file(p):
    p.world.tokens.clear(); r = p.call("POST", "/v8/management/credentials/verify", {"name": "claude-a.json"}, ADMIN)
    return [{"status": [r["status"], json.loads(r["body"]).get("error")]}]
@scene(logins=(("codex-a", "codex"), ("codex-b", "codex")))
def refresh_refused_mid_request(p):
    p.world.tokens.clear(); refuse_refreshes(p.world); out = [codex(p), codex(p)]; saw(p.world.denied, "a refused refresh"); return out


# A Codex account with a second sign-in, for OpenAI's own API. Only the headers' names are compared, without the
# `Originator` that Go invents: OWN_CODEX says why the values differ.
def by_sign_in(p, *calls):
    """What the clients saw, and for each request that went out: where to, with which token, and its body."""
    out = [f(p) for f in calls]
    for s in p.world.seen:
        if not p.world.is_work(s["host"], s["path"]) and "search" not in s["path"]: continue
        h = {k.lower(): v for k, v in s["headers"]}
        out.append({"status": [s["host"] + s["path"], h["authorization"], sorted(set(h) - SKIP_OUT - {"originator"})], "headers": {}, "body": s["raw"], "whole": True})
    return out + [{"status": p.world.used, "headers": {}, "body": b"", "whole": True}]


TWO = (("codex-two", "codex"),)


def without_second_sign_in(w):
    file = w.dir / "auth/codex-two.json"
    doc = json.loads(file.read_text())
    del doc["siwc"]
    file.write_text(json.dumps(doc))


# Compare the local error. Go also renews the main sign-in and then blocks it.
# The router test checks that this proxy leaves it usable.
@scene(logins=TWO, before=without_second_sign_in, only=("client", "provider"))
def missing_second_codex_sign_in(p):
    main = codex(p)
    saw(main["status"] == 200, "a working main sign-in")
    before = len(p.world.work())
    other = p.call("POST", "/v1/responses", {"model": "gpt-6.1-sol", "input": "hello"})
    saw(len(p.world.work()) == before, "a local refusal without borrowing the main sign-in")
    return [main, {"status": other["status"], "body": other["body"]}]


updates = [{"type": "message", "role": "user", "content": "a"}, {"type": "configuration_update", "reasoning": {"effort": "low"}}, {"type": "message", "role": "user", "content": "b"}]
@scene(logins=TWO, only=("client", "left"))
def second_codex_sign_in(p):
    ask = lambda body, h=None, to="/v1/responses": lambda p: p.call("POST", to, body, h)
    return by_sign_in(p, codex, ask({"model": "gpt-6.1-sol", "input": "hello"}), ask({"model": "gpt-6.1-sol", "input": "hello", "stream": True, "temperature": 1, "prompt_cache_retention": "24h", "prompt_cache_key": "k", "instructions": " ", "include": ["file_search_call.results"]}),
        ask({"model": "gpt-6.1-sol", "input": updates, "store": True, "instructions": "be brief"}), ask({"model": "gpt-6.1-sol(high)", "input": updates}), ask({"model": "gpt-6.1-sol", "input": "hello", "store": False}, to="/v1/responses/compact"),
        ask({**CHAT, "model": "gpt-6.1-sol"}, to="/v1/chat/completions"), ask(message(model="gpt-6.1-sol"), claude_code(), "/v1/messages"), ask({"model": "gpt-6.1-sol", "query": "x"}, to="/v1/alpha/search"))
@scene(logins=TWO, only=("client", "left"))
def second_codex_sign_in_refused(p):
    p.world.tokens.clear()
    return by_sign_in(p, codex, lambda p: p.call("POST", "/v1/responses", {"model": "gpt-6.1-sol", "input": "hello"}), codex)
@scene(logins=TWO, lasts=-600, only=("client", "left"))
def second_codex_sign_in_runs_out(p): return by_sign_in(p, codex, lambda p: p.call("POST", "/v1/responses", {"model": "gpt-6.1-sol", "input": "hello"}))


# Both tokens are refused, and the news about the main one comes after the second one was renewed.
@scene(logins=TWO, lasts=9 * 86_400, before=lambda w: setattr(w, "main_lasts", 10 * 86_400), only=("client",))
def two_codex_sign_ins_refused_at_once(p):
    p.world.tokens.clear(); held = p.world.hangs[CODEX] = threading.Event()
    with cf.ThreadPoolExecutor(1) as pool:
        first = pool.submit(codex, p); time.sleep(0.5)
        other = p.call("POST", "/v1/responses", {"model": "gpt-6.1-sol", "input": "hello"}, KEY)
        saw(p.world.used == ["refresh-codex-two-2"] and not first.done(), "a renewal before the other refusal")
        held.set(); mine = first.result(); p.world.seen.sort(key=lambda s: s["host"])  # each sign-in's requests in their order
        out = by_sign_in(p, lambda _: mine, lambda _: other); out[-1]["status"] = p.world.used[:2]  # Go's schedule sometimes renews both once more
        return out


# Each of the two sign-ins in every state: its token good, run out or refused by the provider, and its refresh
# token good, missing or refused. One account for each pair, asked by Codex and by another client.
STATES = [f"{t}{r}" for t in ("good", "old", "refused") for r in ("", "none", "dead")]
PAIRS = {f"{m}-{s}-two": (m, s) for m in STATES for s in STATES}


def in_every_state(w):
    for name, states in PAIRS.items():
        f = w.dir / "auth" / f"{name}.json"; d = json.loads(f.read_text()); d["prefix"] = name
        for state, at in zip(states, (d, d["siwc"])):
            if state.startswith("old"): at.update({k: "2026-01-01T00:00:00Z" for k in ("expired", "expires_at") if k in at})
            if state.startswith("refused"): del w.tokens[at["access_token"]]
            if state.endswith("none"): at["refresh_token"] = ""
            if state.endswith("dead"): del w.refresh[at["refresh_token"]]
        f.write_text(json.dumps(d))
    w.main_lasts = 10 * 86_400   # as OpenAI's do; Go renews shorter ones without end
    w.hangs[CODEX_LOGIN] = 1.5   # Go stops at once when account files change while it starts


def ask_all_pairs(p, *kinds):
    """What the clients got, which token each request went out with, by its host and whether it was a new one, and
    whether that sign-in was renewed meanwhile. How often, and the other one, aren't compared: when a request
    renews one, Go's schedule sometimes renews both once more."""
    p.world.hangs.clear(); seen = []
    while len(seen) < 3 or seen[-3:] != [seen[-1]] * 3:   # until nothing is renewed and no account changes
        files = json.loads(p.call("GET", "/v8/management/credentials", headers={"authorization": "Bearer admin-key"})["body"])["files"]
        seen.append((len(p.world.renewals), sorted((f["name"], f["status"], f["unavailable"], f.get("requires_sign_in", False)) for f in files))); time.sleep(1.2)
    out = [{"status": sorted(set(p.world.renewals))}]
    for name in PAIRS:
        for kind in kinds:
            seen, renewals, model = len(p.world.seen), len(p.world.renewals), name + "/gpt-6.1-sol"
            r = codex(p, model=model) if kind == "codex" else p.call("POST", "/v1/responses", {"model": model, "input": "hello"}, KEY)
            sent = [(s["host"], dict((k.lower(), v) for k, v in s["headers"])["authorization"].endswith(("-1", "-2"))) for s in p.world.seen[seen:] if p.world.is_work(s["host"], s["path"])]
            why = [json.loads(r["body"])["error"].get(k) for k in ("type", "code", "retryable")] if r["status"] != 200 else []
            out.append({"status": [name, kind, r["status"], why, sent, (name, "main" if kind == "codex" else "second") in p.world.renewals[renewals:]]})
    return out
EVERY = dict(logins=[(name, "codex") for name in PAIRS], lasts=9 * 86_400, before=in_every_state, only=("client",))
@scene(**EVERY)
def two_codex_sign_ins_in_every_state(p): return ask_all_pairs(p, "codex", "codex", "other", "other")
@scene(**EVERY)
def two_codex_sign_ins_in_every_state_the_other_way(p): return ask_all_pairs(p, "other", "other", "codex", "codex")


# ---- answers that end badly, or not where they seem to
codex_whole_answer = lambda p: codex(p, stream=False)
spent_codex = [("response.failed", {"response": {"id": "resp_01", "status": "failed", "error": {"code": "usage_limit_reached", "message": "Usage limit reached", "resets_in_seconds": 3600}}})]
@scene(logins=(("codex-a", "codex"),))
def codex_whole_cut_after_its_end(p): p.world.push(CODEX, ("cut", codex_events("gpt-6.1-sol"))); return [codex_whole_answer(p), codex_whole_answer(p)]
@scene(logins=(("codex-a", "codex"),))
def codex_whole_cut_short(p): p.world.push(CODEX, ("cut", codex_events("gpt-6.1-sol")[:3])); return [codex_whole_answer(p), codex_whole_answer(p)]
@scene(logins=(("codex-a", "codex"),))
def codex_limit_and_then_a_cut(p): p.world.push(CODEX, ("cut", spent_codex)); return [codex_whole_answer(p), codex_whole_answer(p)]
@scene(logins=(("codex-a", "codex"),))
def codex_chat_cut_after_its_end(p): p.world.push(CODEX, ("cut", codex_events("gpt-6.1-sol"))); return [p.call("POST", "/v1/chat/completions", {**CHAT, "model": "gpt-6.1-sol"})]

GOOGLES = (("google-a", "antigravity"), ("google-b", "antigravity"))
def google_part(text, why="STOP", token=None, snake=False, **more):
    c = {"content": {"role": "model", "parts": [{"text": text}]}, ("finish_reason" if snake else "finishReason"): why}
    if token: c["continuation_token" if snake else "continuationToken"] = token
    return {"response": {"candidates": [c], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13}, "modelVersion": "gemini-4-neon", "responseId": "g1", **more}}
def google_error(reason="QUOTA_EXHAUSTED", code=429, status="RESOURCE_EXHAUSTED", wait="3600s", message="Quota exhausted"):
    return {"error": {"code": code, "status": status, "message": message, "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": "aicode.googleapis.com"}, {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": wait}]}}
events_of = lambda *payloads: ("raw", b"".join(b"data: " + json.dumps(x).encode() + b"\n\n" for x in payloads), "text/event-stream")
gemini_whole, gemini_stream = lambda p, **k: p.call("POST", GEN + "generateContent", {**GEMINI, **k}), lambda p, **k: p.call("POST", GEN + "streamGenerateContent?alt=sse", {**GEMINI, **k})
gemini_chat = lambda p, stream=False: p.call("POST", "/v1/chat/completions", {**CHAT, "model": "gemini-4-neon", "stream": stream})

def told_google(p, part): return [s for s in p.world.seen if "google" in s["host"] and part in s["path"]]
# Everything else that Google can tell its desktop app by: the handshake, the headers and the order of the members.
@scene(logins=(("google-a", "antigravity"),), lasts=-600, docs={"google-a": {"project_id": ""}}, only=("client",))
def google_sees_its_own_app(p):
    answers, out = [gemini_whole(p), gemini_stream(p), p.call("POST", GEN + "countTokens", GEMINI)], []
    for part in ("/token", ":loadCodeAssist", ":fetchAvailableModels", ":generateContent", ":streamGenerateContent", ":countTokens"):
        asked = told_google(p, part); saw(asked, part); one = asked[0]
        heads = sorted((k.lower(), v) for k, v in one["headers"] if k.lower() not in ("authorization", "content-length"))
        body = json.loads(one["raw"]) if one["raw"][:1] == b"{" else {}
        out.append([part, one["spoke"], heads, list(body), list(body.get("request", {}))])
    return [{"status": [a["status"] for a in answers] + out}]
# A rule for somebody else's model changes nothing, and one that applies leaves the rest as the app writes it.
@scene(logins=(("google-a", "antigravity"),), only=("client",), swap=(("requests:", """requests:
  payload:
    override:
      - models: [{name: "claude-*"}]
        params: {"max_tokens": 5}
      - models: [{name: "gemini-helium-high"}]
        params: {"generationConfig.topK": 7, "labels.team": "a"}
    filter:
      - models: [{name: "gemini-3.1-flash-lite"}]
        params: ["labels.model_enum", "labels.used_claude"]"""),))
def google_requests_keep_their_order_under_rules(p):
    def order(j): return [[k, order(v)] for k, v in j.items()] if isinstance(j, dict) else [order(x) for x in j] if isinstance(j, list) else ""
    asks = [(m, {**GEMINI, "generationConfig": {"temperature": 1}}) for m in ("gemini-4-neon", "gemini-helium-high", "gemini-3.1-flash-lite")]
    got = [p.call("POST", f"/v1beta/models/{m}:generateContent", b)["status"] for m, b in asks]
    got += [p.call("POST", "/v1/chat/completions", {**CHAT, "model": "gemini-3.1-flash-lite", "stream": False, "tools": [{"type": "web_search"}]})["status"]]
    bodies = [json.loads(s["raw"]) for s in told_google(p, "enerateContent")]; saw(len(bodies) >= 3, "the requests")
    return [{"status": got + [[order(b), b["model"], b["request"].get("labels", {}).get("model_enum", "")] for b in bodies]}]
# Google refuses some agents' prompts, and the owner's rules reword them. Each setting alone, and all at once.
PROMPT = "You are omp, a coding agent.\nYou are Claude Code, by Nous Research. Read RFC 2119, and call the proxy a CLAUDE CODE proxy."
def reworded(**rules): return dict(logins=(("google-a", "antigravity"),), swap=(("oauth:", "oauth:\n  providers:\n    antigravity: " + json.dumps({k.replace("_", "-"): v for k, v in rules.items()})),))
def asks_with_a_prompt(p):
    said = {**GEMINI, "systemInstruction": {"parts": [{"text": PROMPT}, {"text": "proxy"}]}, "tools": [{"functionDeclarations": [{"name": "proxy", "description": "proxy"}]}]}
    chat = {**CHAT, "model": "gemini-4-neon", "stream": True, "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": "a proxy by Nous Research"}]}
    return [p.call("POST", GEN + "generateContent", said), p.call("POST", GEN + "streamGenerateContent?alt=sse", said), p.call("POST", GEN + "countTokens", said), p.call("POST", "/v1/chat/completions", chat)]
WORDS, INSTEAD = ["proxy", "Nous Research", " "], {"Claude Code": "the tool", "nous research": "", " RFC ": "rule "}
PATTERNS = [{"pattern": r"(?m)^You are omp[^\n]*\n?", "replacement": ""}, {"pattern": "(unclosed", "replacement": "x"}, {"pattern": r"RFC (\d+)", "replacement": "rule $1"}]
@scene(**reworded(sensitive_words=WORDS))
def google_prompt_with_marked_words(p): return asks_with_a_prompt(p)
@scene(**reworded(sensitive_words_replace=INSTEAD))
def google_prompt_with_other_words(p): return asks_with_a_prompt(p)
@scene(**reworded(sensitive_patterns_replace=PATTERNS))
def google_prompt_by_patterns(p): return asks_with_a_prompt(p)
@scene(**reworded(sensitive_patterns_replace=[{"pattern": "(?s).*", "replacement": ""}]))
def google_prompt_of_which_nothing_is_left(p): return asks_with_a_prompt(p)
@scene(**reworded(sensitive_words=WORDS, sensitive_words_replace=INSTEAD, sensitive_patterns_replace=PATTERNS))
def google_prompt_by_all_rules(p):
    out = asks_with_a_prompt(p); sent = [s["raw"].decode() for s in told_google(p, "generateContent")]
    saw(sent and "omp" not in sent[0] and "p\\u034froxy" in sent[0].replace("\u034f", "\\u034f") and "rule 2119" in sent[0], "a reworded prompt"); return out
@scene(logins=(("google-a", "antigravity"),), only=("client",))
def google_conversations_keep_their_ids(p):
    """The ids differ every time, so what is compared is which of them are the same."""
    turn = lambda role, text: {"role": role, "parts": [{"text": text}]}
    ask = lambda *turns, **h: p.call("POST", GEN + "generateContent", {"contents": list(turns)}, {**KEY, **h})["status"]
    first = [turn("user", "one"), turn("model", "yes"), turn("user", "two")]
    got = [ask(first[0]), ask(*first), ask(turn("user", "other")), ask(turn("user", "other"), turn("model", "no"), turn("user", "more")),
           ask(turn("user", "late"), turn("model", "yes"), turn("user", "on")), ask(turn("user", "one"), **{"x-session-id": "named"}), ask(turn("user", "changed"), **{"x-session-id": "named"})]
    seen, out, number = told_google(p, ":generateContent"), [], lambda known, x: known.setdefault(x, len(known))
    cascades, trajectories = {}, {}; saw(len(seen) == len(got), "every request")
    for s in seen:
        body = json.loads(s["raw"]); labels = body["request"]["labels"]; kind, cascade, _ms, trajectory, step = body["requestId"].split("/")
        h = 0xcbf29ce484222325
        for b in cascade.encode(): h = (h ^ b) * 0x100000001b3 % 2**64
        out.append([kind, number(cascades, cascade), number(trajectories, trajectory), step, body["request"]["sessionId"] == str(h - 2**64 if h >= 2**63 else h), labels["root_cascade_id"] == labels["cascade_id"] == cascade,
                    labels["request_id"].removeprefix(trajectory), labels["last_step_index"], labels["used_claude_conservative"], labels.get("model_enum", "")])
    return [{"status": got + out}]
@scene(logins=(("google-a", "antigravity"),))
def google_quota(p): p.world.push_google(("status", 429, google_error())); return [gemini_whole(p), gemini_whole(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_quota_inside_an_answer(p): p.world.push_google(("status", 200, google_error())); return [gemini_whole(p), gemini_whole(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_quota_inside_a_stream(p): p.world.push_google(events_of(google_error())); return [gemini_stream(p), gemini_stream(p)]
@scene(logins=GOOGLES)
def google_quota_inside_moves_on(p): p.world.push_google(("status", 200, google_error())); return [gemini_whole(p), gemini_whole(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_parts(p): p.world.push_google(("status", 200, google_part("part one, ", "CONTINUATION", "more")), ("status", 200, google_part("part two, ", "CONTINUATION", "yet more"))); return [gemini_chat(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_streamed_parts(p): p.world.push_google(events_of(google_part("part one, ", "CONTINUATION", "more")), events_of(google_part("part two, ", "CONTINUATION", "yet more"))); return [gemini_chat(p, True)]
@scene(logins=(("google-a", "antigravity"),))
def google_part_fails(p): p.world.push_google(("status", 200, google_part("part one", "CONTINUATION", "more")), ("status", 429, google_error())); return [gemini_chat(p), gemini_chat(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_part_is_empty(p): p.world.push_google(("status", 200, google_part("part one", "CONTINUATION", "more")), ("status", 200, {"response": {}})); return [gemini_chat(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_part_stumbles(p): p.world.push_google(("status", 200, google_part("part one, ", "CONTINUATION", "more")), ("status", 503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "try again"}})); return [gemini_chat(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_part_out_of_room(p): p.world.push_google(("status", 200, google_part("part one", "CONTINUATION", "more")), ("status", 400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "max_output_tokens of 9 has already been exhausted"}})); return [gemini_chat(p)]
@scene(logins=(("google-a", "antigravity"),))
def google_streamed_part_fails(p): p.world.push_google(events_of(google_part("part one", "CONTINUATION", "more")), ("status", 429, google_error())); return [gemini_chat(p, True), gemini_chat(p, True)]
@scene(logins=GOOGLES)
def google_pause_in_snake_case(p):
    out = []
    for token, ask in (("one", gemini_whole), ("two", gemini_whole)):
        p.world.push_google(("status", 200, google_part("part one", "CONTINUATION", token, snake=True))); out += [ask(p), ask(p, continuationToken=token)]
    return out
@scene(logins=(("google-a", "antigravity"),))
def google_parts_in_snake_case(p): p.world.push_google(("status", 200, google_part("part one, ", "CONTINUATION", "more", snake=True))); return [gemini_chat(p)]


# ---- usage that comes back before its time. With tokens like a real login's Go also passes Claude's clients
# off as others, which is no part of these scenes: they compare what clients got and what was asked about usage.
def out_of_usage(secs=3600): return limit(secs, **{"anthropic-ratelimit-unified-status": "rejected", "anthropic-ratelimit-unified-reset": str(int(time.time()) + secs)})
def checked(p, *usage):
    p.world.usage = usage; p.world.push(CLAUDE, out_of_usage()); out = [claude(p), claude(p), claude(p, "22222222-2222-4333-8444-555555555555")]; saw(p.world.asked_usage(), "a usage check"); return out
REAL = dict(logins=(("claude-a", "claude"),), only=("client", "usage"), claude_limits=True)
WINDOW = lambda n: {"utilization": n, "resets_at": None}
@scene(**REAL)
def usage_comes_back_early(p): return checked(p, 200, {"five_hour": WINDOW(10), "seven_day": WINDOW(10)}, {})
@scene(**REAL)
def usage_is_still_out(p): return checked(p, 200, {"five_hour": WINDOW(100), "seven_day": WINDOW(10)}, {})
@scene(**REAL)
def usage_check_fails(p): return checked(p, 429, {"error": "later"}, {"retry-after": "1798216000000"})
@scene(**{**REAL, "logins": (("claude-a", "claude"), ("claude-b", "claude"))})
def usage_comes_back_for_both(p):
    p.world.push(CLAUDE, out_of_usage(), out_of_usage(7200)); out = [claude(p), claude(p), claude(p, "22222222-2222-4333-8444-555555555555")]; saw(p.world.asked_usage(), "a usage check"); return out


@scene(logins=(("claude-a", "claude"),))
def an_answer_sent_twice(p):
    say = lambda who: {**claude_events("claude-opus-5-6")[0][1]["message"], "content": [{"type": "text", "text": f"for {who}"}], "stop_reason": "end_turn"}
    p.world.push(CLAUDE, ("twice", say("alice")), ("twice", say("bob")), ("twice", say("carol"))); out = []
    for i, who in enumerate(("alice", "bob", "carol")):
        out.append(claude(p, KNOWN[i], text=who, stream=False)); time.sleep(0.2)
        if f"for {who}".encode() not in out[-1]["body"]: raise RuntimeError(f"{who} got {out[-1]['body'][:200]}")
    return out
PINNED = """  client-profiles:
    - {profile_ref: aaaaaaaa-1111-4111-8111-111111111111, label: pinned, revision: 1, policies: {claude: {mode: only, account_ref: REF-B}, codex: {mode: automatic}}}
  client-profile-keys:
    - {key_ref: bbbbbbbb-1111-4111-8111-111111111111, label: pinned, profile_ref: aaaaaaaa-1111-4111-8111-111111111111, fingerprint: %s, revision: 1}
""" % hashlib.sha256(b"pinned-key").hexdigest()
@scene(claude_limits=True, config=PINNED)
def pinned_client(p):
    pin = lambda s: p.call("POST", "/v1/messages", message(session=s), {**claude_code(s), "authorization": "Bearer pinned-key"})
    out = [pin(f"{i}1111111-2222-4333-8444-555555555555") for i in range(4)]
    p.world.push(CLAUDE, limit(600)); return out + [pin(SESSION), pin(SESSION), claude(p, "99999999-2222-4333-8444-555555555555")]
@scene(crowd=True)
def a_crowd(p):
    p.world.gap = 0.05
    def one(i):
        s = f"{i:08x}-2222-4333-8444-555555555555"
        r = claude(p, s) if i % 2 else codex(p, s)
        return {"status": r["status"], "body": r["body"], "whole": r["whole"]}
    with cf.ThreadPoolExecutor(100) as pool: return list(pool.map(one, range(100)))
@scene()
def client_leaves(p):
    p.world.gap = 0.3
    r = p.call("POST", "/v1/messages", message(), claude_code(), leave_after=20); time.sleep(3)
    q = p.call("GET", "/v8/management/observability/requests/in-flight", headers={"authorization": "Bearer admin-key"}); p.world.gap = 0
    return [r, q, claude(p)]
@scene()
def new_key_without_restart(p):
    p.config.write_text(p.config.read_text().replace("[client-key,", "[client-key, fresh-key,")); time.sleep(3)
    return [p.call("POST", "/v1/messages", message(), {**claude_code(), "authorization": "Bearer fresh-key"})]
@scene()
def dashboard(p): return [p.call("GET", "/v8/management/" + x, headers=h) for x, h in [("credentials", {"authorization": "Bearer admin-key"}), ("config", {"authorization": "Bearer admin-key"}), ("client-profiles", {"authorization": "Bearer admin-key"}), ("observability/usage/api-keys", {"authorization": "Bearer admin-key"}), ("credentials", {}), ("credentials", {"authorization": "Bearer client-key"})]]
def within(secs, f):
    """Whether `f` comes true in time, as an answer to compare. How long it took differs from run to run."""
    end = time.time() + secs
    while time.time() < end:
        if f(): return {"status": "in time"}
        time.sleep(0.05)
    return {"status": "too late"}


def sign_in(p, name):
    """Starts a dashboard sign-in, brings its code, and answers how to ask what became of it."""
    admin = {"authorization": "Bearer admin-key", "content-type": "application/json"}
    state = json.loads(p.call("GET", f"/v8/management/oauth/auth-url?provider={name}", headers=admin)["body"])["state"]
    p.call("POST", "/v8/management/oauth/callback", {"provider": name, "state": state, "code": "abc"}, admin)
    return lambda: json.loads(p.call("GET", f"/v8/management/oauth/status?state={state}", headers=admin)["body"])["status"] != "wait"


def gone(p): return lambda: p.proc.poll() is not None


# A provider that hangs delays only what is asked of it. The hang is far longer than what is waited for.
@scene(logins=(("google-a", "antigravity"),), before=lambda w: w.hangs.update(fetchAvailableModels=20), only=("client",))
def google_hangs_and_a_new_account_is_renewed(p):
    p.world.login(p.dir / "auth", "claude-new", "claude", -3600)
    return [within(8, lambda: claude(p)["status"] == 200)]
@scene(logins=(("claude-a", "claude"),), before=lambda w: w.hangs.update({"api.github.com": 40}), swap=(("disable-auto-update-panel: true", "disable-auto-update-panel: false"),), only=("client",))
def github_hangs_during_a_sign_in_and_a_stop(p):
    saw(within(5, lambda: any("github" in s["host"] for s in p.world.seen))["status"] == "in time", "a question to GitHub")
    out = [within(5, sign_in(p, "claude"))]
    p.proc.send_signal(signal.SIGTERM)
    return out + [within(5, gone(p))]
@scene(logins=(("codex-a", "codex"),), before=lambda w: w.hangs.update({CLAUDE_LOGIN: 20}), only=("client",))
def a_login_server_hangs_and_others_go_on(p):
    stuck, other = sign_in(p, "claude"), sign_in(p, "codex")
    out = [within(5, other), {"status": stuck()}]
    p.world.login(p.dir / "auth", "claude-new", "claude", -3600); p.world.login(p.dir / "auth", "codex-new", "codex", -3600)
    return out + [within(8, lambda: any("codex-new" in t for t in p.world.used))]
# While it stops, whoever is new is refused at once, and an open answer still comes to its end.
@scene(logins=(("claude-a", "claude"),), swap=(("  host: 127.0.0.1", "  shutdown-timeout: 10\n  host: 127.0.0.1"),), only=("client",))
def nobody_new_while_it_stops(p):
    p.world.gap = 0.4
    with cf.ThreadPoolExecutor(1) as pool:
        r = pool.submit(claude, p); time.sleep(0.8); p.proc.send_signal(signal.SIGTERM)
        def refused():
            try: socket.create_connection(("127.0.0.1", p.port), 1).close(); return False
            except OSError: return p.proc.poll() is None
        return [within(1, refused), r.result(), within(3, gone(p))]
# A request waits for its answer while the account it went to changes: `change` happens before the 401 comes.
def refused_after(p, change, headers):
    p.world.push(CLAUDE, ("status", 401, {"type": "error", "error": {"type": "authentication_error", "message": "Invalid bearer token"}}))
    held = p.world.hangs["/v1/messages"] = threading.Event()
    with cf.ThreadPoolExecutor(1) as pool:
        r = pool.submit(p.call, "POST", "/v1/messages", message(), headers)
        try: within(3, lambda: p.world.work()); change(p.world.work()[0]["account"]); time.sleep(1)
        finally: held.set()
        return r.result()
def put_login(p, name, account, provider): return p.call("POST", f"/v8/management/credentials?name={name}.json", p.world.login(p.dir, account, provider), ADMIN)
# Its file holds a login of another provider by then. Nothing meant for Claude may go there, least of all for a client tied to one account.
@scene(logins=(("claude-a", "claude"), ("claude-b", "claude")), config=PINNED, only=("client", "provider"))
def a_pinned_account_becomes_codex(p): return [refused_after(p, lambda who: put_login(p, who, "codex-c", "codex"), {**claude_code(), "authorization": "Bearer pinned-key"})]
@scene(logins=(("claude-a", "claude"), ("claude-b", "claude")), config=PINNED, only=("client", "provider"))
def a_pinned_account_becomes_somebody_elses(p): return [refused_after(p, lambda who: put_login(p, who, "claude-c", "claude"), {**claude_code(), "authorization": "Bearer pinned-key"})]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def a_new_login_in_an_old_file(p):
    known = lambda: [{k: f.get(k) for k in ("inference_verified", "recovery_stage")} for f in json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"]]
    out = [claude(p), {"status": known()}]
    put_login(p, "claude-a", "claude-c", "claude"); time.sleep(0.7)
    return out + [{"status": known()}, claude(p), {"status": known()}]
# A stray comma, or a file that is only half there. The account goes on, with its limit, and both proxies say which file it is.
def spoilt(p, spoil, ask):
    f = p.dir / "auth/claude-a.json"; text = f.read_text(); f.write_text(spoil(text)); time.sleep(1.5)
    out = [ask(), account_state(p, "name", "status", "success", "failed"), {"status": any(x in (p.dir / "log").read_text() for x in ("failed to parse auth file claude-a.json", "claude-a.json isn't a usable account"))}]
    f.write_text(text); time.sleep(1.5); return out + [ask(), account_state(p, "name", "status", "success", "failed")]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def an_account_file_with_a_comma_too_many(p): return [claude(p)] + spoilt(p, lambda t: t.replace(",", ",,", 1), lambda: claude(p))
@scene(logins=(("claude-a", "claude"),), only=("client",), claude_limits=True)
def a_limited_account_whose_file_is_cut_short(p): p.world.push(CLAUDE, limit(3600)); return [claude(p)] + spoilt(p, lambda t: t[:50], lambda: {"status": claude(p)["status"]})
@scene(logins=(("claude-a", "claude"),), only=("client",))
def an_account_file_that_names_no_provider(p):
    f = p.dir / "auth/claude-a.json"; text = f.read_text(); out = [claude(p)]; f.write_text("{}"); time.sleep(1.5); out.append({"status": claude(p)["status"]}); f.write_text(text); time.sleep(1.5); return out + [claude(p)]
# The login server is silent while the owner edits the account it renews. That edit may wait, and nobody else's does.
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), before=lambda w: w.hangs.update({CLAUDE_LOGIN: 8}), only=("client",))
def an_edit_waits_for_a_renewal_and_others_go_on(p):
    change = lambda method, route, body: p.call(method, "/v8/management/credentials" + route, body, ADMIN)
    with cf.ThreadPoolExecutor(3) as pool:
        first = [pool.submit(change, "POST", "/refresh", {"name": "claude-a.json"})]; saw(within(3, lambda: p.world.renewals or any(CLAUDE_LOGIN == s["host"] for s in p.world.seen))["status"] == "in time", "a renewal under way")
        first.append(pool.submit(change, "PATCH", "/fields", {"name": "claude-a.json", "note": "mine"})); time.sleep(0.5)
        others = pool.submit(lambda: [change("PATCH", "/fields", {"name": "codex-a.json", "note": "theirs"})["status"], change("PATCH", "/status", {"name": "codex-a.json", "disabled": True})["status"], put_login(p, "claude-b", "claude-b", "claude")["status"], change("DELETE", "?name=claude-b.json", None)["status"]])
        out = [within(4, others.done), {"status": others.result()}, {"status": [f.result()["status"] for f in first]}]
    return out + [{"status": [json.loads((p.dir / f"auth/{n}.json").read_text())["note"] for n in ("claude-a", "codex-a")]}]
# The config names another account folder, and the proxy goes on with the accounts there. One by the same name keeps its limit and its counters.
def move_folder(p): p.config.write_text(p.config.read_text().replace(f"auth-dir: {p.dir}/auth", f"auth-dir: {p.dir}/next")); time.sleep(3)
@scene(logins=(("claude-a", "claude"),), only=("client",))
def the_accounts_are_in_another_folder(p):
    (p.dir / "next").mkdir(); p.world.login(p.dir / "next", "codex-b", "codex")
    out = [claude(p)]; move_folder(p); return out + [{"status": claude(p)["status"]}, codex(p), account_state(p, "name", "status", "success", "failed")]
@scene(logins=(("claude-a", "claude"),), only=("client",), claude_limits=True)
def another_folder_has_an_account_by_the_same_name(p):
    (p.dir / "next").mkdir(); p.world.login(p.dir / "next", "claude-a", "claude")
    p.world.usage = (200, {"five_hour": WINDOW(100), "seven_day": WINDOW(10)}, {})
    p.world.push(CLAUDE, out_of_usage()); out = [claude(p), claude(p)]; move_folder(p); return out + [claude(p), account_state(p, "name", "status", "success", "failed", "inference_verified")]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def another_folder_that_isnt_there_is_made(p): out = [claude(p)]; move_folder(p); return out + [{"status": claude(p)["status"]}, account_state(p, "name"), {"status": (p.dir / "next").is_dir()}]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def a_thread_goes_on_in_another_folder(p):
    (p.dir / "next").mkdir(); (p.dir / "next/claude-a.json").write_bytes((p.dir / "auth/claude-a.json").read_bytes())
    ask = lambda t: p.call("POST", "/v1/messages", message(stream=False, thread=t), {**claude_code(), "anthropic-beta": claude_code()["anthropic-beta"] + ",message-threads-2026-08-12"})
    first = ask({"type": "create"}); on = {"type": "continue", "previous_message_id": json.loads(first["body"]).get("id", "")}
    move_folder(p); return [first, ask(on)]
# Its file is as long as one may be, and the new tokens make it longer. The account still works, after a restart too.
def fill_up(w):
    f = w.dir / "auth/codex-a.json"; doc = json.loads(f.read_text()); del doc["last_refresh"]; text = json.dumps({**doc, "padding": ""}, separators=(",", ":"))
    f.write_text(text[:-2] + "p" * (4_194_304 - len(text)) + text[-2:])
@scene(logins=(("codex-a", "codex"),), before=fill_up, only=("client",))
def an_account_file_with_no_room_left_is_renewed(p):
    p.world.tokens.clear(); out = [{"status": codex(p)["status"]}, {"status": len(p.world.used)}]; time.sleep(1.2); out.append(account_state(p, "name", "status")); p.stop(); p.start()
    return out + [account_state(p, "name", "status"), {"status": codex(p)["status"]}]
# The old login's answer comes when somebody else's is in its file. It says nothing about that one.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def an_account_is_replaced_while_it_answers(p):
    held = p.world.hangs["/v1/messages"] = threading.Event()
    with cf.ThreadPoolExecutor(1) as pool:
        r = pool.submit(claude, p, stream=False)
        within(3, lambda: p.world.work()); put_login(p, "claude-a", "claude-c", "claude"); time.sleep(0.8); held.set()
        return [r.result(), account_state(p, "inference_verified"), claude(p), account_state(p, "inference_verified")]
# The owner turns an account off while its model list is on the way.
def hold_the_list(w): w.held = w.hangs["fetchAvailableModels"] = threading.Event()
@scene(logins=(("google-a", "antigravity"),), before=hold_the_list, only=("client",))
def google_is_turned_off_while_its_list_comes(p):
    off = p.call("PATCH", "/v8/management/credentials/status", {"name": "google-a.json", "disabled": True}, ADMIN)
    p.world.held.set(); time.sleep(1.5)
    return [off, {"status": json.loads((p.dir / "auth/google-a.json").read_text()).get("disabled")}]
@scene(logins=(("google-a", "antigravity"),), lasts=4, swap=(("oauth:", "oauth:\n  providers:\n    antigravity:\n      refresh-mode: lazy"),), only=("client",))
def google_is_renewed_by_the_request_that_needs_it(p): time.sleep(3.5); return [{"status": gemini_whole(p)["status"]}, {"status": len(p.world.used)}]
def console_wish(p): return [{"status": "create_api_key" in p.call("GET", "/v8/management/oauth/auth-url?provider=claude", headers=ADMIN)["body"].decode()}]
for i, word in enumerate(("false", "False", "off", "no", "true")):
    scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("oauth:", "oauth:\n  providers:\n    claude:\n      oauth-include-create-api-key: " + word),))(type(console_wish)(console_wish.__code__, globals(), f"leave_to_make_keys_{i}"))
# A client that has said all it has to say, and closes its side, still gets its answer.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def a_client_that_closes_its_side(p):
    with socket.create_connection(("127.0.0.1", p.port), 5) as s:
        s.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n"); s.shutdown(socket.SHUT_WR); got = b""
        while more := s.recv(4096): got += more
    return [{"status": got.split(b"\r\n")[0].decode(), "body": got.partition(b"\r\n\r\n")[2]}]
# The owner ties the client to another account while its request waits. The 401 that follows ends it.
@scene(logins=(("claude-a", "claude"), ("claude-b", "claude")), config=PINNED, only=("client", "provider"))
def a_client_is_tied_to_another_account(p):
    def move(_who):
        now = p.call("GET", "/v8/management/client-profiles", headers=ADMIN); one = json.loads(now["body"])["profiles"][0]
        one["policies"]["claude"]["account_ref"] = p.docs["claude-a"]["account_ref"]
        p.call("PUT", f"/v8/management/client-profiles/{one['profile_ref']}", {"label": "pinned", "policies": one["policies"]}, {**ADMIN, "if-match": now["headers"]["etag"]})
    return [refused_after(p, move, {**claude_code(), "authorization": "Bearer pinned-key"}), p.call("POST", "/v1/messages", message(session=KNOWN[1]), {**claude_code(KNOWN[1]), "authorization": "Bearer pinned-key"})]
def account_state(p, *names): return {"status": [{k: f.get(k) for k in names} for f in json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"]]}
@scene(logins=(("claude-a", "claude"),), docs={"claude-a": {"disabled": "true"}}, only=("client",))
def turned_off_in_words(p): return [account_state(p, "disabled"), claude(p)]
@scene(logins=(("codex-a", "codex"),), only=("client",))
def counting_proves_nothing(p): return [p.call("POST", "/v1/messages/count_tokens", message(model="gpt-6.1-sol"), claude_code()), account_state(p, "inference_verified", "success")]
# A provider that closes a connection, winds it up or refuses a request on it says nothing about the account, and the
# request goes out again. Over HTTP/2, which Go doesn't speak with Claude, there are more ways to do it.
def rests(p): return account_state(p, "status", "unavailable")
def after(p, host, ask, *acts):
    out = [ask(p)]; p.world.push(host, *[(a,) for a in acts]); out += [ask(p), ask(p), rests(p)]
    saw(not p.world.script[host], "the end of its connections"); return out
ONE_CLAUDE, ONE_CODEX = {"logins": (("claude-a", "claude"),), "only": ("client",)}, {"logins": (("codex-a", "codex"),), "only": ("client",)}
over_http2 = lambda w: w.speak_http2()
@scene(**ONE_CLAUDE)
def claude_closes_politely(p): return after(p, CLAUDE, claude, "close")
@scene(**ONE_CODEX)
def codex_closes_politely(p): return after(p, CODEX, codex, "close")
@scene(**ONE_CODEX)
def codex_closes_every_time(p): return after(p, CODEX, codex, "close", "close", "close", "close")
@scene(**ONE_CLAUDE, before=over_http2)
def claude_closes_over_http2(p): return after(p, CLAUDE, claude, "close")
@scene(**ONE_CODEX, before=over_http2)
def codex_closes_over_http2(p): return after(p, CODEX, codex, "close")
@scene(**ONE_CLAUDE, before=over_http2)
def claude_winds_its_connection_up(p): return after(p, CLAUDE, claude, "goaway")
@scene(**ONE_CLAUDE, before=over_http2)
def claude_refuses_a_request_unseen(p): return after(p, CLAUDE, claude, "refuse")
@scene(logins=(("google-a", "antigravity"),), only=("client",))
def google_ends_a_stream_before_it_begins(p):
    ask = lambda: p.call("POST", GEN + "streamGenerateContent?alt=sse", GEMINI)
    p.world.push_google(("cut", [])); return [ask(), ask(), rests(p)]
# Three sessions at once leave three connections. Nobody listens on them any more, as after a change of network, and
# nobody says so. The next requests may not wait for minutes, nor each find out by itself.
@scene(**ONE_CLAUDE, before=over_http2)
def connections_die_without_a_word(p):
    p.world.gap = 0.3; p.world.push(CLAUDE, ("deaf",), ("deaf",), ("deaf",)); ids = [f"{i}" * 8 + "-2222-4333-8444-555555555555" for i in (1, 2, 3)]
    with cf.ThreadPoolExecutor(3) as pool: out = list(pool.map(lambda s: claude(p, s), ids))
    saw(not p.world.script[CLAUDE], "the end of its connections"); long = [{"role": "user", "content": "hello " * 50_000}]
    def quick(s): t = time.time(); r = claude(p, s, messages=long); return {**r, "whole": r["whole"] and time.time() - t < 15}
    return out + [quick(s) for s in ids] + [rests(p)]
# Claude knows its models by their own names, whatever the owner calls them here.
def only_real_names(w):
    answer = w.answer
    def strict(h, host, raw):
        if host == CLAUDE and h.path.startswith("/v1/messages") and "/" in json.loads(raw)["model"]: w.push(CLAUDE, ("status", 404, {"type": "error", "error": {"type": "not_found_error", "message": "unknown model"}}))
        return answer(h, host, raw)
    w.answer = strict
@scene(logins=(("claude-a", "claude"),), before=only_real_names, docs={"claude-a": {"prefix": "dev"}}, swap=(("routing:", "routing:\n  force-model-prefix: true"),), only=("client",))
def testing_an_account_with_a_prefix(p): return [{"status": p.call("POST", "/v8/management/credentials/verify", {"name": "claude-a.json", "model": m}, ADMIN)["status"]} for m in ("", "dev/claude-opus-5-6")] + [claude(p, model="dev/claude-opus-5-6")]
# Google may pause twice with the same token, or forget it.
@scene(logins=(("google-a", "antigravity"),), only=("client",), swap=(("request-retry: 1", "request-retry: 0"), ("routing:", "routing:\n  cooldown:\n    disable-cooling: true")))
def google_pauses_twice(p):
    out = []
    for whole in (True, False):
        for second in ("two", "one", None):
            parts = [google_part("FIRST", "CONTINUATION", "one"), google_part("SECOND", "CONTINUATION", second), google_part("LAST")]
            p.world.script.clear(); p.world.push_google(*[("status", 200, x) if whole else events_of(x) for x in parts])
            r = gemini_chat(p, not whole); out.append({"status": [r["status"], [w.decode() for w in (b"FIRST", b"SECOND", b"LAST", b"error", b"[DONE]") if w in r["body"]]]})
    return out
# The owner tests an account and puts another login in its file before the answer comes.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def an_account_is_replaced_while_it_is_tested(p):
    held = p.world.hangs["/v1/messages"] = threading.Event()
    with cf.ThreadPoolExecutor(1) as pool:
        r = pool.submit(p.call, "POST", "/v8/management/credentials/verify", {"name": "claude-a.json", "model": "claude-opus-5-6"}, ADMIN)
        within(3, lambda: p.world.work()); put_login(p, "claude-a", "claude-c", "claude"); time.sleep(0.8); held.set()
        return [{"status": r.result()["status"]}, account_state(p, "inference_verified")]
# A limit met just before the stop is still known after the next start.
@scene(logins=(("claude-a", "claude"), ("claude-b", "claude")), swap=(("routing:", "routing:\n  cooldown:\n    save-cooldown-status: true"),), only=("client",))
def limits_outlast_a_restart(p):
    p.world.push(CLAUDE, limit(300)); out = [claude(p)]
    p.stop(); p.log.close(); p.start(); p.world.seen.clear()
    out += [claude(p, f"{i}" * 8 + "-2222-4333-8444-555555555555") for i in (4, 5, 6)]
    return out + [{"status": sorted({s["account"] for s in p.world.work()})}]
# An account whose own proxy is dead: nothing about it may go out another way, refreshes included.
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), lasts=60, docs={"claude-a": {"proxy_url": "http://127.0.0.1:9"}}, only=("client",))
def an_accounts_own_proxy(p):
    out = [within(10, lambda: any("codex-a" in t for t in p.world.used))]; time.sleep(1)
    return out + [{"status": [t for t in p.world.used if "claude-a" in t]}, {"status": claude(p)["status"]}, {"status": sorted({w["account"] for w in p.world.work()})}]
# An account's own names for its models come before the config's.
ALIASES = [{"name": "claude-opus-5-6", "alias": "mine", "fork": True, "display-name": "My own"}, {"Name": " claude-haiku-4-5-20251001 ", "ALIAS": "shared"}, {"name": "claude-opus-5-5", "alias": "SHARED"}, {"name": "claude-opus-4-8", "alias": "forced", "force-mapping": True}, {"name": "claude-sonnet-5-6", "alias": "claude-sonnet-5-6"}, {"alias": "nothing"}]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), docs={"claude-a": {"model_aliases": ALIASES}}, swap=(("oauth:", "oauth:\n  model-alias:\n    claude:\n      - {name: claude-opus-5-6, alias: shared}\n      - {name: claude-opus-5-6, alias: theirs, fork: true}"),))
def an_accounts_own_aliases(p):
    return [p.call("GET", "/v1/models", headers=h) for h in (KEY, claude_code())] + [claude(p, model=m, stream=False) for m in ("mine", "shared", "forced", "theirs", "claude-opus-5-6", "nothing")]
@scene(only=("client",), swap=(("routing:", "observability:\n  logs: {logging-to-file: true}\nrouting:"),))
def far_off_log_cursor(p):
    logs = p.dir / "auth/logs"
    logs.mkdir(exist_ok=True)
    main = logs / "main.log"
    def quiet(secs):
        seen, since = None, time.time()
        while time.time() - since < secs:
            now = main.stat().st_size if main.exists() else 0
            if now != seen: seen, since = now, time.time()
            time.sleep(0.02)
    quiet(1.5)   # both still write of their start: what came of the model lists, for one
    main.unlink(missing_ok=True)
    (logs / "main.log.1").write_text("older\n")
    out = []
    for value in (0, -1, 2**63 - 1, -2**63, 1e300, "NaN"):
        quiet(0.4); main.write_text("")  # The previous poll can itself have written a line, a moment after its answer.
        cursor = dict(v=1, file="main.log", offset=0, size=0, modTime=value, fingerprint="unknown")
        raw = base64.urlsafe_b64encode(json.dumps(cursor).encode()).decode().rstrip("=")
        page = p.call("GET", "/v8/management/observability/logs?cursor=" + raw, headers=ADMIN)
        out.append({"status": [page["status"], json.loads(page["body"])["line-count"]]})
    return out

# The log of a failed request, by the id its client was given.
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("routing:", "observability:\n  logs:\n    logging-to-file: true\n    error-logs-max-files: 10\nrouting:"),))
def a_failed_requests_log(p):
    p.world.push(CLAUDE, ("status", 400, {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}))
    trace = claude(p)["headers"]["x-cpa-trace-id"]; time.sleep(0.5)
    return [{"status": p.call("GET", "/v8/management/observability/logs/requests/" + i, headers={"authorization": "Bearer admin-key"})["status"]} for i in (trace, trace[-36:], "nobody")]
# Zero error-logs-max-files disables count-based deletion, keeping every failure report.
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("routing:", "observability:\n  logs:\n    error-logs-max-files: 0\nrouting:"),))
def zero_error_file_limit(p):
    for i in range(11): p.call("POST", "/v1/messages", message(model=f"unknown-model-{i}"), claude_code())
    time.sleep(0.5)
    listed = p.call("GET", "/v8/management/observability/logs/errors", headers=ADMIN)
    return [{"status": [listed["status"], len(list(p.dir.rglob("error-*.log"))), len(json.loads(listed["body"])["files"])]}]
# With request-log on, successful and failed requests can both be looked up by full trace id or its last 36 chars.
# Body contents and sizes are omitted from this comparison because this proxy writes a redacted summary without bodies or headers.
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("routing:", "observability:\n  logs:\n    logging-to-file: true\n    request-log: true\nrouting:"),))
def request_log_records_every_request(p):
    out = []
    for fail in (False, True):
        if fail: p.world.push(CLAUDE, ("status", 400, {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}}))
        r = claude(p); trace = r["headers"]["x-cpa-trace-id"]; time.sleep(0.5)
        out.append({"status": [r["status"]] + [p.call("GET", "/v8/management/observability/logs/requests/" + i, headers=ADMIN)["status"] for i in (trace, trace[-36:], "nobody")]})
    listed = p.call("GET", "/v8/management/observability/logs/errors", headers=ADMIN)
    prefixes = sorted({re.sub(r"\d{4}-.*", "", f.name) for f in (p.dir / "auth/logs").iterdir()})
    return out + [{"status": [listed["status"], len(json.loads(listed["body"])["files"]), prefixes]}]
# Switching request-log on from the dashboard enables per-request lookup without a restart.
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("routing:", "observability:\n  logs:\n    logging-to-file: true\nrouting:"),))
def request_log_switched_on_at_runtime(p):
    put = p.call("PUT", "/v8/management/config/observability/logs/request-log", True, ADMIN); time.sleep(1.0)
    r = claude(p); trace = r["headers"]["x-cpa-trace-id"]; time.sleep(0.5)
    return [{"status": [put["status"], r["status"]] + [p.call("GET", "/v8/management/observability/logs/requests/" + i, headers=ADMIN)["status"] for i in (trace, trace[-36:])]}]
# A stream that fails after a sign of life ends as each kind of client expects.
@scene(logins=(("codex-a", "codex"),), only=("client",), swap=(("requests:", "requests:\n  streaming:\n    keepalive-seconds: 1\n    send-keepalive-before-ft: true"),))
def failing_after_a_sign_of_life(p):
    out = []
    for status, body in ((500, {"error": {"message": "it broke", "type": "api_error"}}), (400, {"error": {"message": "bad", "type": "invalid_request_error", "code": "nope"}}), (429, {"error": {"type": "usage_limit_reached", "message": "The usage limit has been reached", "resets_in_seconds": 3600}})):
        for headers in (codex_cli(), KEY):
            p.world.hangs[CODEX] = 2.4; p.world.push(CODEX, *[("status", status, body)] * 4)
            out.append(p.call("POST", "/v1/responses", response(), headers)); p.world.script.clear()
    return out
# A key saved from the dashboard isn't readable in the file, however it is saved.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def a_new_management_key(p):
    out, key = [], "admin-key"
    for method, path, body in (("PUT", "config/management/secret-key", "second-key"), ("PATCH", "config", {"management": {"secret-key": "third-key"}}), ("PUT", "config.yaml", None)):
        new = "fourth-key" if body is None else body if isinstance(body, str) else body["management"]["secret-key"]
        if body is None: body = re.sub(r"secret-key: .*", "secret-key: fourth-key", p.config.read_text()).encode()
        r = p.call(method, "/v8/management/" + path, body, {"authorization": "Bearer " + key, "content-type": "application/yaml" if isinstance(body, bytes) else "application/json"})
        time.sleep(1.0); text = p.config.read_text()  # Go hashes it a moment later
        out += [{"status": [r["status"], new in text, "$2a$" in text]}, {"status": [p.call("GET", "/v8/management/server/server-id", headers={"authorization": "Bearer " + k})["status"] for k in (new, key)]}]
        key = new
    return out
# Settings that change requests or lists, each seen from outside.
def rules(kind, protocol, params): return dict(swap=(("requests:", "requests:\n  payload:\n    " + kind + ":\n      - models: [{name: \"*\", protocol: " + protocol + "}]\n        params: " + json.dumps(params)),))
@scene(**rules("override", "codex", {"service_tier": "priority"}))
def codex_priority_rule_sets_routing_hint(p):
    out = [codex(p)]
    saw(p.world.work() and json.loads(p.world.work()[0]["raw"]).get("service_tier") == "priority", "a priority override")
    return out
@scene(**rules("default", "claude", {"max_tokens": 999, "top_k": 7}))
def defaults_give_way_to_what_was_asked(p): return [p.call("POST", "/v1/chat/completions", {**CHAT, "model": "claude-opus-5-6", "max_completion_tokens": 42}), p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 50, "top_k": 3, "messages": [{"role": "user", "content": "hello"}]}, {**KEY, "anthropic-version": "2023-06-01"})]
@scene(**rules("override", "claude", {"betas": ["made-up-beta"]}))
def a_rule_puts_betas_in_the_body(p): return [claude(p, stream=False)]
@scene(**rules("override", "claude", {"speed": "fast"}))
def a_rule_needs_a_beta(p): return [claude(p), claude(p, stream=False)]
def as_stream(events): return b"".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n".encode() for k, v in events)
# The connection breaks inside an event: the third, and the very first. Go passes the half event on.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def claude_torn(p):
    whole = as_stream(claude_events("claude-opus-5-6")); out = []
    for at in (whole.index(b"content_block_delta") + 60, 40): p.world.push(CLAUDE, ("torn", whole[:at])); out.append(claude(p))
    return out
@scene(logins=(("claude-a", "claude"),), only=("client",))
def claude_packed_without_a_word(p):
    p.world.push(CLAUDE, ("raw", gzip.compress(as_stream(claude_events("claude-opus-5-6"))), "text/event-stream")); return [claude(p)]
# Each part of an answer says for itself how it's packed, and one that breaks off after its end still counts.
@scene(logins=(("google-a", "antigravity"),))
def google_parts_packed_each_in_its_way(p):
    raw = lambda t, sig, pack: ("raw", (gzip.compress if pack else bytes)(events_of(google_part(t, "CONTINUATION", sig))[1]), "text/event-stream", {"Content-Encoding": "gzip"} if pack else {})
    p.world.push_google(raw("part one, ", "more", True), raw("part two, ", "yet more", False)); first = gemini_chat(p, True)
    p.world.push_google(raw("part one, ", "more", False), raw("part two, ", "yet more", True)); return [first, gemini_chat(p, True)]
@scene(logins=(("codex-a", "codex"),))
def codex_packed_and_cut_after_its_end(p):
    p.world.push(CODEX, ("torn", gzip.compress(as_stream(codex_events("gpt-6.1-sol"))))); return [codex_whole_answer(p), codex_whole_answer(p)]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def packed_streams(p):
    from compression import zstd
    events = as_stream(claude_events("claude-opus-5-6"))
    at = events.index(b"content_block_delta") + 5
    multiple = gzip.compress(events[:at]) + gzip.compress(events[at:])
    out = []
    for data, headers in [(multiple, {"Content-Encoding": "gzip"}), (zstd.compress(events), {}), (zstd.compress(events), {"Content-Encoding": "zstd"})]:
        p.world.push(CLAUDE, ("raw", data, "text/event-stream", headers))
        r = claude(p)
        saw(r["status"] == 200 and b"message_stop" in r["body"], "the last event")
        out.append(r)
    return out


# Who started a thread before a restart has to start it over.
@scene(logins=(("claude-a", "claude"),), only=("client",))
def a_thread_outlives_the_proxy(p):
    ask = lambda t: p.call("POST", "/v1/messages", message(stream=False, thread=t), {**claude_code(), "anthropic-beta": claude_code()["anthropic-beta"] + ",message-threads-2026-08-12"})
    first = ask({"type": "create"}); on = {"type": "continue", "previous_message_id": json.loads(first["body"]).get("id", "")}
    out = [first, ask(on)]; p.stop(); p.log.close(); p.start()
    return out + [ask(on)]
@scene(swap=(("requests:", "upstream:\n  claude:\n    disable-cloaking-model-list: true\nrequests:"),))
def other_models_by_their_own_names(p): return [p.call("GET", path, headers={**KEY, "anthropic-version": "2023-06-01"}) for path in ("/v1/models", "/v1/models/gpt-6.1-sol", "/v1/models/claude-opus-5-6")]
@scene()
def gemini_stream_as_json(p): return [p.call("POST", GEN + "streamGenerateContent?alt=json", GEMINI)]
@scene(logins=(("google-a", "antigravity"),))
def gemini_wrapped_count_tokens(p):
    return [p.call("POST", GEN + "countTokens", {"generateContentRequest": {"model": "models/gemini-4-neon", **GEMINI}}, KEY)]
@scene(logins=(("google-a", "antigravity"),), only=("client",), swap=(("request-retry: 1", "request-retry: 0"), ("max-retry-interval: 2", "max-retry-interval: 0")))
def gemini_malformed_call_no_cooldown(p):
    bad = {"response": {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "MALFORMED_FUNCTION_CALL"}]}}
    p.world.push_google(("status", 200, bad))
    r1, r2 = p.call("POST", GEN + "generateContent", GEMINI, KEY), p.call("POST", GEN + "generateContent", GEMINI, KEY)
    p.world.push_google(("raw", f"data: {json.dumps(bad)}\n\n".encode(), "text/event-stream"))
    s1, s2 = p.call("POST", GEN + "streamGenerateContent?alt=sse", GEMINI, KEY), p.call("POST", GEN + "streamGenerateContent?alt=sse", GEMINI, KEY)
    return [r1, r2, s1, s2]
@scene(logins=(("google-a", "antigravity"),), only=("client",))
def gemini_malformed_call_retries(p):
    bad = {"response": {"candidates": [{"content": {"role": "model", "parts": []}, "finishReason": "MALFORMED_FUNCTION_CALL"}]}}
    p.world.push_google(("status", 200, bad))
    r1 = p.call("POST", GEN + "generateContent", GEMINI, KEY)
    p.world.push_google(("raw", f"data: {json.dumps(bad)}\n\n".encode(), "text/event-stream"))
    s1 = p.call("POST", GEN + "streamGenerateContent?alt=sse", GEMINI, KEY)
    return [r1, s1]
@scene(logins=(("codex-a", "codex"),), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:\n  model-alias:\n    codex:\n      - {name: gpt-6.1-sol, alias: my-codex, fork: true}"),))
def usage_by_the_providers_name(p):
    codex(p, model="my-codex"); codex(p)
    return [{"status": [[d[k] for k in ("alias", "model", "provider", "failed")] for d in json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=5", headers={"authorization": "Bearer admin-key"})["body"])]}]
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def usage_queue_survives_disabling(p):
    take = lambda: len(json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=10", headers=ADMIN)["body"]))
    claude(p); claude(p); time.sleep(0.6)
    original = p.config.read_text()
    disabled = original.replace("usage-statistics-enabled: true", "usage-statistics-enabled: false")
    out = []
    for text in (disabled, original):
        p.config.write_text(text); time.sleep(2)
        saw(json.loads(p.call("GET", "/v8/management/config/observability/usage/usage-statistics-enabled", headers=ADMIN)["body"]) == (text == original), "usage setting")
        if text == disabled: claude(p); time.sleep(0.5)
        out.append(take())
    return [{"status": out}]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), only=("client",), swap=(("oauth:", "oauth:\n  model-alias:\n    claude:\n      - {name: claude-opus-5-6, alias: shared-model, fork: true}\n    codex:\n      - {name: gpt-6.1-sol, alias: shared-model, fork: true}"),))
def in_flight_follows_fallback_provider(p):
    p.world.push(CLAUDE, limit(120))
    p.world.push(CODEX, ("slow", 1.5))
    with cf.ThreadPoolExecutor(1) as pool:
        ans = pool.submit(p.call, "POST", "/v1/chat/completions", {**CHAT, "model": "shared-model"})
        saw(within(5, lambda: len(p.world.work()) >= 2)["status"] == "in time", "fallback to codex")
        time.sleep(0.1)
        stats = json.loads(p.call("GET", "/v8/management/observability/requests/in-flight", headers=ADMIN)["body"])
        r = ans.result()
    return [{"status": [r["status"], stats["in_flight"], stats["by_provider"]]}]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex")), only=("client",))
def refused_token_renewal_not_counted_as_failure(p):
    p.world.tokens.clear()
    return [claude(p), codex(p), account_state(p, "name", "success", "failed", "status")]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex"), ("google-a", "antigravity")), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def token_counts_leave_no_usage(p):
    take = lambda: len(json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=10", headers=ADMIN)["body"]))
    claude(p); time.sleep(0.5); first = take()
    p.call("POST", "/v1/messages/count_tokens", message(model="claude-opus-5-6"), claude_code())
    p.call("POST", "/v1/messages/count_tokens", message(model="gpt-6.1-sol"), claude_code())
    p.call("POST", GEN + "countTokens", GEMINI, KEY)
    time.sleep(0.5)
    return [{"status": [first, take()]}]
@scene(logins=(("claude-a", "claude"), ("claude-b", "claude")), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def retry_records_each_attempt(p):
    p.world.push(CLAUDE, limit(120))
    r = claude(p)
    saw(len({w["account"] for w in p.world.work()}) == 2, "two claude accounts")
    time.sleep(0.6)
    rows = json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=10", headers=ADMIN)["body"])
    return [{"status": [r["status"], [[x["provider"], x["failed"]] for x in rows]]}]
@scene(logins=(("claude-a", "claude"),), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def usage_records_delivery_mode(p):
    out = []
    for s in (False, True):
        claude(p, stream=s); time.sleep(0.5)
        rows = json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=5", headers=ADMIN)["body"])
        out.append([len(rows), rows[0].get("stream") if rows else None])
    return [{"status": out}]
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex"), ("google-a", "antigravity")), only=("client",), swap=(("oauth:", "observability:\n  usage:\n    usage-statistics-enabled: true\noauth:"),))
def usage_records_match_go_fields(p):
    # Exclude volatile timings, upstream transport headers, optional tool counts, and raw client api_key.
    skip = {"latency_ms", "ttft_ms", "generation_ms", "response_headers", "tool_usage_details", "api_key"}
    clean = lambda rows: [{k: v for k, v in r.items() if k not in skip} for r in rows]
    drain = lambda: clean(json.loads(p.call("GET", "/v8/management/observability/usage/queue?count=50", headers=ADMIN)["body"]))
    cached_claude = [
        ("message_start", {"message": {"id": "m1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 2000, "output_tokens": 1, "service_tier": "standard"}}}),
        ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "hello"}}),
        ("content_block_stop", {"index": 0}),
        ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"input_tokens": 9, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 2000, "output_tokens": 77}}),
        ("message_stop", {}),
    ]
    whole_claude = {"id": "m2", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 9, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 2000, "output_tokens": 77}}
    cx_usage = {"input_tokens": 900, "input_tokens_details": {"cached_tokens": 700}, "output_tokens": 50, "output_tokens_details": {"reasoning_tokens": 20}, "total_tokens": 950}
    cx_ev = codex_events("gpt-6.1-sol")
    cx_ev[-1][1]["response"]["usage"] = cx_usage
    g_resp = {"response": {"candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 500, "cachedContentTokenCount": 300, "candidatesTokenCount": 40, "thoughtsTokenCount": 60, "totalTokenCount": 600}, "modelVersion": "gemini-4-neon", "responseId": "g1"}}
    # 1-2: Claude stream & whole with cache
    p.world.push(CLAUDE, ("events", cached_claude)); claude(p, output_config={"effort": "high"})
    p.world.push(CLAUDE, ("status", 200, whole_claude)); claude(p, stream=False, output_config={"effort": "high"})
    # 3-4: Codex stream & whole with reasoning + cache
    p.world.push(CODEX, ("events", cx_ev)); codex(p, service_tier="priority")
    p.world.push(CODEX, ("events", cx_ev)); codex(p, stream=False, service_tier="priority")
    # 5: Gemini with cached + thoughts
    p.world.push_google(("status", 200, g_resp)); p.call("POST", GEN + "generateContent", GEMINI, KEY)
    # 6: Failed try (400)
    p.world.push(CLAUDE, ("status", 400, {"type": "error", "error": {"type": "invalid_request_error", "message": "no"}})); claude(p, output_config={"effort": "high"})
    # 7: Cut mid-stream
    p.world.push(CLAUDE, ("cut", cached_claude[:3])); claude(p, output_config={"effort": "high"})
    # 8: Client leaves mid-stream
    p.world.gap = 0.3; p.call("POST", "/v1/messages", message(output_config={"effort": "high"}), claude_code(), leave_after=20); p.world.gap = 0
    time.sleep(1.5)
    return [{"status": 200, "body": json.dumps(drain()).encode()}]
ADMIN = {"authorization": "Bearer admin-key", "content-type": "application/json"}
# The page a provider sends the browser back to has no key to show.
@scene(only=("client",))
def sign_in_callback_without_a_key(p): return [p.call("POST", "/v8/management/oauth/callback", {"provider": "claude", "state": "zzzz", "code": "c"}, {"content-type": "application/json"}), p.call("GET", "/v8/management/oauth/callback?state=zz&code=1", headers={}), p.call("GET", "/v8/management/credentials", headers={})]
@scene(logins=(("claude-a", "claude"),), only=("client",))
def letting_conversations_go(p):
    long = [{"role": "user", "content": "hello " * 900}, {"role": "assistant", "content": "yes"}, {"role": "user", "content": "more"}]
    for m in (long, long + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "again"}]): p.call("POST", "/v1/messages", {"model": "claude-opus-5-6", "max_tokens": 5, "messages": m}, {**KEY, "anthropic-version": "2023-06-01"})
    claude(p)
    return [p.call("DELETE", "/v8/management/routing/session-affinity?name=claude-a.json", headers=ADMIN) for _ in range(2)]
@scene(only=("client",), swap=(("oauth:", "oauth:\n  providers:\n    aistudio:\n      ws-auth: false"),))
def a_profile_key_without_ws_auth(p):
    tag = lambda x: {**ADMIN, "if-match": p.call("GET", "/v8/management/" + x, headers=ADMIN)["headers"]["etag"]}
    r = p.call("POST", "/v8/management/client-profiles", {"label": "one", "policies": {n: {"mode": "automatic"} for n in ("claude", "codex", "antigravity")}}, tag("client-profiles"))
    r = p.call("POST", "/v8/management/client-profile-keys", {"label": "k", "profile_ref": json.loads(r["body"])["result"]["profile_ref"], "api_key": "client-key"}, tag("client-profile-keys"))
    return [{"status": [r["status"], json.loads(r["body"])]}]
def also_in_a_folder(w): (w.dir / "auth/sub").mkdir(); w.login(w.dir / "auth/sub", "codex-a", "codex")
@scene(logins=(("codex-a", "codex"),), before=also_in_a_folder, only=("client",))
def an_account_in_a_folder(p):
    files = lambda: json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"]
    out = [{"status": sorted((f["name"], f["id"]) for f in files())}]
    out.append({"status": p.call("PATCH", "/v8/management/credentials/status", {"name": "sub/codex-a.json", "disabled": True}, ADMIN)["status"]})
    return out + [{"status": sorted((f["name"], f["disabled"]) for f in files())}]
# What the dashboard's "Verify" says, and what is known of the account afterwards.
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex"), ("google-a", "antigravity")), only=("client", "left"))
def verifying_accounts(p):
    admin = {"authorization": "Bearer admin-key", "content-type": "application/json"}
    def verify(name):
        r = p.call("POST", "/v8/management/credentials/verify", {"name": name + ".json"}, admin); d = json.loads(r["body"])
        return {"status": [r["status"], *(d.get(k, "(absent)") for k in ("status", "verified", "inference_verified", "recovery_stage", "renewal_state"))]}
    def known(): return {"status": [[f[k] if k in f else "(absent)" for k in ("name", "status", "unavailable", "success", "failed", "inference_verified", "recovery_stage")] for f in json.loads(p.call("GET", "/v8/management/credentials", headers=admin)["body"])["files"]]}
    out = [verify("claude-a"), verify("codex-a"), verify("google-a"), known()]
    p.world.push(CODEX, ("events", spent_codex)); p.world.push(CLAUDE, limit(300)); p.world.push_google(("status", 200, google_error()))
    return out + [verify("codex-a"), verify("claude-a"), verify("google-a"), known(), verify("codex-a"), known()]
def trades_codes(w):
    """Lets the pretend internet also trade OAuth sign-in codes and answer userinfo/profile lookups."""
    import urllib.parse
    old_login, old_answer = w.login_server, w.answer
    def server(h, host, raw):
        body = json.loads(raw) if raw[:1] == b"{" else dict(urllib.parse.parse_qsl(raw.decode()))
        if body.get("grant_type") != "authorization_code": return old_login(h, host, raw)
        code = body.get("code", "")
        with w.lock: a, r = w.mint(code)
        uid = f"{abs(hash_of(code)):032x}"; u = f"{uid[:8]}-{uid[8:12]}-4{uid[13:16]}-8{uid[17:20]}-{uid[20:32]}"
        out = {"access_token": a, "refresh_token": r, "expires_in": 10 * 86_400 if host == CODEX_LOGIN else 28800, "token_type": "Bearer", "scope": "user:inference user:profile" if host != GOOGLE_LOGIN else "https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email"}
        if host == CLAUDE_LOGIN: out |= {"account": {"uuid": u, "email_address": code + "@example.com"}, "organization": {"uuid": u, "name": "org"}}
        if host == CODEX_LOGIN: out["id_token"] = w.jwt(code)
        w.reply(h, 200, json.dumps(out).encode())
    def answer(h, host, raw):
        if host.endswith("googleapis.com") and "userinfo" in h.path:
            n = w.tokens.get(h.headers.get("authorization", "")[7:], "?")
            return w.reply(h, 200, json.dumps({"email": n + "@example.com", "id": str(abs(hash_of(n)))[:20], "verified_email": True}).encode())
        if h.path.startswith("/api/oauth/profile"):
            n = w.tokens.get(h.headers.get("authorization", "")[7:], "?")
            return w.reply(h, 200, json.dumps({"account": {"uuid": "u-" + n, "email": n + "@example.com"}, "organization": {"uuid": "o-" + n, "name": "n"}}).encode())
        return old_answer(h, host, raw)
    w.login_server, w.answer = server, answer
# A sign-in with its own proxy sends every request over it, saves it, and refuses bad addresses without leaking passwords.
@scene(logins=(), before=trades_codes, swap=(('proxy-url: "', 'proxy-url: "http://127.0.0.1:9" # '),), only=("client",))
def signing_in_over_a_proxy(p):
    out = []
    secret = "proxy-secret-pw"
    for bad in ("direct", "none", "ftp://127.0.0.1:8080", "http://:8080", "http://127.0.0.1:0", "http://127.0.0.1:8080/p", "socks5://127.0.0.1", f"http://u:{secret}@bad host:80"):
        r = p.call("POST", "/v8/management/oauth/auth-url", {"provider": "claude", "proxy_url": bad}, ADMIN)
        out.append({"status": [r["status"], json.loads(r["body"]).get("error"), secret in r["body"].decode()]})
    # A dead sign-in proxy fails without sending a byte elsewhere or leaking its password.
    r = p.call("POST", "/v8/management/oauth/auth-url", {"provider": "claude", "proxy_url": f"http://u:{secret}@127.0.0.1:9"}, ADMIN)
    st = json.loads(r["body"]).get("state", "")
    if st:
        p.call("POST", "/v8/management/oauth/callback", {"provider": "claude", "state": st, "code": "via-dead"}, ADMIN)
        within(15, lambda: json.loads(p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)["body"]).get("status") != "wait")
        sr = p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)
        out.append({"status": [sr["status"], json.loads(sr["body"]).get("status"), len(p.world.seen), secret in sr["body"].decode()]})
    # Global proxy is dead (127.0.0.1:9); sign-in succeeds only if every request uses proxy_url.
    via = p.world.url.replace("http://", f"http://u:{secret}@")
    for prov in ("claude", "codex", "antigravity"):
        r = p.call("POST", "/v8/management/oauth/auth-url", {"provider": prov, "proxy_url": via}, ADMIN)
        st = json.loads(r["body"]).get("state", "")
        out.append({"status": [r["status"], bool(st), secret in r["body"].decode()]})
        if st:
            p.call("POST", "/v8/management/oauth/callback", {"provider": prov, "state": st, "code": f"via-{prov}"}, ADMIN)
            within(15, lambda st=st: json.loads(p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)["body"]).get("status") != "wait")
            sr = p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)
            out.append({"status": [sr["status"], json.loads(sr["body"]).get("status"), secret in sr["body"].decode()]})
    saved = sorted((p.dir / "auth").glob("*.json"))
    out.append({"status": [(f.name, json.loads(f.read_text()).get("proxy_url") == via) for f in saved]})
    # Renewing every saved account uses its saved proxy_url, not the dead global proxy, and sends each refresh token once.
    for f in saved:
        rr = p.call("POST", "/v8/management/credentials/refresh", {"name": f.name}, ADMIN)
        out.append({"status": [rr["status"], json.loads(rr["body"]).get("ok")]})
    out.append({"status": [sorted({t for t in p.world.used if t and p.world.used.count(t) > 1 and "google" not in t}), secret in (p.dir / "log").read_text(errors="replace")]})
    return out
# Testing or bulk-refreshing an account that is turned off sends no request and matches Go's refusal.
@scene(logins=(("claude-a", "claude"), ("codex-a", "codex"), ("google-a", "antigravity")), lasts=10 * 86_400, docs={"google-a": {"disabled": True}}, before=trades_codes)
def testing_an_account_that_is_off(p):
    out = [
        p.call("PATCH", "/v8/management/credentials/status", {"name": "claude-a.json", "disabled": True}, ADMIN),
        p.call("PATCH", "/v8/management/credentials/fields", {"name": "codex-a.json", "disabled": True}, ADMIN),
    ]
    for name in ("claude-a.json", "codex-a.json", "google-a.json"):
        r = p.call("POST", "/v8/management/credentials/verify", {"name": name}, ADMIN)
        d = json.loads(r["body"])
        c = d.get("credential") or {}
        # Not its status_message: Go shows "disabled via management API" there until it rereads the file, sooner or later.
        out.append({"status": [r["status"], d.get("status"), d.get("verified"), d.get("error"), c.get("disabled"), c.get("status"), c.get("success"), c.get("failed"), c.get("inference_verified"), c.get("unavailable")]})
    out.append(p.call("POST", "/v8/management/credentials/refresh", {"all": True}, ADMIN))
    # Re-signing in to a disabled account with verify=true also refuses verification without sending a work request.
    r = p.call("POST", "/v8/management/oauth/auth-url", {"provider": "codex", "name": "codex-a.json", "verify": True}, ADMIN)
    st = json.loads(r["body"])["state"]
    p.call("POST", "/v8/management/oauth/callback", {"provider": "codex", "state": st, "code": "codex-a"}, ADMIN)
    within(15, lambda: json.loads(p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)["body"]).get("status") != "wait")
    sr = p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)
    sd = json.loads(sr["body"])
    out.append({"status": [sr["status"], sd.get("status"), sd.get("verification_error"), sd.get("inference_verified")]})
    return out
# Re-signing in by name to an older Antigravity file without antigravity_account_binding updates it in place, even with a dead token.
@scene(logins=(("google-a", "antigravity"),), before=trades_codes, only=("client", "left"))
def old_google_file_named_sign_in(p):
    p.world.tokens = {t: a for t, a in p.world.tokens.items() if a != "google-a"}
    r = p.call("GET", "/v8/management/oauth/auth-url?provider=antigravity&name=google-a.json", headers=ADMIN)
    st = json.loads(r["body"])["state"]
    cb = p.call("POST", "/v8/management/oauth/callback", {"provider": "antigravity", "state": st, "code": "google-a"}, ADMIN)
    within(15, lambda: json.loads(p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)["body"]).get("status") != "wait")
    sr = p.call("GET", f"/v8/management/oauth/status?state={st}", headers=ADMIN)
    within(5, lambda: "antigravity_capability_hints" in json.loads((p.dir / "auth/google-a.json").read_text()))
    return [cb, sr]
# A Google account suspended for TOS_VIOLATION stays off across reloads, verify, and restart until re-enabled.
@scene(logins=(("google-a", "antigravity"), ("google-b", "antigravity")), swap=(("session-affinity: true", "session-affinity: false"),), only=("client",))
def google_suspended_for_terms(p):
    tos = ("status", 403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "This service has been disabled in this account for violation of Terms of Service.", "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "TOS_VIOLATION", "domain": "cloudcode-pa.googleapis.com", "metadata": {"appeal_url": "https://support.google.com/appeal", "appeal_url_link_text": "Submit an appeal"}}]}})
    ask = lambda: p.call("POST", GEN + "generateContent", GEMINI)
    cred = lambda name: [f for f in json.loads(p.call("GET", "/v8/management/credentials", headers=ADMIN)["body"])["files"] if f["name"] == f"{name}.json"][0]
    snap = lambda name: {k: cred(name).get(k) for k in ("status", "status_message", "unavailable", "disabled", "tos_appeal_url", "tos_appeal_url_text")}
    disk = lambda name: {k: v for k, v in json.loads((p.dir / f"auth/{name}.json").read_text()).items() if "disab" in k or "tos" in k}
    p.world.push_google(tos)
    r1 = ask()
    w = p.world.work()[0]["account"]
    o = "google-b" if w == "google-a" else "google-a"
    out = [r1, {"status": snap(w)}, {"status": disk(w)}]
    # Verify refuses without sending a work request.
    n = len(p.world.work())
    v = p.call("POST", "/v8/management/credentials/verify", {"name": f"{w}.json"}, ADMIN)
    out.append({"status": [v["status"], len(p.world.work()) - n]})
    # Changing another account's file does not bring the suspended account back.
    f = p.dir / f"auth/{o}.json"; d = json.loads(f.read_text()); d["note"] = "edited"; f.write_text(json.dumps(d)); time.sleep(1.5)
    n = len(p.world.work())
    for _ in range(6): ask()
    out.append({"status": sum(x["account"] == w for x in p.world.work()[n:])})
    # Restart keeps it off.
    p.stop(); p.log.close(); p.start()
    n = len(p.world.work())
    for _ in range(4): ask()
    out.append({"status": [snap(w), sum(x["account"] == w for x in p.world.work()[n:])]})
    # Turning it back on via the dashboard clears the TOS fields and lets it serve again.
    en = p.call("PATCH", "/v8/management/credentials/status", {"name": f"{w}.json", "disabled": False}, ADMIN)
    time.sleep(0.5)
    n = len(p.world.work())
    for _ in range(4): ask()
    out.append({"status": [en["status"], snap(w), disk(w), sum(x["account"] == w for x in p.world.work()[n:]) > 0]})
    return out
@scene()
def stops_cleanly(p):
    p.world.gap = 0.3
    with cf.ThreadPoolExecutor(1) as pool:
        r = pool.submit(claude, p); time.sleep(0.8); said = p.stop()
        return [r.result(), {"status": said}]
@scene()
def flat_config(p):
    p.stop()
    p.config.write_text(f"# flat header\nhost: 127.0.0.1\nport: {p.port}\nauth-dir: {p.dir}/auth\napi-keys:\n  - client-key\nproxy-url: \"{p.world.url}\"\nrequest-retry: 1\nremote-management:\n  secret-key: flat-admin\n  disable-control-panel: true\n  disable-auto-update-panel: true\nmystery-setting: 42\ndebug: false\n")
    p.start()
    after = p.config.read_text()
    start_files = sorted(f.name for f in p.dir.iterdir() if "config" in f.name and not f.name.endswith(".lock"))
    stayed_flat = ("config-version:" not in after and "# flat header" in after and "mystery-setting: 42" in after
                   and "server-id:" in after and "flat-admin" not in after and "$2a$10$" in after)
    req = claude(p)
    hdr = {"authorization": "Bearer flat-admin", "content-type": "application/json"}
    raw = p.call("GET", "/v8/management/config.yaml?raw=true", headers=hdr)
    v8 = p.call("GET", "/v8/management/config.yaml", headers=hdr)
    put = p.call("PUT", "/v8/management/config/routing/retry/request-retry", 4, hdr)
    migrated = p.config.read_text()
    edit_files = sorted(f.name for f in p.dir.iterdir() if "config" in f.name and not f.name.endswith(".lock"))
    now_v8 = ("config-version: 8" in migrated and "# flat header" in migrated and "# mystery-setting: 42" in migrated
              and "request-retry: 4" in migrated)
    p.config.write_text(f"host: 127.0.0.1\nport: {p.port}\nauth-dir: {p.dir}/auth\napi-keys:\n  - other-key\nproxy-url: \"{p.world.url}\"\n")
    reloaded = within(6, lambda: p.call("GET", "/v1/models", headers={"authorization": "Bearer other-key"})["status"] == 200)
    old_key = p.call("GET", "/v1/models", headers={"authorization": "Bearer client-key"})["status"]
    return [req, {"status": [start_files, stayed_flat, raw["status"], b"config-version:" not in raw["body"], v8["status"], b"config-version: 8" in v8["body"], put["status"], edit_files, now_v8, reloaded, old_key]}]
@scene(only=("client",))
def dot_env(p):
    p.stop()
    static_dir = p.dir / "static_from_env"; static_dir.mkdir()
    (static_dir / "management.html").write_text("<html>env-panel</html>")
    wp_dir = p.dir / "wp_from_env"; wp_dir.mkdir()
    p.config.write_text(f"config-version: 8\nserver:\n  host: 127.0.0.1\n  port: {p.port}\n  trusted-proxies: [127.0.0.1]\naccess:\n  api-keys: [client-key]\nobservability:\n  logs:\n    logging-to-file: true\nmanagement:\n  allow-remote: false\n  disable-control-panel: false\n  disable-auto-update-panel: true\noauth:\n  auth-dir: {p.dir}/auth\n")
    dotenv_text = f"# .env comment\nBASE=from-env\nexport MANAGEMENT_PASSWORD=\"${{BASE}}-file\" # inline\nMANAGEMENT_STATIC_PATH={static_dir}\nWRITABLE_PATH={wp_dir}\n"
    (p.dir / ".env").write_text(dotenv_text)
    p.start()
    cfg_r = p.call("GET", "/v8/management/config", headers={"authorization": "Bearer from-env-file"})
    rem_r = p.call("GET", "/v8/management/config", headers={"authorization": "Bearer from-env-file", "x-forwarded-for": "203.0.113.5"})
    bad_r = p.call("GET", "/v8/management/config", headers={"authorization": "Bearer wrong"})
    yml_r = p.call("GET", "/v8/management/config.yaml", headers={"authorization": "Bearer from-env-file"})
    old_r = p.call("GET", "/v0/management/config", headers={"authorization": "Bearer from-env-file"})
    panel_r = p.call("GET", "/management.html", headers={})
    wp_log = (wp_dir / "logs/main.log").exists()
    leaked = (b"from-env-file" in cfg_r["body"] or b"from-env-file" in yml_r["body"] or b"from-env-file" in old_r["body"]
              or "from-env-file" in p.config.read_text() or "from-env-file" in (p.dir / "log").read_text(errors="replace"))
    dotenv_unchanged = (p.dir / ".env").read_text() == dotenv_text
    p.stop(); p.start(env_extra={"MANAGEMENT_PASSWORD": "from-real-env"})
    env_wins = [p.call("GET", "/v8/management/config", headers={"authorization": f"Bearer {pw}"})["status"] for pw in ("from-real-env", "from-env-file")]
    p.stop(); p.start(env_extra={"MANAGEMENT_PASSWORD": ""})
    empty_env_wins = p.call("GET", "/v8/management/config", headers={"authorization": "Bearer from-env-file"})["status"]
    return [{"status": [cfg_r["status"], rem_r["status"], bad_r["status"], panel_r["status"], panel_r["body"].decode(), wp_log, leaked, dotenv_unchanged, env_wins, empty_env_wins]}]


# ---- comparing
IDS = [(re.compile(rb"\bcch=(?!00000;)[0-9a-f]{5};"), b"cch=<signed>;"), (re.compile(rb"\bmcp__[a-z]+_[a-z]+__[a-z]+_(?=shell\b)"), b"mcp__<two words>__<word>_"), (re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), b"<uuid>"), (re.compile(rb"\b20\d{12}-(?=[0-9a-f]{16})"), b"<when>-"), (re.compile(rb"\$2a\$10\$[./A-Za-z0-9]{53}"), b"<bcrypt>"),
       (re.compile(rb"-?(?<![0-9a-f])[0-9a-f]{16,64}(?![0-9a-f])"), b"<hex>"), (re.compile(rb"\b1[78]\d{8}(\d{3}|\d{6}|\d{9})?\b"), b"<time>"),
       (re.compile(rb"\b20\d\d-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:\d\d)"), b"<when>"), (re.compile(rb"judge-\w+"), b"<dir>"), (re.compile(rb"127\.0\.0\.1:\d+|(?<=\"port\":)\s*\d+"), b"<port>")]
KNOWN = (SESSION, "22222222-2222-4333-8444-555555555555", "33333333-2222-4333-8444-555555555555")


def plain(b):
    b = b.replace(DEVICE.encode(), b"<caller device>")
    for i, s in enumerate(KNOWN): b = b.replace(s.encode(), b"<session %d>" % i)
    for pat, to in IDS: b = pat.sub(to, b)
    return b


def shape(b):
    """A body as something to compare: JSON as values, a stream as its events, anything else as text."""
    b = plain(b)
    try:
        d = json.loads(b)
        if isinstance(d, dict) and isinstance(d.get("accounts"), list): d["accounts"].sort(key=lambda a: a.get("label", ""))  # Go lists them in no order
        return d
    except ValueError: pass
    if b"data:" in b or b"event:" in b:
        out = []
        for e in re.split(rb"\r?\n\r?\n", b.strip()):
            lines = {}
            for l in e.splitlines():
                k, _, v = l.partition(b":")
                try: lines[k.decode()] = json.loads(v)
                except ValueError: lines[k.decode()] = v.strip().decode(errors="replace")
            out.append(lines)
        return out
    return b.decode(errors="replace")


SKIP_IN = {"date", "content-length", "transfer-encoding", "connection", "vary", "keep-alive"}
SKIP_OUT = {"host", "content-length", "connection", "accept-encoding", "transfer-encoding", "proxy-connection"}


def heads(pairs, skip): return {k.lower(): plain(v.encode()).decode() for k, v in sorted(pairs) if k.lower() not in skip}


def seen(p, crowd):
    out = [{"to": f"{s['method']} {s['host']}{s['path']}", "query": s["query"], "account": s["account"], "headers": heads(s["headers"], SKIP_OUT), "body": shape(s["raw"])} for s in p.world.work()]
    return {"requests": len(out)} if crowd else {f"{i}": s for i, s in enumerate(out)}


def left(p):
    files = {}
    for f in sorted((p.dir / "auth").rglob("*.json")):
        try: d = json.loads(f.read_text())
        except ValueError: d = "not JSON"
        files[str(f.relative_to(p.dir / "auth"))] = shape(json.dumps(d).encode())
    return {"files": files, "refreshes": sorted(p.world.used), "sent twice": sorted({t for t in p.world.used if t and p.world.used.count(t) > 1 and "google" not in t})}


def by_who_served(files, served):
    """Which accounts a crowd's first requests go to is chance in Go, and an account gets its device ID with its first
    request. So each proxy has to have written one for exactly the accounts that served, instead of for the same ones."""
    out = {}
    for name, d in files.items():
        if isinstance(d, dict) and d.get("type") == "claude":
            ids = d.get("claude_device_ids", "(absent)")
            if ids == (["<hex>"] if name.removesuffix(".json") in served else "(absent)"): ids = "(as it served)"
            d = {**d, "claude_device_ids": ids}
        out[name] = d
    return out


def client_body(body):
    """Compare CPA capsules by their authenticated contents. Each seal has a
    fresh nonce. Keep the summary out of difference reports, and require the
    same seal throughout a stream."""
    if b"cpa-ag-compact-v1:" not in body or b"cmp_ag_compact_" not in body: return shape(body)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    seen = set()

    def opened(m):
        encoded = m[1]
        seen.add(encoded)
        if len(seen) != 1: raise ValueError("compaction changed during the stream")
        raw = base64.urlsafe_b64decode(encoded + b"=" * (-len(encoded) % 4))
        plain = AESGCM(hashlib.sha256(b"CLIProxyAPI").digest()).decrypt(raw[:12], raw[12:], None)
        data = json.loads(plain)
        created = data.pop("created_at")
        if type(created) is not int or abs(time.time() - created) > 300: raise ValueError("invalid compaction time")
        digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).digest()
        return b'"encrypted_content":"cpa-ag-compact-v1:' + base64.urlsafe_b64encode(digest) + b'"'

    body = re.sub(rb'"encrypted_content"\s*:\s*"cpa-ag-compact-v1:([a-zA-Z0-9_-]+)"', opened, body)
    # Keep the times numeric so shape() parses the JSON before comparing fields.
    def timestamp(m):
        if abs(time.time() - int(m[2])) > 300: raise ValueError("invalid response time")
        return m[1] + b"0"

    if seen: body = re.sub(rb'("(?:created|completed)_at"\s*:\s*)(1[78]\d{8})(?=[,}])', timestamp, body)
    return shape(body)


def view(p, got, crowd, only=()):
    client = {f"{i}": {k: (heads(v.items(), SKIP_IN) if k == "headers" else client_body(v) if k == "body" else v) for k, v in r.items()} for i, r in enumerate(got)}
    all = {"client": client, "provider": seen(p, crowd), "left": left(p), "usage": p.world.asked_usage()}
    if crowd: all["left"]["files"] = by_who_served(all["left"]["files"], {s["account"] for s in p.world.work()})
    return {k: v for k, v in all.items() if not only or k in only}


DRIFT = 2     # seconds: the two proxies don't run in step
JITTER = 29   # Go adds 1 to 30 random seconds to a Claude limit, so two waits may be that far apart
SPAN = re.compile(r"(?:\d+[hms])+")
WAIT = re.compile(r"(?<=retry after )" + SPAN.pattern)


def seconds(span): return sum(int(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([hms])", span))


def near(at, a, b, claude_limits=False):
    """Whether two waits are the same but for the time that passed, and in a scene about Claude's limits for
    what Go adds at random."""
    most = DRIFT + (JITTER if claude_limits else 0)
    if at.endswith("headers.retry-after"):
        try: return abs(int(a) - int(b)) <= most
        except (TypeError, ValueError): return False
    if isinstance(a, str) and isinstance(b, str):
        if at.endswith("reset_time"): return bool(SPAN.fullmatch(a) and SPAN.fullmatch(b)) and abs(seconds(a) - seconds(b)) <= most
        x, y = WAIT.findall(a), WAIT.findall(b)
        return bool(x) and len(x) == len(y) and WAIT.sub("<wait>", a) == WAIT.sub("<wait>", b) and all(abs(seconds(i) - seconds(k)) <= most for i, k in zip(x, y))
    return at.endswith("reset_seconds") and type(a) is int and type(b) is int and abs(a - b) <= most


def differences(a, b, at="", claude_limits=False):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)): yield from differences(a.get(k, "(absent)"), b.get(k, "(absent)"), f"{at}.{k}" if at else str(k), claude_limits)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)): yield from differences(x, y, f"{at}[{i}]", claude_limits)
    # Python takes `true` for 1, and no provider does.
    elif (a != b or type(a) is not type(b)) and not near(at, a, b, claude_limits): yield at, a, b


def run(cmd, name):
    f, setup = SCENES[name]
    crowd = setup.get("crowd", False)
    p = Under(cmd, **{k: v for k, v in setup.items() if k not in ("crowd", "only", "claude_limits", "go_renews_again")})
    try: return view(p, f(p), crowd, setup.get("only", ())), p.dir
    finally:
        p.stop(); p.world.server.shutdown(); PORTS.pop(p.port).close()


def renewed_once(go):
    """What Go's run looks like without the second renewal it sometimes sends for claude-a's refused login. Anything but
    that one renewal, saved and used, stays as it is."""
    old, new, sent = "sk-ant-oat01-access-claude-a-2", "sk-ant-oat01-access-claude-a-3", "refresh-claude-a-2"
    files, refreshes = go["left"]["files"], go["left"]["refreshes"]
    login = files.get("claude-a.json")
    if refreshes.count(sent) != 1 or not isinstance(login, dict) or (login.get("access_token"), login.get("refresh_token")) != (new, "refresh-claude-a-3"): return go
    turn = lambda s: {**s, "headers": {**s["headers"], "authorization": f"Bearer {old}"}} if s["headers"].get("authorization") == f"Bearer {new}" else s
    return {**go, "provider": {i: turn(s) for i, s in go["provider"].items()},
            "left": {**go["left"], "files": {**files, "claude-a.json": {**login, "access_token": old, "refresh_token": sent}}, "refreshes": [t for t in refreshes if t != sent]}}


def compare(name, go, it):
    setup, again = SCENES[name][1], []
    # The owner, 2026-12-29: Go may renew twice in this scene. Ours may not, even when Go does.
    if setup.get("go_renews_again"):
        once = renewed_once(go)
        again = [(at, x, y, "Go sometimes renews a refused login a second time; ours renews it once") for at, x, y in differences(go, once)]
        go = once
    return again + [(at, x, y, meant(at, x, y)) for at, x, y in differences(go, it, "", setup.get("claude_limits", False))]


def judge(name, other):
    """What differs in a scene, and what Go did otherwise the first time, if it had to be asked again.

    Go doesn't always do the same: now and then it renews a refused token twice, say. So the other proxy, which runs
    once, has to match something Go really does, and a difference counts when three runs of Go all show it."""
    asked = []
    try:
        with cf.ThreadPoolExecutor(2) as pool:
            a, b = pool.submit(run, [str(GO), "--config", "{config}"], name), pool.submit(run, other, name)
            (go, gd), (it, od) = a.result(), b.result()
        out = compare(name, go, it)
        while any(not why for *_, why in out) and len(asked) < 2:
            asked += [sorted(at for at, _, _, why in out if not why)]
            go, gd = run([str(GO), "--config", "{config}"], name)
            out = compare(name, go, it)
    except Exception as e: return name, [("(running it)", "", f"{type(e).__name__}: {e}", "")], "", []
    return name, out, f"{gd} {od}", asked


def main():
    a = argparse.ArgumentParser(); a.add_argument("--other", default=f"{ROOT}/build/blood-cliproxy --config {{config}}"); a.add_argument("--only", default="*"); a.add_argument("-v", action="store_true"); a.add_argument("-j", type=int, default=5)
    a = a.parse_args()
    other = [str(GO), "--config", "{config}"] if a.other == "go" else a.other.split()
    names = [n for n in SCENES if fnmatch.fnmatch(n, a.only)]
    same = 0
    with cf.ThreadPoolExecutor(a.j) as pool:
        for name, diffs, dirs, asked in pool.map(lambda n: judge(n, other), names):
            bad = [d for d in diffs if not d[3]]
            same += not bad
            print(f"{'same     ' if not bad else 'DIFFERENT'} {name}" + (f"  ({len(diffs) - len(bad)} allowed)" if len(diffs) > len(bad) else ""), flush=True)
            if asked and not bad: print(f"            Go did otherwise the first {'time' if len(asked) == 1 else 'two times'}: {', '.join(asked[0][:4])}")
            for at, x, y, _ in bad[:200 if a.v else 6]: print(f"            {at}\n                go    {json.dumps(x)[:300]}\n                other {json.dumps(y)[:300]}")
            if len(bad) > 6 and not a.v: print(f"            ... and {len(bad) - 6} more")
            if bad and a.v: print("            " + dirs)
    print(f"{same} of {len(names)} scenes the same")
    sys.exit(same != len(names))


if __name__ == "__main__": main()

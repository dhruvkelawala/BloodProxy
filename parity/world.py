"""A pretend internet for judging proxies: Claude, OpenAI and Google behind their real names, on this machine.

A proxy under test reaches it through `requests.proxy-url` and trusts its certificates through SSL_CERT_FILE.
The sandbox it runs in lets nothing past 127.0.0.1, so a request this world doesn't know can't leak out.
"""
import base64, collections, datetime, http.server, json, os, pathlib, socket, socketserver, ssl, struct, subprocess, threading, time

CLAUDE, CLAUDE_LOGIN, CODEX, CODEX_LOGIN = "api.anthropic.com", "platform.claude.com", "chatgpt.com", "auth.openai.com"
OPENAI = "api.openai.com"
GOOGLE_LOGIN = "oauth2.googleapis.com"
HOSTS = [CLAUDE, CLAUDE_LOGIN, "claude.ai", CODEX, OPENAI, CODEX_LOGIN, GOOGLE_LOGIN, "www.googleapis.com", "googleapis.com",
         "cloudcode-pa.googleapis.com", "daily-cloudcode-pa.googleapis.com", "daily-cloudcode-pa.sandbox.googleapis.com", "autopush-cloudcode-pa.sandbox.googleapis.com",
         "aicode.googleapis.com", "api.github.com", "github.com", "raw.githubusercontent.com", "models.router-for.me", "antigravity.google"]


def sse(events):
    return "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n" for n, d in events).encode()


def claude_events(model, text="hello there", mid="msg_01"):
    msg = {"id": mid, "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 1}}
    return [("message_start", {"message": msg}), ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}})] + \
        [("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": t}}) for t in (text[:5], text[5:])] + \
        [("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 4}}), ("message_stop", {})]


def codex_events(model, text="hello there", rid="resp_01"):
    item = {"id": "msg_01", "type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": text, "annotations": []}]}
    r = {"id": rid, "object": "response", "created_at": 1700000000, "model": model, "status": "completed", "output": [item], "usage": {"input_tokens": 9, "output_tokens": 4, "total_tokens": 13}}
    ev = [("response.created", {"response": {**r, "status": "in_progress", "output": [], "usage": None}}), ("response.output_item.added", {"output_index": 0, "item": {**item, "status": "in_progress", "content": []}}),
          ("response.output_text.delta", {"item_id": "msg_01", "output_index": 0, "content_index": 0, "delta": text[:5]}), ("response.output_text.delta", {"item_id": "msg_01", "output_index": 0, "content_index": 0, "delta": text[5:]}),
          ("response.output_item.done", {"output_index": 0, "item": item}), ("response.completed", {"response": r})]
    return [(n, {**d, "sequence_number": i}) for i, (n, d) in enumerate(ev)]


def close_politely(sock):
    """Ends a TLS connection the way a server does that shuts down: with a goodbye, and no reset."""
    sock.settimeout(1)
    try: sock = sock.unwrap()
    except (OSError, ValueError): pass
    try: sock.shutdown(socket.SHUT_RDWR)
    except OSError: pass


class Http2:
    """A provider that speaks just enough HTTP/2 to be asked, and to go wrong the ways only HTTP/2 can.

    `decide(body)` gives the answer's bytes and what else happens, `None` or one of
      close    the request is taken and the connection closed
      reset    the same, without a goodbye
      goaway   the connection is wound up; the last request it looked at is an earlier one
      refuse   the request is refused unseen (REFUSED_STREAM)
      deaf     it's answered, and from then on nothing is read from the connection any more
      mute     it's taken, and from then on nothing is said on the connection any more, not even to a PING
      a number the seconds it takes to think; a PING is answered meanwhile
    `log` gets the number of the connection, of the request on it, what happened, and later how many PINGs were answered."""
    count = 0

    def __init__(self, sock, decide, log):
        self.sock, self.decide, self.log, self.lock, self.bodies, self.mute, self.pings = sock, decide, log, threading.Lock(), {}, False, 0
        Http2.count += 1; self.n = Http2.count

    def frame(self, kind, flags, stream, body=b""):
        with self.lock:
            if not self.mute: self.sock.sendall(struct.pack(">I", len(body))[1:] + bytes([kind, flags]) + struct.pack(">I", stream) + body)

    def read(self, n):
        b = b""
        while len(b) < n:
            d = self.sock.recv(n - len(b))
            if not d: raise EOFError
            b += d
        return b

    def serve(self):
        try:
            self.read(24); self.frame(4, 0, 0)
            while True:
                head = self.read(9); n, kind, flags, stream = int.from_bytes(head[:3], "big"), head[3], head[4], int.from_bytes(head[5:], "big") & 0x7FFFFFFF
                body = self.read(n)
                if kind == 4 and not flags & 1: self.frame(4, 1, 0)
                if kind == 6 and not flags & 1: self.pings += not self.mute; self.frame(6, 1, 0, body)
                if kind == 1 and flags & 1: self.frame(1, 5, stream, b"\x8d")     # a question without a body: 404
                if kind == 0:
                    self.bodies[stream] = self.bodies.get(stream, b"") + body
                    if n: self.frame(8, 0, 0, struct.pack(">I", n)); self.frame(8, 0, stream, struct.pack(">I", n))
                    if flags & 1 and not self.asked(stream, self.bodies.pop(stream)): return
        except (OSError, EOFError, ValueError): pass

    def asked(self, stream, body):
        """False when the connection is over, or as good as that."""
        answer, act = self.decide(body); self.log.append({"on": self.n, "stream": stream, "act": act, "pings": lambda: self.pings})
        if act == "close": close_politely(self.sock); return False
        if act == "reset": self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)); self.sock.close(); return False
        if act == "goaway": self.frame(7, 0, 0, struct.pack(">II", max(stream - 2, 0), 0)); time.sleep(0.05); close_politely(self.sock); return False
        if act == "refuse": self.frame(3, 0, stream, struct.pack(">I", 7)); return True
        if act == "mute": self.mute = True; return True
        def give(): self.frame(1, 4, stream, b"\x88\x00\x0ccontent-type\x11text/event-stream"); self.frame(0, 1, stream, answer)
        if isinstance(act, (int, float)): threading.Timer(act, give).start(); return True
        give()
        if act == "deaf": time.sleep(40); return False
        return True


class Tcp(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads, allow_reuse_address, request_queue_size = True, True, 256

    def handle_error(self, *_): pass


class World:
    lead, hangs = "", {}   # for a world put together without `__init__`, as in gateway/stress.py

    def __init__(self, folder, lead=""):
        """`lead` is what Claude's access tokens start with. Both proxies ask about an account's usage only when
        that is `sk-ant-oat01-`, as in a real login."""
        self.dir, self.lead = pathlib.Path(folder), lead
        self.seen, self.script, self.lock = [], collections.defaultdict(collections.deque), threading.Lock()
        self.tokens = {}            # access token -> account
        self.refresh = {}           # live refresh token -> account
        self.used = []              # refresh tokens presented, in order
        self.denied = []            # the ones that were refused
        self.renewals = []          # account and which of its sign-ins, for each of those
        self.main_lasts = 28800     # seconds, for a new token of a Codex account's main sign-in
        self.refusal = {"error": "invalid_grant", "error_description": "Refresh token not found or invalid"}
        self.usage = (200, {"five_hour": {"utilization": 10, "resets_at": None}, "seven_day": {"utilization": 10, "resets_at": None}}, {})
        self.minted = collections.Counter()
        self.catalogs = {}          # (host, path) -> JSON bytes
        self.gap = 0.0
        self.hangs = {}             # part of an address -> seconds before anything there answers, or an event to wait for
        self.http2 = []             # requests that came over HTTP/2, see `Http2`
        self.certs()
        world = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version, timeout = "HTTP/1.1", 60

            def log_message(self, *_): pass

            def do_CONNECT(self):
                self.host = self.path.rsplit(":", 1)[0]
                self.send_response(200, "Connected"); self.end_headers(); self.wfile.flush()
                self.connection = world.tls.wrap_socket(self.connection, server_side=True)
                if self.connection.selected_alpn_protocol() == "h2": Http2(self.connection, lambda body: world.answer_http2(self.host, body), world.http2).serve(); self.close_connection = True; return
                self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", 0)
                self.close_connection = False

            def any(self):
                n = int(self.headers.get("content-length", 0))
                raw = self.rfile.read(n) if n else b""
                if self.headers.get("transfer-encoding", "") == "chunked":
                    raw = b""
                    while size := int(self.rfile.readline().split(b";")[0], 16): raw += self.rfile.read(size); self.rfile.readline()
                    self.rfile.readline()
                world.answer(self, getattr(self, "host", self.headers.get("host", "")), raw)

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = any

        self.server = Tcp(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def certs(self):
        d, run = self.dir, lambda *a: subprocess.run(["openssl", *map(str, a)], check=True, capture_output=True)
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "7", "-subj", "/CN=pretend internet", "-addext", "keyUsage=critical,keyCertSign", "-keyout", d / "ca.key", "-out", d / "ca.pem")
        run("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=pretend", "-keyout", d / "s.key", "-out", d / "s.csr")
        (d / "ext").write_text("subjectAltName=" + ",".join(f"DNS:{h}" for h in HOSTS) + "\nextendedKeyUsage=serverAuth\n")
        run("x509", "-req", "-in", d / "s.csr", "-CA", d / "ca.pem", "-CAkey", d / "ca.key", "-CAcreateserial", "-days", "7", "-extfile", d / "ext", "-out", d / "s.pem")
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(d / "s.pem", d / "s.key")
        self.tls.set_alpn_protocols(["http/1.1"])

    def speak_http2(self):
        """From now on whoever offers HTTP/2 gets it. Little is taken in ahead of being read, so that a provider that
        stops reading leaves a long request half sent."""
        self.tls.set_alpn_protocols(["h2", "http/1.1"]); self.server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)

    def answer_http2(self, host, raw):
        body = json.loads(raw); time.sleep(self.gap)
        with self.lock: act = self.script[host].popleft()[0] if self.script[host] else None
        return sse((claude_events if host == CLAUDE else codex_events)(body.get("model", ""))), act

    # ---- accounts
    def mint(self, account):
        self.minted[account] += 1
        a, r = f"{self.lead if account.startswith('claude') else ''}access-{account}-{self.minted[account]}", f"refresh-{account}-{self.minted[account]}"
        self.tokens[a], self.refresh[r] = account, account
        return a, r

    def login(self, folder, account, provider, lasts=36_000):
        a, r = self.mint(account)
        when = lambda s: (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")
        uid = f"{abs(hash_of(account)):032x}"
        uuid = f"{uid[:8]}-{uid[8:12]}-4{uid[13:16]}-8{uid[17:20]}-{uid[20:32]}"
        doc = {"type": provider, "email": f"{account}@example.com", "access_token": a, "refresh_token": r, "expired": when(lasts), "last_refresh": when(-60), "account_ref": uuid}
        if provider == "claude": doc |= {"account_uuid": uuid, "organization_uuid": uuid}
        if provider == "codex": doc |= {"account_id": f"acct-{account}", "id_token": self.jwt(account), "plan_type": "pro"}
        if provider == "antigravity": doc |= {"project_id": f"project-{account}", "expires_in": lasts, "timestamp": int(time.time() * 1000)}
        if account.endswith("-two"):  # a Codex account with a second sign-in, for OpenAI's own API
            a, r = self.mint(account)
            doc |= {"use_siwc": True, "siwc": {"access_token": a, "refresh_token": r, "client_id": "app_issued", "expired": when(lasts), "expires_at": when(lasts), "id_token": self.jwt(account)}}
        p = pathlib.Path(folder) / f"{account}.json"
        p.write_text(json.dumps(doc)); p.chmod(0o600)
        return doc

    @staticmethod
    def jwt(account):
        part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        return ".".join([part({"alg": "none"}), part({"email": f"{account}@example.com", "exp": 4_102_444_800, "https://api.openai.com/auth": {"chatgpt_account_id": f"acct-{account}", "chatgpt_plan_type": "pro"}}), "sig"])

    # ---- answers
    def push(self, host, *answers): self.script[host].extend(answers)

    def push_google(self, *answers):
        """The next answers of Google, whichever of its addresses is asked."""
        line = collections.deque(answers)
        for h in HOSTS:
            if "cloudcode-pa" in h: self.script[h] = line

    def answer(self, h, host, raw):
        path, _, query = h.path.partition("?")
        if path.startswith("http://"): host, path = path[7:].partition("/")[0], "/" + path[7:].partition("/")[2]
        head = [(k, v) for k, v in h.headers.items()]
        low = {k.lower(): v for k, v in head}
        token = low.get("authorization", "").removeprefix("Bearer ") or low.get("x-api-key", "")
        with self.lock:
            self.seen.append({"host": host, "method": h.command, "path": path, "query": query, "account": self.tokens.get(token, ""), "headers": head, "raw": raw, "at": time.time(),
                              "spoke": [h.request_version, getattr(h.connection, "selected_alpn_protocol", lambda: "no TLS")()]})
            work = self.is_work(host, path)
            wait = next((s for part, s in self.hangs.items() if part in host + path), 0)
            act = self.script[host].popleft() if self.script[host] and (work or "login" in str(self.script[host][0])) else None
        wait.wait(30) if isinstance(wait, threading.Event) else time.sleep(wait)
        if host in ("raw.githubusercontent.com", "models.router-for.me") and (host, path) in self.catalogs:
            return self.reply(h, 200, self.catalogs[host, path])
        if act:
            kind = act[0]
            if kind == "status": return self.reply(h, act[1], json.dumps(act[2]).encode(), extra=act[3] if len(act) > 3 else {})
            # The last three are for HTTP/2, and HTTP/1.1 has one way to do them.
            if kind in ("close", "goaway", "refuse"): h.close_connection = True; close_politely(h.connection); return
            if kind == "hangup": h.close_connection = True; h.connection.close(); return
            if kind == "cut": return self.stream(h, act[1], cut=True)
            if kind == "events": return self.stream(h, act[1])
            if kind == "torn":   # the connection breaks after these bytes, in the middle of an event perhaps
                h.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n" % (len(act[1]), act[1])); h.wfile.flush(); time.sleep(0.2); h.close_connection = True; h.connection.close(); return
            if kind == "raw": return self.reply(h, 200, act[1], act[2], extra=act[3] if len(act) > 3 else {})
            if kind == "twice":  # an answer, and the same again right behind its last byte, before the connection is used again
                body = json.dumps(act[1]).encode(); head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body)
                h.wfile.write(head); time.sleep(0.05); h.wfile.write(body + head + body); return
            if kind == "slow": time.sleep(act[1])
        if host in (CLAUDE_LOGIN, CODEX_LOGIN, GOOGLE_LOGIN) and "token" in path: return self.login_server(h, host, raw)
        if work and token not in self.tokens:
            return self.reply(h, 401, json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "Invalid bearer token"}}).encode())
        try: body = json.loads(raw or b"{}")
        except ValueError: body = {}
        model = body.get("model", "")
        if host == CLAUDE:
            if path.endswith("/count_tokens"): return self.reply(h, 200, b'{"input_tokens":42}')
            if path == "/v1/messages":
                if body.get("stream"): return self.stream(h, claude_events(model))
                m = claude_events(model)[0][1]["message"]
                return self.reply(h, 200, json.dumps({**m, "content": [{"type": "text", "text": "hello there"}], "stop_reason": "end_turn"}).encode(), extra={"request-id": "req_01"})
            if path == "/api/oauth/profile": return self.reply(h, 200, json.dumps({"account": {"uuid": "u", "email": "x@example.com"}, "organization": {"uuid": "o", "name": "n"}}).encode())
            if path == "/api/oauth/usage": return self.reply(h, self.usage[0], json.dumps(self.usage[1]).encode(), extra=self.usage[2])
        if host in (CODEX, OPENAI) and path.endswith("/responses"): return self.stream(h, codex_events(model))
        if host in (CODEX, OPENAI) and path.endswith("/responses/compact"): return self.reply(h, 200, json.dumps({"id": "resp_c", "object": "response.compaction", "output": []}).encode())
        if "cloudcode-pa" in host:
            r = {"candidates": [{"content": {"role": "model", "parts": [{"text": "hello there"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13}, "modelVersion": model, "responseId": "g1"}
            if "streamGenerateContent" in path: return self.reply(h, 200, f"data: {json.dumps({'response': r})}\n\n".encode(), "text/event-stream")
            if "generateContent" in path: return self.reply(h, 200, json.dumps({"response": r}).encode())
            if "countTokens" in path: return self.reply(h, 200, b'{"totalTokens":42}')
            if "fetchAvailableModels" in path: return self.reply(h, 200, json.dumps({"models": {m: {"displayName": m, "modelProvider": "MODEL_PROVIDER_GOOGLE", "quotaInfo": {"remainingFraction": 1}, **number} for m, number in
                                                                                            (("gemini-4-neon", {"model": "MODEL_PLACEHOLDER_M9"}), ("gemini-helium-high", {"model": "MODEL_GOOGLE_HELIUM"}), ("gemini-3.8-flash", {}), ("gemini-3.1-flash-lite", {"model": "MODEL_GOOGLE_LITE"}))}}).encode())
            if "loadCodeAssist" in path: return self.reply(h, 200, b'{"currentTier":{"id":"standard-tier"},"paidTier":{"id":"g1-pro-tier"},"cloudaicompanionProject":"project-google"}')
        self.reply(h, 404, b'{"error":"the pretend internet has no such page"}')

    @staticmethod
    def is_work(host, path):
        return (host == CLAUDE and path.startswith("/v1/messages")) or (host in (CODEX, OPENAI) and "/responses" in path) or ("cloudcode-pa" in host and ("enerateContent" in path or "countTokens" in path))

    def login_server(self, h, host, raw):
        body = json.loads(raw) if raw[:1] == b"{" else {k: v for k, _, v in (p.partition("=") for p in raw.decode().split("&"))}
        old = body.get("refresh_token", "")
        with self.lock:
            self.used.append(old); self.renewals.append((old.removeprefix("refresh-").rpartition("-")[0], "second" if body.get("resource") else "main"))
            account = self.refresh.get(old) if host == GOOGLE_LOGIN else self.refresh.pop(old, None)
            if not account: self.denied.append(old); status, out = 400, self.refusal
            else:
                a, r = self.mint(account)
                status, out = 200, {"access_token": a, "expires_in": self.main_lasts if host == CODEX_LOGIN and not body.get("resource") else 28800, "token_type": "Bearer", "scope": "chatgpt.tokens.use.direct" if body.get("resource") else "user:inference"}
                if host != GOOGLE_LOGIN: out["refresh_token"] = r
                if host == CODEX_LOGIN: out["id_token"] = self.jwt(account)
        self.reply(h, status, json.dumps(out).encode())

    def reply(self, h, status, body, kind="application/json", extra={}):
        h.send_response(status); h.send_header("Content-Type", kind)
        for k, v in extra.items(): h.send_header(k, v)
        h.send_header("Content-Length", str(len(body))); h.end_headers()
        if h.command != "HEAD": h.wfile.write(body)

    def stream(self, h, events, cut=False):
        h.send_response(200); h.send_header("Content-Type", "text/event-stream"); h.send_header("Transfer-Encoding", "chunked"); h.end_headers()
        for e in events:
            b = sse([e]); h.wfile.write(b"%x\r\n%s\r\n" % (len(b), b)); h.wfile.flush()
            if self.gap: time.sleep(self.gap)
        if cut: h.close_connection = True; h.connection.close(); return
        h.wfile.write(b"0\r\n\r\n")

    def asked_usage(self): return sorted(f"{s['account']} {s['query']}" for s in self.seen if s["path"] == "/api/oauth/usage")  # Go asks about its accounts in no order

    def work(self): return [s for s in self.seen if self.is_work(s["host"], s["path"])]


def hash_of(s):
    n = 7
    for c in s.encode(): n = (n * 1_000_003 + c) % (1 << 128)
    return n

"""A pretend internet for load: the providers of parity/world.py behind the same names and certificates, on one
event loop so that hundreds of streams cost little. What it answers is written in the request's own text:

    !slow:N:GAP:PAD!   N pieces, GAP seconds apart, each PAD bytes long
    !cut:N!            N pieces, then the connection breaks
    !fuzz:SEED!        an answer spoiled in a way SEED picks
    !status:N!         status N

Run as `internet.py DIR`, with certificates in DIR; prints its port. `http://control/` answers its counters.
"""
import asyncio, json, pathlib, random, re, ssl, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import world as w

COUNT = {"requests": 0, "open": 0, "peak": 0, "left": 0, "last_left": 0.0, "connections": 0, "foreign": 0, "minted": 0}
MARK = re.compile(rb"!(slow|cut|fuzz|status):([\d.]+)(?::([\d.]+))?(?::([\d.]+))?!")
TLS = None


def piece(i, pad): return f"<{i}>" + "x" * pad


def claude(model, n, pad):
    m = {"id": "msg_01", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 1}}
    yield w.sse([("message_start", {"message": m}), ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}})])
    for i in range(n): yield w.sse([("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": piece(i, pad)}})])
    yield w.sse([("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 4}}), ("message_stop", {})])


def codex(model, n, pad):
    r = {"id": "resp_01", "object": "response", "created_at": 1700000000, "model": model, "status": "in_progress", "output": []}
    yield w.sse([("response.created", {"response": r, "sequence_number": 0})])
    item = {"id": "msg_01", "type": "message", "role": "assistant", "status": "completed", "content": []}
    yield w.sse([("response.output_item.added", {"output_index": 0, "item": {**item, "status": "in_progress"}, "sequence_number": 1})])
    for i in range(n): yield w.sse([("response.output_text.delta", {"item_id": "msg_01", "output_index": 0, "content_index": 0, "delta": piece(i, pad), "sequence_number": i + 2})])
    done = {**item, "content": [{"type": "output_text", "text": "".join(piece(i, pad) for i in range(n)), "annotations": []}]}
    yield w.sse([("response.output_item.done", {"output_index": 0, "item": done, "sequence_number": n + 2}), ("response.completed", {"response": {**r, "status": "completed", "output": [done], "usage": {"input_tokens": 9, "output_tokens": 4, "total_tokens": 13}}, "sequence_number": n + 3})])


def google(model, n, pad):
    for i in range(n + 1):
        c = {"content": {"role": "model", "parts": [{"text": piece(i, pad) if i < n else ""}]}}
        r = {"candidates": [c if i < n else {**c, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13}, "modelVersion": model, "responseId": "g1"}
        yield f"data: {json.dumps({'response': r})}\n\n".encode()


ODD = [b"\x00", b"\xff\xfe", b"\"", b"\\", b"{", b"}", b"[", b"]", b"\n\n", b"\r\n", b"data: ", b"event: x\n", b"null", b"-1", b"99999999999999999999999", b"1e999", b"\\ud800", b"\\u0000", b"\xe2\x82", b":", b",", b"data: [DONE]\n\n", b"true", b"\"type\":\"error\""]
VALUES = [None, True, -1, 0, 1e300, 2**63, 2**64, -(2**63), "", "\u0000", "\ud7ff" * 40, "x" * 3000, [], {}, [[[]]], {"a": {"b": []}}, "9" * 40]


def spoil_json(r, v):
    """Changes one place in a document."""
    if isinstance(v, dict) and v:
        k = r.choice(list(v))
        if r.random() < .3: return {**v, k: r.choice(VALUES)} if r.random() < .7 else {a: b for a, b in v.items() if a != k}
        return {**v, k: spoil_json(r, v[k])}
    if isinstance(v, list) and v:
        i = r.randrange(len(v))
        return v[:i] + [spoil_json(r, v[i])] + v[i + 1:]
    return r.choice(VALUES)


def spoil(r, raw):
    """Changes bytes."""
    b = bytearray(raw)
    for _ in range(r.randint(1, 4)):
        at, how = r.randrange(len(b) + 1), r.random()
        if how < .3: b[at:at + r.randint(1, 30)] = b""
        elif how < .7: b[at:at] = r.choice(ODD)
        elif how < .9: b[at:at + 1] = bytes([r.randrange(256)])
        else: b[at:at] = bytes(b[max(0, at - 200):at])
    return bytes(b)


def spoil_events(r, raw):
    out = []
    for e in raw.split(b"\n\n"):
        head, _, data = e.rpartition(b"data: ")
        if data and r.random() < .5:
            try: data = json.dumps(spoil_json(r, json.loads(data))).encode()
            except ValueError: pass
        out.append(head + b"data: " + data if data else e)
    if r.random() < .2: r.shuffle(out)
    if r.random() < .2: out = out[:r.randrange(len(out) + 1)]
    return b"\n\n".join(out)


async def spoiled(out, seed, maker, model, stream):
    r = random.Random(seed)
    body = b"".join(maker(model, r.randint(0, 4), 3))
    if not stream: body = json.dumps({"id": "msg_01", "type": "message", "role": "assistant", "model": model, "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 1}}).encode()
    if r.random() < .6: body = spoil_events(r, body) if stream else json.dumps(spoil_json(r, json.loads(body))).encode()
    if r.random() < .5 and body: body = spoil(r, body)
    status = r.choice([200] * 12 + [201, 204, 304, 400, 401, 403, 404, 413, 418, 429, 500, 502, 503, 529, 599, 100, 999])
    if status in (401, 403) and r.random() < .97: status = 200
    kind = r.choice(["text/event-stream"] * 6 + ["application/json", "text/html", "", "text/event-stream; charset=utf-16"])
    head = [f"HTTP/1.1 {status} x".encode(), b"Content-Type: " + kind.encode()]
    for k, v in [("Retry-After", ["-1", "99999999999999", "1.5", "Fri, 31 Dec 9999 23:59:59 GMT", "x", "0"]), ("anthropic-ratelimit-unified-reset", ["-1", "99999999999999999999", "x", "0"]), ("anthropic-ratelimit-unified-status", ["rejected", "", "\"", "allowed"]),
                 ("x-codex-primary-used-percent", ["-1", "1e999", "nan", "100"]), ("x-codex-primary-reset-after-seconds", ["9223372036854775807", "-9223372036854775808", "x"]), ("x-odd", ["a" * 5000, "\x01", "\xff"]), ("Content-Encoding", ["gzip", "deflate", "br", "zstd"])]:
        if r.random() < .12: head.append(f"{k}: {r.choice(v)}".encode("latin-1"))
    how = r.random()
    if how < .5: head.append(b"Content-Length: %d" % len(body))
    elif how < .85: head.append(b"Transfer-Encoding: chunked"); body = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in [body[i:i + 61] for i in range(0, len(body), 61)]) + b"0\r\n\r\n"
    elif how < .93: head.append(b"Content-Length: %d" % (len(body) + r.randint(1, 99)))
    raw = b"\r\n".join(head) + b"\r\n\r\n" + body
    if r.random() < .1: raw = spoil(r, raw)
    if r.random() < .05: raw = raw[:r.randrange(len(raw))]
    out.write(raw)
    # Only an answer that keeps to its length leaves the connection fit for another.
    return False


def reply(out, status, body, kind="application/json"):
    out.write(b"HTTP/1.1 %d x\r\nContent-Type: %s\r\nContent-Length: %d\r\n\r\n" % (status, kind.encode(), len(body)) + body)
    return True


async def answer(rd, out, host, method, target, head, raw):
    if host == "control": COUNT["at"] = time.time(); return reply(out, 200, json.dumps(COUNT).encode())
    COUNT["requests"] += 1
    path, _, query = target.partition("?")
    if method == "POST" and host in (w.CLAUDE_LOGIN, w.CODEX_LOGIN, w.GOOGLE_LOGIN):
        COUNT["minted"] += 1
        return reply(out, 200, json.dumps({"access_token": f"again-{COUNT['minted']}", "refresh_token": f"again-r-{COUNT['minted']}", "expires_in": 28800, "token_type": "Bearer", "id_token": w.World.jwt("codex-a"), "scope": "https://www.googleapis.com/auth/cloud-platform https://www.googleapis.com/auth/userinfo.email", "account": {"uuid": "acc-1", "email_address": "someone@example.com"}, "organization": {"uuid": "org-1", "name": "Mine"}}).encode())
    if path.endswith("/oauth/usage"): return reply(out, 200, b'{"five_hour":{"utilization":10,"resets_at":null},"seven_day":{"utilization":10,"resets_at":null}}')
    if "fetchAvailableModels" in path: return reply(out, 200, json.dumps({"models": {m: {"displayName": m, "modelProvider": "MODEL_PROVIDER_GOOGLE", "quotaInfo": {"remainingFraction": 1}} for m in ("gemini-4-neon", "gemini-helium-high", "gemini-3.8-flash")}}).encode())
    if "userinfo" in path: return reply(out, 200, b'{"id":"117","email":"someone@example.com","verified_email":true,"name":"Someone"}')
    if "loadCodeAssist" in path: return reply(out, 200, b'{"currentTier":{"id":"standard-tier"},"cloudaicompanionProject":"project-google"}')
    if not w.World.is_work(host, path): return reply(out, 404, b'{"error":"no such page"}')
    if path.endswith("count_tokens"): return reply(out, 200, b'{"input_tokens":42}')
    try: body = json.loads(raw)
    except ValueError: body = {}
    model = str(body.get("model", "")) if isinstance(body, dict) else ""
    # Some of what comes through isn't JSON any more; the name is still there to read.
    if not model: model = (re.findall(rb'"model": ?"([^"]*)"', raw) or [b""])[-1].decode("latin-1")
    maker = claude if host == w.CLAUDE else codex if host == w.CODEX else google
    if maker is google and ("claude" in model.lower() or "gpt" in model.lower() or not model.startswith("gemini")) and "countTokens" not in path: COUNT["foreign"] += 1; COUNT["foreign_name"] = f"{path} {model!r}"
    stream = maker is codex or "stream" in path or (isinstance(body, dict) and body.get("stream") is True)
    if maker is google: stream = "stream" in path
    marks = MARK.findall(raw)
    kind, a, b, c = marks[-1] if marks else (b"slow", b"2", b"", b"")
    if kind == b"fuzz": return await spoiled(out, int(float(a)), maker, model, stream)
    if kind == b"status": return reply(out, int(float(a)), b'{"type":"error","error":{"type":"api_error","message":"as asked"}}')
    # A spoiled request may ask for any number of pieces.
    n, gap, pad = min(int(float(a)), 10_000), min(float(b or 0), 5.0), min(int(float(c or 0)), 1_000_000)
    if not stream:
        if maker is google: return reply(out, 200, json.dumps({"response": {"candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}, "finishReason": "STOP"}], "usageMetadata": {"totalTokenCount": 3}, "modelVersion": model}}).encode())
        return reply(out, 200, json.dumps({"id": "msg_01", "type": "message", "role": "assistant", "model": model, "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 1}}).encode())
    COUNT["open"] += 1; COUNT["peak"] = max(COUNT["peak"], COUNT["open"])
    try:
        out.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n")
        for i, p in enumerate(maker(model, n, pad)):
            if kind == b"cut" and i == n: return False
            out.write(b"%x\r\n%s\r\n" % (len(p), p)); await out.drain()
            if gap:
                await asyncio.sleep(gap)
                if rd.at_eof() or out.is_closing(): raise ConnectionResetError
        out.write(b"0\r\n\r\n"); await out.drain()
        return True
    except (ConnectionError, ssl.SSLError):
        COUNT["left"] += 1; COUNT["last_left"] = time.time(); raise ConnectionResetError
    finally: COUNT["open"] -= 1


async def guest(rd, out):
    host = ""
    COUNT["connections"] += 1
    try:
        while True:
            head = await rd.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            fields = {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:] if l)}
            if method == "CONNECT":
                host = target.rsplit(":", 1)[0]
                out.write(b"HTTP/1.1 200 Connected\r\n\r\n"); await out.drain()
                await out.start_tls(TLS)
                continue
            if target.startswith("http://"): h, _, rest = target[7:].partition("/"); target = "/" + rest
            else: h = host or fields.get("host", "")
            raw = await rd.readexactly(int(fields.get("content-length", 0)))
            if not await answer(rd, out, h, method, target, fields, raw) : break
            await out.drain()
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, ssl.SSLError, ValueError, OSError): pass
    finally:
        COUNT["connections"] -= 1
        try: out.close()
        except Exception: pass


async def main(folder):
    global TLS
    d = pathlib.Path(folder)
    TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); TLS.load_cert_chain(d / "s.pem", d / "s.key"); TLS.set_alpn_protocols(["http/1.1"])
    s = await asyncio.start_server(guest, "127.0.0.1", 0, backlog=1024, limit=1 << 22)
    print(s.sockets[0].getsockname()[1], flush=True)
    async with s: await s.serve_forever()

if __name__ == "__main__":
    import resource; resource.setrlimit(resource.RLIMIT_NOFILE, (10240, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    asyncio.run(main(sys.argv[1]))

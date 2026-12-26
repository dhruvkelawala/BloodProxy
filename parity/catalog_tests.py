"""Catalogue integration checks. Only the judge's sandboxed proxy and pretend internet are used."""
import contextlib, json, shutil, threading, time
import judge as j

PRIMARY = "raw.githubusercontent.com", "/router-for-me/models/refs/heads/main/"
MIRROR = "models.router-for.me", "/"
GENERAL, CLIENT = "models.json", "codex_client_models.json"
BOTH = (("claude-a", "claude"), ("codex-a", "codex"))
REFRESH = "/v8/management/models/refresh"
CLAUDE, GPT = "claude-opus-next", "gpt-next"
MODELS = {"claude": [{"id": CLAUDE, "type": "claude", "max_completion_tokens": 6789}],
          "codex-pro": [{"id": GPT, "type": "openai"}]}
TEMPLATE = {"slug": GPT, "display_name": "Tomorrow", "description": "A new model", "visibility": "list",
            "base_instructions": "Test", "minimal_client_version": "1", "context_window": 4000, "max_context_window": 8000,
            "priority": 4, "default_reasoning_level": "high", "supported_reasoning_levels": [{"effort": "high"}]}


def address(source, file):
    return source[0], source[1] + file


def hits(p):
    return [(s["host"], s["path"]) for s in p.world.seen if s["path"].endswith("models.json")]


def until(check):
    end = time.monotonic() + 6
    while not check():
        if time.monotonic() >= end: raise AssertionError("catalogue change never took effect")
        time.sleep(.05)


@contextlib.contextmanager
def proxy(*flags, **setup):
    p = j.Under([str(j.ROOT / "build/blood-cliproxy"), "--config", "{config}", *flags], **setup)
    try: yield p
    finally:
        p.stop()
        p.world.server.shutdown()
        p.world.server.server_close()
        p.log.close()
        j.PORTS.pop(p.port).close()
        shutil.rmtree(p.dir)


def get(p, path, headers=j.KEY):
    r = p.call("GET", path, headers=headers)
    assert r["status"] == 200 and r["whole"]
    return json.loads(r["body"])


def ids(p):
    return {m["id"] for m in get(p, "/v1/models")["data"]}


def refresh(p, ok, path=REFRESH):
    r = p.call("POST", path, {}, j.ADMIN)
    assert r["status"] == (200 if ok else 502) and json.loads(r["body"])["ok"] is ok


def exact(p, name):
    r = p.call("POST", "/v1/messages", {"model": name, "messages": [{"role": "user", "content": "hello"}]}, j.claude_code())
    assert r["status"] == 200
    sent = json.loads(p.world.work()[-1]["raw"])
    assert sent["model"] == CLAUDE and sent["max_tokens"] == 6789


def file_source():
    with proxy("--local-model", logins=BOTH) as p:
        old = ids(p)
        assert "claude-opus-5-6" in old and "gpt-6.1-sol" in old and not hits(p)
        original = p.config.read_text()
        file = p.dir / GENERAL
        file.write_text(json.dumps(MODELS))
        p.config.write_text(original.replace("oauth:", f"""models:
  catalog: {file}
oauth:
  model-alias:
    claude:
      - {{name: {CLAUDE}, alias: latest, fork: true, force-mapping: true}}"""))
        until(lambda: {CLAUDE, GPT, "latest"} <= ids(p))
        exact(p, "latest")
        assert j.codex(p, model=GPT)["status"] == 200
        assert json.loads(p.world.work()[-1]["raw"])["model"] == GPT
        assert "gpt-6.1-sol" not in ids(p)
        for bad in ["{", '{"extra":tru}', '{"claude":[null]}', '{"claude":[{"id":"claude-x"},{"id":"claude-x"}]}', " " * (8 * 1024**2 + 1)]:
            file.write_text(bad)
            refresh(p, False)
            assert {CLAUDE, GPT} <= ids(p)
        new = file.with_suffix(".new")
        new.write_text(json.dumps({"claude": [{"id": "claude-later"}]}))
        new.replace(file)
        until(lambda: "claude-later" in ids(p))
        assert not {CLAUDE, GPT, "latest"} & ids(p)
        refresh(p, True)
        file.unlink()
        refresh(p, False)
        assert "claude-later" in ids(p)
        p.config.write_text(original)
        until(lambda: ids(p) == old)
        assert not hits(p)


def failover():
    def setup(w):
        w.catalogs[address(PRIMARY, GENERAL)] = b'{"claude":[null]}'
        w.catalogs[address(MIRROR, GENERAL)] = json.dumps(MODELS).encode()
        w.catalogs[address(MIRROR, CLIENT)] = json.dumps({"models": [TEMPLATE]}).encode()
    with proxy("-local-model=false", logins=BOTH, before=setup) as p:
        until(lambda: {CLAUDE, GPT} <= ids(p))
        menu = lambda: get(p, "/v1/models?client_version=1", j.codex_cli())["models"]
        until(lambda: any(m["slug"] == GPT and m["display_name"] == "Tomorrow" for m in menu()))
        assert sorted(hits(p)) == sorted(address(src, file) for src in (PRIMARY, MIRROR) for file in (GENERAL, CLIENT))
        exact(p, CLAUDE)
        assert j.codex(p, model=GPT)["status"] == 200
        # Neither list says how old its models are, and the image models are on offer too.
        assert any(i.startswith("gpt-image-") for i in ids(p))
        assert j.codex(p, model="auto")["status"] == 200 and json.loads(p.world.work()[-1]["raw"])["model"] in (CLAUDE, GPT)
        p.world.catalogs.clear()
        refresh(p, False)
        assert {CLAUDE, GPT} <= ids(p)
        assert any(m["slug"] == GPT and m["display_name"] == "Tomorrow" for m in menu())


def at_once():
    """A start knows the last lists before its first request, though nobody answers for the new ones."""
    def setup(w):
        w.catalogs[address(PRIMARY, GENERAL)] = json.dumps(MODELS).encode()
        w.catalogs[address(PRIMARY, CLIENT)] = json.dumps({"models": [TEMPLATE]}).encode()
    gate = threading.Event()
    with proxy(logins=BOTH, before=setup) as p:
        saved = [p.dir / "auth" / f for f in ("blood-models.state", "blood-codex-models.state")]
        until(lambda: {CLAUDE, GPT} <= ids(p) and all(f.exists() for f in saved))
        assert all(f.stat().st_mode & 0o777 == 0o600 for f in saved)
        def again():
            p.stop(); p.log.close(); p.start()
        try:
            p.world.hangs["models.json"] = gate
            again()
            assert {CLAUDE, GPT} <= ids(p) and "claude-opus-5-6" not in ids(p)
            exact(p, CLAUDE)
            # A list from another address, or one cut short, counts for nothing.
            for text in ("https://example.com/models.json" + saved[0].read_text(), saved[0].read_text()[:40]):
                saved[0].write_text(text)
                again()
                assert "claude-opus-5-6" in ids(p) and CLAUDE not in ids(p)
        finally: gate.set()


def unavailable():
    gate = threading.Event()
    def slow(w): w.hangs["/main/models.json"] = gate
    with proxy(logins=BOTH[:1], before=slow) as p:
        try:
            assert address(PRIMARY, GENERAL) in hits(p)
            assert j.claude(p)["status"] == 200
            assert get(p, "/v8/management/routing/model-definitions/claude", j.ADMIN)["models"]
        finally: gate.set()
        for path in (REFRESH, "/v8/management/routing/model-definitions/refresh"):
            refresh(p, False, path)
        assert "claude-opus-5-6" in ids(p)


def changed_source():
    # Switch to a local file while the explicitly configured URL has yet to answer.
    gate = threading.Event()
    location = "https://raw.githubusercontent.com/old/models.json"
    def blocked(w):
        w.hangs["/old/models.json"] = gate
        w.catalogs[PRIMARY[0], "/old/models.json"] = b'{"claude":[{"id":"claude-obsolete"}]}'
    with proxy("--local-model", config=f"models:\n  catalog: {location}\n", before=blocked, logins=BOTH) as p:
        try:
            assert hits(p) == [(PRIMARY[0], "/old/models.json")]
            file = p.dir / GENERAL
            file.write_text(json.dumps(MODELS))
            p.config.write_text(p.config.read_text().replace(location, str(file)))
            until(lambda: {CLAUDE, GPT} <= ids(p))
            refresh(p, True)
            assert {CLAUDE, GPT} <= ids(p)
        finally: gate.set()
        assert {CLAUDE, GPT} <= ids(p) and "claude-obsolete" not in ids(p)
        assert hits(p) == [(PRIMARY[0], "/old/models.json")]


def reachable():
    def setup(w):
        w.catalogs[address(PRIMARY, GENERAL)] = json.dumps({**MODELS, "antigravity": [{"id": "gpt-wrong"}]}).encode()
    # Exercise every offered ID with all three providers present, without the separate image endpoints.
    with proxy(before=setup, docs={"codex-a": {"excluded_models": ["gpt-image-*"]}}) as p:
        until(lambda: {CLAUDE, GPT, "gemini-4-neon"} <= ids(p))
        assert "gpt-wrong" not in ids(p)
        cc = get(p, "/v1/models", j.claude_code())["data"]
        cx = get(p, "/v1/models?client_version=0.177.0", j.codex_cli())["models"]
        google = get(p, "/v1beta/models")["models"]
        assert len(cc) == len(cx) == 2 and google
        for m in cc: assert j.claude(p, model=m["id"])["status"] == 200
        for m in cx: assert j.codex(p, model=m["slug"])["status"] == 200
        for m in google:
            assert m["name"].startswith("models/gemini-")
            assert p.call("POST", "/v1beta/" + m["name"] + ":generateContent", j.GEMINI)["status"] == 200
        for m in ids(p): assert p.call("POST", "/v1/chat/completions", {**j.CHAT, "model": m})["status"] == 200
        assert p.call("GET", "/v1beta/models/" + CLAUDE)["status"] == 404
        assert p.call("GET", "/v1/models/gemini-4-neon", headers=j.codex_cli())["status"] == 404


if __name__ == "__main__":
    for check in (file_source, failover, at_once, unavailable, changed_source, reachable):
        check()
        print("ok", check.__name__)

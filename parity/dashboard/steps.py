# What compare.py sends. Each scene is a list of functions that take a Run.
def idx(r, name):
    if name not in r.ctx:
        for f in json.loads(call("GET", V8 + "credentials")[2])["files"]: r.ctx[f["name"]] = f["auth_index"]
    return r.ctx.get(name, "none")


def reads(r):
    for p in ["credentials", "credentials?name=" + CL, "credentials?name=zz", "credentials?page=1&page_size=3", "credentials?page=2&page_size=3", "credentials?page=9", "credentials?page=0", "credentials?page_size=x",
              "observability/requests/in-flight", "observability/usage/api-keys", "observability/usage/queue", "observability/usage/queue?count=0", "observability/usage/queue?count=5",
              "config", "config.yaml", "config.yaml?raw=true", "config/", "config/access/api-keys", "config/server/port", "config/api-keys/claude", "config/nope", "config/oauth/excluded-models", "config/oauth/model-alias", "config/access//api-keys",
              "client-profiles", "client-profile-keys", "client-profile-accounts", "client-profiles/capabilities", "plugins", "plugins/store", "oauth/status", "oauth/status?state=x", "oauth/status?state=a/b",
              "server/latest-version", "server/server-id", "credentials/models?name=" + CL, "credentials/models?name=" + CX, "credentials/models", "credentials/models?name=zz",
              "routing/model-definitions/claude", "routing/model-definitions/Codex", "routing/model-definitions/antigravity", "routing/model-definitions/zz",
              "credentials/download?name=" + CL, "credentials/download?name=zz.json", "credentials/download?name=zz", "credentials/download", "credentials/download?name=..%2Fx.json",
              "oauth/siwc/status", "oauth/siwc/status?name=" + CL, "oauth/siwc/status?name=" + CX, "credentials/siwc/status?name=zz", "nothing", "", "credentials/", "credentials/nothing", "plugins/x/quota", "plugin-routes/x/y", "plugins/%20/quota?auth_index=1"]:
        r.do("GET", p)
    r.do("GET", "credentials?auth_index=" + idx(r, CX)); r.do("GET", f"credentials?auth_index={idx(r, CX)}&name={CL}")
    for p in ["auth-files", "nope", "", "auth-files/"]: r.do("GET", p, v0=True)
    for p in ["/management.html", "/anthropic/callback?state=x&code=1", "/codex/callback", "/antigravity/callback?error=no", "/v8/management", "/v0/management"]: r.do("GET", p, raw=True)
    for m, p in [("HEAD", "credentials"), ("POST", "config"), ("PUT", "credentials"), ("OPTIONS", "credentials"), ("DELETE", "config"), ("POST", "credentials/refresh/"), ("PATCH", "nothing")]: r.do(m, p)
    r.do("OPTIONS", "config", h={"Access-Control-Request-Headers": "authorization, x-my-thing,if-match", "Access-Control-Request-Method": "PUT"})
    r.look("reads")


def old_config(r):
    # The page only checks that this is an object. Blood leaves out the sections it doesn't use.
    st, h, b = call("GET", V0 + "config")
    r.log.append(("GET /v0/management/config, its status, type and kind", json.dumps([st, h["content-type"], type(json.loads(b)).__name__])))
    r.ctx["old"] = json.loads(b)
    if r.go: PREPARED["old"] = r.ctx["old"]
    else: r.log[-1] = (r.log[-1][0], r.log[-1][1]); wrong = {k: (PREPARED["old"].get(k, "(absent)"), v) for k, v in r.ctx["old"].items() if PREPARED["old"].get(k, "(absent)") != v}
    r.log.append(("GET /v0/management/config, the settings Blood gives", "{}" if r.go else json.dumps(wrong)))


def keys_and_bans(r):
    # Go counts a missing key as a wrong one towards the lockout. Here only wrong ones count, by the owner's decision,
    # so a right key wipes the count before it matters.
    good = lambda: r.do("GET", "server/server-id")
    r.do("GET", "credentials", key=None); r.do("GET", "credentials", key="wrong"); r.do("GET", "nope", key=None); r.do("GET", "nope", key=None, v0=True); good()
    r.do("POST", "requests/api-call", {"method": "GET", "url": UP}, key=None); r.do("POST", "api-call", {"method": "GET", "url": UP}, key="wrong", v0=True)
    r.do("GET", "server/server-id", key=None, h={"X-Management-Key": "admin-key"}); r.do("GET", "server/server-id", key=None, h={"Authorization": "admin-key"}); r.do("GET", "server/server-id", key=None, h={"Authorization": "bearer admin-key"})
    good()
    for _ in range(5): r.do("GET", "credentials", key="wrong")
    st, h, b = r.do("GET", "credentials"); r.log[-1] = (r.log[-1][0], re.sub(r"\d+m\d+s|30m0s", "<time>", r.log[-1][1]))
    r.upstream("no key")


def config_edits(r):
    e = lambda m, p, b=None, h={}: (r.do(m, p, b, h), r.look(f"{m} {p} {json.dumps(b) if not isinstance(b, (str, bytes)) else b}"))
    e("PUT", "config/observability/logs/request-log", True); e("PUT", "config/routing/retry/request-retry", 3); e("PATCH", "config", {"observability": {"logs": {"debug": True}}, "routing": {"strategy": "fill-first"}})
    e("PUT", "config/access/api-keys", ["client-key", "client-key-3"]); e("PUT", "config/oauth/excluded-models", {"claude": ["x", "y*"], "codex": []}); e("PUT", "config/oauth/model-alias", {"claude": [{"name": "claude-opus-5", "alias": "big", "fork": True}]})
    e("DELETE", "config/oauth/model-alias"); e("DELETE", "config/oauth/model-alias"); e("DELETE", "config/nope/x"); e("PUT", "config/server/port", "words"); e("PUT", "config/nope", 1); e("PUT", "config/observability/logs/debug", b"{bad"); e("PUT", "config/observability/logs/debug", b"")
    e("PUT", "config", [1]); e("PUT", "config/api-keys/codex", [{"name": "x", "base-url": UP, "keys": [{"api-key": "xk-1", "auth_index": "zz"}, {"api-key": "xk-9", "priority": 2}]}]); r.do("GET", "config"); r.do("GET", "observability/usage/api-keys")
    e("PUT", "config/plugins/configs/p1/enabled", False); r.do("GET", "plugins"); r.do("GET", "plugins/store"); r.do("GET", "config/plugins/configs/p1"); e("PUT", "config/access/client-profiles", [{"label": "x"}])
    tag = r.do("GET", "config")[1]["etag"]
    e("PUT", "config/observability/logs/debug", False, {"If-Match": tag}); e("PUT", "config/observability/logs/debug", True, {"If-Match": tag}); e("PUT", "config/observability/logs/debug", True, {"If-Match": "*"}); e("DELETE", "config/observability/logs/debug", None, {"If-Match": 'W/"x", "y"'})
    text = r.do("GET", "config.yaml")[2].decode()
    e("PUT", "config.yaml", text.replace("# upstream keys", "# keys, said twice") + "# the end\n", {"Content-Type": "application/yaml"}); e("PUT", "config.yaml", "a: [", {"Content-Type": "application/yaml"}); e("PUT", "config.yaml", "", {}); e("PUT", "config.yaml", text + "unknown-thing: 1\n")
    e("PUT", "config/management/secret-key", "admin-key"); r.do("GET", "server/server-id")


def profiles(r):
    rev = lambda: {"If-Match": call("GET", V8 + "client-profiles")[1]["etag"]}
    auto = {"claude": {"mode": "automatic"}, "codex": {"mode": "automatic"}}
    refs = {a["label"]: a["credential_ref"] for a in json.loads(call("GET", V8 + "client-profile-accounts")[2])["accounts"]}
    r.do("POST", "client-profiles", {"label": "Work", "policies": auto}); r.do("POST", "client-profiles", {"label": "Work", "policies": auto}, {"If-Match": '"x"'})
    p = json.loads(r.do("POST", "client-profiles", {"label": "Work", "policies": auto}, rev())[2])["result"]["profile_ref"]; r.look("first profile")
    for b in ({"label": "Work", "policies": auto}, {"label": "", "policies": auto}, {"label": "B", "policies": {}}, {"label": "B", "policies": {**auto, "zz": {"mode": "automatic"}}}, {"label": "B", "extra": 1}, b"{", b'{"label":"a"} x', {"label": 5}, {"label": "B", "policies": {**auto, "claude": {"mode": "maybe"}}}, {"label": "B", "policies": {**auto, "claude": {"mode": "only", "account_ref": "x"}}}):
        r.do("POST", "client-profiles", b, rev())
    for name in ("a@example.com", "d@example.com", "claude-apikey"): r.do("POST", "client-profile-accounts/enroll", {"credential_ref": refs[name]})
    r.look("enrolling"); r.do("POST", "client-profile-accounts/enroll", {"credential_ref": refs["a@example.com"]}); r.do("POST", "client-profile-accounts/enroll", {"credential_ref": "x"}); r.do("POST", "client-profile-accounts/enroll", {"x": 1}); r.do("POST", "client-profile-accounts/enroll", b"")
    mine = {a["label"]: a.get("account_ref") for a in json.loads(r.do("GET", "client-profile-accounts")[2])["accounts"]}
    only = {**auto, "claude": {"mode": "only", "account_ref": mine["a@example.com"]}}
    r.do("PUT", "client-profiles/" + p, {"label": "Work 2", "policies": only}, rev()); r.look("pinning"); r.do("PUT", "client-profiles/zz", {"label": "W", "policies": only}, rev()); r.do("PUT", "client-profiles/" + p, {"label": "Work 2", "policies": {**auto, "codex": {"mode": "only", "account_ref": mine["a@example.com"]}}}, rev())
    r.do("POST", "client-profiles/preview", {"policies": only}); r.do("POST", "client-profiles/preview", {"profile_ref": p}); r.do("POST", "client-profiles/preview", {"profile_ref": "zz"}); r.do("POST", "client-profiles/preview", {"policies": {}}); r.do("POST", "client-profiles/preview", b"[]")
    r.do("GET", "client-profiles")
    k = json.loads(r.do("POST", "client-profile-keys", {"label": "Laptop", "profile_ref": p, "api_key": "client-key"}, rev())[2])["result"]["key_ref"]; r.look("a key")
    r.do("POST", "client-profile-keys", {"label": "L", "profile_ref": p, "api_key": "client-key"}, rev()); r.do("POST", "client-profile-keys", {"label": "L", "profile_ref": p, "api_key": "unknown"}, rev()); r.do("POST", "client-profile-keys", {"label": "L", "profile_ref": "zz", "api_key": "client-key-2"}, rev()); r.do("POST", "client-profile-keys", {"label": "L"})
    r.do("GET", "client-profile-keys"); r.do("GET", "config"); r.do("GET", "config/access"); r.do("DELETE", "client-profiles/" + p, None, rev())
    r.do("PUT", "client-profile-keys/" + k, {"label": "Laptop 2"}, rev()); r.do("PUT", "client-profile-keys/" + k, {"api_key": "client-key-2"}, rev()); r.do("PUT", "client-profile-keys/" + k, {"api_key": "client-key-new"}, rev()); r.look("a new key"); r.do("PUT", "client-profile-keys/zz", {"label": "x"}, rev())
    r.do("PUT", "config/access/api-keys", ["client-key-2"]); r.do("PUT", "config/observability/logs/debug", True); r.look("an edit after profiles")
    r.do("DELETE", "client-profile-keys/" + k, None, rev()); r.look("deleting a key"); r.do("DELETE", "client-profile-keys/" + k, None, rev()); r.do("DELETE", "client-profiles/" + p, None, rev()); r.look("deleting a profile"); r.do("GET", "client-profiles")
    r.do("PATCH", "credentials/status", {"name": CL, "disabled": True}, wait=.3); r.do("GET", "client-profiles")


def multipart(*fs): return b"".join(b"--xx\r\nContent-Disposition: form-data; name=\"file\"; filename=\"" + n.encode() + b"\"\r\nContent-Type: application/json\r\n\r\n" + d + b"\r\n" for n, d in fs) + b"--xx--\r\n"


FORM = {"Content-Type": "multipart/form-data; boundary=xx"}


def credentials(r):
    p = lambda what, b: (r.do("PATCH", "credentials/" + what, b, wait=.3), r.look(json.dumps(b) if not isinstance(b, bytes) else "bytes"))
    for b in ({"name": CL, "disabled": True}, {"name": CL, "disabled": False}, {"name": CL2, "disabled": False}, {"name": AG, "disabled": True}, {"name": CX, "disabled": True}, {"name": CX, "disabled": False}): p("status", b)
    r.do("GET", "credentials")
    for b in ({"name": CL}, {"disabled": True}, {"name": "zz", "disabled": True}, b"{", {"NAME": CL, "disabled": False}, b'{"name":"zz","disabled":true} trailing', {"name": 5, "disabled": True}, {"name": CL, "disabled": "yes"}, b"", b"null", {"name": CL, "auth_index": "zz", "disabled": True}): r.do("PATCH", "credentials/status", b)
    for b in ({"name": CL, "priority": 3, "note": " hey ", "weight": 2, "prefix": "/p/", "headers": {"X-A": "1", "X-B": " 2 "}, "nested.a.b": 1, "websockets": "true", "request_retry": 2, "proxy-url": "http://127.0.0.1:1"},
              {"name": CL, "weight": None, "request_retry": None, "headers": {"X-A": ""}, "note": None, "priority": None, "nested": None}, {"name": CX, "http_to_websockets": True, "websockets": False, "excluded_models": ["a", "B"], "model_aliases": [{"name": "x", "alias": "y"}]},
              {"name": AG, "disabled": False, "weight": -4, "request_retry": -1}, {"name": CL2, "headers": {"X-A": "1"}, "priority": "7"}, {"name": CL2, "headers": {"X-A": None}}, {"name": CL2, "headers": "text", "disabled": "true"}, {"name": CL, "proxy_url": "", "prefix": ""}): p("fields", b)
    r.do("GET", "credentials"); r.do("GET", "auth-files", v0=True)
    for f in ({}, {"weight": 1.5}, {"weight": 1000001}, {"weight": "2"}, {"request_retry": 1.5}, {"request_retry": "1"}, {"excluded_models": ["a", 1]}, {"excluded_models": "a"}, {"model_aliases": [{"name": 1}]}, {"model_aliases": 5}, {"model_aliases": [5]}, {"a": 1, "a.b": 2}, {" ": 1}, {"a..b": 1}, {"weight.x": 1}, {"auth_kind": 5}, {"a ": 1, "a": 2}): r.do("PATCH", "credentials/fields", {"name": CL, **f})
    for b in ({"weight": 1}, {"name": "zz", "weight": 1}, {"name": 5, "weight": 1}, b"[]", b"", {"name": " ", "weight": 1}): r.do("PATCH", "credentials/fields", b)
    new = lambda n, **k: json.dumps({"type": "claude", "email": n + "@example.com", "access_token": "tok-" + n + "-secret", "expired": FAR, **k}).encode()
    r.do("POST", "credentials?name=claude-new.json", new("n", refresh_token="r"), wait=.4); r.look("an upload"); r.do("POST", "credentials?name=claude-new.json", new("n2", **{"proxy-url": "direct"}), wait=.4); r.look("an upload over it"); r.do("GET", "credentials?name=claude-new.json"); r.do("GET", "credentials/download?name=claude-new.json")
    for n, b in [("bad.json", b"nope"), ("bad.txt", b"{}"), ("a%2Fb.json", b"{}"), ("arr.json", b"[1]"), ("str.json", b'"x"'), ("w.json", b'{"type":"claude","weight":1.5}'), ("nul.json", b"null"), ("ex.json", b'{"type":"claude","excluded_models":5}'), ("ex2.json", b'{"type":"claude","excluded_models":["a",{}]}'), ("al.json", b'{"type":"claude","model_aliases":{}}'), ("cut.json", b'{"type":"cl'), ("emp.json", b""), ("tr.json", b'{"a":1}}')]: r.do("POST", "credentials?name=" + n, b)
    r.do("POST", "credentials", b"{}"); r.do("POST", "credentials", multipart(("m1.json", new("m1"))), FORM, wait=.4); r.do("POST", "credentials", multipart(("m2.json", new("m2")), ("bad.txt", b"{}"), ("m5.json", b"[")), FORM, wait=.4); r.do("POST", "credentials", multipart(("m3.json", new("m3")), ("m4.json", new("m4"))), FORM, wait=.4)
    r.do("POST", "credentials", multipart(), FORM); r.do("POST", "credentials", b"junk", FORM); r.do("POST", "credentials", multipart(("bad.txt", b"{}")), FORM); r.do("POST", "credentials", multipart(("m9.json", b"[]")), FORM); r.do("POST", "credentials", b"x", {"Content-Type": "multipart/form-data"})
    r.look("uploads"); r.do("GET", "credentials")
    r.do("DELETE", "credentials?name=m1.json", wait=.2); r.do("DELETE", "credentials", {"names": ["m2.json", "m3.json", "m2.json"]}, wait=.2); r.do("DELETE", "credentials", {"names": ["m2.json", "m4.json"]}, wait=.2)
    for b in (["zz.json"], b"", b"{", {"name": "../x"}, {"names": [1]}, {"name": ["x"]}, b"[1]", b"  ", b'"x"'): r.do("DELETE", "credentials", b)
    r.do("DELETE", "credentials?name=zz.json&name=claude-new.json", wait=.2); r.look("deletes"); r.do("GET", "credentials"); r.do("DELETE", "credentials?all=true", wait=.3); r.look("deleting all"); r.do("GET", "credentials")


def small(r):
    i = idx(r, CL)
    for b in ({"auth_index": i}, {"auth_index": "zz"}, {}, b"", {"auth_index": 5}, b"null", b"[]"): r.do("POST", "routing/cooldown/reset", b)
    for q in ("", "?session_id=abc", "?session_id=", "?name=" + CL, "?auth_index=" + i, "?name=&auth_index=", "?name=zz", "?name=x&session_id=y", "?session_id=a%00b"): r.do("DELETE", "routing/session-affinity" + q)
    for b in ({"name": "zz"}, {}, None, {"name": 5}, {"name": CL}, {"name": AG, "auth_index": "zz"}, b"[]", b"{"): r.do("POST", "credentials/refresh", b)
    r.do("POST", "credentials/refresh", {"all": True})
    for b in ({"name": "zz"}, {}, None, {"name": 5}, b"[]", b"{", {"name": CL, "model": 5}): r.do("POST", "credentials/verify", b)
    for p in ("oauth/import", "oauth/import?provider=x"): r.do("POST", p)
    r.do("DELETE", "plugins/x"); r.do("DELETE", "plugins/%2A"); r.do("POST", "plugins/x/quota"); r.do("POST", "plugins/x/quota", {"auth_index": i}); r.do("GET", "plugins/x/quota?auth_index=" + i); r.do("GET", "plugins/x/quota?auth_index=zz"); r.do("DELETE", "plugins/x/quota"); r.do("DELETE", "plugins/x/quota", {"authIndex": i})
    r.do("GET", "plugin-routes/x/y", h={"X-CPA-Plugin-Generation": "0"}); r.do("POST", "plugin-routes/x/y", h={"X-CPA-Plugin-Generation": "1"}); r.do("GET", "plugin-routes/x")
    r.look("small routes")


def api_calls(r):
    keys = {}
    for g in json.loads(call("GET", V8 + "config")[2])["api-keys"].values():
        for x in g: keys.update({k["api-key"]: k["auth_index"] for k in x["keys"]})
    T = {"Authorization": "Bearer $TOKEN$"}
    c = lambda b, **k: r.do("POST", "requests/api-call", b, **k)
    for i in [idx(r, n) for n in (CL, CL2, CX, AG)] + list(keys.values()): c({"auth_index": i, "method": "get", "url": UP + "/v1/thing?a=1", "header": T})
    r.do("POST", "api-call", {"authIndex": idx(r, CL), "method": "POST", "url": UP + "/x", "header": {**T, "content-type": "text/plain", "x-a": "1"}, "data": "say $TOKEN$ twice $TOKEN$"}, v0=True)
    c({"AuthIndex": idx(r, CL), "method": "PUT", "url": UP, "data": '{"t":"$TOKEN$"}'}); c({"method": "PATCH", "url": UP + "/status/418", "data": "é"}); c({"method": "DELETE", "url": UP + "/bytes"}); c({"method": "GET", "url": UP + "/drop"}); c({"method": "GET", "url": UP, "header": {"Host": "elsewhere.example"}})
    c({"method": "GET", "url": "http://far.example/p?q", "proxy_url": UP}); c({"method": "GET", "url": UP, "proxy_url": "direct"}); c({"method": "GET", "url": UP, "proxy_url": "none", "header": None})
    for b in ({}, {"method": "GET"}, {"method": " ", "url": UP}, {"method": "GET", "url": "nope"}, {"method": "GET", "url": "http://"}, {"method": "GET", "url": "http://a b/"}, {"method": "GET", "url": "http://x:y/"}, {"method": "GET", "url": "%zz"}, {"method": "GET", "url": "ftp://x/"}, {"method": "GET", "url": "http://127.0.0.1:1/"}, {"method": "G ET", "url": UP}, {"method": "GET", "url": UP, "proxy_url": "nope"}, {"method": "GET", "url": UP, "proxy_url": "ftp://x"},
              {"method": "GET", "url": UP, "header": T}, {"auth_index": "zz", "method": "GET", "url": UP, "header": T}, {"auth_index": "zz", "method": "GET", "url": UP}, {"method": "GET", "url": UP, "data": "$TOKEN$"}, {"method": "GET", "url": UP, "header": {"x": 1}}, {"method": "GET", "url": UP, "header": {"bad name": "1"}}, {"method": "GET", "url": UP, "header": {"x": "a\r\nb: c"}}, {"method": 1, "url": UP}, b"", b"[]", b"{"): c(b)
    r.upstream("api-call")
    r.do("PATCH", "credentials/fields", {"name": CL, "proxy_url": UP}, wait=.4); c({"auth_index": idx(r, CL), "method": "GET", "url": "http://through.example/", "header": T}); r.do("PUT", "config/requests/proxy-url", UP, wait=.4); c({"method": "GET", "url": "http://global.example/"}); r.upstream("proxies")


def sign_in(r):
    get = lambda q: json.loads(r.do("GET", "oauth/auth-url?" + q)[2])
    for q in ("", "provider=zz", "provider=claude&name=zz", "provider=codex&name=" + CL, "provider=claude&proxy_url=x"): r.do("GET", "oauth/auth-url?" + q)
    for b in (b"{", b"[]", {"provider": 5}, {"provider": "codex", "is_webui": "maybe"}, {"provider": "codex", "proxy_url": "nope"}, {"provider": "codex", "name": 5}, {}, {"provider": "zz"}): r.do("POST", "oauth/auth-url", b)
    r.do("POST", "oauth/auth-url?provider=claude", {"provider": "codex"}); r.do("GET", "oauth/auth-url?provider=claude", b"{}")
    for p in ("claude", "codex", "antigravity"):
        s = get("provider=" + p)["state"]; r.do("GET", "oauth/status?state=" + s)
        for b in ({"state": s}, {"state": s, "code": "x", "provider": "zz"}, {"state": s, "code": "x", "provider": "a b"}, {"code": "x"}, {"state": "nobody", "code": "x"}, {"state": "a/b", "code": "x"}, {"redirect_url": "http://localhost/cb?code=1"}, {"redirect_url": "http://%zz"}, b"{", {"state": 5}): r.do("POST", "oauth/callback", b)
        r.do("DELETE", "oauth/session?state=" + s); r.do("DELETE", "oauth/session?state=" + s); r.do("GET", "oauth/status?state=" + s); r.do("POST", "oauth/callback", {"state": s, "code": "x"})
        s = get("provider=" + p)["state"]; r.do("POST", "oauth/callback", {"provider": p, "redirect_url": f"http://localhost:1/cb?state={s}&error=access_denied"}); done(r, s)
        r.do("POST", "oauth/callback", {"state": s, "code": "x"}); r.do("DELETE", "oauth/session?state=" + s)
        # The code can't be traded for anything without a network, on either side.
        s = get("provider=" + p)["state"]; r.do("GET", f"/{'anthropic' if p == 'claude' else p}/callback?state={s}&code=abc", raw=True, key=None); done(r, s)
        s = get(f"provider={p}&name={dict(claude=CL, codex=CX, antigravity=AG)[p]}")["state"]; r.do("GET", f"oauth/callback?state={s}&error_description=no"); done(r, s)
    for q in ("", "?state=a/b", "?state=x"): r.do("DELETE", "oauth/session" + q)
    r.look("sign-ins")


def done(r, state):
    for _ in range(200):
        if json.loads(call("GET", V8 + "oauth/status?state=" + state)[2])["status"] != "wait": break
        time.sleep(.1)
    r.do("GET", "oauth/status?state=" + state)


def web_sign_in(r):
    # The provider fixes this port. Someone signing in on this machine right now would be in the way.
    port = 51121
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0: r.log.append(("web sign-in", "skipped: the port is taken")); return
    s = json.loads(r.do("GET", "oauth/auth-url?provider=antigravity&is_webui=true")[2])["state"]
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request("GET", f"/oauth-callback?state={s}&error=no"); a = c.getresponse(); a.read()
    r.log.append(("the callback port", r.ids.sub(f"{a.status} {a.getheader('location')} {a.getheader('cache-control')}")))
    r.do("GET", a.getheader("location")[len(f"http://127.0.0.1:{PORT}"):], raw=True, key=None); done(r, s); time.sleep(.5)
    with socket.socket() as x: r.log.append(("the callback port afterwards", str(x.connect_ex(("127.0.0.1", port)) != 0)))


def log_files(r):
    # Go also writes to main.log as it answers, so only the old files are compared, with it out of the way.
    main = LOGS / "main.log"
    for q in ("errors", "errors/error-v1-messages-2026-12-22T101112-aaaa1111.log", "errors/zz.log", "errors/error-zz.log", "errors/%20", "requests/cccc3333", "requests/123456cccc3333", "requests/zz", "requests/a%5Cb", "requests/%20"): r.do("GET", "observability/logs/" + q)
    def page(q):
        main.unlink(missing_ok=True); st, h, b = r.do("GET", "observability/logs" + q); return json.loads(b)
    for q in ("", "?limit=0", "?limit=x", "?limit=3", "?limit=16", "?limit=30", "?limit=100", "?after=1797760830", "?after=1797760830&limit=2", "?after=x", "?after=1897760830", "?cursor=zz", "?cursor=zz&limit=2", "?cursor=e30"): page(q)
    c = page("?limit=2")["next-cursor"]; page("?cursor=" + c)
    f = LOGS / "main-2026-12-22T00-00-00.log"; t = f.stat().st_mtime
    with f.open("a") as w: w.write("[2026-12-22 00:00:01] later\nhalf a li")
    os.utime(f, (t + 5, t + 5)); c2 = page("?cursor=" + c)["next-cursor"]; page("?limit=1&cursor=" + c2)
    f.write_text("replaced\n"); os.utime(f, (t + 9, t + 9)); page("?cursor=" + c2); page("?limit=1&cursor=" + c)
    main.unlink(missing_ok=True); r.do("DELETE", "observability/logs"); r.log.append(("logs left", str(sorted(p.name for p in LOGS.iterdir() if p.name != "main.log"))))
    r.do("PUT", "config/observability/logs/logging-to-file", False, wait=.5); r.do("GET", "observability/logs"); r.do("DELETE", "observability/logs"); r.do("PUT", "config/observability/logs/request-log", True, wait=.5); r.do("GET", "observability/logs/errors")


SCENES = [("reads", [reads]), ("the old config route", [old_config]), ("keys and bans", [keys_and_bans]), ("config edits", [config_edits]), ("client profiles", [profiles]), ("credentials", [credentials]), ("small routes", [small]),
          ("api-call", [api_calls]), ("sign-in", [sign_in]), ("web sign-in", [web_sign_in]), ("logs", [log_files])]


def random_steps(rng, n):
    """Edits of every kind in any order, with a look at everything now and then."""
    out = []
    word = lambda: rng.choice(["a", "b c", "x-1", "0", "true", "null", "é", "", "a: b", "#x", "*", "'q'", "long " * 8])
    val = lambda d=0: rng.choice([lambda: rng.randint(-3, 70000), lambda: rng.random() < .5, word, lambda: None, lambda: [val(d + 1) for _ in range(rng.randint(0, 3))] if d < 2 else 1, lambda: {word() or "k": val(d + 1) for _ in range(rng.randint(0, 3))} if d < 2 else 2, lambda: 1.5])()
    good = {"observability/logs/debug": lambda: rng.random() < .5, "observability/logs/request-log": lambda: rng.random() < .5, "routing/retry/request-retry": lambda: rng.randint(0, 9), "routing/strategy": lambda: rng.choice(["round-robin", "fill-first", "zz"]), "access/api-keys": lambda: ["client-key", "client-key-2"] + [f"k{rng.randint(0, 9)}"],
            "oauth/excluded-models": lambda: {rng.choice(["claude", "codex", "Claude "]): [word() for _ in range(rng.randint(0, 3))]}, "oauth/model-alias": lambda: {"claude": [{"name": word(), "alias": word()}]}, "routing/quota-exceeded/switch-project": lambda: True, "requests/proxy-url": lambda: rng.choice(["", "direct", "http://127.0.0.1:1"]),
            "api-keys/claude": lambda: [{"name": "c", "base-url": UP, "keys": [{"api-key": f"ck-{rng.randint(0, 5)}", **({"prefix": "q"} if rng.random() < .3 else {})} for _ in range(rng.randint(0, 3))]}], "plugins/configs/p1": lambda: {"enabled": True, "x": word()}, "management/disable-control-panel": lambda: False}
    accounts = [CL, CL2, CX, AG]
    for _ in range(n):
        k = rng.random()
        if k < .35:
            p = rng.choice(list(good)); v = good[p]() if rng.random() < .75 else val(); m = rng.choice(["PUT", "PUT", "PUT", "PATCH", "DELETE"])
            out.append(lambda r, m=m, p=p, v=v: (r.do(m, "config/" + p, None if m == "DELETE" else v), r.look("it")))
        elif k < .42:
            v = {w: val() for w in rng.sample(["observability", "routing", "oauth", "access", "zz", "server"], 2)}; out.append(lambda r, v=v: (r.do("PATCH", "config", v), r.look("it")))
        elif k < .52: a, off = rng.choice(accounts), rng.random() < .5; out.append(lambda r, a=a, off=off: (r.do("PATCH", "credentials/status", {"name": a, "disabled": off}, wait=.25), r.look("it")))
        elif k < .72:
            f = {}
            for _ in range(rng.randint(1, 3)):
                w = rng.choice(["priority", "weight", "note", "prefix", "websockets", "request_retry", "headers", "deep.er.x", "deep.y", "excluded_models", "custom", "disable-cooling"])
                f[w] = {"priority": rng.randint(-2, 9), "weight": rng.choice([0, 3, -1, 2.5, None]), "headers": {rng.choice(["X-A", "X-B"]): rng.choice(["", "v", " w "])}, "excluded_models": [word()], "request_retry": rng.choice([1, 0, -1, None])}.get(w, val())
            a = rng.choice(accounts); out.append(lambda r, a=a, f=f: (r.do("PATCH", "credentials/fields", {"name": a, **f}, wait=.25), r.look("it")))
        elif k < .80:
            n0 = rng.randint(0, 2); b = json.dumps({"type": ["claude", "codex", "claude"][n0], "email": f"u{rng.randint(0, 3)}@example.com", "access_token": "tok-u-secret", "expired": FAR, **({"note": word()} if rng.random() < .5 else {})}); nm = f"up{n0}.json"
            out.append(lambda r, b=b, nm=nm: (r.do("POST", "credentials?name=" + nm, b, wait=.35), r.look("it")))
        elif k < .85: nm = f"up{rng.randint(0, 2)}.json"; out.append(lambda r, nm=nm: (r.do("DELETE", "credentials?name=" + nm, wait=.25), r.look("it")))
        elif k < .90:
            lb = rng.choice(["One", "Two", "123", "true"])
            def add(r, lb=lb):
                r.do("POST", "client-profiles", {"label": lb, "policies": {"claude": {"mode": "automatic"}, "codex": {"mode": "automatic"}}}, {"If-Match": call("GET", V8 + "client-profiles")[1]["etag"]}); r.look("it")
            out.append(add)
        else: p = rng.choice(["config", "config.yaml", "credentials", "client-profiles", "observability/usage/api-keys", "plugins"]); out.append(lambda r, p=p: r.do("GET", p))
    out.append(lambda r: [r.do("GET", p) for p in ("config", "config.yaml", "credentials", "client-profiles")])
    return out

"""The judge's own rules, where a mistake would hide a difference. Run it on its own."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import json
from judge import SCENES, as_stream, by_who_served, claude_events, compare, differences, meant, near, shape

R, S = "client.0.headers.retry-after", "client.0.body.error.message"
wait = lambda t: f"rate limited (retry after {t})"
for at, a, b, claude, want in [
    (R, "3600", "3599", False, True), (R, "1", "30", False, False), (R, "1", "30", True, True), (R, "3601", "3630", True, True), (R, "1", "3600", True, False), (R, "5", "(absent)", True, False),
    (S, wait("1s"), wait("1h0m0s"), False, False), (S, wait("1s"), wait("1h0m0s"), True, False), (S, wait("2m0s"), wait("2m29s"), True, True), (S, wait("2m0s"), wait("2m29s"), False, False), (S, wait("59m59s"), wait("1h0m0s"), False, True),
    ("client.0.body.error.reset_time", "1h0m0s", "59m59s", False, True), ("client.0.body.error.reset_time", "1h0m0s", "1s", True, False), ("client.0.body.error.reset_time", "1h0m0s", "soon", True, False),
    (S, wait("1s"), "something else", True, False), (S, "no wait", "no wait at all", True, False),
    ("client.0.body.error.reset_seconds", 100, 101, False, True), ("client.0.body.error.reset_seconds", 100, 129, False, False), ("client.0.body.error.reset_seconds", True, 2, True, False),
]: assert near(at, a, b, claude) is want, (at, a, b, claude)
assert list(differences({"a": [1, {"b": 2}]}, {"a": [1, {"b": 3}]})) == [("a[1].b", 2, 3)]
assert list(differences({"a": True, "b": 0, "c": 1}, {"a": 1, "b": False, "c": 1})) == [("a", True, 1), ("b", 0, False)]
assert list(differences({"a": 1}, {})) == [("a", 1, "(absent)")]

# Claude disguise differences are no longer excused, including left.files.claude*.disabled.
H, B, NONE = "provider.0.headers.", "provider.0.body.", "(absent)"
for at, a, b, want in [
    (H + "user-agent", "claude-cli/2.1.354 (external, cli)", "blood-proxy/0.1.0", False),
    (H + "x-app", "cli", NONE, False),
    (H + "anthropic-beta", "claude-code-20250219,oauth-2025-04-20", "oauth-2025-04-20", False),
    (B + "tools[0].name", "mcp__<two words>__<word>_shell", "shell", False),
    ("left.files.claude-a.json.claude_device_ids", ["<hex>"], NONE, False),
    ("left.files.claude-a.json.disabled", False, NONE, False),
    ("left.files.claude-a.json.disabled", True, NONE, False),
    ("left.files.claude-a.json.refresh_token", "r", NONE, False),
]: assert bool(meant(at, a, b)) is want, (at, a, b)

# Nor is anything by which Google could tell us from its desktop app.
for at, a, b in [
    (H + "user-agent", "antigravity/hub/2.40.0 (aidev_client; os_type=darwin; arch=arm64; cl=1042482837)", "blood-proxy"),
    (B + "userAgent", "antigravity", NONE), (B + "request.labels", {"cascade_id": "<uuid>"}, NONE),
    (B + "requestId", "agent/<uuid>/<time>/<uuid>/1", "agent/<uuid>"),
]: assert not meant(at, a, b), (at, a, b)

# Half an event, and right beside it what isn't one.
ev = lambda kind, data: {"event": kind, "data": data}
whole = shape(as_stream(claude_events("claude-opus-5-6")))
begin, word, half, err, stop = ev("message_start", {"a": 1}), ev("content_block_delta", {"b": 1}), ev("content_block_delta", '{"b": '), ev("error", {"type": "error"}), ev("message_stop", {})
for a, b, want in [([begin, word, half, err], [begin, word, err], True), ([begin, word, half, err], [begin, err], False), ([begin, word, half, err], [begin, word], False), ([begin, word, err], [begin, err], False), ([begin, half, word, err], [begin, word, err], False),
                   ([ev("message_start", "{"), err], whole, True), ([ev("message_start", "{"), err], [e for e in whole if e["event"] != "content_block_delta"], False), ([ev("message_start", "{"), err], [begin, word, stop], False), ([ev("message_start", "{"), err], [begin, word], False), ([ev("message_start", "{"), err], [], False), ([begin, half, err], whole, False)]:
    assert bool(meant("client.0.body", a, b)) is want, (a, b)
assert meant("client.1.body.files[0].siwc_bind_supported", True, False) and not meant("client.1.body.files[0].siwc_bind_supported", False, True) and not meant("client.1.body.files[0].disabled", True, False)
print("the judge tells waits apart, and does not excuse disguise diffs")

# Only omissions that follow from the client protocol, including Codex's consecutive extra priorities.
menus = "client.2.body.models"
g, c = {"slug": "gemini-4-neon", "priority": 300}, {"slug": "claude-new", "priority": 400}
assert meant(menus, [g, c], [{**c, "priority": 300}])
assert not meant(menus, [g, c], [c])
assert not meant(menus, [g, c], [g])
assert not meant(menus, [g, c], [{**c, "priority": 300, "visibility": "hide"}])
assert not meant(menus, [g, c], [])
assert not meant("provider.0.body.models", [g, c], [{**c, "priority": 300}])

# In a crowd a device ID belongs to exactly the accounts that served. One that's missing, too many or not an ID still shows.
login = lambda **more: {"claude-a.json": {"type": "claude", **more}}
fine = by_who_served(login(claude_device_ids=["<hex>"]), {"claude-a"})
assert fine == by_who_served(login(), {"claude-b"})
for files, served in [(login(), {"claude-a"}), (login(claude_device_ids=["<hex>"]), set()), (login(claude_device_ids=["junk"]), {"claude-a"}), (login(claude_device_ids=["<hex>", "<hex>"]), {"claude-a"}), (login(claude_device_ids=[]), {"claude-a"})]:
    assert [at for at, *_ in differences(fine, by_who_served(files, served))] == ["claude-a.json.claude_device_ids"], files
assert by_who_served({"codex-a.json": {"type": "codex"}, "x.json": "not JSON"}, set()) == {"codex-a.json": {"type": "codex"}, "x.json": "not JSON"}

# Go may renew a refused login twice in one scene. Ours may not, whatever Go does, and nothing else is let through with it.
def renewed(times, used=None, saved=None, **more):
    n = times + 1
    return {"client": {}, "provider": {"0": {"headers": {"authorization": f"Bearer sk-ant-oat01-access-claude-a-{used or n}"}}}, "usage": [], **more,
            "left": {"files": {"claude-a.json": {"access_token": f"sk-ant-oat01-access-claude-a-{n}", "refresh_token": f"refresh-claude-a-{saved or n}"}}, "refreshes": [f"refresh-claude-a-{i}" for i in range(1, n)] + ["refresh-codex-a-1"], "sent twice": []}}
unexcused = lambda go, it, scene="signed out token": [at for at, _, _, why in compare(scene, go, it) if not why]
assert [n for n, (_, setup) in SCENES.items() if setup.get("go_renews_again")] == ["signed out token"]
for go, it, same in [(renewed(1), renewed(1), True), (renewed(2), renewed(1), True), (renewed(2, used=2), renewed(1), True),
                     (renewed(1), renewed(2), False), (renewed(2), renewed(2), False), (renewed(3), renewed(1), False), (renewed(2), renewed(0), False),
                     (renewed(2, saved=2), renewed(1), False), (renewed(2, usage=["more"]), renewed(1), False)]:
    assert (not unexcused(go, it)) is same, (go, it)
assert unexcused(renewed(2), renewed(1), "expired tokens")

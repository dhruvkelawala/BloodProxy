"""The judge's own rules, where a mistake would hide a difference. Run it on its own."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import json
from judge import DISGUISE, IDENTITY, as_stream, claude_events, differences, lost_marks, lost_words, meant, near, shape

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

# What Go's disguise excuses, and right beside it the losses it must not excuse.
H, B, NONE = "provider.0.headers.", "provider.0.body.", "(absent)"
OURS = "claude-code-20250219,oauth-2025-04-20,context-management-2025-06-27,extended-cache-ttl-2025-04-11"
GOES = "claude-code-20250219,oauth-2025-04-20,context-management-2025-06-27,thinking-binding-controls-2026-08-01,extended-cache-ttl-2025-04-11"
line = lambda rest: f"x-anthropic-billing-header: cc_version=2.1.354.abc; cc_entrypoint=cli; {rest}"
who = lambda device, account, session: json.dumps({"device_id": device, "account_uuid": account, "session_id": session})
text = lambda t: {"type": "text", "text": t}
date = text("<system-reminder>\n# currentDate\nToday\'s date is 2026-12-25.\n</system-reminder>")
hello = {"role": "user", "content": [text("hello")]}
forged = [text(line("cch=12345; cc_turn_index=1;")), text(IDENTITY)]
for at, a, b, want in [
    (H + "anthropic-beta", GOES, OURS, True), (H + "anthropic-beta", GOES, OURS.replace("context-management-2025-06-27,", ""), False), (H + "anthropic-beta", GOES, OURS.replace("claude-code-20250219,", ""), False),
    (H + "anthropic-beta", GOES, OURS + ",made-up", False), (H + "anthropic-beta", GOES, NONE, False), (H + "anthropic-beta", GOES, "oauth-2025-04-20,extended-cache-ttl-2025-04-11", True),
    (H + "anthropic-beta", GOES, "extended-cache-ttl-2025-04-11", False),
    (H + "user-agent", "claude-cli/2.1.354 (external, cli)", "blood-proxy/0.1.0", True), (H + "user-agent", "claude-cli/2.1.354 (external, cli)", NONE, False), (H + "user-agent", "claude-cli/2.1.354 (external, cli)", "claude-cli/2", False),
    (H + "x-app", "cli", NONE, True), (H + "x-app", "cli", "other", False), (H + "x-claude-code-session-id", "<session 0>", NONE, False), (H + "authorization", "Bearer a", NONE, False), (H + "accept", "application/json", NONE, False),
    (B + "system[0].text", line("cch=12345; cc_turn_index=1;"), line("cch=00000;"), True), (B + "system[0].text", line("cch=12345;"), "", False), (B + "system[0].text", line("cch=12345;"), line("cch=00000;").replace("2.1.354", "2.1.0"), False),
    (B + "system", forged, [text("Be brief.")], True), (B + "system", forged, NONE, True), (B + "system", forged[:1], [text("Be brief.")], False), (B + "system", [text("Be brief.")], NONE, False),
    (B + "system", [text(IDENTITY)], [text(line("cch=00000;")), text(IDENTITY)], True), (B + "system", [text(IDENTITY), text("more")], [text(line("cch=00000;")), text(IDENTITY)], False),
    (B + "messages", [{"role": "user", "content": [date, text("hello")]}, {"role": "system", "content": [text("Be brief.")]}], [hello], True), (B + "messages", [{"role": "user", "content": [date, text("hello")]}, hello], [hello], False), (B + "messages", [hello, hello], [hello], False),
    (B + "messages[0].content", [date, text("hello")], [text("hello")], True), (B + "messages[0].content", [date, text("hello")], [], False), (B + "messages[1].content", [date, text("hello")], [text("hello")], False),
    (B + "metadata", {"user_id": who("<hex>", "<uuid>", "<uuid>")}, NONE, True), (B + "metadata", {"user_id": "someone"}, NONE, False),
    (B + "metadata.user_id", who("<hex>", "<uuid>", "<session 0>"), who("<hex>", "", "<session 0>"), True), (B + "metadata.user_id", who("<hex>", "<uuid>", "<session 0>"), who("<hex>", "", "<session 1>"), False), (B + "metadata.user_id", who("<hex>", "<uuid>", "<session 0>"), NONE, False),
    (B + "tools[0].name", "mcp__<two words>__<word>_shell", "shell", True), (B + "tools[0].name", "mcp__<two words>__<word>_shell", "bash", False), (B + "tools[0].input_schema", {}, NONE, False), (B + "model", "claude-opus-5-6", "claude-haiku-5-5", False), (B + "thinking", {"type": "adaptive"}, NONE, False),
    ("left.files.claude-a.json.claude_device_ids", ["<hex>"], NONE, True), ("left.files.claude-a.json.disabled", False, NONE, True), ("left.files.claude-a.json.disabled", True, NONE, False), ("left.files.claude-a.json.refresh_token", "r", NONE, False), ("client.0.headers.x-app", "cli", NONE, False),
]: assert (meant(at, a, b) == DISGUISE) is want, (at, a, b)
moved = {"provider": {"0": {"body": {"messages": [hello, {"role": "system", "content": [text("Be brief.")]}]}}}}
assert not list(lost_words(moved, {"provider": {"0": {"body": {"system": [text("Be brief.")], "messages": [hello]}}}}))
assert list(lost_words(moved, {"provider": {"0": {"body": {"messages": [hello]}}}}))
own = lambda *system: {"provider": {"0": {"headers": {"user-agent": "claude-cli/2.1.354"}, "body": {"system": list(system), "messages": [hello]}}}}
assert not list(lost_words(own(*forged), own(text(line("cch=00000;")), text(IDENTITY)))) and list(lost_words(own(*forged), own()))
# Half an event, and right beside it what isn't one.
ev = lambda kind, data: {"event": kind, "data": data}
whole = shape(as_stream(claude_events("claude-opus-5-6")))
begin, word, half, err, stop = ev("message_start", {"a": 1}), ev("content_block_delta", {"b": 1}), ev("content_block_delta", '{"b": '), ev("error", {"type": "error"}), ev("message_stop", {})
for a, b, want in [([begin, word, half, err], [begin, word, err], True), ([begin, word, half, err], [begin, err], False), ([begin, word, half, err], [begin, word], False), ([begin, word, err], [begin, err], False), ([begin, half, word, err], [begin, word, err], False),
                   ([ev("message_start", "{"), err], whole, True), ([ev("message_start", "{"), err], [e for e in whole if e["event"] != "content_block_delta"], False), ([ev("message_start", "{"), err], [begin, word, stop], False), ([ev("message_start", "{"), err], [begin, word], False), ([ev("message_start", "{"), err], [], False), ([begin, half, err], whole, False)]:
    assert bool(meant("client.0.body", a, b)) is want, (a, b)
assert meant("client.1.body.files[0].siwc_bind_supported", True, False) and not meant("client.1.body.files[0].siwc_bind_supported", False, True) and not meant("client.1.body.files[0].disabled", True, False)
# Go makes these up for others, but Claude Code brought its own.
sent = lambda agent, headers, body: {"provider": {"0": {"headers": {"user-agent": agent, **headers}, "body": body}}}
full = ({"x-app": "cli", "x-client-request-id": "<uuid>"}, {"metadata": {"user_id": "u"}})
assert not list(lost_marks(sent("claude-cli/2", *full), sent("claude-cli/2", *full))) and not list(lost_marks(sent("claude-cli/2", *full), sent("blood-proxy/0", {}, {})))
assert len(list(lost_marks(sent("claude-cli/2", *full), sent("claude-cli/2", {"x-app": "cli"}, {})))) == 2
print("the judge tells waits apart, and a disguise from a loss")

# Only omissions that follow from the client protocol, including Codex's consecutive extra priorities.
menus = "client.2.body.models"
g, c = {"slug": "gemini-4-neon", "priority": 300}, {"slug": "claude-new", "priority": 400}
assert meant(menus, [g, c], [{**c, "priority": 300}])
assert not meant(menus, [g, c], [c])
assert not meant(menus, [g, c], [g])
assert not meant(menus, [g, c], [{**c, "priority": 300, "visibility": "hide"}])
assert not meant(menus, [g, c], [])
assert not meant("provider.0.body.models", [g, c], [{**c, "priority": 300}])

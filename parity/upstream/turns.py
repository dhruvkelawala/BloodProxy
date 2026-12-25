#!/usr/bin/env python3
"""Conversations of several turns through the real Go proxy and this one, compared like the scenes of
parity/judge.py: what each proxy remembers of one request has to show in the next.

    parity/upstream/turns.py [--other CMD]
"""
import argparse
import base64
import json
import pathlib
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import judge
from judge import CLAUDE, CODEX, ROOT, SESSION, claude_code, message, sse

_answer = judge.World.answer


def answer(self, h, host, raw):
    """The pretend internet, which can also be told an answer word for word."""
    path, _, query = h.path.partition("?")
    if not (self.script[host] and self.script[host][0][0] == "said" and self.is_work(host, path)):
        return _answer(self, h, host, raw)
    _, kind, body = self.script[host].popleft()
    account = self.tokens.get(h.headers.get("authorization", "").removeprefix("Bearer "), "")
    self.seen.append({"host": host, "method": h.command, "path": path, "query": query, "account": account, "headers": list(h.headers.items()), "raw": raw, "at": time.time()})
    self.reply(h, 200, body, kind)


judge.World.answer = answer
judge.SCENES.clear()
STREAM = "text/event-stream"


def sealed(seed):
    return base64.urlsafe_b64encode(bytes([0x80]) + bytes(8) + bytes((seed + i) % 256 for i in range(64))).decode().rstrip("=")


def events(*all):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in all).encode()


def gpt(items):
    done = [{"type": "response.output_item.done", "output_index": i, "item": it} for i, it in enumerate(items)]
    return ("said", STREAM, events({"type": "response.created", "response": {"id": "resp_1", "model": "gpt-6.1-sol", "status": "in_progress", "output": []}}, *done,
                                   {"type": "response.completed", "response": {"id": "resp_1", "model": "gpt-6.1-sol", "status": "completed", "output": [], "usage": {"input_tokens": 5, "output_tokens": 5, "total_tokens": 10}}}))


def thought(n): return {"type": "reasoning", "id": f"rs_{n}", "summary": [], "encrypted_content": sealed(n)}
def words(t): return {"type": "message", "id": "msg_" + t, "role": "assistant", "content": [{"type": "output_text", "text": t, "annotations": []}]}
def call(n): return {"type": "function_call", "id": f"fc_{n}", "call_id": f"call_{n}", "name": "Bash", "arguments": "{\"command\":\"ls\"}"}


def user(t): return {"role": "user", "content": [{"type": "text", "text": t}]}
def said(t): return {"role": "assistant", "content": [{"type": "text", "text": t}]}
def used(n): return [{"role": "assistant", "content": [{"type": "tool_use", "id": f"call_{n}", "name": "Bash", "input": {"command": "ls"}}]}, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"call_{n}", "content": "a.txt"}]}]


def talk(p, turns, stream=True, session=SESSION, key="client-key", **extra):
    return p.call("POST", "/v1/messages?beta=true", {**message(session=session, model="gpt-6.1-sol", stream=stream), "messages": turns}, {**claude_code(session), "authorization": f"Bearer {key}", **extra})


def reasoning(stream):
    def f(p):
        p.world.push(CODEX, gpt([thought(1), call(1)]), gpt([thought(2), words("done")]), gpt([thought(3), words("done")]), gpt([words("bye")]), gpt([words("other")]))
        first, second = [user("go"), *used(1)], [user("go"), *used(1), said("done"), user("again")]
        return [talk(p, first[:1], stream), talk(p, first, stream), talk(p, second, stream), talk(p, [*second, said("done"), user("more")], stream), talk(p, second, stream, session="22222222-2222-4333-8444-555555555555")]
    return f


judge.SCENES["a GPT model gets its reasoning back, streamed"] = (reasoning(True), {})
judge.SCENES["a GPT model gets its reasoning back, whole"] = (reasoning(False), {})


@judge.scene()
def an_agent_has_reasoning_of_its_own(p):
    p.world.push(CODEX, gpt([thought(1), words("done")]), gpt([words("a")]), gpt([words("b")]))
    turns = [user("go"), said("done"), user("again")]
    return [talk(p, turns[:1]), talk(p, turns, **{"x-claude-code-agent-id": "agent-1"}), talk(p, turns)]


@judge.scene()
def refused_reasoning_is_forgotten(p):
    refusal = ("status", 400, {"error": {"type": "invalid_request_error", "code": "invalid_encrypted_content", "message": "The encrypted content could not be verified."}})
    p.world.push(CODEX, gpt([thought(1), words("done")]), refusal, gpt([words("fine")]))
    turns = [user("go"), said("done"), user("again")]
    return [talk(p, turns[:1]), talk(p, turns), talk(p, turns)]


def claude_answer(n, stream):
    m = {"id": f"msg_thread_{n}", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1}}
    if not stream: return ("said", "application/json", json.dumps({**m, "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}).encode())
    return ("said", STREAM, events({"type": "message_start", "message": m}, {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}, {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
                                   {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 2}}, {"type": "message_stop"}))


def threads(stream):
    def f(p):
        p.world.push(CLAUDE, *[claude_answer(n, stream) for n in (1, 2, 3)])
        betas = claude_code()["anthropic-beta"] + ",message-threads-2026-08-12"
        def turn(thread, extra="", **more): return p.call("POST", "/v1/messages?beta=true", message(stream=stream, thread=thread, **more), claude_code(**{"anthropic-beta": betas + extra}))
        return [turn({"type": "create"}, ",effort-2025-11-24"), turn({"type": "continue", "previous_message_id": "msg_thread_1"}, thinking={"type": "disabled"}), turn({"type": "continue", "previous_message_id": "msg_thread_2"}, thinking={"type": "disabled"})]
    return f


judge.SCENES["a Claude thread keeps its betas, streamed"] = (threads(True), {})
judge.SCENES["a Claude thread keeps its betas, whole"] = (threads(False), {})

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--other", default=f"{ROOT}/build/blood-cliproxy --config {{config}}")
    sys.argv = [sys.argv[0], "--other", a.parse_args().other]
    judge.main()

"""Compare the proxy's instruction count on two sizes of the same history.
Uses the same macOS counter and sandbox as score.py. No wall time limit."""
import json, shutil, sys
from score import judge, work


def chat(model, n):
    messages = []
    for i in range(n):
        call = {"type": "function", "id": f"call_{i}", "function": {"name": "f", "arguments": "{}"}}
        messages.extend([{"role": "user", "content": "go"},
                         {"role": "assistant", "tool_calls": [call]},
                         {"role": "tool", "tool_call_id": call["id"], "content": "done"}])
    return json.dumps({"model": model, "messages": messages}).encode()


def measure(p, model, n):
    body = chat(model, n)
    before = work(p.proc.pid)[0]
    reply = p.call("POST", "/v1/chat/completions", body)
    after = work(p.proc.pid)[0]
    if reply["status"] != 200 or not reply["whole"]:
        raise RuntimeError(f"{model}, {n} results failed ({reply['status']})")
    return after - before


if __name__ == "__main__":
    p = judge.Under([str(judge.ROOT / "build/blood-cliproxy"), "--config", "{config}"])
    try:
        failed = False
        for model in ("claude-opus-5-6", "gemini-4-neon", "gpt-6.1-sol"):
            measure(p, model, 10)
            small, large = (measure(p, model, n) for n in (250, 2000))
            print(f"{model}: 8x the results took {large / small:.2f}x the instructions")
            failed |= large > 16 * small
        sys.exit(failed)
    finally:
        p.stop()
        shutil.rmtree(p.dir, ignore_errors=True)

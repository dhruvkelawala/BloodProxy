#!/usr/bin/env python3
"""Times this proxy and CLIProxyAPI against the same pretend Claude, on this machine and with no internet.

    parity/bench/bench.py [--rounds 3] [--out FILE.json]

Each round asks the pretend Claude directly, then through each proxy, in turns; the middle round counts. What a
proxy costs is its number less the direct one. Needs parity/setup.sh and build/blood-cliproxy.
"""
import argparse, json, pathlib, shutil, statistics, subprocess, sys, tempfile, threading, time, urllib.request
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import judge

ROOT = HERE.parent.parent
CLAUDE = (("claude-a", "claude"), ("claude-b", "claude"))
# name: (request size, pieces in the answer, ms between them, clients, requests, or seconds)
RUNS = {
    "one small request at a time": ("small", 5, 0, 1, 400, 0),
    "one 250 KB Claude Code request at a time": ("large", 5, 0, 1, 60, 0),
    "8 Claude Code sessions, 250 KB each": ("large", 100, 10, 8, 32, 0),
    "as fast as it goes, 64 clients": ("small", 20, 0, 64, 0, 2),
    "150 Claude Code sessions at once": ("large", 100, 20, 150, 150, 0),
}


def usage(pid):
    """Processor seconds so far, and memory in MB."""
    t, rss = subprocess.run(["ps", "-o", "time=,rss=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout.split()
    secs = 0.0
    for part in t.split(":"): secs = secs * 60 + float(part)
    return secs, int(rss) / 1024


def talk(kb):
    """A conversation of about that size: prose, code and tool output have quotes and newlines in them."""
    line = 'The test said "expected 3, got 4".\n    if x == nil { return fmt.Errorf("no such file: %s", name) }\n'
    turns = []
    while len(turns) * 4 < kb: turns.append({"role": "user" if len(turns) % 2 == 0 else "assistant", "content": [{"type": "text", "text": (line * 40)[:3700]}]})
    return turns + ([{"role": "user", "content": [{"type": "text", "text": "go on"}]}] if len(turns) % 2 == 0 else [])


def main():
    a = argparse.ArgumentParser(); a.add_argument("--rounds", type=int, default=3); a.add_argument("--out"); a = a.parse_args()
    dir = pathlib.Path(tempfile.mkdtemp(prefix="bench-"))
    load = dir / "load"
    subprocess.run(["go", "build", "-o", load, HERE / "load.go"], check=True)
    nets, proxies, starts = [], {}, {}

    def claude_at(world):
        net = subprocess.Popen([load, "serve", world.dir], stdout=subprocess.PIPE, text=True)
        nets.append(net); world.url = f"http://127.0.0.1:{int(net.stdout.readline())}"
    try:
        for name, cmd in {"Blood": [str(ROOT / "build/blood-cliproxy"), "--config", "{config}"], "Go": [str(judge.GO), "-config", "{config}"]}.items():
            proxies[name] = judge.Under(cmd, logins=CLAUDE, before=claude_at)
            starts[name] = {"idle": usage(proxies[name].proc.pid)[1]}
        for kind, body in {"small": judge.message(), "large": {**judge.message(), "messages": talk(250)}}.items(): (dir / kind).write_text(json.dumps(body))
        (dir / "headers").write_text(json.dumps(judge.claude_code()))
        got = {}
        for round in range(a.rounds):
            order = ["direct", *proxies] if round % 2 == 0 else ["direct", *reversed(proxies)]
            for run, (body, events, gap, clients, n, secs) in RUNS.items():
                for name in order:
                    under = proxies.get(name)
                    world = (under or proxies["Blood"]).world
                    def ask_net(): return int(urllib.request.urlopen(f"{world.url}/set?events={events}&gap={gap}").read())
                    ask_net()
                    way = ["-url", f"http://127.0.0.1:{under.port}/v1/messages?beta=true"] if under else ["-url", "https://api.anthropic.com/v1/messages?beta=true", "-via", world.url, "-ca", world.dir / "ca.pem"]
                    (before, rss), over = usage(under.proc.pid) if under else (0, 0), threading.Event()
                    peak = [rss]

                    def watch():
                        while not over.wait(0.1): peak[0] = max(peak[0], usage(under.proc.pid)[1])
                    if under: t = threading.Thread(target=watch); t.start()
                    r = json.loads(subprocess.run([load, "ask", *way, "-body", dir / body, "-headers", dir / "headers", "-session", judge.SESSION, "-clients", str(clients), "-n", str(n), "-secs", str(secs)], check=True, capture_output=True, text=True).stdout)
                    over.set(); r["conns"] = ask_net()
                    if under: t.join(); secs_after, rss = usage(under.proc.pid); r |= {"cpu_ms": (secs_after - before) * 1000 / max(1, r["done"]), "peak": max(peak[0], rss)}
                    got.setdefault(run, {}).setdefault(name, []).append(r)
                    if r["failed"]: print(f"  {name}, {run}: {r['failed']} failed: {r['why']}", flush=True)
        mid = {run: {name: {k: statistics.median(r[k] for r in rs) for k in rs[0] if k != "why"} for name, rs in by.items()} for run, by in got.items()}
        for run, by in mid.items():
            print(f"\n{run}\n  {'':8}{'req/s':>8}{'first byte p50/p99 ms':>24}{'whole p50/p99 ms':>20}{'piece late p50/p99 ms':>24}{'CPU ms/req':>12}{'peak MB':>9}{'conns':>7}{'failed':>8}")
            for name, r in by.items():
                pair = lambda k, d=2: f"{r[k + '50']:.{d}f} / {r[k + '99']:.{d}f}"
                print(f"  {name:8}{r['rate']:8.0f}{pair('first'):>24}{pair('whole', 1):>20}{pair('lag'):>24}{r.get('cpu_ms', 0):12.2f}{r.get('peak', 0):9.0f}{r['conns']:7.0f}{r['failed']:8.0f}")
        print("\nmemory at rest, MB: " + ", ".join(f"{n} {s['idle']:.0f} before, {usage(proxies[n].proc.pid)[1]:.0f} after" for n, s in starts.items()))
        if a.out: pathlib.Path(a.out).write_text(json.dumps({"middle": mid, "all": got, "idle": starts}, indent=1))
    finally:
        for p in proxies.values(): p.stop(); shutil.rmtree(p.dir, ignore_errors=True)
        for n in nets: n.kill()
        shutil.rmtree(dir, ignore_errors=True)


if __name__ == "__main__": main()

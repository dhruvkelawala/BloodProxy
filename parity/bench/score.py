#!/usr/bin/env python3
"""What one request costs, for each of several builds, in turns.

    parity/bench/score.py BIN [BIN...] [--kind large|small] [--clients 1] [--runs 5] [--n 200]

BIN is a build of this proxy, or `go` for CLIProxyAPI (parity/setup.sh). Every
number but the instructions rises on a busy machine, cycles by half, so compare only builds from the same run and
never two runs. Fewer instructions alone prove nothing, since code that waits on its own
branches can run fewer and take longer. macOS only.
"""
import argparse, ctypes, json, pathlib, shutil, statistics, struct, subprocess, sys, tempfile, urllib.request
HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import bench, judge


def work(pid):
    """Instructions and cycles so far (`ri_instructions`, `ri_cycles` of RUSAGE_INFO_V4)."""
    b = ctypes.create_string_buffer(1024)
    if ctypes.CDLL(None).proc_pid_rusage(pid, 4, b): raise OSError(f"no usage for {pid}")
    return struct.unpack_from("31Q", b.raw, 16)[29:]


def main():
    a = argparse.ArgumentParser(); a.add_argument("bins", nargs="+"); a.add_argument("--kind", choices=("large", "small"), default="large")
    a.add_argument("--clients", type=int, default=1); a.add_argument("--runs", type=int, default=5); a.add_argument("--n", type=int, default=200); p = a; a = a.parse_args()
    if min(a.clients, a.runs, a.n) < 1: p.error("--clients, --runs and --n have to be at least 1")
    d, nets, ps = pathlib.Path(tempfile.mkdtemp(prefix="score-")), [], []
    load = d / "load"
    subprocess.run(["go", "build", "-o", load, HERE / "load.go"], check=True)
    (d / "body").write_text(json.dumps({**judge.message(), "messages": bench.talk(250)} if a.kind == "large" else judge.message()))
    (d / "headers").write_text(json.dumps(judge.claude_code()))

    def claude_at(world):
        net = subprocess.Popen([load, "serve", world.dir], stdout=subprocess.PIPE, text=True)
        nets.append(net); world.url = f"http://127.0.0.1:{int(net.stdout.readline())}"

    def ask(p, n):
        r = json.loads(subprocess.run([load, "ask", "-url", f"http://127.0.0.1:{p.port}/v1/messages?beta=true", "-body", d / "body", "-headers", d / "headers", "-session", judge.SESSION, "-clients", str(a.clients), "-n", str(n)],
                                      check=True, capture_output=True, text=True).stdout)
        if r["done"] != n: sys.exit(f"{r['failed']} of {n} requests failed: {r['why']}")
        return r
    try:
        for b in a.bins:
            cmd = [str(judge.GO), "-config", "{config}"] if b == "go" else [str(pathlib.Path(b).resolve()), "--config", "{config}"]
            ps.append(judge.Under(cmd, logins=bench.CLAUDE, before=claude_at))
            urllib.request.urlopen(ps[-1].world.url + "/set?events=5&gap=0").read()
        for p in ps: ask(p, 40)
        got = [[] for _ in ps]
        for _ in range(a.runs):
            for p, mine in zip(ps, got):
                pid = p.proc.pid; cpu, (ins, cyc) = bench.usage(pid)[0], work(pid)
                r = ask(p, a.n)
                now, (ins2, cyc2) = bench.usage(pid), work(pid)
                mine.append({"Mcycles": (cyc2 - cyc) / a.n / 1e6, "Minstr": (ins2 - ins) / a.n / 1e6, "CPU ms": (now[0] - cpu) * 1000 / a.n, "first byte ms": r["first50"], "p99 ms": r["first99"], "req/s": r["rate"], "MB": now[1]})
        for b, g in zip(a.bins, got):
            print(f"{pathlib.Path(b).name:16}" + "  ".join(f"{k} {statistics.median(x[k] for x in g):.2f} ({min(x[k] for x in g):.2f} to {max(x[k] for x in g):.2f})" for k in g[0]))
    finally:
        for p in ps: p.stop(); shutil.rmtree(p.dir, ignore_errors=True)
        for n in nets: n.kill()
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__": main()

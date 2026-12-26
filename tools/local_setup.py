#!/usr/bin/env python3
"""Start the README example and ask the OS where the gateway really listens."""
import json, os, pathlib, secrets, socket, subprocess, sys

import owner

EXAMPLE = owner.BIN.parents[1] / "local.example.yaml"


def listeners(pid):
    if sys.platform == "darwin":
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"],
                             capture_output=True, text=True, check=True)
        return [line[1:] for line in out.stdout.splitlines() if line.startswith("n")]
    # /proc/PID/net describes the whole network namespace. Match the socket inodes
    # against this process's open files so another listener can't satisfy the test.
    proc = pathlib.Path("/proc") / str(pid)
    sockets = set()
    for fd in (proc / "fd").iterdir():
        try: sockets.add(os.readlink(fd))
        except FileNotFoundError: pass
    found = []
    for table in ("tcp", "tcp6"):
        path = proc / "net" / table
        if not path.exists(): continue
        for line in path.read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] == "0A" and f"socket:[{fields[9]}]" in sockets:
                addr, port = fields[1].split(":")
                host = socket.inet_ntoa(int(addr, 16).to_bytes(4, sys.byteorder)) if table == "tcp" else "IPv6"
                found.append(f"{host}:{int(port, 16)}")
    return found


def require(ok, reason):
    if not ok: raise SystemExit("FAIL " + reason)


def main():
    example = EXAMPLE.read_text()
    key = secrets.token_hex(24)
    path = "/v8/management/server/server-id"
    for test_gate in (False, True):
        with owner.proxy(start=False) as p:
            text = example.replace("port: 18421", f"port: {p.port}").replace("api-keys: []", "api-keys: " + json.dumps([key]))
            if test_gate:
                # With no management secret all callers get 404, even if allow-remote
                # regresses. Give the gate a secret and simulate a remote caller.
                text = text.replace("management:\n", "management:\n  secret-key: " + secrets.token_hex(24) + "\n")
                text = text.replace("server:\n", "server:\n  trusted-proxies: [127.0.0.1]\n")
            p.config.write_text(text)
            check = p.run("--check")
            require(check.returncode == 0 and f"port {p.port}," in check.stdout and
                    f"accounts in {p.dir}/.blood-proxy/accounts" in check.stdout, "example did not pass --check")
            p.start()
            require(p.proc.poll() is None and listeners(p.proc.pid) == [f"127.0.0.1:{p.port}"],
                    "expected one listener on IPv4 loopback")
            if test_gate:
                status, reason = p.call("GET", path, headers={"X-Forwarded-For": "203.0.113.5"})
                require(status == 403 and b"remote management disabled" in reason, "remote management enabled")
            else:
                require(p.call("GET", path, headers={})[0] == 404, "management API is active")
                require(p.call("GET", "/v1/models", headers={})[0] == 401 and
                        p.call("GET", "/v1/models", headers={"Authorization": "Bearer " + key})[0] == 200,
                        "example client key was not enforced")
    print("ok    local example listens only on 127.0.0.1 and refuses remote management")


if __name__ == "__main__": main()

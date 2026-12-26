#!/usr/bin/env python3
"""Check both gateway logs without Go or the stress suite."""
import base64, json, secrets, urllib.parse

import owner, pretend
import log_privacy

LOGS = """observability:
  logs:
    logging-to-file: true
    error-logs-max-files: 3
"""


def require(ok, reason):
    if not ok: raise SystemExit("FAIL " + reason)


def check_forms(markers):
    # Keep the detector honest even when the gateway has nothing to hide.
    for kind, value in markers.items():
        for form in (value.encode(), json.dumps(value).encode(), urllib.parse.quote(value, safe="").encode(),
                     b"".join(b"%%%02x" % c for c in value.encode()),
                     base64.b64encode(value.encode()), base64.urlsafe_b64encode(b"x " + value.encode()),
                     value[:8].encode(), value[-8:].encode()):
            require(log_privacy.detected(form, markers) == kind, f"{kind} in probe")


def main():
    with pretend.gateway(LOGS) as (p, net, headers, credential):
        text = secrets.token_urlsafe(24) + '/+"\\ ' + secrets.token_urlsafe(24)
        markers = {"client key": headers["authorization"].removeprefix("Bearer "),
                   "provider credential": credential, "request body": text}
        check_forms(markers)
        try:
            p.start()
            for status in (200, 400):
                if status == 400:
                    net.push(pretend.world.CLAUDE, ("status", 400, {"error": {"message": "refused"}}))
                got, _ = p.call("POST", "/v1/messages", pretend.message(text), headers)
                require(got == status, f"expected HTTP {status}")
        finally:
            p.stop()
        work = net.work()
        require(len(work) == 2 and all(r["account"] == "claude-test" and
                json.dumps(text)[1:-1].encode() in r["raw"] for r in work), "provider missed a marker")
        folder = p.dir / "auth/logs"
        main_log = folder / "main.log"
        failures = list(folder.glob("error-*.log"))
        require(main_log.is_file() and len(failures) == 1, "missing main or failure log")
        leak = log_privacy.leak([main_log, *failures], markers)
        if leak: raise SystemExit("FAIL " + leak)
        for path, statuses in ((main_log, (200, 400)), (failures[0], (400,))):
            lines = path.read_bytes().splitlines()
            for status in statuses:
                require(any(f"{status} |".encode() in line and b'POST "/v1/messages"' in line for line in lines),
                        f"missing HTTP {status} in {path.name}")
    print("ok    successful and failed requests keep keys, credentials and bodies out of both logs")


if __name__ == "__main__": main()

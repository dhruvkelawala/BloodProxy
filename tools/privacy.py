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

REQUEST_LOGS = """observability:
  logs:
    logging-to-file: true
    request-log: true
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
        marker = secrets.token_urlsafe(24)
        value = marker + "\xe9"
        headers["x-client-app"] = value
        markers = {"header": marker,"client key": headers["authorization"].removeprefix("Bearer "),
                   "provider credential": credential, "request body": text}
        check_forms(markers)
        try:
            p.start()
            for status in (200, 400):
                if status == 400:
                    net.push(pretend.world.CLAUDE, ("status", 400, {"error": {"message": "refused"}}))
                data = b"\xef\xbb\xbf" + json.dumps(pretend.message(text)).encode()
                got, answer = p.call("POST", "/v1/messages", data, headers)
                require(marker not in str(answer), "header in answer")
                require(got == status, f"expected HTTP {status}")
        finally:
            p.stop()
        work = net.work()
        require(len(work) == 2 and all(r["account"] == "claude-test" and
                ("x-client-app", value) in [(k.lower(), v) for k, v in r["headers"]] and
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
    with pretend.gateway(REQUEST_LOGS) as (p, net, headers, credential):
        text = secrets.token_urlsafe(24) + '/+"\\ ' + secrets.token_urlsafe(24)
        extra_header = secrets.token_urlsafe(20)
        req_headers = {**headers, "x-secret-probe": extra_header}
        markers = {"client key": headers["authorization"].removeprefix("Bearer "),
                   "provider credential": credential, "request body": text, "request header": extra_header}
        check_forms(markers)
        try:
            p.start()
            for status in (200, 400):
                if status == 400:
                    net.push(pretend.world.CLAUDE, ("status", 400, {"error": {"message": "refused"}}))
                got, _ = p.call("POST", "/v1/messages", pretend.message(text), req_headers)
                require(got == status, f"expected HTTP {status}")
        finally:
            p.stop()
        folder = p.dir / "auth/logs"
        main_log = folder / "main.log"
        failures = list(folder.glob("error-*.log"))
        successes = list(folder.glob("v1-messages-*.log"))
        require(main_log.is_file() and len(failures) == 1 and len(successes) == 1,
                f"missing main, failure or success request log: {[f.name for f in folder.iterdir()]}")
        leak = log_privacy.leak([main_log, *failures, *successes], markers)
        if leak: raise SystemExit("FAIL " + leak)
        for path, statuses in ((main_log, (200, 400)), (failures[0], (400,)), (successes[0], (200,))):
            lines = path.read_bytes().splitlines()
            for status in statuses:
                require(any(f"{status} |".encode() in line and b'POST "/v1/messages"' in line for line in lines),
                        f"missing HTTP {status} in {path.name}")
    print("ok    successful and failed requests keep keys, credentials, headers and bodies out of all logs")


if __name__ == "__main__": main()

# How it fits together

The repository holds two programs: the main proxy (`gateway.main`) and the earlier [quota demo](quota-demo.md) (`proxy.main`).

## Main proxy folders

| Folder | Holds |
|---|---|
| `gateway/` | The server: connections, routes, reload, shutdown, logs and the command line |
| `router/` | Which account serves a request: cooldowns, retries, sticky conversations, client profiles |
| `upstream/` | Requests to Claude and Codex, their answers, and translation between the formats |
| `google/` | Gemini requests through Antigravity, and the rule that only Google's models go there |
| `hush/` | Taking credentials out of a provider's errors |
| `accounts/` | Sign-in, token refresh and account files |
| `settings/` | The config file, client keys and profiles |
| `dashboard/` | The management API |
| `pipe/` | HTTP and TLS through libcurl, and telling a dead connection from a provider that thinks |
| `parity/` | The proof against the Go proxy; `parity/setup.sh` prepares it, `parity/judge.py` judges |

[gateway/waits.md](../gateway/waits.md) documents every wake source and timer bound in the gateway.

## Quota demo folders

The separate quota demo lives in `core/`, `live/`, `flight/`, `proxy/`, `cockpit/` and `lab/`. See [docs/quota-demo.md](quota-demo.md) for what each holds.

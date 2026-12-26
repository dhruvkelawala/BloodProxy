<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/header-light.svg">
  <img alt="blood-proxy" src="docs/assets/header-light.svg" width="380">
</picture>

**A local AI proxy in Blood, built as a drop-in replacement for CLIProxyAPI.**

[Get started](#get-started) · [Benchmarks](#benchmarks) · [Setup](docs/setup.md) · [Supervision](docs/supervision.md) · [Differences from Go](docs/differences.md) · [Agent skill](skills/blood-proxy/SKILL.md)

</div>

> [!WARNING]
> **Public beta.** `blood-proxy` is written in pre-alpha [Blood](https://github.com/anomalyco/blood) 0.0.21. Keep [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) installed while you try it. This is an independent project and is not affiliated with the authors of Blood or CLIProxyAPI.

## What it does

- **Drop-in for CLIProxyAPI.** Uses the same config file (v8 or older flat layout), account format, client keys and dashboard. Spreads requests across multiple Claude, Codex, Antigravity and Gemini API key logins.
- **Checked against Go.** `parity/judge.py` runs both proxies through 175 scenes in a pretend internet and compares what clients received, what providers saw and what stayed on disk.
- **Safer token refreshes.** Sends a one-time refresh token once unless nothing left the machine or the provider proves it unused, with one guarded last try when the access token has run out and no successor exists.
- **No client disguise.** Passes each client's own headers through and identifies itself as `blood-proxy` instead of posing as Claude Code, `codex-tui` or Google's desktop app.
- **Zero-downtime updates and fast crash recovery.** With `--keep`, a small keeper process holds the listening port. After a crash the proxy is back in about a tenth of a second, and `SIGHUP` starts a new version beside the old one while active streams finish.
- **Lower CPU and memory use.** Compiles to a native binary with no garbage collector.

## Benchmarks

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/bench/bench-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/bench/bench-light.svg">
  <img alt="blood-proxy vs CLIProxyAPI benchmarks" src="docs/bench/bench-light.svg" width="840">
</picture>

Raw numbers, machine specs and commands are in [docs/bench/results.json](docs/bench/results.json), and [docs/bench/draw.py](docs/bench/draw.py) draws both charts from that file. Each measurement is the middle one of three runs of `parity/bench/bench.py`, with both proxies in front of the same pretend Claude on the same machine. In real use each proxy had traffic of its own, so those numbers stand apart.

## Get started

<!-- downloads -->

### Build from source

You need [Blood](https://github.com/anomalyco/blood) 0.0.21 plus a C compiler and the headers of libcurl and zlib (Xcode Command Line Tools on macOS; `clang`, `libcurl4-openssl-dev` and `zlib1g-dev` on Ubuntu or Debian). On macOS, `brew install curl` is also recommended because it halves large-request CPU cost and brings libcurl 8.10+ for faster dead-connection checks.

Install Blood 0.0.21 if you do not already have it:

```sh
curl -fsSLO https://raw.githubusercontent.com/anomalyco/blood/HEAD/tools/install/install.sh
sh install.sh --version 0.0.21
export PATH="$HOME/.blood/bin:$PATH"
blood --version
```

Get the source, build the proxy, create a loopback-only config with a random client key and an account folder of its own, and check it:

```sh
git clone https://github.com/dhruvkelawala/blood-proxy && cd blood-proxy
umask 077
export MANAGEMENT_PASSWORD=
mkdir -p "$HOME/.blood-proxy/accounts"
config="$HOME/.blood-proxy/config.yaml"
if [ ! -e "$config" ]; then
  python3 -c '
import pathlib, secrets, sys
text = pathlib.Path("local.example.yaml").read_text()
text = text.replace("api-keys: []", f"api-keys: [\"{secrets.token_hex(24)}\"]", 1)
pathlib.Path(sys.argv[1]).write_text(text)
' "$config"
  chmod 600 "$config"
fi
blood pkg fetch
rm -f build/blood-cliproxy
blood build gateway.main -o build/blood-cliproxy
build/blood-cliproxy --config "$config" --check
```

Sign in to at least one provider (always in its own account folder, never CLIProxyAPI's) and start the proxy:

```sh
build/blood-cliproxy login claude --config "$config"   # or codex, or antigravity
build/blood-cliproxy status --config "$config"
build/blood-cliproxy --config "$config"
```

In a second terminal, confirm that it listens only on `127.0.0.1:18421`, or the port you chose (`lsof -nP -iTCP:18421 -sTCP:LISTEN` on macOS, `ss -ltn 'sport = :18421'` on Linux) and answers `curl -fsS http://127.0.0.1:18421/healthz`.

### Or ask your coding agent

Paste this into Claude Code, Codex or another coding agent:

```text
Set up blood-proxy from https://github.com/dhruvkelawala/blood-proxy for me. Clone it, then read and follow skills/blood-proxy/SKILL.md.
```

See [docs/setup.md](docs/setup.md) for model catalogues, `.env` rules, remote browser login and Homebrew libcurl, and [docs/supervision.md](docs/supervision.md) for `launchd`, `systemd`, `--keep` and zero-downtime updates.

## Use with Claude Code and Codex

Use the client key from `access.api-keys` in `$HOME/.blood-proxy/config.yaml` and the port you chose (default `18421`).

**Claude Code** (in your shell or in `~/.claude/settings.json` under `"env"`):

```sh
export ANTHROPIC_BASE_URL="http://127.0.0.1:18421"   # no /v1 suffix
export ANTHROPIC_AUTH_TOKEN="<your-client-key>"
```

**Codex** (in `~/.codex/config.toml`, with `export BLOOD_PROXY_KEY="<your-client-key>"` in your shell):

```toml
model_provider = "blood"

[model_providers.blood]
name = "blood-proxy"
base_url = "http://127.0.0.1:18421/v1"
env_key = "BLOOD_PROXY_KEY"
wire_api = "responses"
```

**Moving over from CLIProxyAPI:** Give `blood-proxy` its own `oauth.auth-dir` and verify the folders are separate before signing in (refresh tokens work once, so sharing a folder or copying login files can sign the other proxy out; see [docs/setup.md](docs/setup.md#keep-the-accounts-separate)). Existing CLIProxyAPI configs (v8 or older flat layout) work once `oauth.auth-dir` is separate and `access.api-keys` is non-empty.

**Going back:** Start CLIProxyAPI with its own config and restore its address and client key in Claude Code and Codex. Leave both account folders untouched.

## What's missing and where it differs from Go

- **Not built yet:** Plugins, images, audio, video, live sessions, Responses over WebSocket, and providers outside Claude, Codex, Antigravity and Gemini API keys. Gemini API key models are served only at `/v1beta`.
- **No client disguise:** Claude and ChatGPT accept it, but Google refuses new Antigravity personal-plan sign-ins (`UNSUPPORTED_CLIENT`). Use a Gemini API key or keep Gemini OAuth on CLIProxyAPI.
- **Process and scale limits:** A crash ends the whole process (run with `--keep`), about 230 requests can run at once (more queue), JSON deeper than 500 levels returns 400, and only HTTP/2 provider connections are pooled.
- **Deliberate differences from Go:** Refuses to start with empty `api-keys`, protects one-time refresh tokens on ambiguous errors, recovers faster after waking offline, redacts keys and bodies from request logs and usage records, adds `Cache-Control: no-store` to sensitive management responses, and does not count missing dashboard keys toward lockout.

Read the complete lists in [docs/differences.md](docs/differences.md).

## More docs

- [Setup and configuration](docs/setup.md)
- [Supervision and zero-downtime updates](docs/supervision.md)
- [Differences from CLIProxyAPI](docs/differences.md)
- [How it fits together](docs/architecture.md)
- [Checks and parity tests](docs/checks.md)
- [The quota demo](docs/quota-demo.md) (earlier standalone prototype)

## Licence

[MIT](LICENSE). Parts come from other projects, which [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) names.

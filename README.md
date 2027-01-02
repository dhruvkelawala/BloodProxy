<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/header-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/header-light.svg">
  <img alt="BloodProxy" src="docs/assets/header-light.svg" width="380">
</picture>

**A local AI proxy in Blood, built as a drop-in replacement for CLIProxyAPI.**

[Get started](#get-started) · [Benchmarks](#benchmarks) · [Setup](docs/setup.md) · [Supervision](docs/supervision.md) · [Differences from Go](docs/differences.md) · [Agent skill](skills/blood-proxy/SKILL.md)

</div>

> [!WARNING]
> **Public beta.** BloodProxy is written in pre-alpha [Blood](https://github.com/anomalyco/blood) 0.0.21. Keep [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) installed while you try it. This is an independent project and is not affiliated with the authors of Blood or CLIProxyAPI.

## What it does

- **Drop-in for CLIProxyAPI.** Uses the same config file (v8 or older flat layout), account format, client keys and dashboard. Spreads requests across multiple Claude, Codex, Antigravity and Gemini API key logins.
- **Checked against Go.** `parity/judge.py` runs both proxies through 190 scenes in a pretend internet and compares what clients received, what providers saw and what stayed on disk.
- **Safer token refreshes.** Sends a one-time refresh token once unless nothing left the machine or the provider proves it unused, with one guarded last try when the access token has run out and no successor exists.
- **Claude Code and Antigravity compatibility, no Codex disguise.** Claude OAuth logins match CLIProxyAPI's Claude Code wire format so third-party clients work alongside Claude Code. Antigravity logins go out as from Google's desktop app, as in CLIProxyAPI. Codex, API-key logins and other TLS fingerprints are not disguised: they pass each client's own headers through and identify themselves as `blood-proxy`.
- **Zero-downtime updates and fast crash recovery.** With `--keep`, a small keeper process holds the listening port. After a crash the proxy is back in about a tenth of a second, and `SIGHUP` starts a new version beside the old one while active streams finish.
- **Lower CPU and memory use.** Compiles to a native binary with no garbage collector.

## Benchmarks

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/bench/bench-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/bench/bench-light.svg">
  <img alt="BloodProxy vs CLIProxyAPI benchmarks" src="docs/bench/bench-light.svg" width="840">
</picture>

Raw numbers, machine specs and commands are in [docs/bench/results.json](docs/bench/results.json), and [docs/bench/draw.py](docs/bench/draw.py) draws both charts from that file. Each measurement is the middle one of three runs of `parity/bench/bench.py`, with both proxies in front of the same pretend Claude on the same machine. In real use each proxy had traffic of its own, so those numbers stand apart.

## Get started

### 1. Download it

For a Mac with Apple Silicon and macOS 15 or newer, or Linux on x86-64 (Intel Haswell, AMD Zen or newer) and arm64: Ubuntu 24.04, Debian 12, Fedora 43 or newer, with libcurl installed.

```sh
v=v0.1.0-beta.1
case "$(uname -sm)" in
  "Darwin arm64") n=BloodProxy-macos-arm64 ;;
  "Linux x86_64") n=BloodProxy-linux-x86_64 ;;
  "Linux aarch64") n=BloodProxy-linux-arm64 ;;
  *) n=; echo "No download for this machine. Build it instead." ;;
esac
curl -fsSLO "https://github.com/dhruvkelawala/BloodProxy/releases/download/$v/$n.tar.gz"
curl -fsSLO "https://github.com/dhruvkelawala/BloodProxy/releases/download/$v/SHA256SUMS"
grep " $n.tar.gz\$" SHA256SUMS | if command -v shasum >/dev/null; then shasum -a 256 -c; else sha256sum -c; fi
tar -xzf "$n.tar.gz" && cd "$n"
bin=./blood-cliproxy
```

Go on only if the checksum says `OK`. On a Mac, `brew install curl` is worth it: it halves what a large request costs, and a dead connection is noticed in seconds.

<details>
<summary>Or build it from source</summary>

You need [Blood](https://github.com/anomalyco/blood) 0.0.21, a C compiler and the headers of libcurl and zlib (Xcode Command Line Tools on macOS; `clang`, `libcurl4-openssl-dev` and `zlib1g-dev` on Ubuntu or Debian).

```sh
curl -fsSLO https://raw.githubusercontent.com/anomalyco/blood/HEAD/tools/install/install.sh
sh install.sh --version 0.0.21
export PATH="$HOME/.blood/bin:$PATH"
git clone https://github.com/dhruvkelawala/BloodProxy && cd BloodProxy
blood pkg fetch
blood build gateway.main -o build/blood-cliproxy
bin=build/blood-cliproxy
```

</details>

### 2. Set it up

This makes a config that only this machine can reach, with a random client key and an account folder of its own, and checks it. A config that's there already stays as it is.

```sh
umask 077
export MANAGEMENT_PASSWORD=
mkdir -p "$HOME/.blood-proxy/accounts"
config="$HOME/.blood-proxy/config.yaml"
[ -e "$config" ] || sed "s/api-keys: \[\]/api-keys: [$(openssl rand -hex 24)]/" local.example.yaml > "$config"
"$bin" --config "$config" --check
```

### 3. Sign in and start

Sign in to at least one provider. The accounts go into the folder that the check has just named, which must never be CLIProxyAPI's.

```sh
"$bin" login claude --config "$config"   # or codex, or antigravity
"$bin" status --config "$config"
"$bin" --config "$config"
```

In a second terminal, confirm that it listens only on `127.0.0.1:18421`, or the port you chose (`lsof -nP -iTCP:18421 -sTCP:LISTEN` on macOS, `ss -ltn 'sport = :18421'` on Linux) and answers `curl -fsS http://127.0.0.1:18421/healthz`.

### Or ask your coding agent

Paste this into Claude Code, Codex or another coding agent:

```text
Set up BloodProxy from https://github.com/dhruvkelawala/BloodProxy for me. Clone it, then read and follow skills/blood-proxy/SKILL.md.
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
name = "BloodProxy"
base_url = "http://127.0.0.1:18421/v1"
env_key = "BLOOD_PROXY_KEY"
wire_api = "responses"
```

**Moving over from CLIProxyAPI:** Give BloodProxy its own `oauth.auth-dir` and verify the folders are separate before signing in (refresh tokens work once, so sharing a folder or copying login files can sign the other proxy out; see [docs/setup.md](docs/setup.md#keep-the-accounts-separate)). Existing CLIProxyAPI configs (v8 or older flat layout) work once `oauth.auth-dir` is separate and `access.api-keys` is non-empty.

**Going back:** Start CLIProxyAPI with its own config and restore its address and client key in Claude Code and Codex. Leave both account folders untouched.

## What's missing and where it differs from Go

- **Not built yet:** Plugins, images, audio, video, live sessions, Responses over WebSocket, and providers outside Claude, Codex, Antigravity and Gemini API keys. Gemini API key models are served only at `/v1beta`.
- **Antigravity can cost you the login:** [Google's terms](https://antigravity.google/terms) forbid Antigravity logins in third-party software, and accounts have been suspended for it, with CLIProxyAPI too. Passing for the desktop app doesn't protect you from that. A Gemini API key carries no such risk. When Google answers an agent's prompt with a 429 although there is quota left, CLIProxyAPI's `sensitive-words`, `sensitive-words-replace` and `sensitive-patterns-replace` under `oauth.providers.antigravity` reword the system prompt here too.
- **Gemini and Claude Code or Codex:** Antigravity's Gemini models are served at `/v1beta` and `/v1/chat/completions` only, and Antigravity's Claude models not at all.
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

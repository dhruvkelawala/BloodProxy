---
name: blood-proxy
description: Install, check, run, supervise, update or troubleshoot BloodProxy on macOS or Linux. Use when setting up BloodProxy from scratch, migrating from CLIProxyAPI, rolling back, configuring launchd or systemd with --keep, applying a zero-downtime update, or diagnosing listener, config or account problems.
---

# BloodProxy

Local drop-in replacement for CLIProxyAPI written in Blood 0.0.21 (beta). Read [docs/setup.md](../../docs/setup.md) for config and migration details, [docs/supervision.md](../../docs/supervision.md) for service templates, and [docs/differences.md](../../docs/differences.md) for known gaps.

## Rules

Follow every rule below before running any command:

1. **Keep account folders separate.** Create a dedicated `oauth.auth-dir` for BloodProxy (default `~/.blood-proxy/accounts`). Never point it at CLIProxyAPI's folder and never copy login files between proxies. Refresh tokens work once, so two proxies sharing a login sign each other out.
2. **Keep secrets out of output.** Never print client keys, management passwords, refresh tokens, access tokens, `.env` values, or account JSON files to stdout, logs, or chat. Generate keys directly into the config file under `umask 077`.
3. **Leave browser sign-in to the user.** Print the `login` command for the user to run in their own terminal, or start it and hand the sign-in URL to the user. Never automate browser OAuth login or read existing login directories (`~/.cli-proxy-api`, `~/.claude*`, `~/.codex*`).
4. **Bind only to `127.0.0.1` on a free port.** Confirm the port is unused before starting, and confirm the live listener is only `127.0.0.1:<port>` after starting. Keep `MANAGEMENT_PASSWORD` empty and `management.allow-remote: false`.
5. **Ask before touching a running proxy.** Never stop, restart, edit the config of, or replace a running BloodProxy or CLIProxyAPI instance without explicit user confirmation.
6. **Update through the keeper (`--keep` + `SIGHUP`).** Replace the binary atomically (`cp ... .new && mv`) and send `SIGHUP` so active streams finish cleanly. Never restart a live proxy in a way that cuts open answers off unless the user asks for a hard restart.

## 1. Install and build

Prerequisites:
- **macOS (Apple Silicon):** Xcode Command Line Tools (`xcode-select --install`). Optional but strongly recommended: `brew install curl` (halves large-request CPU cost and brings libcurl 8.10+ for faster dead-connection detection).
- **Linux (x86_64 or arm64):** `clang`, `libcurl4-openssl-dev`, `zlib1g-dev`, `openssl`, `curl`, `git`.

The README's "Download it" has ready-made binaries, which save the compiler. To use one, clone the repository for its docs, put the binary at `build/blood-cliproxy` in it once its checksum is `OK`, and go on with step 2. Otherwise build it:

Install Blood 0.0.21 if `blood --version` is missing or not `0.0.21`:

```sh
curl -fsSLO https://raw.githubusercontent.com/anomalyco/blood/HEAD/tools/install/install.sh
sh install.sh --version 0.0.21
export PATH="$HOME/.blood/bin:$PATH"
blood --version
```

Get the source if you don't have it, and build the proxy in the repository's root:

```sh
[ -f local.example.yaml ] || { git clone https://github.com/dhruvkelawala/BloodProxy && cd BloodProxy; }
blood pkg fetch
rm -f build/blood-cliproxy
blood build gateway.main -o build/blood-cliproxy
build/blood-cliproxy --version
```

Done when `build/blood-cliproxy --version` prints `blood-cliproxy 0.1.0`.

## 2. Configure safely

Pick a free loopback port (default `18421`) and check that nothing listens on it:

```sh
port=18421
python3 -c '
import socket, sys
p = int(sys.argv[1])
with socket.socket() as s:
    s.bind(("127.0.0.1", p))
print(f"127.0.0.1:{p} is free")
' "$port"
```

Create a private config and dedicated account folder without printing the generated key:

```sh
umask 077
export MANAGEMENT_PASSWORD=
mkdir -p "$HOME/.blood-proxy/accounts"
config="$HOME/.blood-proxy/config.yaml"
if [ ! -e "$config" ]; then
  python3 -c '
import pathlib, secrets, sys
dst = pathlib.Path(sys.argv[1])
port = int(sys.argv[2])
text = pathlib.Path("local.example.yaml").read_text()
text = text.replace("port: 18421", f"port: {port}", 1)
text = text.replace("api-keys: []", f"api-keys: [\"{secrets.token_hex(24)}\"]", 1)
dst.write_text(text)
' "$config" "$port"
  chmod 600 "$config"
fi
build/blood-cliproxy --config "$config" --check
```

If CLIProxyAPI is also installed, make sure before any sign-in that the two use different account folders. Ask BloodProxy which one it uses and don't assume it: a config that was there before may name CLIProxyAPI's, and one without an `oauth.auth-dir` means `~/.cli-proxy-api`, which is CLIProxyAPI's own.

```sh
theirs="$HOME/.cli-proxy-api"   # CLIProxyAPI's `auth-dir`, from its config if it names another
said=$(build/blood-cliproxy --config "$config" --check | sed -n 's/.* is fine: port [0-9]*, accounts in //p')
if [ -z "$said" ] || [ ! -d "$said" ] || [ ! -d "$theirs" ]; then
  echo "STOP: the config isn't fine, or one of the folders isn't there. Make BloodProxy's with mkdir -p."
elif [ "$said" -ef "$theirs" ]; then
  echo "STOP: both proxies would use the same accounts. Give BloodProxy an oauth.auth-dir of its own."
else
  echo "Separate folders: BloodProxy uses $said"
fi
```

Done when `--check` exits 0 with `port <port>, accounts in <dir>` and account separation prints `Separate folders` (when CLIProxyAPI is present).

## 3. Sign in and start

Hand sign-in to the user in their own terminal:

```sh
config="$HOME/.blood-proxy/config.yaml"
build/blood-cliproxy login claude --config "$config"        # or codex, or antigravity
build/blood-cliproxy status --config "$config"
```

For headless or remote machines, add `--no-browser` and let the user paste the final callback URL where `login` waits.

Start the proxy in the foreground to verify:

```sh
export MANAGEMENT_PASSWORD=
build/blood-cliproxy --config "$HOME/.blood-proxy/config.yaml"
```

In a second terminal, confirm that it listens only on `127.0.0.1` and answers, on the port that its own config names:

```sh
config="$HOME/.blood-proxy/config.yaml"
port=$(build/blood-cliproxy --config "$config" --check | sed -n 's/.* is fine: port \([0-9]*\),.*/\1/p')
if [ "$(uname)" = Darwin ]; then lsof -nP -iTCP:"$port" -sTCP:LISTEN; else ss -ltnp "sport = :$port"; fi
curl -fsS "http://127.0.0.1:$port/healthz"
```

The listener's process has to be the `blood-cliproxy` that was just started. Another proxy on that port would answer as well.

Stop immediately if the listener shows `0.0.0.0`, `*`, `::`, or any non-loopback address.

## 4. Supervise and update without cutting streams

For daily use, install the binary to a stable path (for example `$HOME/.blood-proxy/blood-cliproxy`) and run it with `--keep` under launchd (macOS) or systemd (Linux). Full unit templates and cleanup commands are in [docs/supervision.md](../../docs/supervision.md).

After rebuilding, update a running supervised proxy without dropping open streams:

```sh
bin="$HOME/.blood-proxy/blood-cliproxy"
cp build/blood-cliproxy "$bin.new" && mv "$bin.new" "$bin"
```

Then ask the keeper to hand over:

- macOS: `launchctl kill HUP "gui/$(id -u)/local.blood-proxy"`
- Linux: `systemctl --user reload blood-proxy`

The new binary starts beside the old one, takes over once ready, and lets the old one drain every open response. If the new binary or config fails validation, the old one keeps serving. Check the proxy log to confirm handover succeeded.

## 5. Point clients and roll back

Give clients the local URL, with the port from above in place of `PORT`, and the key stored in `access.api-keys` (have the user read it from `$HOME/.blood-proxy/config.yaml` directly; do not print it in chat):

- **Claude Code:** set `ANTHROPIC_BASE_URL=http://127.0.0.1:PORT` (no `/v1` suffix) and `ANTHROPIC_AUTH_TOKEN` (or `ANTHROPIC_API_KEY`) to the client key.
- **Codex:** in `~/.codex/config.toml`, define a `model_providers.<name>` entry with `base_url = "http://127.0.0.1:PORT/v1"`, `wire_api = "responses"`, and `env_key` naming the shell variable holding the client key.

To roll back to CLIProxyAPI, start CLIProxyAPI with its own config and restore its URL and key in the clients. Leave both account folders untouched.

## 6. Troubleshoot

- **`cannot read safe package tree` on `blood build`:** Blood pruned `~/.cache/blood`. Run `blood pkg fetch` and rebuild.
- **`access.api-keys` refused on startup or `--check`:** BloodProxy refuses to start with empty, missing, or template keys. Add a random key in `access.api-keys`.
- **Port already taken:** Check what owns the port (`lsof` on macOS, `ss` on Linux). Ask the user before stopping any existing proxy, or pick another free port.
- **Remote management unexpectedly enabled:** Check whether `MANAGEMENT_PASSWORD` is set without printing it (`[ -n "${MANAGEMENT_PASSWORD:-}" ] && echo set || echo empty`) and check for a `.env` file in the working directory. Export `MANAGEMENT_PASSWORD=` (empty) to block `.env` overrides.
- **`UNSUPPORTED_CLIENT` on Antigravity login:** Google won't give this account the personal plan, although BloodProxy signs in as Google's desktop app does. Use a Gemini API key (`/v1beta`). Tell the owner before any Antigravity login that Google's terms forbid it in third-party software and that accounts have been suspended for it.
- **Slow large requests or slow dead-connection detection on macOS:** Install Homebrew curl (`brew install curl`) and reload or restart the proxy so it picks up Homebrew's libcurl 8.10+. Check the first startup log line to see which libcurl was loaded.
- **systemd stopped restarting after crashes:** Fix the config, verify with `--check`, then run `systemctl --user reset-failed blood-proxy` and `systemctl --user start blood-proxy`.
- **Verify crash recovery end-to-end:** Run `python3 tools/recovery.py` after building (uses a disposable port, temp folder, and pretend provider).

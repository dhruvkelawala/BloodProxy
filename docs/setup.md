# Setup and configuration

This guide covers building `blood-proxy`, configuring it safely on one machine, keeping accounts separate from CLIProxyAPI, model catalogues, and migrating an existing CLIProxyAPI config or `.env` file.

## Build and check the config

For one machine, copy [local.example.yaml](../local.example.yaml) to a new file. Pick a free port and put your own random client key inside the empty brackets under `access.api-keys`. Give that key to your clients.

Keep `MANAGEMENT_PASSWORD` empty in the shell and the supervisor, and out of any `.env` file in the folder the proxy starts in. Setting it also allows remote management, even with `management.allow-remote: false`.

```sh
umask 077
export MANAGEMENT_PASSWORD=   # empty, so that one in a .env file here doesn't count either
mkdir -p "$HOME/.blood-proxy"
config="$HOME/.blood-proxy/config.yaml"
cp -n local.example.yaml "$config"   # leaves an existing config alone
# Edit the copy before continuing: set a free port and add a random key to access.api-keys.
blood build gateway.main -o build/blood-cliproxy
build/blood-cliproxy --config "$config" --check
```

Building requires [Blood](https://github.com/anomalyco/blood) 0.0.21 plus a C toolchain and libcurl development files (Xcode Command Line Tools on macOS; `clang`, `libcurl4-openssl-dev` and `zlib1g-dev` on Ubuntu or Debian).

## Keep the accounts separate

`local.example.yaml` sets `oauth.auth-dir` to `~/.blood-proxy/accounts`. Create a new folder for it:

```sh
mkdir -p "$HOME/.blood-proxy/accounts"
```

If you also use CLIProxyAPI, compare the two account folders before the first login. blood-proxy says itself which one it uses: without an `oauth.auth-dir` in the config that's `~/.cli-proxy-api`, CLIProxyAPI's own. Refresh tokens work once, so sharing a folder or copying a login can sign the other proxy out.

```sh
theirs="$HOME/.cli-proxy-api"   # CLIProxyAPI's `auth-dir`, from its config if it names another
said=$(build/blood-cliproxy --config "$config" --check | sed -n 's/.* is fine: port [0-9]*, accounts in //p')
if [ -z "$said" ] || [ ! -d "$said" ] || [ ! -d "$theirs" ]; then
  echo "STOP: the config isn't fine, or one of the folders isn't there. Make blood-proxy's with mkdir -p."
elif [ "$said" -ef "$theirs" ]; then
  echo "STOP: both proxies would use the same accounts. Give blood-proxy an oauth.auth-dir of its own."
else
  echo "Separate folders: blood-proxy uses $said"
fi
```

`-ef` compares the directories themselves through symlinks without opening account files. Continue only after `Separate folders`, and never otherwise. Sign in to each proxy separately.

```sh
build/blood-cliproxy login claude --config "$config"   # or codex, or antigravity
build/blood-cliproxy status --config "$config"
build/blood-cliproxy --config "$config"
```

If the browser is on another machine, sign in there (or run `login` with `--no-browser`), copy the address of the page that does not load at the end, and paste it where `login` waits.

## Check the listener

In another terminal, verify where the proxy listens. Substitute your port if you changed it from `18421`.

- macOS: `lsof -nP -iTCP:18421 -sTCP:LISTEN`
- Linux: `ss -ltn 'sport = :18421'`

Expect only `127.0.0.1:18421`. Stop if you see a wildcard or another address. Restart after changing the host or port.

## macOS: Homebrew libcurl

On a Mac, `brew install curl` halves what a large request costs: Homebrew's libcurl uses the processor's encryption instructions and the Mac's own does not. It also brings libcurl 8.10 or newer, which detects dead upstream connections within seconds instead of up to a minute.

The proxy finds Homebrew's libcurl by itself when it starts, says in its first log line which one it uses, and falls back on the Mac's. After a `brew upgrade` of curl, restart the proxy. Setting `BLOOD_PROXY_CURL=` (empty) forces the Mac's own libcurl.

## Stopping, live reloads and logs

Ctrl-C stops the proxy once open streams have finished, for as long as `server.shutdown-timeout` allows. A second Ctrl-C stops it at once.

The proxy picks up changes to the config file and the account folder by itself. That includes when `oauth.auth-dir` names another folder: a token that is being renewed is still saved in the folder it came from, and what is known of open conversations goes along. If the new folder cannot be read or made, the accounts in the old one stay, and the log says so.

Setting `observability.logs.error-logs-max-files: 0` keeps every failed request's summary without deleting older ones by count, so the log folder grows without a limit unless `observability.logs.logs-max-total-size-mb` is set with file logging on.

## Switching clients and rolling back

To switch from CLIProxyAPI, point your clients at the new address and use the new client key. To roll back, start the previous proxy with its own config and restore its address and key in the clients. Leave both account folders untouched.

## Model catalogues

The proxy starts with bundled definitions. In the background it checks for new models and Codex client templates at startup and every three hours. Each list has its own fallback mirror. A failed read keeps the last good version. The dashboard refresh button retries both sources immediately and reports a failure if either fails.

To supply your own lists, set `models.catalog` for model definitions and `models.codex-catalog` for Codex client templates. Each accepts an absolute path or an HTTP(S) URL. Run with `--local-model` to skip the default downloads. Explicit sources still apply, so for a fully local setup use file paths:

```yaml
models:
  catalog: /absolute/path/to/models.json
```

The proxy watches local files for changes. A valid file replaces its whole list. For example, a file containing only `claude` removes the GPT plan definitions. Codex templates describe models a plan already offers. They cannot add a model to a plan.

## Bringing a config or `.env` from CLIProxyAPI

First give this proxy an account folder of its own: the `auth-dir` of a config that CLIProxyAPI uses is CLIProxyAPI's folder, and a shared one signs both out (see [Keep the accounts separate](#keep-the-accounts-separate)).

A config in CLIProxyAPI's older flat layout (before `config-version: 8`) works as-is, and so does a mix of flat and v8 settings (where v8 wins). At startup the proxy keeps a flat file in place, adding `server.server-id` and hashing a plain management secret if the file is writable, while leaving comments and unknown settings alone. A read-only file is left untouched and the proxy still starts. Saving a change from the dashboard rewrites the file in the v8 layout, keeping comments and commenting out unknown settings, with no backup copy. Settings this proxy does not use are named in the startup warnings and in `--check`, and an empty or missing `api-keys` list is still refused.

If a `.env` file sits in the working directory where the proxy starts, it is read once at startup (without ever being written) for `MANAGEMENT_PASSWORD`, `MANAGEMENT_STATIC_PATH`, `WRITABLE_PATH`, `writable_path`, `SSL_CERT_FILE` and `HOME`, using the same syntax as Go's `godotenv`. Process environment variables always win over `.env`, even when set to an empty string. Setting `MANAGEMENT_PASSWORD` in either the environment or `.env` also allows remote management, even with `allow-remote: false`. Values from `.env` never appear in logs, errors or the dashboard. A missing `.env` is quiet; an unreadable or malformed one logs a warning without its contents and does not stop startup.

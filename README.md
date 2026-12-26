# blood-proxy

A local AI proxy in [Blood](https://github.com/anomalyco/blood) 0.0.21, built to replace [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) without changing anything around it: the same config file, account files, client keys and dashboard. It spreads requests over several Claude, Codex and Antigravity logins.

**Status: on trial.** It matches the Go proxy in every scene of `parity/judge.py`. Since 26 December 2026 it also answers the real Claude Code and Codex on a real Claude and a real ChatGPT account. Blood is pre-alpha, so keep the Go proxy installed.

## Run it

For one machine, copy [local.example.yaml](local.example.yaml) to a new file. Pick a free port and put your own random client key inside the empty brackets under `access.api-keys`. Give that key to your clients. Keep `MANAGEMENT_PASSWORD` empty in the shell and the supervisor, and out of a `.env` file in the folder the proxy starts in. Setting it also allows remote management, even with `management.allow-remote: false`.

```sh
umask 077
export MANAGEMENT_PASSWORD=   # empty, so that one in a .env file here doesn't count either
mkdir -p "$HOME/.blood-proxy"
config="$HOME/.blood-proxy/config.yaml"
cp -n local.example.yaml "$config"   # leaves an existing config alone
# Edit the copy before continuing.
blood build gateway.main -o build/blood-cliproxy
build/blood-cliproxy --config "$config" --check
```

### Model catalogues

The proxy starts with bundled definitions. In the background it checks for new models and Codex client templates at startup and every three hours. Each list has its own fallback mirror. A failed read keeps the last good version. The dashboard refresh button retries both sources immediately and reports a failure if either fails.

To supply your own lists, set `models.catalog` for model definitions and `models.codex-catalog` for Codex client templates. Each accepts an absolute path or an HTTP(S) URL. Run with `--local-model` to skip the default downloads. Explicit sources still apply, so for a fully local setup use file paths.

```yaml
models:
  catalog: /absolute/path/to/models.json
```

The proxy watches local files for changes. A valid file replaces its whole list. For example, a file containing only `claude` removes the GPT plan definitions. Codex templates describe models a plan already offers. They cannot add a model to a plan.

### Keep the accounts separate

The example sets `oauth.auth-dir` to `~/.blood-proxy/accounts`. Create a new folder with `mkdir -p "$HOME/.blood-proxy/accounts"`.

If you also use CLIProxyAPI, compare both configs' account paths before the first login. Substitute the actual paths below. Refresh tokens work once, so sharing a folder or copying a login can sign the other proxy out.

```sh
previous="$HOME/.go-proxy/accounts"
blood="$HOME/.blood-proxy/accounts"
if [ ! -d "$previous" ] || [ ! -d "$blood" ]; then
  echo "STOP: missing folder or broken link. Check both paths."
elif [ "$previous" -ef "$blood" ]; then
  echo "STOP: both paths lead to the same folder."
else
  echo "Separate folders"
fi
```

`-ef` compares the directories themselves through symlinks without opening account files. Continue only after “Separate folders”. Sign in to each proxy separately.

```sh
build/blood-cliproxy login claude --config "$config"   # or codex, or antigravity
build/blood-cliproxy status --config "$config"
build/blood-cliproxy --config "$config"
```

In another terminal use `lsof -nP -iTCP:18421 -sTCP:LISTEN` on macOS or `ss -ltn 'sport = :18421'` on Linux. Substitute your port. Expect only `127.0.0.1:18421`. Stop if you see a wildcard or another address. Restart after changing the host or port.

If the browser is on another machine, sign in there, copy the address of the page that doesn't load at the end, and paste it where `login` waits.

On a Mac, `brew install curl` halves what a large request costs: Homebrew's libcurl uses the processor's encryption instructions and the Mac's own doesn't. The proxy finds it by itself when it starts, says in its first log line which one it uses, and falls back on the Mac's. After a `brew upgrade` of curl, restart it. `BLOOD_PROXY_CURL=` (empty) forces the Mac's own.

Ctrl-C stops it once open streams have finished, for as long as `server.shutdown-timeout` allows; a second Ctrl-C stops it at once. It picks up changes to the config and the account folder by itself, and so it does when `oauth.auth-dir` names another folder: a token that's being renewed is still saved in the folder it came from, and what's known of open conversations goes along. If the new one can't be read or made, the accounts in the old one stay, and the log says so.

Setting `observability.logs.error-logs-max-files: 0` keeps every failed request's summary without deleting older ones by count, so the log folder grows without a limit unless `observability.logs.logs-max-total-size-mb` is set with file logging on.

To switch, point clients at the new address and use its key. To roll back, start the previous proxy with its own config and restore its address and key in the clients. Leave both account folders untouched.

### Bringing a config or `.env` from CLIProxyAPI

First give this proxy an account folder of its own: the `auth-dir` of a config that CLIProxyAPI uses is CLIProxyAPI's folder, and a shared one signs both out (see above).

A config in CLIProxyAPI's older flat layout (before `config-version: 8`) works as-is, and so does a mix of flat and v8 settings (where v8 wins). At startup the proxy keeps a flat file in place, adding `server.server-id` and hashing a plain management secret if the file is writable, while leaving comments and unknown settings alone. A read-only file is left untouched and the proxy still starts. Saving a change from the dashboard rewrites the file in the v8 layout, keeping comments and commenting out unknown settings, with no backup copy. Settings this proxy doesn't use are named in the startup warnings and in `--check`, and an empty or missing `api-keys` list is still refused.

If a `.env` file sits in the working directory where the proxy starts, it is read once at startup (without ever being written) for `MANAGEMENT_PASSWORD`, `MANAGEMENT_STATIC_PATH`, `WRITABLE_PATH`, `writable_path`, `SSL_CERT_FILE` and `HOME`, using the same syntax as Go's `godotenv`. Process environment variables always win over `.env`, even when set to an empty string. Setting `MANAGEMENT_PASSWORD` in either the environment or `.env` also allows remote management, even with `allow-remote: false`. Values from `.env` never appear in logs, errors or the dashboard; a missing `.env` is quiet and an unreadable or malformed one logs a warning without its contents and does not stop startup.

## Start again after a crash

Stop the foreground copy first. Create the supervisor’s folder if needed. Replace the paths that begin with `/absolute` with your own. Both user services start at login. After a reboot, sign in and check the listener again. For Linux before login, enable lingering with `loginctl enable-linger "$USER"`.

On macOS save this as `~/Library/LaunchAgents/local.blood-proxy.plist`.

```xml
<plist version="1.0"><dict>
  <key>Label</key><string>local.blood-proxy</string>
  <key>ProgramArguments</key><array>
    <string>/absolute/proxy</string><string>--keep</string>
    <string>--config</string><string>/absolute/config.yaml</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>Umask</key><integer>63</integer>
  <key>StandardOutPath</key><string>/absolute/proxy.log</string>
  <key>StandardErrorPath</key><string>/absolute/proxy.log</string>
</dict></plist>
```

```sh
job="$HOME/Library/LaunchAgents/local.blood-proxy.plist"
launchctl bootstrap "gui/$(id -u)" "$job"    # start
launchctl bootout "gui/$(id -u)" "$job"      # stop until next login
rm "$job"                                    # remove after stopping
```

With `--keep` a small process, the keeper, holds the port and starts the proxy. After a crash the proxy is back in about a tenth of a second, and whoever connects meanwhile waits instead of being refused. launchd only has to look after the keeper. It leaves ten seconds between two starts and keeps trying indefinitely, so unload the job while fixing a bad config. Without the two log paths launchd drops what the proxy says, crashes included.

On Linux save this as `~/.config/systemd/user/blood-proxy.service`.

```ini
[Unit]
StartLimitIntervalSec=60
StartLimitBurst=3
[Service]
ExecStart=/absolute/proxy --keep --config /absolute/config.yaml
ExecReload=/bin/kill -HUP $MAINPID
KillMode=mixed
UMask=0077
Restart=on-failure
RestartSec=2
[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now blood-proxy    # install and start
systemctl --user stop blood-proxy            # stop until next login or start
systemctl --user start blood-proxy           # start again
systemctl --user disable --now blood-proxy   # remove with the next two lines
rm ~/.config/systemd/user/blood-proxy.service
systemctl --user daemon-reload
```

After three starts in a minute systemd blocks the next one. Fix the config, run `systemctl --user reset-failed blood-proxy` and start again.

Run `python3 tools/recovery.py` after building. It uses a temporary job, account folder, pretend provider and free loopback port. It kills its own gateway mid-stream, times the next authenticated answer and checks for replay, a deliberate stop and repeated bad starts. It unloads the job and removes the folder even on Ctrl-C. If the script itself is killed, run the cleanup command it printed.

A client can see HTTP 200 and part of an answer, then a broken connection with no final event. The gateway never replays that request. Check what the provider already did before retrying.

## Update it without cutting anybody off

Put the new version in the old one's place and tell the keeper:

```sh
cp build/blood-cliproxy /absolute/proxy.new && mv /absolute/proxy.new /absolute/proxy
launchctl kill HUP "gui/$(id -u)/local.blood-proxy"   # macOS
systemctl --user reload blood-proxy                   # Linux
```

The new version starts beside the old one and takes over once it's ready. The old one finishes every answer it has begun, however long that takes, and leaves. If the new version or the config is no good, the old one stays, and the log says so. The same signal takes up settings that need a restart, such as the port.

A conversation may move to another account at an update, as it may at any restart. A sign-in that was begun from the dashboard has to be begun again.

## What's missing

- Plugins, images, audio, video, live sessions, Responses over WebSocket, and providers other than Claude, Codex, Antigravity and Gemini API keys.
- Models that come from a Gemini API key work only at `/v1beta`. Go also serves them to chat clients at `/v1/chat/completions`. Here `/v1/models` leaves them out.
- It uses a Codex account's second sign-in (`use_siwc`) and renews it, but can't add one. CLIProxyAPI's dashboard can.
- A crash can't be kept to one request. It ends the process and cuts every open stream, so run it with `--keep`, which starts it again at once.
- About 230 requests can be active at once; more wait in a queue.
- If you edit the config by hand twice within the instant in which the dashboard saves, only one of the two edits can stay in the file. The other is kept beside it as `config.yaml.edited-1`.
- JSON that nests more than 500 levels deep is refused with a 400. Go takes 10,000, but here each level costs stack, and running out of it ends the process.
- A provider that sends nothing at all for an hour is given up, because it holds one of those places. Go waits for ever.
- A connection that has died without a word is found out within seconds: the provider is asked for a sign of life while it thinks. That takes libcurl 8.10 or newer, which macOS doesn't come with, so there `brew install curl` helps with this too. Without it, it can take a minute. A request that the provider had taken by then ends with a 504 and isn't sent again, because it may have been served.
- `requests.payload` rules can't change a request's model. In Go they can, except for Antigravity.
- Only HTTP/2 connections to providers are kept for the next request, so a provider or proxy that speaks HTTP/1.1 costs a new connection each time.
- It doesn't disguise clients, as the Go proxy does. Claude and ChatGPT accept that. Google doesn't: a new Antigravity sign-in is refused its personal plan (`UNSUPPORTED_CLIENT`), so use a Gemini API key or keep Gemini on the Go proxy.

## Where it means to differ from Go

- **Model menus.** Claude Code and Codex can use Claude and GPT models here, so their menus leave out Google's models. The Gemini API lists only Google's. OpenAI chat clients can also use Antigravity's Gemini models and still see them in the plain list. Go translates more combinations.
- **A token refresh that goes wrong in passing.** After a 5xx to a Claude refresh Go sends the token again at once. The token may be used up by then, and sending it twice can end the sign-in, so this proxy waits unless the answer proves the token unused. A Codex login Go gives up after any such refusal, a 429 too, and the account stops days later, when its access token has run out. Here a token that was proved unused is sent again a few minutes later. For the others, Claude's and Codex's, there's one last try when nothing is left to lose: the access token has run out, no receipt or file has the token's successor, and no other proxy on the folder is alive. The owner is asked to sign in if that fails as well.
- **Waking up without a network.** When a token has run out and its renewal can't even leave this machine, Go keeps the account out for five minutes, as after a refusal. Here it's tried again after a second, then two, and so on up to half a minute, so accounts are back soon after the network is. A renewal that the provider turned away still waits five minutes.
- **No client keys.** With `access.api-keys` (or flat `api-keys`) empty, missing or blank, Go lets everyone in. This proxy won't start like that, won't save such a config from the dashboard, and keeps the old one if the file is edited that way.
- **The dashboard's lockout.** Go counts requests without a key as wrong ones, so a page opened without a key can lock its owner out for half an hour. Here only wrong keys count, and the right key ends a lockout, which another program with an old key may have caused. Only one new key in two seconds is looked at meanwhile.
- **What browsers may keep.** Answers of the management API that hold tokens, keys or config say `Cache-Control: no-store`, which most of Go's don't.
- **The dashboard page.** Go falls back on a page from its project's website, and replaces a page the owner put there. This proxy takes only a page that matches the digest its GitHub release publishes, and never replaces the owner's own.
- **An account file longer than 4 MiB.** An edit that would make one is refused, like an upload of one, because a file has to have room for its next tokens. Go takes both.
- **A new `oauth.auth-dir` that can't be read or made** leaves the accounts in the old folder in service. In Go every account is gone.
- **An upload that is no account** doesn't replace one that is. In Go it does, and that login is gone.
- **A second Codex sign-in** can't be added from the dashboard, so its button isn't offered. An account file that has one works.
- **A Claude answer that breaks off inside an event** ends with the error alone. Go passes the half event on first.
- **Usage records hold no keys.** Go writes the client's whole key into each, and a provider's API key too. Here both are left out, as are the provider's response headers.
- **A packed request** may unpack to 128 MB unless `server.max-request-body-bytes` says otherwise.
- **A summary that Claude cuts short.** When Codex compacts a conversation on a Claude model and Claude stops at its limit, Go hands on the half summary, and the rest of the conversation is lost. Here Codex gets an error and keeps the conversation.
- **Request logs.** With `observability.logs.request-log` on, Go writes full request and response bodies and headers. This proxy keeps only a redacted summary per request, never a body, header, key or token.

## How it fits together

| Folder | Holds |
|---|---|
| `gateway/` | the server: connections, routes, reload, shutdown, logs and the command line |
| `router/` | which account serves a request: cooldowns, retries, sticky conversations, client profiles |
| `upstream/` | requests to Claude and Codex, their answers, and translation between the formats |
| `google/` | Gemini requests through Antigravity, and the rule that only Google's models go there |
| `hush/` | taking credentials out of a provider's errors |
| `accounts/` | sign-in, token refresh and account files |
| `settings/` | the config file, client keys and profiles |
| `dashboard/` | the management API |
| `pipe/` | HTTP and TLS through libcurl, and telling a dead connection from a provider that thinks |
| `parity/` | the proof against the Go proxy; `parity/setup.sh` prepares it, `parity/judge.py` judges |

## Check it

```sh
scripts/check.sh              # everything CI and the push hook run
parity/setup.sh               # once: builds the Go proxy to compare with (macOS)
python3 parity/judge.py       # 150 scenes against the Go proxy
parity/gateway/run.sh         # the judge, then load, fuzzing and a soak; about half an hour
parity/bench/bench.py         # speed, processor time and memory of both proxies; about two minutes
parity/bench/score.py BIN go   # what one request costs a build, in processor cycles, next to Go
parity/router/run.sh          # Go's own tests answered by Blood; each piece has one
```

`AGENTS.md` has the rules for working here.

## Licence

[MIT](LICENSE). Parts come from other projects, which [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) names.

# The quota demo

The first version of this project, kept because its proofs are worth reading. It's a separate program that nothing above uses.


A local AI proxy in [Blood](https://github.com/anomalyco/blood) 0.0.21. It spreads requests over two Claude accounts, Codex and Antigravity, and its routing rules are model-checked on the same functions that serve traffic. Every decision is recorded in SQLite and can be replayed.

It's an experiment on a pre-alpha language. It never touches CLIProxyAPI: a config that names port 8317 or 8318 is refused.

### Run it

```sh
blood build proxy.main -o build/blood-proxy
blood build cockpit.main -o build/cockpit

build/blood-proxy serve proxy.example.json      # http://127.0.0.1:18317
build/cockpit live flight.db                    # the window over a running proxy
build/cockpit storm                             # the window over a simulated week, no proxy needed
```

Stop the proxy with Ctrl-C; open streams finish first. In the cockpit, drag on the strips to travel, press Space to play, and use Left and Right to step. Close the window to quit.

`proxy.example.json` points at made-up local ports. For a real provider, set `base` to its `https://` address and `key_env` to the name of an environment variable holding the key. Set `chat_path` if the provider keeps OpenAI's chat format somewhere else, as Gemini does. Keys are never read from the file, logged or recorded.

| Request | Goes to |
|---|---|
| `POST /v1/messages` | Claude accounts |
| `POST /v1/responses` | Codex |
| `POST /v1/chat/completions` | any of them, since each provider has an endpoint in this format |
| `GET /v1/models`, `/health`, `/admin/state` | the proxy itself |

The proxy doesn't translate between formats, so only `/v1/chat/completions` can fail over to another family. `/v1/messages` fails over between the two Claude accounts.

Optional request headers: `x-blood-lane` (`interactive`, `review`, `unattended`), `x-blood-prefer` or `x-blood-only` (a pool), `x-blood-strict` (never change model), `x-blood-author: google` (review of Antigravity's work, which Codex may not do), `x-blood-wait` (seconds).

### Check it

```sh
blood check && blood test                       # proofs, races, properties, mutants, budget
tools/policy.sh --fixtures && tools/e2e.py      # the real binary against mock providers
tools/tls.sh                                    # verified TLS through libcurl
blood build lab.main -o build/lab
build/lab prove                                 # the proofs, with their sizes
build/lab storm --weeks 5                       # simulated weeks
build/lab storm --break antigravity             # what a broken rule looks like
build/blood-proxy replay flight.db              # replay a recording; exits 1 on any difference
```

Leave `--release` off `blood test`: the virtual-time test runs only on Blood's VM, which `--release` turns off.

### Change the policy without a restart

Edit `live/live.blood`, then:

```sh
tools/policy.sh --adopt
```

It proves the new rules, builds a dylib and hands it to the proxy. The proxy asks it 201,600 questions before adopting it, refuses it if one answer breaks a law, and keeps judging every answer afterwards. Open streams don't notice: the policy only runs while a lease is granted or closed. A restart goes back to the built-in policy.

### How it fits together

| Folder | Holds |
|---|---|
| `core/` | the router (`policy`), the laws that judge it (`law`), the lock around it (`broker`), and what proves it (`spec`, `race`, `storm`, `mutants`) |
| `live/` | the policy as a swappable dylib |
| `flight/` | the recording, exact and counterfactual replay, and the cockpit's timeline |
| `proxy/` | the HTTP server, and `bridge.c` over the system's libcurl |
| `cockpit/` | the window |
| `lab/` | proofs and storms from a terminal |

`law.blood` works out what was legal from raw fields and shares no code with the router, so a wrong rule can't excuse itself. Time is stored as countdowns, so the router with tiny limits has a finite number of states and can be explored whole.

### What isn't proved or real

- It has only talked to mock providers. It sends API keys, not the subscription logins CLIProxyAPI uses, so it can't replace CLIProxyAPI for those accounts yet.
- The proofs cover the router with tiny limits. Real-size limits are covered by random testing.
- "No interactive request starves" assumes that time passes, that a caller who could lease again and again eventually does, and that a provider doesn't answer 429 forever.
- The race check covers three callers, a clock and one account. The HTTP server and the C bridge are tested, not proved.
- Quota units are invented, because providers publish percentages only. The proxy learns about a full account from its 429s.
- `replay --policy` is a guess at what would have happened: it assumes a request sent to another pool would have succeeded there.
- The recorder writes 20 times a second. A crash can lose the last moment.
- `pkg/http` links Blood's own TLS code, which is unaudited. The proxy uses it only for plain HTTP on this machine; HTTPS goes through libcurl.

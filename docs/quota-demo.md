# The quota demo

The first version of this project, kept because its proofs are worth reading. It is a separate program that nothing in the main proxy uses.

It is a local AI proxy in [Blood](https://github.com/anomalyco/blood) 0.0.21. It spreads requests over two Claude accounts, Codex and Antigravity, and its routing rules are model-checked on the same functions that serve traffic. Every decision is recorded in SQLite and can be replayed.

It is an experiment on a pre-alpha language. It never touches CLIProxyAPI: a config that names port 8317 or 8318 is refused.

## Run it

```sh
blood build proxy.main -o build/blood-proxy
blood build cockpit.main -o build/cockpit

build/blood-proxy serve proxy.example.json      # http://127.0.0.1:18317
build/cockpit live flight.db                    # the window over a running proxy
build/cockpit storm                             # the window over a simulated week, no proxy needed
```

Stop the proxy with Ctrl-C; open streams finish first. In the cockpit, drag on the strips to travel, press Space to play, and use Left and Right to step. Close the window to quit.

[proxy.example.json](../proxy.example.json) points at made-up local ports. For a real provider, set `base` to its `https://` address and `key_env` to the name of an environment variable holding the key. Set `chat_path` if the provider keeps OpenAI's chat format somewhere else, as Gemini does. Keys are never read from the file, logged or recorded.

| Request | Goes to |
|---|---|
| `POST /v1/messages` | Claude accounts |
| `POST /v1/responses` | Codex |
| `POST /v1/chat/completions` | Any of them, since each provider has an endpoint in this format |
| `GET /v1/models`, `/health`, `/admin/state` | The proxy itself |

The proxy does not translate between formats, so only `/v1/chat/completions` can fail over to another family. `/v1/messages` fails over between the two Claude accounts.

Optional request headers: `x-blood-lane` (`interactive`, `review`, `unattended`), `x-blood-prefer` or `x-blood-only` (a pool), `x-blood-strict` (never change model), `x-blood-author: google` (review of Antigravity's work, which Codex may not do), `x-blood-wait` (seconds).

## Check it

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

## Change the policy without a restart

Edit `live/live.blood`, then:

```sh
tools/policy.sh --adopt
```

It proves the new rules, builds a dylib and hands it to the proxy. The proxy asks it 201,600 questions before adopting it, refuses it if one answer breaks a law, and keeps judging every answer afterwards. Open streams do not notice: the policy only runs while a lease is granted or closed. A restart goes back to the built-in policy.

## How it fits together

| Folder | Holds |
|---|---|
| `core/` | The router (`policy`), the laws that judge it (`law`), the lock around it (`broker`), and what proves it (`spec`, `race`, `storm`, `mutants`) |
| `live/` | The policy as a swappable dylib |
| `flight/` | The recording, exact and counterfactual replay, and the cockpit's timeline |
| `proxy/` | The HTTP server, and `bridge.c` over the system's libcurl |
| `cockpit/` | The window |
| `lab/` | Proofs and storms from a terminal |

`law.blood` works out what was legal from raw fields and shares no code with the router, so a wrong rule cannot excuse itself. Time is stored as countdowns, so the router with tiny limits has a finite number of states and can be explored whole.

## What isn't proved or real

- It has only talked to mock providers. It sends API keys, not the subscription logins CLIProxyAPI uses, so it cannot replace CLIProxyAPI for those accounts yet.
- The proofs cover the router with tiny limits. Real-size limits are covered by random testing.
- "No interactive request starves" assumes that time passes, that a caller who could lease again and again eventually does, and that a provider does not answer 429 forever.
- The race check covers three callers, a clock and one account. The HTTP server and the C bridge are tested, not proved.
- Quota units are invented, because providers publish percentages only. The proxy learns about a full account from its 429s.
- `replay --policy` is a guess at what would have happened: it assumes a request sent to another pool would have succeeded there.
- The recorder writes 20 times a second. A crash can lose the last moment.
- `pkg/http` links Blood's own TLS code, which is unaudited. The proxy uses it only for plain HTTP on this machine; HTTPS goes through libcurl.

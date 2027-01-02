# Differences from CLIProxyAPI

BloodProxy is judged against CLIProxyAPI by `parity/judge.py`. Everything below is either not yet built or deliberately different from Go.

## What's missing

- Plugins, images, audio, video, live sessions, Responses over WebSocket, and providers other than Claude, Codex, Antigravity and Gemini API keys.
- Models that come from a Gemini API key work only at `/v1beta`. Go also serves them to chat clients at `/v1/chat/completions`. Here `/v1/models` leaves them out.
- It uses a Codex account's second sign-in (`use_siwc`) and renews it, but cannot add one. CLIProxyAPI's dashboard can.
- A crash cannot be kept to one request. It ends the process and cuts every open stream, so run it with `--keep`, which starts it again at once.
- About 230 requests can be active at once; more wait in a queue.
- If you edit the config by hand twice within the instant in which the dashboard saves, only one of the two edits can stay in the file. The other is kept beside it as `config.yaml.edited-1`.
- JSON that nests more than 500 levels deep is refused with a 400. Go takes 10,000, but here each level costs stack, and running out of it ends the process.
- A provider that sends nothing at all for an hour is given up, because it holds one of those places. Go waits forever.
- A connection that has died without a word is found out within seconds: the provider is asked for a sign of life while it thinks. That takes libcurl 8.10 or newer, which macOS does not come with, so there `brew install curl` helps with this too. Without it, it can take a minute. A request that the provider had taken by then ends with a 504 and is not sent again, because it may have been served.
- `requests.payload` rules cannot change a request's model. In Go they can, except for Antigravity.
- Only HTTP/2 connections to providers are kept for the next request, so a provider or proxy that speaks HTTP/1.1 costs a new connection each time.
- It does not disguise Codex clients, or copy browser TLS fingerprints, as the Go proxy does. Antigravity logins do go out as from Google's desktop app, like Go's, except that a client's own `model_enum` label is never passed on, and that a conversation isn't remembered by an id of more than 256 bytes. Go's optional Antigravity settings (`sensitive-words` and its two `-replace` forms, `user-agent-platform`, `strict-hub-envelope`, `connection-pool`, `aicode-endpoint-mode` and the like) are not read. Claude OAuth logins match Go's Claude Code wire format for both third-party and native Claude Code callers (headers, betas, billing header signing, system relocation, `account_uuid`, diagnostics, Stainless version floors, and MCP tool aliasing); ChatGPT accepts undisguised headers.

## Where it means to differ from Go

- **Model menus.** Claude Code and Codex can use Claude and GPT models here, so their menus leave out Google's models. The Gemini API lists only Google's. OpenAI chat clients can also use Antigravity's Gemini models and still see them in the plain list. Go translates more combinations.
- **A token refresh that goes wrong in passing.** After a 5xx to a Claude refresh Go sends the token again at once. The token may be used up by then, and sending it twice can end the sign-in, so this proxy waits unless the answer proves the token unused. A Codex login Go gives up after any such refusal, a 429 too, and the account stops days later, when its access token has run out. Here a token that was proved unused is sent again a few minutes later. For the others, Claude's and Codex's, there is one last try when nothing is left to lose: the access token has run out, no receipt or file has the token's successor, and no other proxy on the folder is alive. The owner is asked to sign in if that fails as well.
- **Waking up without a network.** When a token has run out and its renewal cannot even leave this machine, Go keeps the account out for five minutes, as after a refusal. Here it is tried again after a second, then two, and so on up to half a minute, so accounts are back soon after the network is. A renewal that the provider turned away still waits five minutes.
- **No client keys.** With `access.api-keys` (or flat `api-keys`) empty, missing or blank, Go lets everyone in. This proxy will not start like that, will not save such a config from the dashboard, and keeps the old one if the file is edited that way.
- **The dashboard's lockout.** Go counts requests without a key as wrong ones, so a page opened without a key can lock its owner out for half an hour. Here only wrong keys count, and the right key ends a lockout, which another program with an old key may have caused. Only one new key in two seconds is looked at meanwhile.
- **What browsers may keep.** Answers of the management API that hold tokens, keys or config say `Cache-Control: no-store`, which most of Go's do not.
- **The dashboard page.** Go falls back on a page from its project's website, and replaces a page the owner put there. This proxy takes only a page that matches the digest its GitHub release publishes, and never replaces the owner's own.
- **An account file longer than 4 MiB.** An edit that would make one is refused, like an upload of one, because a file has to have room for its next tokens. Go takes both.
- **A new `oauth.auth-dir` that cannot be read or made** leaves the accounts in the old folder in service. In Go every account is gone.
- **An upload that is no account** does not replace one that is. In Go it does, and that login is gone.
- **A second Codex sign-in** cannot be added from the dashboard, so its button is not offered. An account file that has one works.
- **A Claude answer that breaks off inside an event** ends with the error alone. Go passes the half event on first.
- **Usage records hold no keys.** Go writes the client's whole key into each, and a provider's API key too. Here both are left out, as are the provider's response headers.
- **A packed request** may unpack to 128 MB unless `server.max-request-body-bytes` says otherwise.
- **A summary that Claude cuts short.** When Codex compacts a conversation on a Claude model and Claude stops at its limit, Go hands on the half summary, and the rest of the conversation is lost. Here Codex gets an error and keeps the conversation.
- **Request logs.** With `observability.logs.request-log` on, Go writes full request and response bodies and headers. This proxy keeps only a redacted summary per request, never a body, header, key or token.
- **Dates** in account files and in answers of the management API are written in UTC. Go writes local time with its offset. It's the same moment, and each proxy reads the other's. Log lines have local time in both.
- **A Codex search that fails.** When the provider says how long to wait, the client gets a `Retry-After`. Go passes on the status and the body and drops it (#32).

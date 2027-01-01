# BloodProxy

A drop-in replacement for the owner's CLIProxyAPI (Go), written in Blood 0.0.21, a pre-alpha language. `docs/architecture.md` says what each folder holds. Load the `blood` skill (`.claude/skills/blood`) before touching `.blood` files.

## Trunk-based development

`main` is the trunk. There are no pull requests and no long-lived branches.

- **Small and often.** Finish one step, commit it, `git pull --rebase origin main`, push to `main`.
- **Before every push** the hook runs `scripts/check.sh` on a clean copy of the commit. Push an exact commit (`git push origin <sha>:main`): git looks at `HEAD` again after the hook, so a commit made meanwhile would go out unchecked. Run `lefthook install` once per clone, unless your global git hooks call lefthook already. Never bypass it (`--no-verify`, `LEFTHOOK=0`) unless the owner says so.
- **After every push** check that CI passed for your commit: `gh run list -c <sha>`. If `main` is red, the next commit fixes it or reverts.
- **trunkr reviews every push** and files what it finds. Its reviews advise and never block, but high and critical findings get fixed next.
- **Unfinished work stays off**, behind a config key or flag that isn't documented until the work is done.
- Commit messages say what changed and why. No AI co-author trailers and no "Generated with" lines.

## What must stay true

- **Blood first.** Use C only for what Blood’s library lacks. Every C function must say in a comment what is missing.
- **Match Go.** `parity/judge.py` runs the owner's real Go proxy and this one through the same scenes and has to say every scene is the same. A difference is a bug here unless `meant` in that file gives a reason. Adding a reason is the owner's decision.
- **Never change the model a client asked for,** and never send a model that isn't Google's to Antigravity.
- **Client disguise.** For Claude OAuth logins (`sk-ant-oat`), this proxy matches CLIProxyAPI's Claude Code wire format: non-Claude-Code clients are disguised as Claude Code (headers, betas, billing header + CCH signing, system relocation, `metadata.user_id`, `context_management`, `diagnostics`, and MCP tool aliasing), and native Claude Code requests are normalized to match Go (billing header completion + CCH signing, first-party betas, `account_uuid`, diagnostics continuity, and Stainless version floors). Antigravity logins match CLIProxyAPI's disguise as Google's desktop app (user agent, envelope, labels, conversation ids, member order, HTTP/1.1 without ALPN); `google/disguise.blood` holds it, and its version and `cl` number follow the Go build that `parity/setup.sh` pins. Codex, API-key logins, and all other TLS fingerprints are not disguised: those pass a client's own headers through and call themselves `blood-proxy`.
- **A refresh token is sent once.** Only "not one byte left this machine", or an answer that proves it unused (`claude.proves_unused` and `codex.proves_unused` say which do), allows a second try. There is one exception: a token, Claude's or Codex's, whose answer was lost gets one last try when nothing can be lost by it any more, which means that the access token has run out, no receipt or file has its successor, and no other proxy on the folder is alive. One `accounts.Keeper` per process holds what the disk wouldn't take. `tools/wire.py` and the model in `accounts/` prove it.
- **No key, token or request body** in a log, an error, a test's output or a commit.
- **Never weaken a check** to make it pass, and never raise a test's timeout to hide a slow one.

## The owner's live setup is off limits

Never touch port 8317 or 8318, `~/.cli-proxy-api`, `~/.local/share/cliproxyapi`, `~/.codex*`, `~/.claude*`, or `trial/`, which holds the trial's real login. Tests use the pretend internet in `parity/world.py`. The two proxies must never share an account folder: refresh tokens work once, so one would sign the other out.

## Blood 0.0.21, learned the hard way

- `blood build` leaves the old binary in place when linking fails. Check its exit status.
- C sources of a sibling package aren't linked. A program that uses `pipe` includes `pipe/pipe.c` from a C file of its own.
- `BLOOD_THREADS` is read only when a process starts, and `for_n_unordered` runs at most 64 at once.
- A trap (panic) ends the whole process. Indexing, arithmetic and casts on outside data must not be able to trap.
- `blood test` stops a test after 30 s. The checks use `--release`, except for `core`, whose virtual-time test needs the plain build. Split a proof that comes near the limit; don't raise it.
- `std.compress.gzip.Decoder` keeps back what it has until much more comes in, flushed or not. For a stream use `gateway/deflate.blood`. A test of a stream has to look at when each event arrives, not only at the first byte and the whole.
- Blood tidies `~/.cache/blood` by itself and may throw out packages that are still needed. Then every build says "cannot read safe package tree", and `blood pkg fetch` brings them back.
- 0.0.21 compiles one kind of loop wrongly, without a word: `while i < n { let j = i + 1; while j < n { … } i += 1 }` inside another loop that lets `n` grow and doesn't set `i` back (blood#4872, mended in 0.0.23). `for i in 0..n` is safe. `blood build --emit ir` shows `blood.tri` where the compiler has touched such a loop; on 26 December 2026 the proxy had none.

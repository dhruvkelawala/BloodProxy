#!/usr/bin/env bash
# Prepares build/go: the exact CLIProxyAPI this proxy has to match, built, and a sandbox to run it in. macOS only.
#
#   parity/setup.sh [CHECKOUT]      default ~/code/CLIProxyAPI, which is only read
#
# The sandbox lets nothing past 127.0.0.1 and hides this machine's real logins.
set -euo pipefail
commit=62c835762a7e033c85d6620e6125283b39b6f0a6   # sumo-v8.1.37-20261224.1
root=$(cd "$(dirname "$0")/.." && pwd)
go=$root/build/go
mkdir -p "$go/home" "$go/tmp"
[[ -d $go/src ]] || { git clone --quiet --no-hardlinks "${1:-$HOME/code/CLIProxyAPI}" "$go/src"; git -C "$go/src" remote remove origin; }
git -C "$go/src" checkout --quiet --detach "$commit"
cat >"$go/nonet.sb" <<SB
(version 1)(allow default)(deny network-outbound (remote ip))(allow network-outbound (remote ip "localhost:*"))
(deny file-read* file-write*
  (subpath "$HOME/.cli-proxy-api")
  (subpath "$HOME/.local/share/cliproxyapi/auth")
  (subpath "$HOME/.codex") (subpath "$HOME/.codex-cliproxyapi")
  (subpath "$HOME/.claude") (subpath "$HOME/.gemini")
  (subpath "$HOME/.ssh") (subpath "$HOME/Library/Keychains"))
SB
(cd "$go/src" && go build -trimpath -o ../go-proxy ./cmd/server)
python3 -c "import cryptography" 2>/dev/null || echo "The judge opens Go's sealed summaries with Python's cryptography package, which isn't installed: python3 -m pip install cryptography" >&2
echo "ready: $go"

#!/bin/sh
# Proves the libcurl bridge does real, verified TLS, against a local OpenSSL server.
set -eu
cd "$(dirname "$0")/.."
OPENSSL=${OPENSSL:-/opt/homebrew/opt/openssl@3/bin/openssl}
[ -x "$OPENSSL" ] || OPENSSL=openssl
dir=$(mktemp -d "${TMPDIR:-/tmp}/blood-tls.XXXXXX")
server=
trap 'kill $server 2>/dev/null; wait 2>/dev/null; rm -rf "$dir"' EXIT

"$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 1 -keyout "$dir/key.pem" -out "$dir/cert.pem" \
    -subj /CN=localhost -addext subjectAltName=DNS:localhost 2>/dev/null
port=$((20000 + $$ % 20000))
"$OPENSSL" s_server -accept "127.0.0.1:$port" -key "$dir/key.pem" -cert "$dir/cert.pem" -www -quiet 2>"$dir/log" &
server=$!
sleep 1
fail=0
want() { # want NAME EXPECTED-EXIT PATTERN COMMAND...
    name=$1 code=$2 pattern=$3; shift 3
    out=$("$@" 2>&1) && got=0 || got=$?
    if [ "$got" = "$code" ] && printf '%s' "$out" | grep -q "$pattern"; then echo "  ok   $name  ($out)"; else echo "  FAIL $name  (exit $got: $out)"; fail=1; fi
}
want "a trusted local certificate is verified" 0 "status 200.*https verified" build/blood-proxy fetch "https://localhost:$port/" --ca "$dir/cert.pem"
want "the same certificate untrusted is refused" 1 "failed: curl 60" build/blood-proxy fetch "https://localhost:$port/"
want "the right certificate for another name is refused" 1 "failed: curl 60" build/blood-proxy fetch "https://127.0.0.1:$port/" --ca "$dir/cert.pem"
want "a public site verifies against the system's roots" 0 "status 200.*https verified" build/blood-proxy fetch https://example.com/
exit $fail

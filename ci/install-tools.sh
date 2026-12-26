#!/usr/bin/env bash
# Installs what the checks need on Linux, or Blood alone on a Mac, from pinned releases, each checked by sha256 before
# it's unpacked.
#
#   ci/install-tools.sh DIR      puts the programs in DIR/bin, and on $GITHUB_PATH when that is set
set -euo pipefail
dir=${1:?usage: ci/install-tools.sh DIR}
blood=0.0.21 actionlint=1.7.12 shellcheck=0.11.0 gitleaks=8.30.1

case "$(uname -sm)" in
"Darwin arm64") downloads="
blood https://github.com/anomalyco/blood/releases/download/v$blood/blood-$blood-macos-arm64.tar.gz 6e9ab48ee402bbec2d22ac5fcf414ab01d2fe5faec5a52c6204df1d299245f5a" ;;
"Linux x86_64") downloads="
blood https://github.com/anomalyco/blood/releases/download/v$blood/blood-$blood-linux-x86_64.tar.gz d04da5052614a835d88a8b8f8e6a49d1a0351bdb8d20b0428f71d397247ab53c
actionlint https://github.com/rhysd/actionlint/releases/download/v$actionlint/actionlint_${actionlint}_linux_amd64.tar.gz 8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8
shellcheck https://github.com/koalaman/shellcheck/releases/download/v$shellcheck/shellcheck-v$shellcheck.linux.x86_64.tar.gz b7af85e41cc99489dcc21d66c6d5f3685138f06d34651e6d34b42ec6d54fe6f6
gitleaks https://github.com/gitleaks/gitleaks/releases/download/v$gitleaks/gitleaks_${gitleaks}_linux_x64.tar.gz 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb" ;;
"Linux aarch64" | "Linux arm64") downloads="
blood https://github.com/anomalyco/blood/releases/download/v$blood/blood-$blood-linux-arm64.tar.gz 6b64e1616218c160e4d42788cf559bff881f454b457e60e7df96f60ffa298870
actionlint https://github.com/rhysd/actionlint/releases/download/v$actionlint/actionlint_${actionlint}_linux_arm64.tar.gz 325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6
shellcheck https://github.com/koalaman/shellcheck/releases/download/v$shellcheck/shellcheck-v$shellcheck.linux.aarch64.tar.gz 68a8133197a50beb8803f8d42f9908d1af1c5540d4bb05fdfca8c1fa47decefc
gitleaks https://github.com/gitleaks/gitleaks/releases/download/v$gitleaks/gitleaks_${gitleaks}_linux_arm64.tar.gz e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080" ;;
*) echo "no tools for $(uname -sm)" >&2; exit 1 ;;
esac

mkdir -p "$dir/bin"
dir=$(cd "$dir" && pwd)
while read -r tool url sha; do
    [[ -n $tool ]] || continue
    archive=$dir/${url##*/}
    curl --fail --silent --show-error --location --proto '=https' --retry 3 --output "$archive" "$url"
    echo "$sha  $archive" | shasum -a 256 --check --strict --quiet
    mkdir -p "$dir/$tool"
    tar -xzf "$archive" -C "$dir/$tool"
    rm "$archive"
    program=$(find "$dir/$tool" -type f -name "$tool" -perm -u+x | head -1)
    [[ -n $program ]] || { echo "no $tool in ${url##*/}" >&2; exit 1; }
    ln -sf "$program" "$dir/bin/$tool"
done <<<"$downloads"
[[ -z ${GITHUB_PATH:-} ]] || echo "$dir/bin" >>"$GITHUB_PATH"

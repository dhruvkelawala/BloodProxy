#!/usr/bin/env bash
# Runs the checks on a clean copy of the commit being pushed, so unsaved work can't make them pass. A push of
# nothing but Markdown skips them. lefthook passes git's lines on stdin: LOCAL_REF SHA REMOTE_REF SHA.
set -euo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX
root=$(git rev-parse --show-toplevel)
cd "$root"
zero=0000000000000000000000000000000000000000
while read -r _ sha _ old; do
    [[ $sha != "$zero" ]] || continue
    if [[ $old != "$zero" ]] && ! git diff --name-only "$old" "$sha" | grep -qvE '\.md$'; then echo "only Markdown changed; checks skipped"; continue; fi
    copy=$(mktemp -d "${TMPDIR:-/tmp}/blood-proxy-push.XXXXXX")
    trap 'git -C "$root" worktree remove --force "$copy" 2>/dev/null || true' EXIT
    git worktree add --quiet --detach "$copy" "$sha"
    mkdir -p "$copy/build"
    [[ ! -d $root/build/go ]] || ln -s "$root/build/go" "$copy/build/go"
    "$copy/scripts/check.sh"
done

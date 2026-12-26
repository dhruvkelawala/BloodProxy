#!/usr/bin/env bash
# Pushes to a throwaway repository with this one's lefthook.yml: the checks have to run for the commit that is
# pushed, wherever HEAD is, and a push has to fail when they do. Needs lefthook; says so where there is none.
set -euo pipefail
command -v lefthook >/dev/null || { echo "skipped: there is no lefthook here"; exit 0; }
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_PREFIX LEFTHOOK LEFTHOOK_EXCLUDE
root=$(cd "$(dirname "$0")/.." && pwd)
dir=$(mktemp -d); trap 'rm -rf "$dir"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
git init -q --bare -b main "$dir/remote"; git init -q -b main "$dir/clone"; cd "$dir/clone"
git config user.name test; git config user.email test@example.com; git remote add origin "$dir/remote"
cp "$root/lefthook.yml" .; mkdir -p .lefthook/pre-push
# In the place of the real checks: says what it was asked to check, and refuses when told to.
printf '#!/bin/sh\ncat >"%s"\n[ ! -e "%s" ]\n' "$dir/asked" "$dir/refuse" >.lefthook/pre-push/checks.sh; chmod +x .lefthook/pre-push/checks.sh
git add -A; git commit -qm one; git push -q origin main; git remote set-head origin main
lefthook install >/dev/null
echo two >file; git add file; git commit -qm two; new=$(git rev-parse HEAD); old=$(git rev-parse HEAD^)
for at in "$new" "$old"; do
    git checkout -q --detach "$at"; rm -f "$dir/asked"; touch "$dir/refuse"
    if git push origin "$new:main" >"$dir/out" 2>&1; then echo "WRONG: a push went through that the checks refuse"; cat "$dir/out"; exit 1; fi
    grep -q " $new\|^$new" "$dir/asked" || { echo "WRONG: the checks weren't asked about the commit that was pushed"; exit 1; }
done
rm "$dir/refuse" "$dir/asked"; git push -q origin "$new:main" >/dev/null 2>&1
[[ -s $dir/asked && $(git -C "$dir/remote" rev-parse main) == "$new" ]] || { echo "WRONG: a push that the checks allow didn't go through"; exit 1; }
echo "ok    the checks run for the commit that is pushed, wherever HEAD is"

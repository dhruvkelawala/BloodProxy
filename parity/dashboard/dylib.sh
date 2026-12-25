#!/bin/zsh
# Builds build/dashboard/dashboard.dylib: a copy of the package with exports.blood.txt inside it.
set -eu
here=${0:A:h}; root=${here:h:h}; work=$root/build/dashboard; ws=$work/lib
for p in settings accounts dashboard; do mkdir -p $ws/$p; rsync -a --delete --exclude '*_tests.blood' $root/$p/ $ws/$p/; perl -0pi -e 's/\n\s*test_deps:[^\n]*//' $ws/$p/package.blood; done
cp $here/exports.blood.txt $ws/dashboard/go_exports.blood
perl -0pi -e 's/(version: "[^"]*")/$1\n    ffi: Ffi { symbols: ["bp_go_*"] }/' $ws/dashboard/package.blood
print 'Workspace { members: ["settings", "accounts", "dashboard"] }' > $ws/workspace.blood
cd $ws; rm -f package.lock; blood pkg lock > /dev/null
blood build dashboard --emit cdylib -o $work/dashboard.dylib ${@:-}

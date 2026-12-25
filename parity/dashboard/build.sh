#!/bin/zsh
# Builds build/dashboard/server from copies of the packages, in a workspace of its own.
set -eu
here=${0:A:h}; root=${here:h:h}; work=$root/build/dashboard; ws=$work/ws
mkdir -p $ws/server
for p in settings accounts dashboard; do mkdir -p $ws/$p; rsync -a --delete --exclude '*_tests.blood' $root/$p/ $ws/$p/; done
for p in accounts dashboard settings; do perl -0pi -e 's/\n\s*test_deps:[^\n]*//' $ws/$p/package.blood; done
cp $here/server.blood $ws/server/main.blood; cp $here/package.blood.txt $ws/server/package.blood
print 'Workspace { members: ["settings", "accounts", "dashboard", "server"] }' > $ws/workspace.blood
cd $ws; rm -f package.lock; blood pkg lock > /dev/null
blood build server -o $work/server ${@:-}

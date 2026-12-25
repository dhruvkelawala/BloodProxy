#!/bin/zsh
# Everything there is to prove about the built proxy, in a pretend internet on 127.0.0.1.
#
#   parity/gateway/run.sh [quick]
#
# Builds, judges it against Go three times, then drives it hard: 200 and more slow streams, rude clients,
# changes under load, the ways to stop, sign-ins, logs, HTTP/2, 240,000 spoiled requests, and 5 minutes at
# 50 requests a second. `quick` leaves out the last two. Takes about half an hour.
set -u
here=${0:A:h}; root=${here:h:h}; cd $root; bad=0
rm -f build/blood-cliproxy   # a failed link would leave the old one in place
blood build gateway.main -o build/blood-cliproxy || exit 1
print "sha256 $(shasum -a 256 build/blood-cliproxy | cut -c1-64)"
for i in 1 2 3; do python3 parity/judge.py || bad=1; done
scenes=(streams rude nested hostages leaving packed reload stopping signing_in logs two)
[[ ${1:-} == quick ]] || scenes+=(fuzz soak)
python3 $here/stress.py $scenes --fuzz 240000 --soak 300 || bad=1
(( bad )) && print FAIL || print "PASS"
exit $bad

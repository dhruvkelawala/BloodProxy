# Checks and parity tests

```sh
scripts/check.sh              # everything CI and the push hook run
parity/setup.sh               # once: builds the Go proxy to compare with (macOS)
python3 parity/judge.py       # 175 scenes against the Go proxy
parity/gateway/run.sh         # the judge, then load, fuzzing and a soak; about half an hour
parity/bench/bench.py         # speed, processor time and memory of both proxies; about two minutes
parity/bench/score.py BIN go  # what one request costs a build, in processor cycles, next to Go
parity/router/run.sh          # Go's own tests answered by Blood; each piece has one
```

[AGENTS.md](../AGENTS.md) has the rules for working in this repository.

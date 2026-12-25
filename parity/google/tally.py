"""Reads the log of one Go suite and holds its failures against left_out.tsv. Exits 1 when a failure isn't
listed, when a listed test passed or never ran, or when the suite didn't run to its end."""
import re, sys

package, log, listed = sys.argv[1], open(sys.argv[2], errors="replace").read(), sys.argv[3]
passed = set(re.findall(r"^--- PASS: (\S+)", log, re.M))
failed = set(re.findall(r"^--- FAIL: (\S+)", log, re.M))
skipped = set(re.findall(r"^--- SKIP: (\S+)", log, re.M))
left_out = {t for p, t, _ in (line.rstrip("\n").split("\t") for line in open(listed)) if p == package}
new, stale = sorted(failed - left_out), sorted(left_out - failed)
note = f", {len(skipped)} skipped by Go itself" if skipped else ""
print(f"{package}: {len(passed)} passed, {len(failed & left_out)} left out by name, {len(new)} failed{note}")
for t in new: print("  FAILED:", t)
for t in stale: print("  listed as left out, but did not fail:", t)
ended = re.search(r"^(ok|FAIL)\s+\S+\s+[\d.]+s", log, re.M) and "\npanic:" not in log
if not ended or not passed: print("  the suite did not finish:\n" + "\n".join(log.splitlines()[-20:]))
sys.exit(bool(new or stale or not ended or not passed))

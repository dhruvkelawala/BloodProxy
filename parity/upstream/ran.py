"""Fails when a comparison under FOLDER left no result in LOG: Go counts "no tests to run" as a pass.

    ran.py FOLDER LOG
"""
import pathlib
import re
import sys

folder, log = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).read_text(errors="replace")
want = {n for f in folder.glob("*.go.txt") for n in re.findall(r"^func (Test(?:JSON|Blood)\w*)\(t \*testing\.T\)", f.read_text(), re.M)}
ended = set(re.findall(r"^--- (?:PASS|FAIL): (\S+)", log, re.M))
missing = sorted(want - ended)
print(f"{len(want & ended)} of {len(want)} comparisons ran")
for name in missing:
    print("  never ran:", name)
sys.exit(bool(missing or not want))

"""Writes the overlay for a parity run: in each listed Go file the named functions are renamed to
goref<Name>, and a shim beside it answers under the old names from Blood. The checkout is not touched."""
import json, pathlib, re, sys

here = pathlib.Path(__file__).resolve().parent
src, work, compare, only = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2]).resolve(), sys.argv[3] == "compare", sys.argv[4]
swaps = json.loads((here / "swaps.json").read_text())
replace = {str(src / "internal/antigravitycatalog/blood_bridge.go"): str(work / "bridge.go")}
(work / "bridge.go").write_text((here / "go/bridge.go.txt").read_text())
for n, s in enumerate(swaps):
    if s["package"] != only: continue
    for file, names in s["rename"].items():
        text = (src / file).read_text()
        for name in names:
            text, hits = re.subn(rf"(?m)^func ((?:\([^)]*\) )?){name}\(", rf"func \1goref{name}(", text)
            assert hits == 1, f"{file}: {name} found {hits} times"
        out = work / f"{n}-{pathlib.Path(file).name}"
        out.write_text(text)
        replace[str(src / file)] = str(out)
    for kind in ["shim"] + (["compare"] if compare else []):
        if kind not in s: continue
        name = "blood_shim.go" if kind == "shim" else "blood_compare_test.go"
        out = work / f"{n}-{name}"
        out.write_text((here / "go" / s[kind]).read_text())
        replace[str(src / s["package"] / name)] = str(out)
if compare:
    # The reference has to be Go all the way down: none of the renamed functions may reach a name Blood answers for.
    text = "\n".join(pathlib.Path(replace.get(str(f), f)).read_text() for f in sorted((src / only).glob("*.go")) if not f.name.endswith("_test.go"))
    bodies = {m[1]: m[2] for m in re.finditer(r"(?ms)^func (?:\([^)]*\) )?(\w+)(.*?)^}", text)}
    swapped = {n for s in swaps if s["package"] == only for names in s["rename"].values() for n in names}
    for name in swapped:
        seen, left = set(), [f"goref{name}"]
        while left:
            f = left.pop()
            if f in seen: continue
            seen.add(f); left += [c for c in set(re.findall(r"\b(\w+)\b", bodies.get(f, ""))) if c in bodies or c in swapped]
        assert not seen & swapped, f"the reference for {name} reaches Blood's {seen & swapped}"
(work / "overlay.json").write_text(json.dumps({"Replace": replace}, indent=1))

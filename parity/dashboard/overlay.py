"""Writes the overlay for `go test`: what to add to the Go checkout, and what to answer from Blood.

usage: overlay.py compare|tests GO_SOURCE WORK_FOLDER
"""
import json, os, re, sys

mode, src, work = sys.argv[1:4]
here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "go")
out = os.path.join(work, mode)
os.makedirs(out, exist_ok=True)
replace = {}
MGMT = "internal/api/handlers/management"


def put(path, text):
    f = os.path.join(out, path.replace("/", "__"))
    open(f, "w").write(text)
    replace[os.path.join(src, path)] = f


def read(name): return open(os.path.join(here, name)).read()


put("docs/bloodcall.go", read("bloodcall.go.txt"))
put(MGMT + "/blood_shim.go", read("shim.go.txt"))
if mode == "compare":
    put(MGMT + "/zz_blood_compare_test.go", read("compare_test.go.txt"))
    put("internal/managementasset/zz_blood_compare_test.go", read("compare_asset_test.go.txt"))
else:
    # `// file: PATH`, then for each function its header's start and the Go code to run first.
    for part in re.split(r"^// file: ", read("shims.txt"), flags=re.M)[1:]:
        path, rest = part.split("\n", 1)
        text = open(os.path.join(src, path)).read()
        if "\nimport (\n" not in text: text = re.sub(r"^(package \w+\n)", r"\1\nimport (\n)\n", text, count=1, flags=re.M)
        text = re.sub(r"^import \(\n", 'import (\n\tbloodcall "github.com/router-for-me/CLIProxyAPI/v8/docs"\n', text, count=1, flags=re.M)
        for shim in re.split(r"^// (?=func: |also:|import: )", rest, flags=re.M)[1:]:
            head, body = shim.split("\n", 1)
            if head == "also:": text += "\n" + body; continue
            if head.startswith("import: "): text = text.replace("import (\n", "import (\n\t" + head[8:] + "\n", 1); continue
            head = head[6:]
            assert text.count("\n" + head) == 1, (path, head)
            at = text.index("\n" + head) + 1
            brace = text.index("{\n", at) + 2
            text = text[:brace] + body.rstrip("\n") + "\n" + text[brace:]
        if "bloodcall." not in text.split("\n)\n", 1)[1]: text = text.replace('\tbloodcall "github.com/router-for-me/CLIProxyAPI/v8/docs"\n', "", 1)
        put(path, text)
json.dump({"Replace": replace}, open(os.path.join(work, mode + ".json"), "w"))

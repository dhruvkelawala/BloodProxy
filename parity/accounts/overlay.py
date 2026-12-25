"""Writes the overlay for `go test`: what to add to the Go checkout, and what to answer from Blood.

usage: overlay.py compare|tests GO_SOURCE WORK_FOLDER
"""
import json, os, re, sys

mode, src, work = sys.argv[1:4]
here = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(work, mode)
os.makedirs(out, exist_ok=True)
replace = {}


def put(path, text):
    f = os.path.join(out, path.replace("/", "__"))
    open(f, "w").write(text)
    replace[os.path.join(src, path)] = f


def read(name):
    return open(os.path.join(here, name)).read()


put("docs/bloodcall.go", read("bloodcall.go.txt"))
if mode == "compare":
    common = read("compare/common.go.inc")
    for pkg, name in [("internal/auth/claude", "claude"), ("internal/auth/codex", "codex"), ("internal/auth/antigravity", "google"), ("sdk/cliproxy/auth", "auth"), ("sdk/auth", "files")]:
        if os.path.exists(os.path.join(here, f"compare/{name}_test.go.txt")):
            put(f"{pkg}/zz_blood_compare_test.go", read(f"compare/{name}_test.go.txt").replace("//COMMON", common))
else:
    # `// file: PATH`, then for each function its header's start and the Go code to run instead.
    for part in re.split(r"^// file: ", read("shims.go.txt"), flags=re.M)[1:]:
        path, rest = part.split("\n", 1)
        text = open(os.path.join(src, path)).read()
        if "\nimport (\n" not in text:
            text = re.sub(r"^(package \w+\n)", r"\1\nimport (\n)\n", text, count=1, flags=re.M)
        text = re.sub(r"^import \(\n", 'import (\n\tbloodcall "github.com/router-for-me/CLIProxyAPI/v8/docs"\n', text, count=1, flags=re.M)
        for shim in re.split(r"^// (?=func: |swap: |also:|import: )", rest, flags=re.M)[1:]:
            head, body = shim.split("\n", 1)
            if head == "also:":
                text += "\n" + body
                continue
            if head.startswith("import: "):
                text = text.replace("import (\n", "import (\n\t" + head[8:] + "\n", 1)
                continue
            if head.startswith("swap: "):
                old = "\n" + head[6:].replace("|", "\t") + "\n"
                assert text.count(old) == 1, (path, head, text.count(old))
                text = text.replace(old, "\n" + body.rstrip("\n") + "\n")
                continue
            head = head[6:]
            assert text.count("\n" + head) == 1, (path, head)
            at = text.index("\n" + head) + 1
            brace = text.index("{\n", at) + 2
            text = text[:brace] + body.rstrip("\n") + "\n" + text[brace:]
        put(path, text)
json.dump({"Replace": replace}, open(os.path.join(work, mode + ".json"), "w"))

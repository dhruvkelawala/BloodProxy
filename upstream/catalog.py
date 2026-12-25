#!/usr/bin/env python3
"""Writes catalog.blood from the model files and file types committed in the Go proxy's source.

    upstream/catalog.py [GO_CHECKOUT]      default build/go/src

The JSON is copied value for value; only its whitespace goes. Run it again when Go's files change.
"""
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
GO = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "build/go/src"
FAMILIES = ["claude", "codex-free", "codex-plus", "codex-team", "codex-pro"]


def text(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    hashes = "#"
    while '"' + hashes in raw:
        hashes += "#"
    return f'r{hashes}"{raw}"{hashes}'


def main():
    models = json.loads((GO / "internal/registry/models/models.json").read_text())
    client = json.loads((GO / "internal/registry/models/codex_client_models.json").read_text())
    out = [
        "/// Written by catalog.py from the Go proxy's committed model files. Don't edit it by hand.",
        "namespace upstream",
        "",
        "/// The models each kind of account has, as Go's registry lists them.",
        "priv fn catalog_text(family: str) -> str {",
        "    match family {",
    ]
    for name in FAMILIES:
        out.append(f'        "{name}" => {text(models[name])},')
    out += ['        _ => "[]",', "    }", "}", "", "/// What Codex CLI is told about each of its models, as Go's template file has it.", "priv fn codex_client_text(slug: str) -> str {", "    match slug {"]
    for m in client["models"]:
        out.append(f'        "{m["slug"]}" => {text(m)},')
    slugs = [m["slug"] for m in client["models"]]
    out += ['        _ => "",', "    }", "}", "", f"const CODEX_CLIENT_SLUGS: str = \"{' '.join(slugs)}\"", ""]
    types = re.findall(r'^\s*"([^"]+)":\s*"([^"]+)"', (GO / "internal/misc/mime-type.go").read_text(), re.M)
    other = [e for e, t in types if t not in ("application/pdf", "text/plain", "application/octet-stream", "binary/octet-stream")]
    out += ["/// File name endings Go knows to be neither PDF nor plain text.", f"const OTHER_ENDINGS: str = \" {' '.join(other)} \"", ""]
    (HERE / "catalog.blood").write_text("\n".join(out))


main()

#!/usr/bin/env python3
"""Writes words.blood: the o200k_base vocabulary and the character classes its splitter needs.

    upstream/words.py [GO_CHECKOUT]      default build/go/src

Both come from what the Go proxy itself is built with: the tokenizer module it pins, and the Unicode
tables of its Go toolchain.
"""
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
GO = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "build/go/src"
SIMPLE = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, '"': 34}
CLASSES = {"Lu": 1, "Lt": 1, "Ll": 2, "Lm": 3, "Lo": 3, "Mn": 4, "Mc": 4, "Me": 4, "Nd": 5, "Nl": 5, "No": 5}


def go(*args):
    return subprocess.run(["go", *args], cwd=GO, capture_output=True, text=True, check=True).stdout.strip()


def token(literal):
    if literal[0] == "`":
        return literal[1:-1].encode()
    out, i = bytearray(), 1
    while i < len(literal) - 1:
        if literal[i] != "\\":
            out += literal[i].encode()
            i += 1
            continue
        kind = literal[i + 1]
        size = {"x": 2, "u": 4, "U": 8}.get(kind)
        if size:
            n = int(literal[i + 2 : i + 2 + size], 16)
            out += bytes([n]) if kind == "x" else chr(n).encode()
            i += 2 + size
        else:
            out.append(SIMPLE[kind])
            i += 2
    return bytes(out)


def blob(name, about, data):
    text = "".join(chr(b) if 32 <= b <= 126 and b not in (34, 36, 92) else f"\\x{b:02x}" for b in data)
    return [f"/// {about}", f'const {name}: [u8; {len(data)}] = b"{text}"', ""]


def small(n):
    return n.to_bytes(3, "little")


def main():
    module = pathlib.Path(go("list", "-m", "-f", "{{.Dir}}", "github.com/tiktoken-go/tokenizer"))
    source = (module / "codec/o200k_base_vocab.go").read_text()
    ranks = {token(m[1]): int(m[2]) for m in re.finditer(r'^\t\t("(?:[^"\\]|\\.)*"|`[^`]*`):\s*(\d+),$', source, re.M)}
    assert len(ranks) == 199998, len(ranks)

    # Words of one length stand together, sorted, so that a word is found without a list of places.
    lengths = sorted({len(t) for t in ranks})
    short, long, order, groups = bytearray(), bytearray(), bytearray(), {}
    for n in lengths:
        words = sorted(t for t in ranks if len(t) == n)
        to = short if n <= 7 else long
        groups[n] = (len(to), len(order) // 3, len(words))
        for w in words:
            to += w
            order += small(ranks[w])

    tables = pathlib.Path(go("env", "GOROOT"), "src/unicode/tables.go").read_text()
    kinds = {}
    for name, kind in CLASSES.items():
        body = re.search(rf"^var _{name} = &RangeTable\{{(.*?)^\}}", tables, re.M | re.S)[1]
        for lo, hi, step in re.findall(r"\{0x([0-9a-f]+), 0x([0-9a-f]+), (\d+)\}", body):
            for c in range(int(lo, 16), int(hi, 16) + 1, int(step)):
                kinds[c] = kind
    starts, last = bytearray(), -1
    for c in range(0x110000):
        kind = kinds.get(c, 0)
        if kind != last:
            starts += small(c) + bytes([kind])
            last = kind

    out = ["/// Written by words.py from the tokenizer and Unicode tables the Go proxy is built with. Don't edit it by hand.", "namespace upstream", ""]
    out += blob("SHORT_WORDS", "The vocabulary's words of up to seven bytes, by length and then in order.", short)
    out += blob("LONG_WORDS", "The longer ones, likewise.", long)
    out += blob("WORD_RANKS", "Each word's rank, three bytes, in the same order.", order)
    out += blob("CLASS_STARTS", "Where runs of characters of one class start: three bytes of code point, one of class.", starts)
    out += ["/// Where the words of a length start, the place of their first rank, and how many there are.", "priv fn word_group(length: u64) -> (u64, u64, u64) {", "    match length {"]
    out += [f"        {n} => ({a}, {b}, {c})," for n, (a, b, c) in groups.items()]
    out += ["        _ => (0, 0, 0),", "    }", "}", ""]
    (HERE / "words.blood").write_text("\n".join(out))


main()

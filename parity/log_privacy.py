"""Shared by the gateway soak and the short log check. Never return log content."""
import base64, json, urllib.parse


def fragments(marker):
    # A logger may keep just the first or last few characters, or escape a string
    # before encoding it. Eight consecutive characters also catch middle slices.
    raw = marker.encode()
    for form in {raw, json.dumps(marker)[1:-1].encode()}:
        for i in range(max(1, len(form) - 7)):
            yield form[i:i + 8]
        # A header or a whole request may have been encoded with the marker inside.
        # Keep only complete triples of bytes, for each possible starting alignment.
        for offset in range(3):
            whole = form[offset:offset + (len(form) - offset) // 3 * 3]
            if len(whole) >= 6:
                for encode in (base64.b64encode, base64.urlsafe_b64encode):
                    yield encode(whole)


def detected(data, markers):
    decoded = urllib.parse.unquote_to_bytes(data)
    for kind, marker in markers.items():
        if any(piece in data or piece in decoded for piece in fragments(marker)):
            return kind


def leak(files, markers):
    for path in files:
        kind = detected(path.read_bytes(), markers)
        if kind: return f"{kind} in {path.name}"

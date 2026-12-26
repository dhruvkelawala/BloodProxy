#!/usr/bin/env python3
"""Render light and dark benchmark SVG charts from docs/bench/results.json.

Standard library only. Every number, label, and metadata line in the output
comes directly from results.json. Platforms whose entry is null are skipped.
"""
import argparse
import json
import pathlib
from xml.sax.saxutils import escape

THEMES = {
    "light": {
        "bg": "#ffffff",
        "card": "#f8fafc",
        "card_obs": "#f6f8fa",
        "border": "#d0d7de",
        "divider": "#e5e7eb",
        "text": "#111827",
        "muted": "#57606a",
        "track": "#eaeef2",
        "blood": "#c81e35",
        "blood_badge_bg": "#fdecef",
        "blood_badge_fg": "#9f1229",
        "go": "#8b949e",
        "go_badge_bg": "#eaeef2",
        "go_badge_fg": "#374151",
    },
    "dark": {
        "bg": "#0d1117",
        "card": "#161b22",
        "card_obs": "#131820",
        "border": "#30363d",
        "divider": "#21262d",
        "text": "#f0f6fc",
        "muted": "#8b949e",
        "track": "#21262d",
        "blood": "#f04458",
        "blood_badge_bg": "#3c161e",
        "blood_badge_fg": "#ff8b98",
        "go": "#6e7681",
        "go_badge_bg": "#21262d",
        "go_badge_fg": "#c9d1d9",
    },
}

FONT = "ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"


def fmt_val(val, unit, decimals=1):
    if decimals == 0 or unit in ("req/s", "MB"):
        return f"{val:,.0f} {unit}"
    if decimals == 2:
        return f"{val:.2f} {unit}"
    return f"{val:.1f} {unit}"


def ratio_badge(blood, go, better, explicit_ratio=None):
    if explicit_ratio is not None:
        return f"{explicit_ratio:.1f}x better", "blood"
    if blood <= 0 or go <= 0:
        return "n/a", "tie"
    if better == "higher":
        r = blood / go
        if r >= 1.05:
            return f"{r:.1f}x better", "blood"
        if (go / blood) >= 1.05:
            return f"Go {go / blood:.1f}x better", "go"
        return "about the same", "tie"
    r = go / blood
    if r >= 1.05:
        return f"{r:.1f}x better", "blood"
    if (blood / go) >= 1.05:
        return f"Go {blood / go:.1f}x better", "go"
    return "about the same", "tie"


def extract_platform_rows(plat):
    w = plat.get("workloads", {})
    rest = plat.get("memory_at_rest", {})
    specs = [
        ("Single 250 KB request", "throughput · higher is better",
         "one 250 KB Claude Code request at a time", "rate", "req/s", "higher", 0),
        ("64 clients at once", "throughput · higher is better",
         "as fast as it goes, 64 clients", "rate", "req/s", "higher", 0),
        ("64 clients at once", "CPU per request · lower is better",
         "as fast as it goes, 64 clients", "cpu_ms", "ms", "lower", 2),
        ("64 clients at once", "first byte p99 · lower is better",
         "as fast as it goes, 64 clients", "first99", "ms", "lower", 1),
        ("8 sessions (250 KB each)", "stream piece delay p50 · lower is better",
         "8 Claude Code sessions, 250 KB each", "lag50", "ms", "lower", 2),
        ("150 sessions at once", "first byte p50 · lower is better",
         "150 Claude Code sessions at once", "first50", "ms", "lower", 1),
        ("150 sessions at once", "peak memory · lower is better",
         "150 Claude Code sessions at once", "peak", "MB", "lower", 0),
    ]
    rows = []
    for title, sub, workload_key, field, unit, better, dec in specs:
        wl = w.get(workload_key)
        if not wl or "Blood" not in wl or "Go" not in wl:
            continue
        b = wl["Blood"].get(field)
        g = wl["Go"].get(field)
        if b is None or g is None:
            continue
        rows.append({
            "title": title,
            "sub": sub,
            "blood": float(b),
            "go": float(g),
            "unit": unit,
            "better": better,
            "decimals": dec,
            "ratio": None,
        })
    if "Blood" in rest and "Go" in rest:
        b = rest["Blood"].get("after_mb")
        g = rest["Go"].get("after_mb")
        if b is not None and g is not None:
            rows.append({
                "title": "Memory at rest (after load)",
                "sub": "resident set size · lower is better",
                "blood": float(b),
                "go": float(g),
                "unit": "MB",
                "better": "lower",
                "decimals": 0,
                "ratio": None,
            })
    return rows


def extract_observed_rows(obs):
    rows = []
    for m in obs.get("metrics", []):
        better = m["better"]
        sub_dir = "higher is better" if better == "higher" else "lower is better"
        rows.append({
            "title": m["label"],
            "sub": sub_dir,
            "blood": float(m["blood"]),
            "go": float(m["go"]),
            "unit": m["unit"],
            "better": better,
            "decimals": m.get("decimals", 0),
            "ratio": m.get("ratio"),
        })
    return rows


def render_rows(out, rows, y0, t, x_label, x_bar, bar_max_w, x_badge):
    row_h = 46
    bar_h = 11
    y = y0
    for r in rows:
        mx = max(r["blood"], r["go"], 1e-9)
        bw = max(4.0, bar_max_w * (r["blood"] / mx))
        gw = max(4.0, bar_max_w * (r["go"] / mx))
        b_txt = fmt_val(r["blood"], r["unit"], r["decimals"])
        g_txt = fmt_val(r["go"], r["unit"], r["decimals"])
        badge_txt, winner = ratio_badge(r["blood"], r["go"], r["better"], r["ratio"])

        # Subtle row separator
        out.append(f'  <line x1="{x_label}" y1="{y - 6}" x2="{x_badge + 106}" y2="{y - 6}" stroke="{t["divider"]}" stroke-width="1"/>')

        # Metric label + direction subtitle
        out.append(f'  <text x="{x_label}" y="{y + 12}" font-family="{FONT}" font-size="12.5" font-weight="600" fill="{t["text"]}">{escape(r["title"])}</text>')
        out.append(f'  <text x="{x_label}" y="{y + 27}" font-family="{FONT}" font-size="10.5" fill="{t["muted"]}">{escape(r["sub"])}</text>')

        # Blood bar
        by = y + 2
        out.append(f'  <rect x="{x_bar}" y="{by}" width="{bar_max_w}" height="{bar_h}" rx="3" fill="{t["track"]}"/>')
        out.append(f'  <rect x="{x_bar}" y="{by}" width="{bw:.1f}" height="{bar_h}" rx="3" fill="{t["blood"]}"/>')
        out.append(f'  <text x="{x_bar + bw + 7:.1f}" y="{by + 9.5}" font-family="{MONO}" font-size="11" font-weight="600" fill="{t["text"]}">{escape(b_txt)}</text>')

        # Go bar
        gy = y + 18
        out.append(f'  <rect x="{x_bar}" y="{gy}" width="{bar_max_w}" height="{bar_h}" rx="3" fill="{t["track"]}"/>')
        out.append(f'  <rect x="{x_bar}" y="{gy}" width="{gw:.1f}" height="{bar_h}" rx="3" fill="{t["go"]}"/>')
        out.append(f'  <text x="{x_bar + gw + 7:.1f}" y="{gy + 9.5}" font-family="{MONO}" font-size="11" fill="{t["muted"]}">{escape(g_txt)}</text>')

        # Ratio pill badge
        bg = t["blood_badge_bg"] if winner == "blood" else t["go_badge_bg"]
        fg = t["blood_badge_fg"] if winner == "blood" else t["go_badge_fg"]
        pill_w = 106
        pill_h = 22
        pill_y = y + 5
        out.append(f'  <rect x="{x_badge}" y="{pill_y}" width="{pill_w}" height="{pill_h}" rx="11" fill="{bg}"/>')
        out.append(f'  <text x="{x_badge + pill_w / 2:.1f}" y="{pill_y + 14.8:.1f}" text-anchor="middle" font-family="{FONT}" font-size="11" font-weight="600" fill="{fg}">{escape(badge_txt)}</text>')

        y += row_h
    return y


def draw_svg(data, theme_name):
    t = THEMES[theme_name]
    W = 840
    pad = 24
    x_label = pad + 14
    x_bar = 278
    bar_max_w = 310
    x_badge = W - pad - 14 - 106

    platforms = []
    bench = data.get("benchmark", {})
    for key in ("linux", "macos"):
        entry = bench.get(key)
        if isinstance(entry, dict):
            rows = extract_platform_rows(entry)
            if rows:
                platforms.append((key, entry, rows))

    obs = data.get("observed")
    obs_rows = extract_observed_rows(obs) if isinstance(obs, dict) else []

    # Calculate total height dynamically
    header_h = 62
    gap = 18
    y = pad + header_h

    plat_boxes = []
    for key, entry, rows in platforms:
        card_h = 60 + len(rows) * 46 + 26
        plat_boxes.append((y, card_h, key, entry, rows))
        y += card_h + gap

    obs_box = None
    if obs_rows:
        obs_h = 66 + len(obs_rows) * 46 + 20
        obs_box = (y, obs_h, obs, obs_rows)
        y += obs_h + gap

    H = y + pad - gap

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="blood-proxy vs CLIProxyAPI benchmarks">',
        f'  <title>blood-proxy vs CLIProxyAPI benchmarks</title>',
        f'  <rect x="0" y="0" width="{W}" height="{H}" rx="12" fill="{t["bg"]}"/>',
    ]

    # Top title + legend
    out.append(f'  <text x="{pad}" y="{pad + 22}" font-family="{FONT}" font-size="18" font-weight="700" fill="{t["text"]}">blood-proxy vs CLIProxyAPI (Go)</text>')
    out.append(f'  <text x="{pad}" y="{pad + 42}" font-family="{FONT}" font-size="12" fill="{t["muted"]}">Measured against a local pretend Claude endpoint; Go wins are shown where Go is faster or lower.</text>')

    # Legend on top right
    lx = W - pad - 238
    ly = pad + 12
    out.append(f'  <rect x="{lx}" y="{ly}" width="12" height="12" rx="3" fill="{t["blood"]}"/>')
    out.append(f'  <text x="{lx + 18}" y="{ly + 10}" font-family="{FONT}" font-size="12" font-weight="600" fill="{t["text"]}">blood-proxy</text>')
    out.append(f'  <rect x="{lx + 110}" y="{ly}" width="12" height="12" rx="3" fill="{t["go"]}"/>')
    out.append(f'  <text x="{lx + 128}" y="{ly + 10}" font-family="{FONT}" font-size="12" fill="{t["muted"]}">CLIProxyAPI (Go)</text>')

    # Benchmark platform cards
    for cy, ch, _key, entry, rows in plat_boxes:
        out.append(f'  <rect x="{pad}" y="{cy}" width="{W - 2 * pad}" height="{ch}" rx="10" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1"/>')
        title = entry.get("label", "Benchmark")
        meta = f'{entry.get("machine", "")} · {entry.get("os", "")} · {entry.get("date", "")} · commit {entry.get("commit", "")}'
        out.append(f'  <text x="{x_label}" y="{cy + 24}" font-family="{FONT}" font-size="14" font-weight="700" fill="{t["text"]}">{escape(title)}</text>')
        out.append(f'  <text x="{x_label}" y="{cy + 42}" font-family="{FONT}" font-size="11" fill="{t["muted"]}">{escape(meta)}</text>')

        end_y = render_rows(out, rows, cy + 58, t, x_label, x_bar, bar_max_w, x_badge)
        cmd = entry.get("command", "")
        runs_note = f'Middle of {entry.get("runs", 3)} runs · {cmd}' if cmd else ""
        out.append(f'  <text x="{x_label}" y="{end_y + 10}" font-family="{MONO}" font-size="10.5" fill="{t["muted"]}">{escape(runs_note)}</text>')

    # Separate observed real-use card
    if obs_box is not None:
        cy, ch, obs_entry, rows = obs_box
        out.append(f'  <rect x="{pad}" y="{cy}" width="{W - 2 * pad}" height="{ch}" rx="10" fill="{t["card_obs"]}" stroke="{t["border"]}" stroke-width="1" stroke-dasharray="5 4"/>')
        label = obs_entry.get("label", "Observed in real use")
        sub = f'{obs_entry.get("date", "")} · {obs_entry.get("machine", "")} ({obs_entry.get("os", "")}) · {obs_entry.get("summary", "")}'
        note = obs_entry.get("note", "")
        out.append(f'  <text x="{x_label}" y="{cy + 24}" font-family="{FONT}" font-size="13.5" font-weight="700" fill="{t["text"]}">{escape(label)}</text>')
        out.append(f'  <text x="{x_label}" y="{cy + 42}" font-family="{FONT}" font-size="11" fill="{t["muted"]}">{escape(sub)}</text>')
        end_y = render_rows(out, rows, cy + 62, t, x_label, x_bar, bar_max_w, x_badge)
        if note:
            out.append(f'  <text x="{x_label}" y="{end_y + 8}" font-family="{FONT}" font-size="10.5" fill="{t["muted"]}">{escape(note)}</text>')

    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    here = pathlib.Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=pathlib.Path, default=here / "results.json")
    ap.add_argument("--out-dir", type=pathlib.Path, default=here)
    args = ap.parse_args()

    data = json.loads(args.input.read_text(encoding="utf-8"))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for theme in ("light", "dark"):
        svg = draw_svg(data, theme)
        (args.out_dir / f"bench-{theme}.svg").write_text(svg, encoding="utf-8")


if __name__ == "__main__":
    main()

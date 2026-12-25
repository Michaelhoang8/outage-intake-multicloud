"""Draw the GitOps e2e run (events.jsonl + timeline.jsonl from scripts/e2e-gitops.sh) as one picture.

    python scripts/render_gitops_timeline.py EVIDENCE_DIR releases.svg
"""

import base64
import json
import sys
from html import escape
from pathlib import Path

COLORS = {"v1": "#2f9e58", "v2": "#e0301e", "v3": "#ffc527"}
INK = "#1d2726"
W, H = 1600, 760
L, R, T, B = 80, 50, 180, 170
FONTS = Path(__file__).parents[1] / "src/outage/fonts"


def load(d: Path):
    ev = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    rows = []
    for x in (d / "timeline.jsonl").read_text().splitlines():
        if not x.strip():
            continue
        r = json.loads(x)
        rps = {m["metric"].get("release"): float(m["value"][1]) for m in r["rps"].get("data", {}).get("result", [])}
        err = {m["metric"].get("release"): float(m["value"][1]) for m in r["errors"].get("data", {}).get("result", [])}
        rows.append((r["t"], rps, err))
    return ev, rows


def face(name: str, file: str, weight: int = 400) -> str:
    data = base64.b64encode((FONTS / file).read_bytes()).decode()
    return f"@font-face{{font-family:{name};font-weight:{weight};src:url(data:font/woff2;base64,{data})}}"


def main(src: str, out: str) -> None:
    ev, rows = load(Path(src))
    t0, t1 = rows[0][0], rows[-1][0]
    x = lambda t: L + (t - t0) / (t1 - t0) * (W - L - R)  # noqa: E731
    ymax = max(sum(r[1].values()) for r in rows) * 1.08
    y = lambda v: H - B - v / ymax * (H - T - B)  # noqa: E731
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Barlow" font-weight="500" font-size="21" fill="{INK}">',
         f'<style>{face("Marker", "marker.woff2")}{face("Barlow", "medium.woff2", 500)}{face("Barlow", "bold.woff2", 700)}</style>',
         f'<rect width="{W}" height="{H}" fill="#a9d9d6"/>',
         f'<text x="{L}" y="72" font-family="Marker" font-weight="400" font-size="46">The broken one never got past a fifth of the traffic</text>']
    lx = L
    for rel, name in [("v1", "The old version"), ("v2", "A broken one"), ("v3", "A good one")]:
        p.append(f'<rect x="{lx}" y="106" width="24" height="24" rx="4" fill="{COLORS[rel]}" stroke="{INK}" stroke-width="2.5"/><text x="{lx + 34}" y="126" font-weight="700">{name}</text>')
        lx += 76 + len(name) * 10
    p.append(f'<text x="{L}" y="{T - 8}" font-size="19">Requests a second</text>')
    p.append(f'<rect x="{L}" y="{T}" width="{W - L - R}" height="{H - T - B}" fill="#fff"/>')
    base = [0.0] * len(rows)  # stacked, bottom to top
    for rel in ["v1", "v2", "v3"]:
        top = [b + r[1].get(rel, 0.0) for b, r in zip(base, rows)]
        if max(t - b for t, b in zip(top, base)) > 0.05:
            pts = [f"{x(r[0]):.1f},{y(v):.1f}" for r, v in zip(rows, top)] + [f"{x(r[0]):.1f},{y(v):.1f}" for r, v in zip(rows[::-1], base[::-1])]
            p.append(f'<polygon points="{" ".join(pts)}" fill="{COLORS[rel]}" stroke="{INK}" stroke-width="3" stroke-linejoin="round"/>')
        base = top
    for v in range(0, int(ymax) + 1, 5):
        p.append(f'<text x="{L - 12}" y="{y(v) + 7:.1f}" text-anchor="end">{v}</text>')
    said = [("v1 healthy", None), ("a broken release", "Broken one starts"), ("v2 aborted", "Too many errors, pulled"), ("a healthy release", "Good one starts"),
            ("first check", "First check passed"), ("promoted", "Everyone's on it")]
    marks = []
    for e in ev:
        words = next((w for key, w in said if key in e["detail"]), None)
        if e["event"] in ("commit", "rollout") and words and e["t"] >= t0:
            marks.append((e["t"], words))
    ends = [-1e9] * 3  # right edge of the last label in each row
    for t, words in marks:
        width = len(words) * 11
        right = x(t) + 14 + width > W - 10
        lane = next((i for i, e in enumerate(ends) if x(t) > e + 20), 0)
        ends[lane] = x(t) + 14 + width
        yy = H - B + 42 + lane * 40
        p.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{T}" y2="{yy}" stroke="{INK}" stroke-width="3"/>'
                 f'<text x="{x(t) + (-12 if right else 12):.1f}" y="{yy}" text-anchor="{"end" if right else "start"}" font-weight="700">{escape(words)}</text>')
    p.append(f'<text x="{L}" y="{H - 26}" font-size="19">{t1 - t0:.0f} seconds from one real run, start to finish</text>')
    p.append("</svg>")
    Path(out).write_text("\n".join(p))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

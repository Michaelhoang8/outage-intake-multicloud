"""Draw the GitOps e2e run (events.jsonl + timeline.jsonl from scripts/e2e-gitops.sh) as one picture.

    python scripts/render_gitops_timeline.py EVIDENCE_DIR docs/media/gitops-canary.svg
"""

import json
import sys
from html import escape
from pathlib import Path

COLORS = {"v1": "#6d83c7", "v2": "#ff3d6e", "v3": "#ffb43d"}
W, H = 1600, 690
L, R, T, B = 90, 40, 150, 150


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


def main(src: str, out: str) -> None:
    ev, rows = load(Path(src))
    t0, t1 = rows[0][0], rows[-1][0]
    x = lambda t: L + (t - t0) / (t1 - t0) * (W - L - R)  # noqa: E731
    ymax = max(sum(r[1].values()) for r in rows) * 1.08
    y = lambda v: H - B - v / ymax * (H - T - B)  # noqa: E731
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Inter, Segoe UI, sans-serif">',
         '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0c1230"/><stop offset="1" stop-color="#07080f"/></linearGradient></defs>',
         f'<rect width="{W}" height="{H}" fill="url(#bg)" rx="18"/>',
         f'<text x="{L}" y="54" fill="#eef1ff" font-size="30" font-weight="700">A bad release, caught by the canary and rolled back on its own</text>',
         f'<text x="{L}" y="88" fill="#9aa3c7" font-size="17">Live traffic by release during the real CI run. Each release is just a Git commit; Argo CD deploys it, Argo Rollouts shifts traffic, Prometheus judges it.</text>']
    for v in range(0, int(ymax) + 1, 5):
        p.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#ffffff14"/>'
                 f'<text x="{L - 12}" y="{y(v) + 5:.1f}" fill="#7d86ad" font-size="14" text-anchor="end">{v}</text>')
    p.append(f'<text x="22" y="{(T + H - B) / 2}" fill="#7d86ad" font-size="14" transform="rotate(-90 22 {(T + H - B) / 2})" text-anchor="middle">requests per second</text>')
    # stacked areas, bottom to top v1, v2, v3
    order = ["v1", "v2", "v3"]
    base = [0.0] * len(rows)
    for rel in order:
        top = [b + r[1].get(rel, 0.0) for b, r in zip(base, rows)]
        if max(t - b for t, b in zip(top, base)) > 0.05:
            pts = [f"{x(r[0]):.1f},{y(v):.1f}" for r, v in zip(rows, top)] + [f"{x(r[0]):.1f},{y(v):.1f}" for r, v in zip(rows[::-1], base[::-1])]
            p.append(f'<polygon points="{" ".join(pts)}" fill="{COLORS[rel]}" fill-opacity="0.82" stroke="#07080f" stroke-width="1.5"/>')
        base = top
    # error bursts
    for t, _, err in rows:
        for rel, e in err.items():
            if e > 0.01:
                p.append(f'<circle cx="{x(t):.1f}" cy="{y(0) - 10:.1f}" r="{3 + min(e, 3) * 2:.1f}" fill="#ff3d6e" opacity="0.9"/>')
    p.append(f'<line x1="{L}" x2="{W - R}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#c9cff0" stroke-width="1.5"/>')
    # event markers
    marks = [(e["t"], e["detail"]) for e in ev if e["event"] in ("commit", "rollout") and e["t"] >= t0]
    ends = [-1e9] * 4  # right edge of the last label in each lane
    for t, d in marks:
        label = d.split(",")[0].replace("serving: ", "")
        color = "#ff8aa7" if "abort" in d or "broken" in d else "#ffd38a" if "v3" in d else "#c9cff0"
        lane = next((i for i, e in enumerate(ends) if x(t) > e + 14), 0)
        ends[lane] = x(t) + 9 + len(label) * 8
        yy = H - B + 34 + lane * 28
        p.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{T}" y2="{yy - 14}" stroke="{color}" stroke-dasharray="3 5" opacity="0.6"/>'
                 f'<circle cx="{x(t):.1f}" cy="{yy - 5}" r="4" fill="{color}"/>'
                 f'<text x="{x(t) + 9:.1f}" y="{yy}" fill="{color}" font-size="15">{escape(label)}</text>')
        lane += 1
    lx = L
    for rel, name in [("v1", "v1 (stable)"), ("v2", "v2 (30% of requests fail)"), ("v3", "v3 (healthy)")]:
        p.append(f'<rect x="{lx}" y="110" width="16" height="16" rx="4" fill="{COLORS[rel]}"/>'
                 f'<text x="{lx + 24}" y="123" fill="#dfe3fb" font-size="15">{name}</text>')
        lx += 40 + len(name) * 8
    p.append(f'<circle cx="{lx + 8}" cy="118" r="6" fill="#ff3d6e"/><text x="{lx + 22}" y="123" fill="#dfe3fb" font-size="15">failed requests seen by Prometheus</text>')
    p.append("</svg>")
    Path(out).write_text("\n".join(p))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

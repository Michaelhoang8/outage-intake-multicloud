"""Fail every line and send a storm to every site, then pack the page into one file: python -m gridlock.build"""

import base64
import json
from pathlib import Path

import numpy as np

from . import cascade

HERE = Path(__file__).parent
KM = (71.0, 111.2)  # kilometres in one degree, across and up, at the middle of Germany
STORM = 30  # km from the centre to the edge


def spots(data):
    return np.array([b[:2] for b in data["buses"]], float) * KM


def struck(data, centre, radius=STORM):
    """The lines that pass within `radius` km of a point."""
    where = spots(data)
    ends = np.array([line[:2] for line in data["lines"]])
    start, along = where[ends[:, 0]], where[ends[:, 1]] - where[ends[:, 0]]
    size = np.maximum((along**2).sum(1), 1e-9)
    t = np.clip(((centre - start) * along).sum(1) / size, 0, 1)
    return np.flatnonzero(np.hypot(*(start + t[:, None] * along - centre).T) < radius)


def results(data):
    out = {}
    where = spots(data)
    for mode in ("safe", "tight"):
        grid = cascade.Grid(data, mode)
        lines = [grid.fail([k]) for k in range(len(data["lines"]))]
        storms = [grid.fail(struck(data, c)) for c in where]
        out[mode] = {
            "lost": [round(mw) for mw, _ in lines],
            "spread": [sum(steps[1:]) for _, steps in lines],
            "storm": [round(mw) for mw, _ in storms],
            "stormSpread": [sum(steps[1:]) for _, steps in storms],
        }
    return out


def page(data, tests):
    def font(name):
        return base64.b64encode((HERE / "page" / name).read_bytes()).decode()

    code = (HERE / "grid.js").read_text(encoding="utf-8").replace("export ", "")
    script = (HERE / "page" / "page.js").read_text(encoding="utf-8")
    script = "\n".join(line for line in script.splitlines() if not line.startswith("import "))
    html = (HERE / "page" / "source.html").read_text(encoding="utf-8")
    html = html.replace("@@MEDIUM@@", font("medium.woff2")).replace("@@BOLD@@", font("bold.woff2"))
    slim = {**data, "modes": {m: {k: v for k, v in d.items() if k != "flow"} for m, d in data["modes"].items()}}

    def pack(thing):
        return json.dumps(thing, separators=(",", ":"), ensure_ascii=False)

    return html.replace("@@CODE@@", code + script).replace("@@DATA@@", pack(slim)).replace("@@TESTS@@", pack(tests))


def main():
    data = cascade.load()
    tests = results(data)
    (HERE / "results.json").write_text(json.dumps(tests, separators=(",", ":")) + "\n", encoding="utf-8")
    (HERE / "index.html").write_text(page(data, tests), encoding="utf-8")
    for mode, r in tests.items():
        storm = np.array(r["storm"])
        print(mode, "spread", sum(s > 0 for s in r["spread"]), "worst line", max(r["lost"]), "storms", storm.mean(), storm.max(), (storm > 5000).sum(), (storm > 10000).sum(), sum(s > 0 for s in r["stormSpread"]))


if __name__ == "__main__":
    main()

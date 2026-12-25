"""Check the grid page: flows against PyPSA, small cases by hand, and the page's own code against the Python version."""

import json
import shutil
import subprocess

import numpy as np
import pytest

from gridlock import build, cascade

SAVED = json.loads((build.HERE / "results.json").read_text(encoding="utf-8"))
DATA = cascade.load()
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")


def node(script):
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], cwd=build.HERE, capture_output=True, text=True, check=True
    )
    return json.loads(run.stdout)


def tiny(limits=(100, 100, 100)):
    """Three places in a triangle, all lines alike: 90 MW made at the first, 90 used at the third."""
    lines = [[0, 1, 1.0, limits[0], 1], [1, 2, 1.0, limits[1], 1], [0, 2, 1.0, limits[2], 1]]
    return {"lines": lines, "transformers": [], "modes": {"x": {"made": [90, 0, 0], "used": [0, 0, 90]}}}


@pytest.mark.parametrize("mode", ["safe", "tight"])
def test_flows_match_pypsa(mode):
    grid = cascade.Grid(DATA, mode)
    _, _, flow = grid.settle(np.ones(len(grid.y), bool), grid.made, grid.used)
    assert np.abs(flow - DATA["modes"][mode]["flow"]).max() < 0.5
    limit = {"safe": 0.7, "tight": 1.0}[mode]
    lines = len(DATA["lines"])
    assert (np.abs(flow) / grid.cap)[:lines].max() < limit + 0.01


def test_triangle_by_hand():
    grid = cascade.Grid(tiny(), "x")
    _, _, flow = grid.settle(np.ones(3, bool), grid.made, grid.used)
    assert flow == pytest.approx([30, 30, 60])  # two thirds takes the short way
    assert grid.fail([2]) == (0, [1])  # the long way can carry all 90
    lost, steps = cascade.Grid(tiny((50, 100, 100)), "x").fail([2])
    assert (lost, steps) == (90, [1, 1])  # 90 on a line made for 50, so that goes too


def test_a_cut_off_part_shares_what_it_has():
    data = tiny()
    data["modes"]["x"] = {"made": [60, 0, 30], "used": [10, 0, 80]}
    lost, _ = cascade.Grid(data, "x").fail([1, 2])
    assert lost == pytest.approx(50)


def test_storm_reaches_the_right_lines():
    data = {"buses": [[0, 0], [1, 0], [0, 1], [1, 1]], "lines": [[0, 1], [2, 3]]}
    assert list(build.struck(data, np.array([35, 20]))) == [0]
    assert list(build.struck(data, np.array([35, 55.6]))) == []
    assert list(build.struck(data, np.array([35, 55.6]), radius=60)) == [0, 1]


def test_saved_sample_can_be_rerun():
    where = build.spots(DATA)
    for mode in ("safe", "tight"):
        grid, saved = cascade.Grid(DATA, mode), SAVED[mode]
        for k in [*range(0, 852, 71), int(np.argmax(saved["lost"]))]:
            lost, steps = grid.fail([k])
            assert (round(lost), sum(steps[1:])) == (saved["lost"][k], saved["spread"][k])
        for k in [*range(0, 585, 65), int(np.argmax(saved["storm"]))]:
            lost, steps = grid.fail(build.struck(DATA, where[k]))
            assert (round(lost), sum(steps[1:])) == (saved["storm"][k], saved["stormSpread"][k])


@needs_node
def test_page_code_agrees_with_python():
    out = node("""
      import { readFileSync } from "node:fs";
      import { makeGrid, overloaded, settle, struck } from "./grid.js";
      const D = JSON.parse(readFileSync("grid.json")), R = JSON.parse(readFileSync("results.json"));
      const at = D.buses.map((b) => [b[0] * 71, b[1] * 111.2]), km = D.lines.map(([a, b]) => [...at[a], ...at[b]]);
      const add = (l) => l.reduce((a, b) => a + b, 0), wrong = [];
      let tried = 0;
      for (const mode of ["safe", "tight"]) {
        const G = makeGrid(D, mode);
        const run = (hit) => {
          const on = G.a.map(() => true);
          let s = G, trips = 0;
          hit.forEach((k) => (on[k] = false));
          for (;;) {
            s = settle(G, on, s.made, s.used);
            const over = overloaded(G, on, s.flow);
            if (!over.length) return [add(G.used) - add(s.used), trips];
            trips += over.length;
            over.forEach((k) => (on[k] = false));
          }
        };
        const same = ([mw, trips], a, b, what) => { tried++; if (Math.abs(mw - a) > 1 || trips !== b) wrong.push([mode, what, mw, a, trips, b]); };
        for (let k = 0; k < 852; k += R[mode].spread[k] ? 1 : 13) same(run([k]), R[mode].lost[k], R[mode].spread[k], k);
        for (let k = 0; k < 585; k += 9) same(run(struck(km, ...at[k], 30)), R[mode].storm[k], R[mode].stormSpread[k], "storm " + k);
      }
      console.log(JSON.stringify({ tried, wrong }));
    """)
    assert out["tried"] > 200
    assert out["wrong"] == []


def test_page_is_current():
    saved = (build.HERE / "index.html").read_text(encoding="utf-8")
    assert build.page(DATA, SAVED) == saved, "run python -m gridlock.build"


def test_figures_quoted_in_the_readme():
    safe, tight = np.array(SAVED["safe"]["storm"]), np.array(SAVED["tight"]["storm"])
    assert (safe.max(), tight.max()) == (8562, 20389)
    assert (int((safe > 10000).sum()), int((tight > 10000).sum())) == (0, 33)
    assert [sum(n > 0 for n in SAVED[m]["spread"]) for m in ("safe", "tight")] == [19, 60]
    cost = [DATA["modes"][m]["cost"] for m in ("safe", "tight")]
    assert round(100 * (cost[0] / cost[1] - 1)) == 35

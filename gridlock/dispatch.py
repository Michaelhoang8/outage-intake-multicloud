"""Decide which power stations run on the German grid, twice: python -m gridlock.dispatch path/to/scigrid-de

Needs `pip install pypsa highspy` and the scigrid-de folder from the PyPSA repository's examples. Once keeping every
line at or below 70% of its limit, so there is room if one fails, and once running lines right up to it.
"""

import json
import logging
import sys
import warnings
from pathlib import Path

HERE = Path(__file__).parent
HOUR = 17  # the busiest hour of the day
# Three lines on the sheet are too thin to serve the towns behind them. PyPSA's own example raises them the same way.
WIDER = {"316": 1715, "527": 1715, "602": 1715}


def solve(folder, limit):
    import pypsa

    net = pypsa.Network(folder)
    for line, mw in WIDER.items():
        net.lines.loc[line, "s_nom"] = mw
    net.lines.s_max_pu = limit
    cost = 0
    for start in range(0, 24, 4):  # four hours at a time, as in PyPSA's example
        status = net.optimize(net.snapshots[start : start + 4], solver_name="highs")
        assert status[1] == "optimal", status
        cost += net.objective
    return net, cost


def main(folder):
    warnings.filterwarnings("ignore")
    logging.disable(logging.CRITICAL)
    out = {"modes": {}}
    for mode, limit in (("safe", 0.7), ("tight", 1.0)):
        net, cost = solve(folder, limit)
        when = net.snapshots[HOUR]
        net.calculate_dependent_values()
        buses = list(net.buses.index)
        spot = {b: i for i, b in enumerate(buses)}
        made, used = [0.0] * len(buses), [0.0] * len(buses)
        fuel = {}
        for g, mw in net.generators_t.p.loc[when].items():
            made[spot[net.generators.bus[g]]] += mw
        for g, mw in net.generators_t.p.sum().items():
            kind = net.generators.carrier[g]
            fuel[kind] = fuel.get(kind, 0) + mw
        for s, mw in net.storage_units_t.p.loc[when].items():  # pumping water uphill counts as demand
            (made if mw > 0 else used)[spot[net.storage_units.bus[s]]] += abs(mw)
        for load, mw in net.loads_t.p_set.loc[when].items():
            used[spot[net.loads.bus[load]]] += mw
        flow = [*net.lines_t.p0.loc[when], *net.transformers_t.p0.loc[when]]
        out["modes"][mode] = {
            "cost": round(cost),
            "made": [round(v, 1) for v in made],
            "used": [round(v, 1) for v in used],
            "flow": [round(float(v), 1) for v in flow],
            "fuel": {k: round(v) for k, v in sorted(fuel.items()) if v >= 1},
        }
        if mode == "safe":
            names = net.buses.osm_name.fillna("")
            out["buses"] = [
                [round(float(net.buses.x[b]), 3), round(float(net.buses.y[b]), 3), int(net.buses.v_nom[b]), str(names[b])]
                for b in buses
            ]
            out["lines"] = [
                [spot[a], spot[b], float(f"{x:.6g}"), round(float(s)), round(float(km))]
                for a, b, x, s, km in zip(
                    net.lines.bus0, net.lines.bus1, net.lines.x_pu_eff, net.lines.s_nom, net.lines.length, strict=True
                )
            ]
            out["transformers"] = [
                [spot[a], spot[b], float(f"{x:.6g}"), round(float(s))]
                for a, b, x, s in zip(
                    net.transformers.bus0, net.transformers.bus1, net.transformers.x_pu_eff, net.transformers.s_nom, strict=True
                )
            ]
    (HERE / "grid.json").write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print({m: v["cost"] for m, v in out["modes"].items()}, len(out["lines"]), len(out["transformers"]))


if __name__ == "__main__":
    main(sys.argv[1])

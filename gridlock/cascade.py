"""What happens when a line fails: power reroutes at once, and anything pushed too far trips as well."""

import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
TRIP = 1.2  # a line or transformer carrying more than 120% of its limit switches itself off


class Grid:
    def __init__(self, data, mode):
        edges = [*data["lines"], *data["transformers"]]
        self.a = np.array([e[0] for e in edges])
        self.b = np.array([e[1] for e in edges])
        self.y = 1 / np.array([e[2] for e in edges], float)
        self.cap = np.array([e[3] for e in edges], float)
        self.made = np.array(data["modes"][mode]["made"], float)
        self.used = np.array(data["modes"][mode]["used"], float)
        self.n = len(self.made)

    def islands(self, on):
        """Which connected part each place belongs to."""
        part = np.arange(self.n)
        for a, b in zip(self.a[on], self.b[on], strict=True):
            while part[a] != a:
                part[a] = part[part[a]]
                a = part[a]
            while part[b] != b:
                part[b] = part[part[b]]
                b = part[b]
            part[max(a, b)] = min(a, b)
        for i in range(self.n):
            part[i] = part[part[i]]
        return part

    def settle(self, on, made, used):
        """Balance every part, then find the flow on each line. Too much power is turned down, too little means cuts."""
        part = self.islands(on)
        have, need = np.bincount(part, made, self.n), np.bincount(part, used, self.n)
        serve = np.minimum(have, need)
        with np.errstate(divide="ignore", invalid="ignore"):
            made = made * np.nan_to_num(serve / have)[part]
            used = used * np.nan_to_num(serve / need)[part]
        matrix = np.zeros((self.n, self.n))
        a, b, y = self.a[on], self.b[on], self.y[on]
        np.add.at(matrix, (a, a), y)
        np.add.at(matrix, (b, b), y)
        np.add.at(matrix, (a, b), -y)
        np.add.at(matrix, (b, a), -y)
        anchor = np.flatnonzero(part == np.arange(self.n))  # one fixed point in each part
        matrix[anchor] = 0
        matrix[anchor, anchor] = 1
        push = made - used
        push[anchor] = 0
        angle = np.linalg.solve(matrix, push)
        flow = np.zeros(len(self.y))
        flow[on] = y * (angle[a] - angle[b])
        return made, used, flow

    def fail(self, first):
        """Trip some lines and follow it through. Returns megawatts lost and how many lines went, step by step."""
        on = np.ones(len(self.y), bool)
        on[list(first)] = False
        made, used = self.made, self.used
        steps = [len(first)]
        while True:
            made, used, flow = self.settle(on, made, used)
            over = on & (np.abs(flow) > TRIP * self.cap)
            if not over.any():
                return float(self.used.sum() - used.sum()), steps
            on &= ~over
            steps.append(int(over.sum()))


def load():
    return json.loads((HERE / "grid.json").read_text(encoding="utf-8"))

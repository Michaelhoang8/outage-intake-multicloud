// A power grid as one set of equations. Same rules as cascade.py, fast enough to run in the page.
export const TRIP = 1.2; // a line carrying more than 120% of its limit switches itself off

export function makeGrid(data, mode) {
  const edges = [...data.lines, ...data.transformers],
    { made, used } = data.modes[mode];
  return {
    n: made.length,
    a: edges.map((e) => e[0]),
    b: edges.map((e) => e[1]),
    y: edges.map((e) => 1 / e[2]),
    cap: edges.map((e) => e[3]),
    made,
    used,
  };
}

export function islands(grid, on) {
  const part = Array.from({ length: grid.n }, (_, i) => i),
    root = (i) => {
      while (part[i] !== i) i = part[i] = part[part[i]];
      return i;
    };
  on.forEach((live, k) => {
    if (!live) return;
    const p = root(grid.a[k]),
      q = root(grid.b[k]);
    part[Math.max(p, q)] = Math.min(p, q);
  });
  return part.map((_, i) => root(i));
}

/** Solve a symmetric system in place by Cholesky, skipping the zeros. */
function solve(m, v, n) {
  for (let j = 0; j < n; j++) {
    const jj = j * n;
    for (let k = 0; k < j; k++) {
      const f = m[jj + k];
      if (f === 0) continue;
      for (let i = j; i < n; i++) m[i * n + j] -= f * m[i * n + k];
    }
    const d = Math.sqrt(m[jj + j]);
    for (let i = j; i < n; i++) m[i * n + j] /= d;
  }
  for (let i = 0; i < n; i++) {
    let s = v[i];
    for (let k = 0; k < i; k++) s -= m[i * n + k] * v[k];
    v[i] = s / m[i * n + i];
  }
  for (let i = n - 1; i >= 0; i--) {
    v[i] /= m[i * n + i];
    for (let k = 0; k < i; k++) v[k] -= m[i * n + k] * v[i];
  }
  return v;
}

/** Balance each connected part, then find the flow on every line. */
export function settle(grid, on, made, used) {
  const { n, a, b, y } = grid,
    part = islands(grid, on),
    have = new Float64Array(n),
    need = new Float64Array(n);
  part.forEach((p, i) => ((have[p] += made[i]), (need[p] += used[i])));
  const share = (mine) => (v, i) => {
    const p = part[i];
    return v && mine[p] ? (v * Math.min(have[p], need[p])) / mine[p] : 0;
  };
  made = made.map(share(have));
  used = used.map(share(need));
  const m = new Float64Array(n * n),
    push = new Float64Array(n),
    fixed = part.map((p, i) => p === i); // one fixed point in each part
  for (let i = 0; i < n; i++) {
    if (fixed[i]) m[i * n + i] = 1;
    else push[i] = made[i] - used[i];
  }
  on.forEach((live, k) => {
    if (!live) return;
    const p = a[k],
      q = b[k];
    if (!fixed[p]) m[p * n + p] += y[k];
    if (!fixed[q]) m[q * n + q] += y[k];
    if (!fixed[p] && !fixed[q]) {
      m[p * n + q] -= y[k];
      m[q * n + p] -= y[k];
    }
  });
  const angle = solve(m, push, n);
  return { made, used, flow: a.map((p, k) => (on[k] ? y[k] * (angle[p] - angle[b[k]]) : 0)) };
}

export const overloaded = (grid, on, flow) =>
  on.flatMap((live, k) => (live && Math.abs(flow[k]) > TRIP * grid.cap[k] ? [k] : []));

/** Everything within `radius` km of a point: lines given as [x1, y1, x2, y2] in km. */
export function struck(lines, x, y, radius) {
  return lines.flatMap(([x1, y1, x2, y2], k) => {
    const dx = x2 - x1,
      dy = y2 - y1,
      t = Math.min(1, Math.max(0, ((x - x1) * dx + (y - y1) * dy) / Math.max(dx * dx + dy * dy, 1e-9)));
    return Math.hypot(x1 + t * dx - x, y1 + t * dy - y) < radius ? [k] : [];
  });
}

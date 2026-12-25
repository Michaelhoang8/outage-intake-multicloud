import { makeGrid, overloaded, settle, struck } from "./grid.js";
const $ = (id) => document.getElementById(id),
  add = (l) => l.reduce((a, b) => a + b, 0),
  num = (n) => Math.round(n).toLocaleString("en-US"),
  many = (n, one) => `${num(n)} ${one}${n === 1 ? "" : "s"}`,
  still = matchMedia("(prefers-reduced-motion: reduce)").matches,
  KX = 71,
  KY = 111.2,
  R = 30,
  LINES = D.lines.length,
  at = D.buses.map((b) => [b[0] * KX, b[1] * KY]),
  km = D.lines.map(([a, b]) => [...at[a], ...at[b]]),
  grids = { safe: makeGrid(D, "safe"), tight: makeGrid(D, "tight") };
let mode = "safe",
  tool = "storm",
  grid,
  on,
  now,
  cut = 0,
  spread = 0,
  steps = 0,
  fresh = [],
  storm = null,
  hover = null,
  busy = 0;

/* ---------- drawing ---------- */
const box = [Math.min(...at.map((p) => p[0])), Math.max(...at.map((p) => p[0])), Math.min(...at.map((p) => p[1])), Math.max(...at.map((p) => p[1]))];
let W, H, S, OX, OY;
const X = (x) => OX + (x - box[0]) * S,
  Y = (y) => OY + (box[3] - y) * S;
function draw() {
  const c = $("map"),
    d = Math.min(2, devicePixelRatio || 1);
  W = c.clientWidth;
  H = c.clientHeight;
  if (c.width !== Math.round(W * d) || c.height !== Math.round(H * d)) {
    c.width = Math.round(W * d);
    c.height = Math.round(H * d);
  }
  S = Math.min((W - 50) / (box[1] - box[0]), (H - 44) / (box[3] - box[2]));
  OX = (W - (box[1] - box[0]) * S) / 2;
  OY = (H - (box[3] - box[2]) * S) / 2;
  const g = c.getContext("2d");
  g.setTransform(d, 0, 0, d, 0, 0);
  g.fillStyle = "#c7d2c8";
  g.fillRect(0, 0, W, H);
  g.strokeStyle = "#bfcbc1";
  g.lineWidth = 1;
  g.beginPath();
  for (let x = 0; x < W; x += 34) (g.moveTo(x + 0.5, 0), g.lineTo(x + 0.5, H));
  for (let y = 0; y < H; y += 34) (g.moveTo(0, y + 0.5), g.lineTo(W, y + 0.5));
  g.stroke();
  if (storm) {
    g.beginPath();
    g.arc(X(storm[0]), Y(storm[1]), R * S, 0, 7);
    g.fillStyle = "rgba(20,35,28,.2)";
    g.fill();
  }
  const big = Math.max(0.75, S * 0.72);
  g.lineCap = "round";
  D.lines.forEach(([a, b, , cap], k) => {
    const full = Math.abs(now.flow[k]) / cap;
    g.beginPath();
    g.moveTo(X(at[a][0]), Y(at[a][1]));
    g.lineTo(X(at[b][0]), Y(at[b][1]));
    if (!on[k]) {
      g.setLineDash([5, 5]);
      g.lineWidth = fresh.includes(k) ? 4 * big : 1.8 * big;
      g.strokeStyle = fresh.includes(k) ? "#c8201a" : "#14231c";
    } else {
      g.setLineDash([]);
      g.lineWidth = (D.buses[a][2] > 300 ? 3 : 1.9) * big;
      g.strokeStyle = full > 1.0005 ? "#c8201a" : full > 0.71 ? "#d58a00" : "#17694c";
    }
    g.stroke();
  });
  g.setLineDash([]);
  D.buses.forEach((_, i) => {
    const want = grid.used[i];
    if (want < 1) return;
    const lit = now.used[i] / want,
      r = (1.7 + Math.sqrt(want) * 0.2) * big;
    g.beginPath();
    g.arc(X(at[i][0]), Y(at[i][1]), r, 0, 7);
    const mix = (p, q) => Math.round(p + (q - p) * lit * lit);
    g.fillStyle = `rgb(${mix(16, 255)},${mix(22, 210)},${mix(19, 31)})`;
    g.fill();
    g.lineWidth = 1.1;
    g.strokeStyle = "#14231c";
    g.stroke();
  });
  if (hover && !busy) {
    g.strokeStyle = "#14231c";
    g.lineWidth = 2;
    if (tool === "storm") {
      g.beginPath();
      g.arc(X(hover[0]), Y(hover[1]), R * S, 0, 7);
      g.stroke();
    } else {
      const k = nearest(...hover);
      if (k >= 0) {
        const [a, b] = D.lines[k];
        g.lineWidth = 7 * big;
        g.beginPath();
        g.moveTo(X(at[a][0]), Y(at[a][1]));
        g.lineTo(X(at[b][0]), Y(at[b][1]));
        g.stroke();
      }
    }
  }
}
function nearest(x, y) {
  let best = -1,
    far = 14;
  km.forEach(([x1, y1, x2, y2], k) => {
    if (!on[k]) return;
    const dx = x2 - x1,
      dy = y2 - y1,
      t = Math.min(1, Math.max(0, ((x - x1) * dx + (y - y1) * dy) / Math.max(dx * dx + dy * dy, 1e-9))),
      d = Math.hypot(x1 + t * dx - x, y1 + t * dy - y);
    if (d < far) ((far = d), (best = k));
  });
  return best;
}

/* ---------- breaking things ---------- */
const lost = () => (add(grid.used) - add(now.used)) / 1000;
function meter() {
  const mw = lost() < 0.05 ? "0.0" : lost().toFixed(1);
  $("count").innerHTML = [...mw.padStart(4, "0")].map((c) => `<b${c === "." ? ' class="dot"' : ""}>${c}</b>`).join("");
}
function say(done) {
  if (!cut) return ($("say").textContent = "Everything is running. Yellow lamps are places drawing power. They dim when supply falls short.");
  const share = (100 * lost() * 1000) / add(grid.used),
    first = `${many(cut, "line")} ${cut === 1 ? "was" : "were"} knocked out.`,
    then = spread ? ` The power they carried pushed ${many(spread, "more line")} too far, ${steps === 1 ? "all at once" : `in ${steps} waves`}.` : done ? " Every other line took the extra load." : "",
    end = done ? (lost() < 0.05 ? " Nobody lost power." : ` ${share < 1 ? "Under 1" : Math.round(share)}% of the country’s demand is cut off.`) : "";
  $("say").textContent = first + then + end;
}
function reset() {
  busy++;
  grid = grids[mode];
  on = grid.a.map(() => true);
  now = settle(grid, on, grid.made, grid.used);
  cut = spread = steps = 0;
  fresh = [];
  storm = null;
  busy = 0;
  $("modenote").textContent = { safe: "No line is more than 70% full, so there’s space if one fails.", tight: "Lines may run 100% full. It’s cheaper, and nothing is held back." }[mode];
  draw();
  meter();
  say(true);
}
let token = 0;
async function smash(hit) {
  hit = hit.filter((k) => on[k]);
  if (!hit.length || busy) return;
  const mine = ++token,
    pause = () => new Promise((r) => setTimeout(r, still ? 0 : 620));
  busy = 1;
  hit.forEach((k) => (on[k] = false));
  cut += hit.length;
  fresh = hit;
  draw();
  say(false);
  await pause();
  for (;;) {
    if (mine !== token) return;
    now = settle(grid, on, now.made, now.used);
    const over = overloaded(grid, on, now.flow);
    draw();
    meter();
    if (!over.length) break;
    await pause();
    if (mine !== token) return;
    over.forEach((k) => (on[k] = false));
    spread += over.filter((k) => k < LINES).length;
    steps++;
    fresh = over;
    draw();
    say(false);
    await pause();
  }
  busy = 0;
  fresh = [];
  draw();
  say(true);
}
const place = (e) => {
  const r = $("map").getBoundingClientRect();
  return [box[0] + (e.clientX - r.left - OX) / S, box[3] - (e.clientY - r.top - OY) / S];
};
function strike([x, y]) {
  if (busy) return;
  if (tool === "storm") {
    const hit = struck(km, x, y, R);
    if (hit.some((k) => on[k])) storm = [x, y];
    smash(hit);
  } else {
    const k = nearest(x, y);
    if (k >= 0) smash([k]);
  }
}
$("map").onclick = (e) => strike(place(e));
$("map").onpointermove = (e) => {
  if (e.pointerType === "touch" || busy) return;
  hover = place(e);
  draw();
};
$("map").onpointerleave = () => ((hover = null), draw());
const restart = () => (token++, (busy = 0), reset());
$("fix").onclick = restart;
$("worst").onclick = () => {
  restart();
  const list = T[mode][tool === "storm" ? "storm" : "lost"],
    k = list.indexOf(Math.max(...list));
  if (tool === "storm") strike(at[k]);
  else smash([k]);
};
document.querySelectorAll("[name=mode]").forEach((r) => (r.onchange = () => ((mode = r.value), restart())));
document.querySelectorAll("[name=tool]").forEach((r) => (r.onchange = () => ((tool = r.value), restart())));

/* ---------- every storm ---------- */
function storms() {
  const c = $("storms"),
    d = Math.min(2, devicePixelRatio || 1),
    w = c.clientWidth,
    h = c.clientHeight,
    small = w < 700,
    g = c.getContext("2d");
  c.width = w * d;
  c.height = h * d;
  g.scale(d, d);
  const top = 21,
    x = (v) => 8 + (v / top) * (w - 24),
    tall = h / 2 - 48,
    pile = (r) => Math.max(...["safe", "tight"].flatMap((m) => Object.values(T[m].storm.reduce((o, v) => ((o[Math.round(x(v / 1000) / (r * 2))] ??= 0), o[Math.round(x(v / 1000) / (r * 2))]++, o), {}))));
  let r = 4.4;
  while (r > 1 && pile(r) * r * 2 > tall) r -= 0.1;
  g.font = `700 ${small ? 15 : 19}px Board`;
  ["safe", "tight"].forEach((m, row) => {
    const base = row ? h - 34 : h / 2 - 34,
      heap = {};
    g.fillStyle = "#14231c";
    g.textAlign = "left";
    g.fillText(row ? "Right to the limit" : "Room to spare", x(small ? 9 : 5.5), base - (h / 2) * 0.5);
    g.fillStyle = row ? "#c8201a" : "#17694c";
    for (const mw of [...T[m].storm].sort((a, b) => a - b)) {
      const bin = Math.round(x(mw / 1000) / (r * 2)),
        n = (heap[bin] = (heap[bin] ?? 0) + 1);
      g.beginPath();
      g.arc(bin * r * 2, base - r - (n - 1) * r * 2, r - 0.35, 0, 7);
      g.fill();
    }
    g.fillStyle = "#14231c";
    g.fillRect(0, base, w, 2);
  });
  g.font = `500 ${small ? 14 : 17}px Board`;
  for (const v of [0, 5, 10, 15, 20]) {
    g.textAlign = v ? "center" : "left";
    g.fillText(v ? `${v} GW` : "0", v ? x(v) : 2, h - 10);
  }
  const mean = (m) => (add(T[m].storm) / T[m].storm.length / 1000).toFixed(1),
    bad = (m) => T[m].storm.filter((v) => v > 10000).length,
    lines = (m) => T[m].spread.filter((v) => v > 0).length;
  $("stormtext").textContent = `One dot is one storm. There are ${T.safe.storm.length}, one centred on each place on the map, and each was run on both nights. With lines run right to the limit, a storm cuts off ${mean("tight")} GW on average instead of ${mean("safe")}, and ${bad("tight")} of them cut off more than 10 GW. With room to spare, ${bad("safe") || "none"} did. Single lines show the same thing: breaking one sets off more failures for ${lines("tight")} of the ${LINES} lines, against ${lines("safe")}.`;
  c.setAttribute("aria-label", $("stormtext").textContent);
}

/* ---------- the bill ---------- */
{
  const a = D.modes.safe,
    b = D.modes.tight,
    m = (v) => `€${(v / 1e6).toFixed(1)} million`,
    COL = { "Brown Coal": "Brown coal", "Hard Coal": "Hard coal", "Wind Onshore": "Wind on land", "Wind Offshore": "Wind at sea", "Run of River": "River hydro", Nuclear: "Nuclear", Gas: "Gas" },
    top = Math.max(...Object.keys(COL).flatMap((k) => [a.fuel[k], b.fuel[k]])),
    bar = (v, c) => `<i style="--w:${(78 * v) / top}%;--c:${c}">${num(v / 1000)}</i>`;
  $("billtext").textContent = `Keeping lines at 70% means some cheap power can’t get to where it’s needed, so dearer stations run instead, mostly burning hard coal. That adds ${Math.round((100 * (a.cost - b.cost)) / b.cost)}% to the day’s running costs.`;
  $("bill").innerHTML = `<div><strong style="color:#17694c">${m(a.cost)}</strong>a day with room to spare</div><div><strong style="color:#c8201a">${m(b.cost)}</strong>a day right to the limit</div>`;
  $("fuel").innerHTML = `<p>Power made over the day, in gigawatt-hours</p>` + Object.entries(COL).map(([k, n]) => `<div>${n}<span>${bar(a.fuel[k], "#17694c")}${bar(b.fuel[k], "#c8201a")}</span></div>`).join("");
}
document.fonts.load("700 20px Board").then(() => document.fonts.ready).then(() => {
  reset();
  storms();
});
let wide = innerWidth;
addEventListener("resize", () => {
  draw();
  if (innerWidth !== wide) ((wide = innerWidth), storms());
});

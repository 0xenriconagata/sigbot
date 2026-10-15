"use strict";
// The sigbot dashboard (Plan 2c). Every 2 s the page asks /api/version whether the bot's database changed; when it
// did (or every 30 s), it reads the open tab again. Ages count up here between reads, against the server's clock.
// Charts are SVG drawn by this file: no library, nothing from other sites (the page's CSP forbids both).

const POLL_MS = 2000;
const REFRESH_MS = 30000;
const LABELS = {arb: "Baskets", fav: "Favourites", conv: "Fair value"};
const KEYS = ["arb", "fav", "conv"];
const OPEN_NOTE = {arb: "locked in held baskets", fav: "held to settlement, at the bid", conv: "open positions"};
const REASONS = {
  "arb-entry": "basket entry", "arb-exit": "basket exit", "arb-repair": "basket repair",
  "arb-unwind": "basket unwind", "fav-entry": "favourite entry", "fav-exit": "favourite exit",
  "fav-stop": "favourite stop", "conv-entry": "fair-value entry", "conv-half": "fair-value half exit",
  "conv-exit": "fair-value exit", "conv-stop": "fair-value stop", "conv-time": "fair-value time limit",
};
const RANGES = {"1d": 86400, "7d": 7 * 86400, all: Infinity};
const S = {
  mode: null, tab: "overview", seen: null, loadedAt: 0, offset: 0, status: null, feed: null, data: {},
  range: "7d", filters: {race: "", strategy: "", reason: "", from: ""},
};

const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g,
  (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
const num = (v, d = 0) => v == null || v === "" || !Number.isFinite(Number(v)) ? "—"
  : Number(v).toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d});
function signed(v, d = 0) {
  if (v == null || !Number.isFinite(v)) return "—";
  const zero = Number(Math.abs(v).toFixed(d)) === 0;
  return (zero ? "" : v > 0 ? "+" : "−") + num(Math.abs(v), d);
}
const tone = (v) => v == null || Math.abs(v) < 0.5 ? "" : v > 0 ? "pos" : "neg";
const why = (r) => REASONS[r] || (String(r).startsWith("settled-") ? "settled " + r.slice(8).toUpperCase() : r);
const utc = (ts) => new Date(ts * 1000).toISOString();
const stamp = (ts) => utc(ts).slice(5, 16).replace("T", " ");
const serverNow = () => Date.now() / 1000 + S.offset;
const uniq = (xs) => [...new Set(xs)].sort();

function ago(ts) {
  const s = Math.max(0, serverNow() - ts);
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} d`;
}
const agoSpan = (ts) => ts ? `<span data-ago="${ts}">${ago(ts)}</span>` : "—";

function banner(text) {
  const el = $("#banner");
  el.textContent = text;
  el.hidden = !text;
}

const failed = (part) => part && part.error
  ? `<p class="empty">This part couldn't be worked out (${esc(part.error)}). The rest of the page is unaffected.</p>`
  : "";

async function getJSON(url) {
  const r = await fetch(url, {cache: "no-store"});
  const body = await r.json().catch(() => ({error: `HTTP ${r.status}`}));
  if (!r.ok) throw Object.assign(new Error(body.error || `HTTP ${r.status}`), {status: r.status});
  return body;
}

async function poll() {
  try {
    const v = await getJSON("/api/version");
    S.offset = v.now - Date.now() / 1000;
    if (S.mode === null) setMode(v.live_begun ? "live" : "paper", false);
    if (v.bot === null) {
      banner("The bot hasn't created its records yet. This page checks again every 2 seconds.");
    } else if (v.bot !== S.seen || Date.now() - S.loadedAt > REFRESH_MS) {
      await load();
      S.seen = v.bot;
    }
    document.body.classList.remove("stale");
  } catch (e) {
    document.body.classList.add("stale");
    banner(e.status ? `The dashboard answered ${e.status} (${e.message}). Trying again.`
      : "Can't reach the dashboard. Is the SSH tunnel open? The numbers below are from the last update.");
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

async function load() {
  const tab = S.tab, mode = S.mode;
  const d = await getJSON(`/api/${tab}?mode=${mode}`);
  if (tab !== S.tab || mode !== S.mode) return;  // switched while it loaded: that view loads itself
  S.data[tab] = d;
  S.loadedAt = Date.now();
  S.status = d.status;
  S.feed = d.feed;
  RENDER[tab](d);
  paintHeader();
  banner("");
  $("#updated").textContent = "updated " + utc(d.now).slice(11, 19) + " UTC";
}

function refresh() {
  load().catch((e) => banner(`Couldn't read this view (${e.message}). Trying again.`));
}

function setMode(mode, reload = true) {
  S.mode = mode;
  S.data = {};
  document.querySelectorAll("[data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
  if (reload) refresh();
}

function showTab(tab) {
  S.tab = tab;
  document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tab)));
  for (const t of ["overview", "trades", "results"]) $(`#tab-${t}`).hidden = t !== tab;
  if (S.data[tab]) RENDER[tab](S.data[tab]);
  if (S.mode) refresh();
}

function pill(sel, kind, text) {
  const el = $(sel);
  el.className = "pill " + kind;
  el.textContent = text;
}

function paintHeader() {
  const st = S.status, feed = S.feed;
  if (st && st.error) pill("#bot", "bad", `status unavailable (${st.error})`);
  else if (st) {
    const age = st.last_cycle == null ? null : serverNow() - st.last_cycle;
    const state = age == null || age > st.stopped_s ? "stopped" : age > st.running_s ? "late" : "running";
    pill("#bot", {running: "good", late: "warn", stopped: "bad"}[state],
      st.last_cycle == null ? "stopped · no cycle recorded" : `${state} · last cycle ${ago(st.last_cycle)} ago`);
    pill("#stage", "info", `stage ${st.stage}`);
    const flags = [st.paused && "paused", st.stop_on && "stopped from Telegram", st.kill && "KILL file",
      st.loss_stopped && "loss stop on"].filter(Boolean);
    $("#flags").innerHTML = flags.map((f) => `<span class="pill bad">${esc(f)}</span>`).join("");
  }
  if (feed && feed.error) pill("#feed", "warn", `feed unknown (${feed.error})`);
  else if (feed && feed.state === "not installed") pill("#feed", "", "feed not installed");
  else if (feed) {
    const silent = feed.last == null || serverNow() - feed.last > feed.silent_s;
    pill("#feed", silent ? "warn" : "", silent ? "feed silent" + (feed.last ? ` for ${ago(feed.last)}` : "")
      : "feed recording");
  }
}

function table(cols, rows, empty) {
  if (!rows.length) return `<p class="empty">${esc(empty)}</p>`;
  const head = cols.map((c) => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("");
  const body = rows.map((r) => "<tr>" + cols.map((c) =>
    `<td class="${c.num ? "num " : ""}${c.cls ? c.cls(r) : ""}">${c.html ? c.html(r) : esc(c.get(r))}</td>`).join("")
    + "</tr>").join("");
  return `<div class="scroll"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

const TRADE_COLS = [
  {label: "Time (UTC)", html: (t) => `<span title="${esc(utc(t.ts))}">${esc(stamp(t.ts))}</span>`},
  {label: "Race", get: (t) => t.race},
  {label: "Strategy", get: (t) => LABELS[t.strategy] || t.strategy},
  {label: "Why", get: (t) => why(t.reason) + (t.contested ? " · contested" : "")},
  {label: "Trade", get: (t) => `${t.action} ${String(t.side).toUpperCase()}`},
  {label: "Qty", num: true, get: (t) => num(t.qty)},
  {label: "Price", num: true, get: (t) => num(t.price, 3)},
  {label: "Fair", num: true, get: (t) => num(t.fair, 3)},
  {label: "Profit", num: true, cls: (t) => tone(t.profit), get: (t) => t.action === "sell" ? signed(t.profit) : ""},
];
const POSITION_COLS = [
  {label: "Race", get: (p) => p.race},
  {label: "Strategy", get: (p) => LABELS[p.strategy] || p.strategy},
  {label: "Side", get: (p) => p.strategy === "arb" ? `NO × ${p.legs} legs` : String(p.side).toUpperCase()},
  {label: "Qty", num: true, get: (p) => num(p.qty)},
  {label: "Paid", num: true, get: (p) => num(p.avg, 3) + (p.strategy === "arb" ? " / set" : "")},
  {label: "Now", num: true, get: (p) => p.strategy === "arb" ? "locked" : num(p.now, 3)},
  {label: "Profit", num: true, cls: (p) => tone(p.pnl), get: (p) => signed(p.pnl)},
  {label: "Held", num: true, html: (p) => agoSpan(p.opened_at)},
];
const ORDER_COLS = [
  {label: "Placed", get: (o) => stamp(o.placed_at)},
  {label: "Race", get: (o) => o.race},
  {label: "Order", get: (o) => `${o.action} ${String(o.side).toUpperCase()}`},
  {label: "Qty", num: true, get: (o) => num(o.qty)},
  {label: "Limit", num: true, get: (o) => num(o.limit, 3)},
  {label: "State", get: (o) => o.state},
];
const DAY_COLS = [
  {label: "Day", get: (r) => r.day},
  {label: "Baskets", num: true, cls: (r) => tone(r.arb), get: (r) => signed(r.arb)},
  {label: "Favourites", num: true, cls: (r) => tone(r.fav), get: (r) => signed(r.fav)},
  {label: "Fair value", num: true, cls: (r) => tone(r.conv), get: (r) => signed(r.conv)},
  {label: "Total", num: true, cls: (r) => tone(r.arb + r.fav + r.conv), get: (r) => signed(r.arb + r.fav + r.conv)},
];
const TRIP_COLS = [
  {label: "Opened", get: (t) => stamp(t.opened)},
  {label: "Closed", get: (t) => stamp(t.closed)},
  {label: "Race", get: (t) => t.race},
  {label: "Side", get: (t) => String(t.side).toUpperCase()},
  {label: "Qty", num: true, get: (t) => num(t.qty)},
  {label: "Ended", get: (t) => t.ending},
  {label: "Profit", num: true, cls: (t) => tone(t.profit), get: (t) => signed(t.profit)},
];
const BASKET_COLS = [
  {label: "Race", get: (b) => b.race},
  {label: "Legs", num: true, get: (b) => num(b.legs)},
  {label: "Sets", num: true, get: (b) => num(b.sets)},
  {label: "Cost", num: true, get: (b) => num(b.cost)},
  {label: "Locked profit", num: true, cls: (b) => tone(b.locked), get: (b) => signed(b.locked)},
  {label: "Held", num: true, html: (b) => agoSpan(b.opened_at)},
];

function niceTicks(lo, hi, n) {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw)), f = raw / mag;
  const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step);
  return out;
}

function lineChart(el, points, base) {
  if (points.length < 2) {
    el.innerHTML = `<p class="empty">The chart starts after the first 5-minute snapshot.</p>`;
    return;
  }
  const W = 800, H = 220, L = 64, R = 12, T = 12, B = 26;
  const ys = points.map((p) => p[1]).concat(base == null ? [] : [base]);
  const x0 = points[0][0], x1 = points[points.length - 1][0];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.1 || Math.max(1, Math.abs(hi) * 0.001);
  lo -= pad;
  hi += pad;
  const X = (t) => L + (t - x0) / (x1 - x0 || 1) * (W - L - R);
  const Y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  let svg = niceTicks(lo, hi, 4).map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/>`
    + `<text class="axis" x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(num(v))}</text>`).join("");
  svg += [x0, (x0 + x1) / 2, x1].map((t, i) => `<text class="axis" x="${X(t)}" y="${H - 6}" `
    + `text-anchor="${["start", "middle", "end"][i]}">${esc(stamp(t))}</text>`).join("");
  if (base != null) {
    svg += `<line class="base" x1="${L}" x2="${W - R}" y1="${Y(base)}" y2="${Y(base)}"/>`
      + `<text class="axis" x="${W - R}" y="${Y(base) - 5}" text-anchor="end">start ${esc(num(base))}</text>`;
  }
  const d = points.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  svg += `<path class="line" d="${d}"/><line class="cross" y1="${T}" y2="${H - B}" visibility="hidden"/>`
    + `<circle class="dot" r="4" visibility="hidden"/>`
    + `<rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Account value over time">${svg}</svg>`
    + `<div class="tip" hidden></div>`;
  hover(el, points, X, Y, W, H);
}

function hover(el, points, X, Y, W, H) {
  const svg = el.querySelector("svg"), hit = svg.querySelector(".hit"), cross = svg.querySelector(".cross");
  const dot = svg.querySelector(".dot"), tip = el.querySelector(".tip");
  hit.addEventListener("mousemove", (ev) => {
    const box = svg.getBoundingClientRect(), vx = (ev.clientX - box.left) / box.width * W;
    let best = points[0];
    for (const p of points) if (Math.abs(X(p[0]) - vx) < Math.abs(X(best[0]) - vx)) best = p;
    const px = X(best[0]), py = Y(best[1]);
    cross.setAttribute("x1", px);
    cross.setAttribute("x2", px);
    cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", px);
    dot.setAttribute("cy", py);
    dot.setAttribute("visibility", "visible");
    tip.innerHTML = `${esc(stamp(best[0]))} UTC<br><strong>${esc(num(best[1]))}</strong>`;
    tip.hidden = false;
    // CSSOM writes: the page's CSP allows them (it blocks style attributes in markup)
    tip.style.left = Math.min(Math.max(px / W * box.width, 70), box.width - 70) + "px";
    tip.style.top = (py / H * box.height - 8) + "px";
  });
  hit.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    dot.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
}

function dayChart(el, days) {
  if (!days.length) {
    el.innerHTML = `<p class="empty">No realized profit yet.</p>`;
    return;
  }
  const W = 800, H = 220, L = 64, R = 12, T = 12, B = 26, keys = KEYS;
  const vals = days.flatMap((d) => keys.map((k) => d[k] || 0));
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (hi - lo < 1) hi = lo + 1;
  const pad = (hi - lo) * 0.08;
  if (lo < 0) lo -= pad;
  hi += pad;
  const Y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  const band = (W - L - R) / days.length, bw = Math.max(2, Math.min(24, band * 0.8 / keys.length));
  const every = Math.ceil(days.length / 10);
  let svg = niceTicks(lo, hi, 4).map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/>`
    + `<text class="axis" x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(num(v))}</text>`).join("");
  days.forEach((d, i) => {
    const cx = L + band * (i + 0.5);
    keys.forEach((k, j) => {
      const v = d[k] || 0, y = Math.min(Y(v), Y(0)), h = Math.max(v ? 1 : 0, Math.abs(Y(v) - Y(0)));
      const x = cx - (keys.length * bw + (keys.length - 1) * 2) / 2 + j * (bw + 2);  // 2 px gaps between the bars
      svg += `<rect class="s-${k}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" `
        + `height="${h.toFixed(1)}" rx="2"><title>${esc(d.day)} · ${LABELS[k]}: ${esc(signed(v))}</title></rect>`;
    });
    if (i % every === 0) svg += `<text class="axis" x="${cx}" y="${H - 6}" text-anchor="middle">${esc(d.day.slice(5))}</text>`;
  });
  svg += `<line class="axisline" x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}"/>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Realized profit per day, by strategy">${svg}</svg>`;
}

function tiles(a, score) {
  if (failed(a)) return failed(a);
  const tile = (label, value, note, cls = "") => `<div class="tile"><div class="label">${esc(label)}</div>`
    + `<div class="value ${cls}">${value}</div><div class="note">${note}</div></div>`;
  const sc = score && !score.error ? score : null;
  return [
    tile("Account value", num(a.value), a.change == null ? "counted from the first live snapshot"
      : `<span class="${tone(a.change)}">${signed(a.change)}</span> since the start (${num(a.start)})`),
    tile("Today", signed(a.today), a.loss_stop == null ? "baseline taken at 00:00 UTC"
      : `loss stop at ${signed(a.loss_stop)}`, tone(a.today)),
    tile("Money at work", num(a.at_work), a.cap == null ? "no stage cap here" : `of the ${num(a.cap)} cap`),
    tile("Cash", num(a.cash), `floor ${num(a.floor)}` + (a.owner_positions ? ` · your own positions: ${a.owner_positions}` : "")),
    tile("Smart Score", sc ? num(sc.score, 2) : "—", sc ? `rank ${num(sc.rank)} of ${num(sc.total)}`
      + (sc.elite ? " · elite" : "") : "saved daily at 00:00 UTC"),
  ].join("");
}

function tripLine(t) {
  if (!t.count) return "No fair-value round trip closed yet.";
  const ends = Object.entries(t.endings).map(([k, n]) => `${n} ${esc(k)}`).join(" · ");
  return `Fair-value round trips closed: ${t.count} (${ends}) · win rate ${Math.round(t.win_rate * 100)}%`;
}

function strategies(s, trips) {
  const rows = KEYS.map((k) => ({k, ...s[k], total: s[k].realized + s[k].open}));
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.total)));
  return rows.map((r) => `<div class="hbar"><span>${LABELS[r.k]}</span><span class="${tone(r.total)}">`
    + `${signed(r.total)}</span></div><svg class="track" viewBox="0 0 100 8" preserveAspectRatio="none" `
    + `aria-hidden="true"><rect class="track-bg" width="100" height="8" rx="2"/><rect class="s-${r.k}" `
    + `width="${(Math.abs(r.total) / max * 100).toFixed(1)}" height="8" rx="2"/></svg><div class="note">realized `
    + `${signed(r.realized)} · ${OPEN_NOTE[r.k]} ${signed(r.open)}`
    + (r.k === "fav" ? ` · expected at settlement ${signed(r.expected)}` : "") + `</div>`
  ).join("") + (failed(trips) || `<p class="note">${tripLine(trips)}</p>`);
}

function gateHtml(g) {
  if (g === null) return `<p class="muted">live80 is the last stage.</p>`;
  if (failed(g)) return failed(g);
  const verdict = g.open === true ? "open" : g.open === false ? "closed" : "check with sigbot gate";
  const mark = (ok) => ok === true ? `<span class="pos">ok</span>` : ok === false ? `<span class="neg">not yet</span>`
    : `<span class="muted">?</span>`;
  return `<p>Next gate, ${esc(g.stage)}: <strong>${verdict}</strong></p><ul class="checks">`
    + g.checks.map((c) => `<li>${mark(c.ok)} ${esc(c.text)}</li>`).join("") + "</ul>";
}

function health(h) {
  const events = h.events.map((e) => `<li><span class="muted">${esc(stamp(e.ts))}</span> `
    + `<span class="${e.level === "error" ? "neg" : "warn"}">${esc(e.level)}</span> ${esc(e.kind)}: `
    + `${esc(e.message)}</li>`).join("");
  return `<p>Errors in the last 24 h: <strong class="${h.errors ? "neg" : "pos"}">${h.errors}</strong> · `
    + `warnings ${h.warnings}</p>` + (events ? `<ul class="events">${events}</ul>` : "")
    + `<p>Orders on the book: ${h.orders.length}</p>` + (h.orders.length ? table(ORDER_COLS, h.orders, "") : "")
    + gateHtml(h.gate);
}

function dailyLast(points) {
  const by = new Map();
  for (const [ts, v] of points) by.set(utc(ts).slice(0, 10), v);
  return [...by.entries()].reverse();
}

function renderEquity() {
  const d = S.data.overview;
  if (!d) return;
  const el = $("#equity-chart");
  if (failed(d.equity)) {
    el.innerHTML = failed(d.equity);
    return;
  }
  const from = serverNow() - RANGES[S.range];
  const pts = d.equity.filter((p) => p[0] >= from);
  const a = d.account && !d.account.error ? d.account : null;
  if (a) pts.push([d.now, a.value]);
  lineChart(el, pts, a ? a.start : null);
  $("#equity-table").innerHTML = table([{label: "Day (UTC)", get: (r) => r[0]},
    {label: "Last snapshot", num: true, get: (r) => num(r[1])}], dailyLast(d.equity), "No snapshots yet.");
}

function renderOverview(d) {
  $("#tiles").innerHTML = tiles(d.account, d.smart_score);
  renderEquity();
  $("#positions").innerHTML = failed(d.positions) || table(POSITION_COLS, d.positions, "Nothing held.");
  $("#recent").innerHTML = failed(d.recent) || table(TRADE_COLS, d.recent, "No trades yet.");
  $("#strategies").innerHTML = failed(d.strategies) || strategies(d.strategies, d.round_trips);
  $("#health").innerHTML = failed(d.health) || health(d.health);
}

function fillSelect(sel, values, current, all, label = (v) => v) {
  const el = $(sel);
  el.innerHTML = `<option value="">${esc(all)}</option>`
    + values.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join("");
  el.value = values.includes(current) ? current : "";
  return el.value;
}

function renderTrades(d) {
  const all = d.trades, f = S.filters;
  f.race = fillSelect("#f-race", uniq(all.map((t) => t.race)), f.race, "All races");
  f.strategy = fillSelect("#f-strategy", uniq(all.map((t) => t.strategy)), f.strategy, "All strategies",
    (k) => LABELS[k] || k);
  f.reason = fillSelect("#f-reason", uniq(all.map((t) => t.reason)), f.reason, "All reasons", why);
  const from = f.from ? Date.parse(f.from + "T00:00:00Z") / 1000 : null;
  const rows = all.filter((t) => (!f.race || t.race === f.race) && (!f.strategy || t.strategy === f.strategy)
    && (!f.reason || t.reason === f.reason) && (from == null || t.ts >= from));
  const total = rows.reduce((s, t) => s + (t.profit || 0), 0);
  $("#trades-count").textContent = `${rows.length} trades shown · realized ${signed(total)}`
    + (d.total > all.length ? ` (the newest ${all.length} of ${d.total})` : "");
  $("#trades-table").innerHTML = table(TRADE_COLS, rows, "No trades match these filters.");
}

function totals(d) {
  const r = d.realized, p = d.practice, l = d.live;
  const lines = [`Realized: baskets ${signed(r.arb)} · favourites ${signed(r.fav)} · fair value ${signed(r.conv)}`];
  if (p && p.error) lines.push(`Practice figures unavailable (${esc(p.error)})`);
  else if (p) {
    lines.push(`Round trips: uncontested ${signed(p.trips.uncontested)} · contested ${signed(p.trips.contested)}`);
    lines.push(`Locked in baskets: uncontested ${signed(p.locked.uncontested)} · contested `
      + signed(p.locked.contested));
    lines.push(p.checked ? `Contested fills: ${p.contested} of ${p.checked} `
      + `(${Math.round(p.contested / p.checked * 100)}%); practice profit on those is optimistic`
      : "Contested fills: none checked yet");
    lines.push(`<strong>Uncontested simulated P&amp;L: <span class="${tone(p.uncontested_pnl)}">`
      + `${signed(p.uncontested_pnl)}</span></strong> (what the live10 gate reads)`);
  }
  if (l && l.error) lines.push(`Live profit unavailable (${esc(l.error)})`);
  else if (l) lines.push(`<strong>Live P&amp;L as the gates count it: <span class="${tone(l.pnl)}">`
    + `${signed(l.pnl)}</span></strong>`);
  return lines.map((x) => `<p>${x}</p>`).join("");
}

function renderResults(d) {
  $("#days-legend").innerHTML = KEYS.map((k) =>
    `<span><span class="swatch s-${k}"></span>${LABELS[k]}</span>`).join("");
  dayChart($("#days-chart"), d.days);
  $("#days-table").innerHTML = table(DAY_COLS, d.days.slice().reverse(), "No realized profit yet.");
  $("#totals").innerHTML = totals(d);
  const t = d.round_trips;
  $("#trip-stats").innerHTML = t.count ? `<p>${tripLine(t)}</p><p>Average win <span class="pos">`
    + `${signed(t.avg_win)}</span> · average loss <span class="neg">${signed(t.avg_loss)}</span> · ${t.wins} won, `
    + `${t.losses} lost, ${t.count - t.wins - t.losses} even</p>` : `<p class="empty">No fair-value round trip `
    + "closed yet.</p>";
  $("#trips").innerHTML = table(TRIP_COLS, t.list, "None yet.");
  $("#baskets").innerHTML = table(BASKET_COLS, d.baskets, "No basket held.");
}

const RENDER = {overview: renderOverview, trades: renderTrades, results: renderResults};

setInterval(() => {
  paintHeader();
  document.querySelectorAll("[data-ago]").forEach((el) => { el.textContent = ago(Number(el.dataset.ago)); });
}, 1000);

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  document.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => {
    S.range = b.dataset.range;
    document.querySelectorAll("[data-range]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    renderEquity();
  }));
  for (const [id, key] of [["#f-race", "race"], ["#f-strategy", "strategy"], ["#f-reason", "reason"],
    ["#f-from", "from"]]) {
    $(id).addEventListener("change", (e) => {
      S.filters[key] = e.target.value;
      if (S.data.trades) renderTrades(S.data.trades);
    });
  }
  poll();
});

/* Lightweight canvas chart: candles, moving averages, bases, pivot, marks, volume. */
(function () {
  "use strict";

  function css(name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  function sma(a, n) {
    const out = new Array(a.length).fill(null);
    let s = 0;
    for (let i = 0; i < a.length; i++) {
      s += a[i];
      if (i >= n) s -= a[i - n];
      if (i >= n - 1) out[i] = s / n;
    }
    return out;
  }

  function ema(a, n) {
    const out = new Array(a.length).fill(null);
    const k = 2 / (n + 1);
    let e = null;
    for (let i = 0; i < a.length; i++) {
      e = e === null ? a[i] : a[i] * k + e * (1 - k);
      if (i >= n - 1) out[i] = e;
    }
    return out;
  }

  function line(name, c) {
    const n = parseInt(name.slice(3), 10);
    return name.startsWith("ema") ? ema(c, n) : sma(c, n);
  }

  function fmtNum(x) {
    if (x === null || x === undefined) return "—";
    if (x >= 1e7) return (x / 1e7).toFixed(2) + "cr";
    if (x >= 1e5) return (x / 1e5).toFixed(2) + "L";
    if (x >= 1e3) return (x / 1e3).toFixed(1) + "k";
    return String(Math.round(x));
  }

  function niceTicks(lo, hi, count) {
    const span = hi - lo;
    if (span <= 0) return [lo];
    const raw = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const steps = [1, 2, 2.5, 5, 10];
    let step = mag;
    for (const s of steps) { if (s * mag >= raw) { step = s * mag; break; } }
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(+v.toFixed(6));
    return out;
  }

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const niceDate = (s) => +s.slice(8, 10) + " " + MONTHS[+s.slice(5, 7) - 1] + " " + s.slice(0, 4);
  const fmtP = (x) => (x === null || x === undefined || !isFinite(x) ? "—" : x >= 1000 ? x.toFixed(1) : x.toFixed(2));
  const maName = (n) => n.toUpperCase().replace(/^(SMA|EMA)(\d+)/, (_, a, b) => (a === "SMA" ? "MA" : "EMA") + b);

  /** The visible window: opts.end (last bar shown, default the latest) and opts.bars. */
  function view(N, opts) {
    const bars = Math.max(10, Math.min(N, Math.round(opts.bars || 190)));
    // a short history (a new listing on weekly / monthly) keeps at least 10 slots wide, but never reads past its last bar
    const end = Math.min(N - 1, Math.max(bars - 1, opts.end === undefined || opts.end === null ? N - 1 : Math.round(opts.end)));
    return { bars, end, i0: Math.max(0, end - bars + 1) };
  }

  function pill(ctx, x, y, w, h, r, fill) {
    ctx.fillStyle = fill; ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r); else ctx.rect(x, y, w, h);
    ctx.fill();
  }

  /**
   * draw(canvas, d, opts)
   *  d: {dates[], o[], h[], l[], c[], v[], bases[], marks{sq,fp,so}, hv{}, cons[]}
   *  opts: {bars, end, lines:["sma50","sma200"], pivot, showBases, showCons, compact, log, hover:{i, y}}
   */
  function draw(canvas, d, opts) {
    opts = opts || {};
    canvas._re = () => draw(canvas, d, opts);     // app.js calls this when the window changes size
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W || !H) return;
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) { canvas.width = W * dpr; canvas.height = H * dpr; }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const col = {
      up: css("--up", "#16a34a"), down: css("--down", "#dc2626"), grid: css("--grid", "#eef0f3"),
      text: css("--muted", "#6b7280"), ink: css("--ink", "#111827"), base: css("--base", "#16a34a"),
      inner: css("--inner", "#6b7280"), pivot: css("--pivot", "#15803d"), squat: css("--squat", "#d97706"),
      bg: css("--card", "#ffffff"), onTag: css("--on-fill", "#ffffff"), ma: [css("--ma1", "#2563eb"), css("--ma2", "#9ca3af"), css("--ma3", "#db2777"), css("--ma4", "#f59e0b")],
    };
    const N = d.c.length;
    if (!N) return;
    const { bars, end: i1, i0 } = view(N, opts);
    opts._view = { bars, end: i1 };
    if (!d._lines) d._lines = {};
    const lines = (opts.lines || ["sma50", "sma200"]).map((n) => ({ name: n, v: d._lines[n] || (d._lines[n] = line(n, d.c)) }));

    // a line keeps its colour when another one is switched off: short average blue, long one orange
    const maCol = (name, k) => col.ma[{ ema9: 0, sma50: 0, ema21: 1, sma200: 1 }[name] ?? k % col.ma.length];

    const big = !opts.compact;
    const padR = big ? 64 : 46, padL = 4, padT = big ? 26 : 14, axisH = 18;
    const volH = Math.round((H - padT - axisH) * (big ? 0.18 : 0.18));
    const priceH = H - padT - axisH - volH - 4;
    const plotW = W - padL - padR;
    const bw = plotW / bars;

    // ---- price range (what is visible)
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i <= i1; i++) { lo = Math.min(lo, d.l[i]); hi = Math.max(hi, d.h[i]); }
    const span0 = hi - lo;
    if (opts.pivot && opts.pivot < hi + span0 * 0.35 && opts.pivot > lo - span0 * 0.35) { hi = Math.max(hi, opts.pivot); lo = Math.min(lo, opts.pivot); }
    const pad = (hi - lo) * 0.07;
    hi += pad; lo -= pad;
    const useLog = opts.log && lo > 0;
    const ty = (p) => (useLog ? padT + (Math.log(hi) - Math.log(p)) / (Math.log(hi) - Math.log(lo)) * priceH : padT + (hi - p) / (hi - lo) * priceH);
    const fy = (y) => (useLog ? Math.exp(Math.log(hi) - (y - padT) / priceH * (Math.log(hi) - Math.log(lo))) : hi - (y - padT) / priceH * (hi - lo));
    const tx = (i) => padL + (i - i0 + 0.5) * bw;
    let vmax = 0;
    for (let i = i0; i <= i1; i++) vmax = Math.max(vmax, d.v[i] || 0);
    const vTop = padT + priceH + 4;
    const vy = (v) => vTop + volH - (vmax ? v / vmax * volH : 0);
    const inView = (i) => i >= i0 && i <= i1;

    ctx.save();
    ctx.beginPath(); ctx.rect(padL, 0, plotW, H); ctx.clip();
    // ---- grid
    ctx.strokeStyle = col.grid; ctx.lineWidth = 1;
    const yt = niceTicks(lo, hi, big ? 7 : 4);
    for (const t of yt) { const y = Math.round(ty(t)) + 0.5; ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke(); }
    // month grid + labels (thinned to fit)
    const monthIdx = [];
    let lastM = -1;
    for (let i = i0; i <= i1; i++) {
      const dt = d.dates[i]; if (!dt) continue;
      const m = +dt.slice(5, 7);
      if (m !== lastM && lastM !== -1) monthIdx.push(i);
      lastM = m;
    }
    const fit = Math.max(1, Math.floor(plotW / 60)), every = Math.max(1, Math.ceil(monthIdx.length / fit));
    // long charts: always the same months of the year, January among them, so every year is named
    const step = every > 2 ? [3, 4, 6, 12, 24, 36, 60].find((s) => monthIdx.length / s <= fit) || 120 : 0;
    const named = (i, k) => { if (!step) return k % every === 0; const y = +d.dates[i].slice(0, 4), m = +d.dates[i].slice(5, 7) - 1; return step <= 12 ? m % step === 0 : m === 0 && y % (step / 12) === 0; };
    monthIdx.forEach((i, k) => {
      if (!named(i, k)) return;
      const x = Math.round(tx(i) - bw / 2) + 0.5;
      ctx.strokeStyle = col.grid; ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, vTop + volH); ctx.stroke();
    });

    // labels never sit on top of each other: on small charts one that has no room is left out
    const small = !big && H < 180, taken = [], labels = [];
    const room = (x, y, w, h) => !taken.some((r) => x < r[0] + r[2] + 3 && x + w + 3 > r[0] && y < r[1] + r[3] + 1 && y + h + 1 > r[1]);

    // ---- bases
    if (opts.showBases !== false) {
      for (const b of d.bases || []) {
        if (b.b < i0 || b.a > i1) continue;
        const x1 = tx(Math.max(b.a, i0 - 1)) - bw / 2, x2 = tx(Math.min(b.b, i1 + 1)) + bw / 2;
        const y1 = ty(b.p), y2 = ty(b.lo);
        const inner = b.lvl > 1;
        const c = inner ? col.inner : col.base;
        ctx.globalAlpha = b.forming ? 0.10 : 0.06;
        ctx.fillStyle = c; ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
        ctx.globalAlpha = 0.85;
        ctx.setLineDash([3, 3]); ctx.strokeStyle = c; ctx.lineWidth = 1;
        ctx.strokeRect(Math.round(x1) + 0.5, Math.round(y1) + 0.5, Math.round(x2 - x1), Math.round(y2 - y1));
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        if (b.lab && x2 - x1 > 18) labels.push({ b, inner, x: Math.max(x1 + 3, padL + 3), y: y1 - 3 });
        // breakout arrow
        if (big && !b.forming && inView(b.b)) {
          const x = tx(b.b), y = ty(d.h[b.b]) - 6;
          ctx.fillStyle = col.up; ctx.beginPath(); ctx.moveTo(x, y - 7); ctx.lineTo(x - 4.5, y); ctx.lineTo(x + 4.5, y); ctx.closePath(); ctx.fill();
        }
      }
    }

    // ---- the base picked in the table under the chart
    if (opts.mark) {
      const b = opts.mark;
      if (!(b.b < i0 || b.a > i1)) {
        const x1 = tx(Math.max(b.a, i0 - 1)) - bw / 2, x2 = tx(Math.min(b.b, i1 + 1)) + bw / 2;
        const y1 = ty(b.p), y2 = ty(b.lo);
        ctx.globalAlpha = 0.16; ctx.fillStyle = css("--ma1", "#2563eb"); ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
        ctx.globalAlpha = 1; ctx.strokeStyle = css("--ma1", "#2563eb"); ctx.lineWidth = 2;
        ctx.strokeRect(Math.round(x1) + 0.5, Math.round(y1) + 0.5, Math.round(x2 - x1), Math.round(y2 - y1));
      }
    }

    // ---- the day the stock went on your watchlist
    if (opts.addedOn && d.dates) {
      let k = d.dates.findIndex((x) => x && x >= opts.addedOn);
      if (k < 0 && d.dates[N - 1] && d.dates[N - 1] < opts.addedOn) k = N - 1;
      if (k >= i0 && k <= i1) {
        const x = Math.round(tx(k)) + 0.5;
        ctx.save(); ctx.strokeStyle = css("--ma4", "#d99200"); ctx.setLineDash([4, 3]); ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, padT + priceH); ctx.stroke(); ctx.restore();
        if (opts.addedAt) { const y = ty(opts.addedAt); ctx.fillStyle = css("--ma4", "#d99200"); ctx.beginPath(); ctx.arc(x, y, 3.5, 0, Math.PI * 2); ctx.fill(); }
        const t = "★ added " + opts.addedOn.slice(8, 10) + "/" + opts.addedOn.slice(5, 7);
        ctx.font = "600 10px system-ui, sans-serif"; const w = ctx.measureText(t).width + 10;
        pill(ctx, Math.min(x + 3, padL + plotW - w), padT + 2, w, 15, 4, css("--ma4", "#d99200"));
        ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText(t, Math.min(x + 3, padL + plotW - w) + 5, padT + 9.5);
      }
    }

    // ---- days with a company announcement: a small "A" under the candle
    if (opts.annDates && opts.annDates.size && d.dates) {
      ctx.font = "700 9px Inter, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      for (let i = i0; i <= i1; i++) {
        if (!opts.annDates.has(d.dates[i])) continue;
        const x = tx(i), y = Math.min(padT + priceH - 7, ty(d.l[i]) + 12);
        ctx.fillStyle = css("--ma4", "#f59e0b"); ctx.beginPath(); ctx.arc(x, y, 6, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.fillText("A", x, y + 0.5);
      }
    }

    // ---- RS line (stock ÷ Nifty 500), drawn in the lower part of the price pane
    if (opts.rs && opts.rs.length === N) {
      const seg = opts.rs.slice(i0, i1 + 1).filter((x) => x !== null && isFinite(x));
      if (seg.length > 2) {
        const lo = Math.min(...seg), hi = Math.max(...seg), top = padT + priceH * 0.72, h = priceH * 0.26;
        const ry = (v) => top + h - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * h;
        ctx.strokeStyle = css("--ma3", "#db2777"); ctx.lineWidth = 1.3; ctx.beginPath();
        let on = false;
        for (let i = i0; i <= i1; i++) { const v = opts.rs[i]; if (v === null || !isFinite(v)) continue; const x = tx(i), y = ry(v); on ? ctx.lineTo(x, y) : ctx.moveTo(x, y); on = true; }
        ctx.stroke();
        ctx.font = "600 10px Inter, system-ui, sans-serif"; ctx.fillStyle = css("--ma3", "#db2777"); ctx.textAlign = "left"; ctx.textBaseline = "bottom";
        ctx.fillText("RS line", padL + 4, top + 2);
      }
    }

    // ---- contractions (zigzag)
    if (opts.showCons && d.cons) {
      ctx.strokeStyle = col.squat; ctx.lineWidth = 1.2;
      ctx.font = "9.5px Inter, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "top";
      for (const [hiI, loI, dep] of d.cons) {
        if (loI < i0 || hiI > i1) continue;
        ctx.beginPath(); ctx.moveTo(tx(hiI), ty(d.h[hiI])); ctx.lineTo(tx(loI), ty(d.l[loI])); ctx.stroke();
        ctx.fillStyle = col.squat; ctx.fillText("-" + Math.round(dep) + "%", tx(loI), ty(d.l[loI]) + 3);
      }
    }

    // ---- moving averages
    lines.forEach((ln, k) => {
      ctx.strokeStyle = maCol(ln.name, k); ctx.lineWidth = big ? 1.4 : 1.2; ctx.beginPath();
      let started = false;
      for (let i = Math.max(0, i0 - 1); i <= Math.min(N - 1, i1 + 1); i++) {
        const v = ln.v[i];
        if (v === null) { started = false; continue; }
        if (!started) { ctx.moveTo(tx(i), ty(v)); started = true; } else ctx.lineTo(tx(i), ty(v));
      }
      ctx.stroke();
    });

    // ---- candles + volume
    const cw = Math.max(1, Math.min(11, bw * 0.7));
    for (let i = i0; i <= i1; i++) {
      const up = d.c[i] >= d.o[i];
      const cc = up ? col.up : col.down;
      ctx.strokeStyle = ctx.fillStyle = cc;
      const x = tx(i);
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, ty(d.h[i])); ctx.lineTo(Math.round(x) + 0.5, ty(d.l[i])); ctx.stroke();
      const yo = ty(d.o[i]), yc = ty(d.c[i]);
      ctx.fillRect(x - cw / 2, Math.min(yo, yc), cw, Math.max(1, Math.abs(yc - yo)));
      ctx.globalAlpha = 0.35;
      ctx.fillRect(x - cw / 2, vy(d.v[i] || 0), cw, vTop + volH - vy(d.v[i] || 0));
      ctx.globalAlpha = 1;
    }
    ctx.font = "600 8.5px Inter, system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "bottom"; ctx.fillStyle = col.text;
    for (const k in d.hv || {}) {
      const i = +k;
      if (!inView(i)) continue;
      const hx = tx(i), hy = Math.max(vTop + 8, vy(d.v[i]) - 1), hw = ctx.measureText(d.hv[k]).width;
      if (hx - hw / 2 < padL || hx + hw / 2 > padL + plotW || !room(hx - hw / 2, hy - 9, hw, 9)) continue;
      taken.push([hx - hw / 2, hy - 9, hw, 9]);
      ctx.fillText(d.hv[k], hx, hy);
    }

    // ---- base labels: the forming base first, then the newest, outer before inner
    labels.sort((p, q) => (q.b.forming ? 1 : 0) - (p.b.forming ? 1 : 0) || (p.inner ? 1 : 0) - (q.inner ? 1 : 0) || q.b.b - p.b.b);
    ctx.font = (big ? "600 11px" : "9.5px") + " Inter, system-ui, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
    let shown = 0;
    for (const L of labels) {
      if (small && shown >= 2) break;
      if (L.y < (big ? 10 : 8)) continue;                       // its lid is above the visible prices
      const w = ctx.measureText(L.b.lab).width, h = big ? 12 : 10;
      const x = Math.max(padL + 3, Math.min(L.x, padL + plotW - w - 2)), y = Math.max(h, L.y);
      if (!room(x, y - h, w, h)) { if (!big) continue; }        // the big chart keeps every label
      taken.push([x, y - h, w, h]); shown++;
      ctx.globalAlpha = 0.8; ctx.fillStyle = col.bg; ctx.fillRect(x - 1, y - h, w + 2, h); ctx.globalAlpha = 1;
      ctx.fillStyle = L.inner ? col.inner : col.pivot; ctx.fillText(L.b.lab, x, y);
    }

    // ---- marks
    const m = d.marks || {}, mk = small ? 0.62 : 1;
    ctx.lineWidth = small ? 1.1 : 1.5;
    for (const i of m.sq || []) { if (!inView(i)) continue; ctx.strokeStyle = col.squat; ctx.beginPath(); ctx.arc(tx(i), ty(d.h[i]) - 6 * mk, 3.5 * mk, 0, Math.PI * 2); ctx.stroke(); }
    for (const i of m.fp || []) { if (!inView(i)) continue; ctx.fillStyle = col.down; ctx.beginPath(); ctx.arc(tx(i), ty(d.h[i]) - 13 * mk, 2.6 * mk, 0, Math.PI * 2); ctx.fill(); }
    for (const i of m.so || []) { if (!inView(i)) continue; ctx.fillStyle = col.ma[0]; ctx.beginPath(); ctx.arc(tx(i), ty(d.l[i]) + 6 * mk, 2.4 * mk, 0, Math.PI * 2); ctx.fill(); }

    // ---- pivot line
    if (opts.pivot && opts.pivot <= hi && opts.pivot >= lo) {
      const y = Math.round(ty(opts.pivot)) + 0.5;
      ctx.setLineDash([6, 4]); ctx.strokeStyle = col.pivot; ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke(); ctx.setLineDash([]);
      if (big) {
        const t = "pivot ₹" + fmtP(opts.pivot);
        ctx.font = "600 11px Inter, system-ui, sans-serif";
        const w = ctx.measureText(t).width + 12;
        pill(ctx, padL + plotW - w - 6, y - 18, w, 16, 4, col.pivot);
        ctx.fillStyle = col.onTag; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText(t, padL + plotW - w, y - 10);
      }
    }
    // last close line
    const lc = d.c[N - 1];
    if (big && lc <= hi && lc >= lo) {
      const y = Math.round(ty(lc)) + 0.5;
      ctx.setLineDash([2, 3]); ctx.strokeStyle = N > 1 && lc < d.c[N - 2] ? col.down : col.up; ctx.globalAlpha = 0.6;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
    }

    // ---- crosshair
    const hv = opts.hover;
    if (hv && inView(hv.i)) {
      ctx.strokeStyle = col.text; ctx.setLineDash([3, 3]); ctx.lineWidth = 1; ctx.globalAlpha = 0.8;
      const cx = Math.round(tx(hv.i)) + 0.5;
      ctx.beginPath(); ctx.moveTo(cx, padT); ctx.lineTo(cx, vTop + volH); ctx.stroke();
      if (hv.y >= padT && hv.y <= padT + priceH) { ctx.beginPath(); ctx.moveTo(padL, Math.round(hv.y) + 0.5); ctx.lineTo(padL + plotW, Math.round(hv.y) + 0.5); ctx.stroke(); }
      ctx.setLineDash([]); ctx.globalAlpha = 1;
    }
    ctx.restore();

    // ---- right axis: ticks, then tags (MAs, pivot, last close, crosshair price)
    ctx.font = (big ? "11px" : "10px") + " Inter, system-ui, sans-serif"; ctx.textBaseline = "middle"; ctx.textAlign = "left"; ctx.fillStyle = col.text;
    const tags = [], tagP = (v) => (big ? fmtP(v) : v >= 10000 ? v.toFixed(0) : v >= 1000 ? v.toFixed(1) : v.toFixed(2));
    if (big) lines.forEach((ln, k) => { const v = ln.v[i1]; if (v !== null && v <= hi && v >= lo) tags.push({ y: ty(v), t: maName(ln.name), c: maCol(ln.name, k) }); });
    if (opts.pivot && opts.pivot <= hi && opts.pivot >= lo) tags.push({ y: ty(opts.pivot), t: tagP(opts.pivot), c: col.pivot, pri: 1 });
    if (lc <= hi && lc >= lo) tags.push({ y: ty(lc), t: tagP(lc), c: N > 1 && lc < d.c[N - 2] ? col.down : col.up, pri: 2 });
    tags.sort((a, b) => a.y - b.y);
    for (let k = 1; k < tags.length; k++) if (tags[k].y - tags[k - 1].y < 16) tags[k].y = tags[k - 1].y + 16;   // no overlaps
    for (const t of yt) { const y = ty(t); if (y > padT - 2 && y < padT + priceH + 2 && !tags.some((g) => Math.abs(g.y - y) < 14)) ctx.fillText(t >= 1000 ? t.toFixed(0) : t.toFixed(t < 10 ? 2 : 1), padL + plotW + 6, y); }
    for (const g of tags) {
      pill(ctx, padL + plotW + 2, g.y - 8, padR - 4, 16, 3, g.c);
      ctx.fillStyle = col.onTag; ctx.font = "600 10.5px Inter, system-ui, sans-serif"; ctx.fillText(g.t, padL + plotW + 6, g.y);
    }
    if (hv && hv.y >= padT && hv.y <= padT + priceH) {
      pill(ctx, padL + plotW + 2, hv.y - 8, padR - 4, 16, 3, col.ink);
      ctx.fillStyle = col.bg; ctx.font = "600 10.5px Inter, system-ui, sans-serif"; ctx.fillText(fmtP(fy(hv.y)), padL + plotW + 6, hv.y);
    }
    // ---- bottom axis: months, crosshair date
    ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.fillStyle = col.text; ctx.font = (big ? "11px" : "10px") + " Inter, system-ui, sans-serif";
    monthIdx.forEach((i, k) => {
      if (!named(i, k)) return;
      const dt = d.dates[i], mm = +dt.slice(5, 7);
      const x = tx(i) - bw / 2;
      if (x > padL + 14 && x < padL + plotW - 14) ctx.fillText(mm === 1 ? dt.slice(0, 4) : MONTHS[mm - 1], x, vTop + volH + 4);
    });
    if (hv && inView(hv.i) && d.dates[hv.i]) {
      const t = niceDate(d.dates[hv.i]);
      ctx.font = "600 10.5px Inter, system-ui, sans-serif";
      const w = ctx.measureText(t).width + 12, x = Math.max(padL, Math.min(padL + plotW - w, tx(hv.i) - w / 2));
      pill(ctx, x, vTop + volH + 2, w, 15, 3, col.ink);
      ctx.fillStyle = col.bg; ctx.textAlign = "left"; ctx.fillText(t, x + 6, vTop + volH + 4);
    }

    // ---- header: OHLC of the hovered (or last visible) bar, then the moving averages
    if (big) {
      const i = hv && inView(hv.i) ? hv.i : i1;
      const prev = i > 0 ? d.c[i - 1] : d.c[i];
      const ch = (d.c[i] / prev - 1) * 100;
      const dcol = d.c[i] >= prev ? col.up : col.down;
      const dt = d.dates[i] ? new Date(d.dates[i] + "T00:00:00") : null;
      let x = padL + 4;
      let y = 12, row = 0;
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      // on a narrow chart the line wraps once, then drops what still doesn't fit (never cut mid-word)
      const seg = (t, c, bold) => {
        ctx.font = (bold ? "600 " : "") + "11.5px Inter, system-ui, sans-serif";
        const w = ctx.measureText(t).width;
        if (x + w > padL + plotW && x > padL + 4) { if (row) return; row = 1; y += 15; x = padL + 4; }
        ctx.fillStyle = c; ctx.fillText(t, x, y); x += w + 9;
      };
      if (dt) seg(DAYS[dt.getDay()] + ", " + niceDate(d.dates[i]), col.ink, true);
      seg("O " + fmtP(d.o[i]), dcol); seg("H " + fmtP(d.h[i]), dcol); seg("L " + fmtP(d.l[i]), dcol); seg("C " + fmtP(d.c[i]), dcol, true);
      seg((ch >= 0 ? "+" : "") + ch.toFixed(2) + "%", dcol, true);
      seg("Vol " + fmtNum(d.v[i]), col.text);
      let med = null;
      if (i >= 20) { const a = d.v.slice(i - 20, i).slice().sort((p, q) => p - q); med = (a[9] + a[10]) / 2; }
      if (med) seg("Rel vol " + (d.v[i] / med).toFixed(2) + "×", col.text);
      if (x < plotW - 120) lines.forEach((ln, k) => { const v = ln.v[i]; if (v !== null) seg(maName(ln.name) + " " + fmtP(v), maCol(ln.name, k)); });
    }

    canvas._geom = { i0, i1, N, tx, ty, fy, bw, padL, plotW, padT, priceH, vTop, volH, lo, hi, d, useLog, bars };
  }

  /** Pan (drag), zoom (wheel / pinch), crosshair (hover), reset (double-click) on a big chart. */
  function attachHover(canvas, d, opts, tip, onView) {
    if (tip) tip.style.display = "none";
    let raf = 0;
    const redraw = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw(canvas, d, opts); }); };
    const N = d.c.length;
    const barAt = (x) => { const g = canvas._geom; return g ? Math.floor((x - g.padL) / g.bw) + g.i0 : null; };
    const local = (ev) => { const r = canvas.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    const setView = (bars, end) => {
      bars = Math.max(Math.min(20, N), Math.min(N, Math.round(bars)));
      end = Math.min(N - 1, Math.max(bars - 1, Math.round(end)));
      opts.bars = bars; opts.end = end >= N - 1 ? null : end;
      if (onView) onView(opts);
      redraw();
    };
    let drag = null;
    canvas.style.cursor = "crosshair";
    canvas.style.touchAction = "none";
    const pointers = new Map();
    canvas.addEventListener("pointerdown", (ev) => {
      canvas.setPointerCapture(ev.pointerId);
      pointers.set(ev.pointerId, local(ev));
      const v = view(N, opts);
      if (pointers.size === 1) drag = { x: local(ev)[0], end: v.end, bars: v.bars, moved: false };
      else if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        drag = { pinch: Math.abs(a[0] - b[0]) || 1, bars: v.bars, end: v.end, mid: barAt((a[0] + b[0]) / 2) };
      }
    });
    canvas.addEventListener("pointermove", (ev) => {
      const [x, y] = local(ev);
      if (pointers.has(ev.pointerId)) pointers.set(ev.pointerId, [x, y]);
      const g = canvas._geom;
      if (drag && g && pointers.size === 2 && drag.pinch) {
        const [a, b] = [...pointers.values()];
        const bars = drag.bars * drag.pinch / (Math.abs(a[0] - b[0]) || 1);
        setView(bars, drag.mid + (drag.end - drag.mid) * bars / drag.bars);
        return;
      }
      if (drag && g && pointers.size === 1 && !drag.pinch) {
        const dx = x - drag.x;
        if (Math.abs(dx) > 3) drag.moved = true;
        if (drag.moved) { canvas.style.cursor = "grabbing"; opts.hover = null; setView(drag.bars, drag.end - dx / g.bw); return; }
      }
      const i = barAt(x);
      opts.hover = i === null || i < 0 || i >= N ? null : { i: Math.min(i, view(N, opts).end), y };
      redraw();
    });
    const up = (ev) => { pointers.delete(ev.pointerId); if (!pointers.size) { drag = null; canvas.style.cursor = "crosshair"; } };
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("pointercancel", up);
    canvas.addEventListener("pointerleave", (ev) => { if (ev.pointerType === "mouse") { opts.hover = null; redraw(); } });
    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const v = view(N, opts);
      const g = canvas._geom;
      if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) { setView(v.bars, v.end + ev.deltaX / (g ? g.bw : 4)); return; }   // trackpad sideways = pan
      const [x] = local(ev);
      const at = Math.max(v.i0, Math.min(v.end, barAt(x) ?? v.end));
      const bars = v.bars * Math.pow(1.0018, ev.deltaY);
      setView(bars, at + (v.end - at) * bars / v.bars);
    }, { passive: false });
    canvas.addEventListener("dblclick", () => setView(opts.bars, N - 1));
    canvas._nav = (what) => {
      const v = view(N, opts), step = Math.max(1, Math.round(v.bars / 10));
      if (what === "left") setView(v.bars, v.end - step);
      else if (what === "right") setView(v.bars, v.end + step);
      else if (what === "in") setView(v.bars / 1.25, v.end);
      else if (what === "out") setView(v.bars * 1.25, v.end);
      else if (what === "last") setView(v.bars, N - 1);
    };
    canvas.tabIndex = 0;
    canvas.addEventListener("keydown", (ev) => {
      const v = view(N, opts);
      const step = Math.max(1, Math.round(v.bars / 10));
      if (ev.key === "ArrowLeft") setView(v.bars, v.end - step);
      else if (ev.key === "ArrowRight") setView(v.bars, v.end + step);
      else if (ev.key === "+" || ev.key === "=") setView(v.bars / 1.25, v.end);
      else if (ev.key === "-") setView(v.bars * 1.25, v.end);
      else return;
      ev.preventDefault();
    });
  }

  /** simple line chart for breadth / equity curves: series = [{name, v[], color, axis}] */
  function lines(canvas, xs, series, opts) {
    opts = opts || {};
    canvas._re = () => lines(canvas, xs, series, opts);
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W || !H) return;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const padL = 6, padR = 52, padT = 18, padB = 18;
    const pw = W - padL - padR, ph = H - padT - padB;
    let lo = opts.min !== undefined ? opts.min : Infinity, hi = opts.max !== undefined ? opts.max : -Infinity;
    if (opts.min === undefined || opts.max === undefined) {
      for (const s of series) for (const v of s.v) if (v !== null && v !== undefined) {
        if (opts.min === undefined) lo = Math.min(lo, v);
        if (opts.max === undefined) hi = Math.max(hi, v);
      }
    }
    if (!isFinite(lo) || !isFinite(hi)) return;
    if (hi === lo) { hi += 1; lo -= 1; }
    const useLog = opts.log && lo > 0;
    const ty = (v) => useLog ? padT + (Math.log(hi) - Math.log(v)) / (Math.log(hi) - Math.log(lo)) * ph : padT + (hi - v) / (hi - lo) * ph;
    const n = xs.length;
    const tx = (i) => padL + (n <= 1 ? 0 : i / (n - 1) * pw);
    ctx.font = "10px system-ui, sans-serif";
    ctx.strokeStyle = css("--grid", "#eee"); ctx.fillStyle = css("--muted", "#777");
    ctx.textBaseline = "middle"; ctx.textAlign = "left";
    const ticks = useLog ? niceTicks(lo, hi, 5) : niceTicks(lo, hi, 5);
    for (const t of ticks) {
      const y = Math.round(ty(t)) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
      ctx.fillText(opts.fmt ? opts.fmt(t) : String(+t.toFixed(2)), padL + pw + 4, y);
    }
    if (opts.zero !== undefined && opts.zero >= lo && opts.zero <= hi) {
      ctx.strokeStyle = css("--muted", "#999"); ctx.beginPath(); ctx.moveTo(padL, ty(opts.zero)); ctx.lineTo(padL + pw, ty(opts.zero)); ctx.stroke();
    }
    // x labels
    ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.fillStyle = css("--muted", "#777");
    const step = Math.max(1, Math.floor(n / 6));
    const monYear = (x) => { const m = /^(\d{4})-(\d\d)/.exec(String(x)); return m ? ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][+m[2] - 1] + " " + m[1] : String(x).slice(0, 7); };
    for (let i = 0; i < n; i += step) ctx.fillText(monYear(xs[i]), Math.min(Math.max(tx(i), 24), padL + pw - 24), H - padB + 3);
    for (const s of series) {
      ctx.strokeStyle = s.color; ctx.lineWidth = s.width || 1.5; ctx.beginPath();
      let st = false;
      if (s.bars) {
        ctx.fillStyle = s.color;
        const bw = Math.max(1, pw / n * 0.8);
        const y0 = ty(Math.max(lo, 0));
        s.v.forEach((v, i) => { if (v === null) return; const y = ty(v); ctx.fillRect(tx(i) - bw / 2, Math.min(y, y0), bw, Math.abs(y0 - y)); });
        continue;
      }
      s.v.forEach((v, i) => {
        if (v === null || v === undefined) { st = false; return; }
        if (!st) { ctx.moveTo(tx(i), ty(v)); st = true; } else ctx.lineTo(tx(i), ty(v));
      });
      ctx.stroke();
    }
    // legend
    let x = padL + 2;
    ctx.textAlign = "left"; ctx.textBaseline = "top";
    for (const s of series) {
      if (!s.name) continue;
      ctx.fillStyle = s.color; ctx.fillRect(x, 5, 10, 3); x += 14;
      ctx.fillStyle = css("--ink", "#222"); ctx.fillText(s.name, x, 1); x += ctx.measureText(s.name).width + 12;
    }
    canvas._lg = { tx, ty, n, padL, pw, xs, series };
  }

  /** scatter: pts=[{x,y,label,color,r,href}] */
  function scatter(canvas, pts, opts) {
    opts = opts || {};
    canvas._re = () => { if (canvas.clientWidth) scatter(canvas, pts, opts); };
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const pad = 34;
    const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
    const xlo = opts.xmin ?? Math.min(...xs), xhi = opts.xmax ?? Math.max(...xs);
    let ylo = opts.ymin ?? Math.min(...ys), yhi = opts.ymax ?? Math.max(...ys);
    const ym = Math.max(Math.abs(ylo), Math.abs(yhi), 1);
    if (opts.ysym) { ylo = -ym; yhi = ym; }
    const tx = (x) => pad + (x - xlo) / ((xhi - xlo) || 1) * (W - 2 * pad);
    const ty = (y) => pad / 2 + (yhi - y) / ((yhi - ylo) || 1) * (H - 1.5 * pad);
    // quadrants
    const qx = tx(opts.xsplit ?? 50), qy = ty(0);
    const qcol = [css("--q-pow", "rgba(22,163,74,.07)"), css("--q-turn", "rgba(37,99,235,.06)"), css("--q-cool", "rgba(217,119,6,.07)"), css("--q-fall", "rgba(220,38,38,.06)")];
    ctx.fillStyle = qcol[0]; ctx.fillRect(qx, 0, W - qx, qy);
    ctx.fillStyle = qcol[1]; ctx.fillRect(0, 0, qx, qy);
    ctx.fillStyle = qcol[2]; ctx.fillRect(qx, qy, W - qx, H - qy);
    ctx.fillStyle = qcol[3]; ctx.fillRect(0, qy, qx, H - qy);
    ctx.font = "11px system-ui, sans-serif"; ctx.fillStyle = css("--muted", "#888");
    ctx.textAlign = "right"; ctx.textBaseline = "top"; ctx.fillText("Powering up", W - 6, 4);
    ctx.textAlign = "left"; ctx.fillText("Turning up", 6, 4);
    ctx.textBaseline = "bottom"; ctx.fillText("Falling back", 6, H - 22);
    ctx.textAlign = "right"; ctx.fillText("Cooling off", W - 6, H - 22);
    ctx.textAlign = "center"; ctx.textBaseline = "bottom"; ctx.fillText(opts.xlabel || "RS rating →", W / 2, H - 2);
    ctx.strokeStyle = css("--grid", "#ddd");
    ctx.beginPath(); ctx.moveTo(qx, 0); ctx.lineTo(qx, H - pad); ctx.moveTo(0, qy); ctx.lineTo(W, qy); ctx.stroke();
    const placed = [];
    for (const p of pts) {
      const x = tx(p.x), y = ty(p.y);
      ctx.fillStyle = p.color || css("--ma1", "#2563eb");
      ctx.globalAlpha = 0.8;
      ctx.beginPath(); ctx.arc(x, y, p.r || 4, 0, Math.PI * 2); ctx.fill();
      ctx.globalAlpha = 1;
      if (p.label && opts.labels !== false) {
        const box = [x + 5, y - 6, x + 5 + p.label.length * 5.6, y + 6];
        if (!placed.some((b) => !(box[2] < b[0] || box[0] > b[2] || box[3] < b[1] || box[1] > b[3]))) {
          ctx.fillStyle = css("--ink", "#222"); ctx.textAlign = "left"; ctx.textBaseline = "middle";
          ctx.font = "10px system-ui, sans-serif"; ctx.fillText(p.label, x + 6, y);
          placed.push(box);
        }
      }
    }
    canvas._sc = { pts, tx, ty };
  }

  window.BChart = { draw, attachHover, lines, scatter, sma, ema, line };
})();

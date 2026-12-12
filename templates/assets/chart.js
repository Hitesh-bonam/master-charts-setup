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

  /**
   * draw(canvas, d, opts)
   *  d: {dates[], o[], h[], l[], c[], v[], bases[], marks{sq,fp,so}, hv{}, cons[]}
   *  opts: {bars, lines:["sma50","sma200"], pivot, showBases, showCons, compact, log}
   */
  function draw(canvas, d, opts) {
    opts = opts || {};
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    if (!W || !H) return;
    canvas.width = W * dpr; canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const col = {
      up: css("--up", "#16a34a"), down: css("--down", "#dc2626"), grid: css("--grid", "#eef0f3"),
      text: css("--muted", "#6b7280"), ink: css("--ink", "#111827"), base: css("--base", "#16a34a"),
      inner: css("--inner", "#6b7280"), pivot: css("--pivot", "#15803d"), squat: css("--squat", "#d97706"),
      bg: css("--card", "#ffffff"), ma: [css("--ma1", "#2563eb"), css("--ma2", "#9ca3af"), css("--ma3", "#db2777"), css("--ma4", "#f59e0b")],
    };
    const N = d.c.length;
    const bars = Math.min(N, opts.bars || 190);
    const i0 = N - bars;
    const lines = (opts.lines || ["sma50", "sma200"]).map((n) => ({ name: n, v: line(n, d.c) }));

    const padR = opts.compact ? 46 : 56, padL = 4, padT = 14, axisH = 16;
    const volH = Math.round((H - padT - axisH) * (opts.compact ? 0.18 : 0.2));
    const priceH = H - padT - axisH - volH - 4;
    const plotW = W - padL - padR;
    const bw = plotW / bars;

    // ---- price range
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i < N; i++) { lo = Math.min(lo, d.l[i]); hi = Math.max(hi, d.h[i]); }
    if (opts.pivot) { hi = Math.max(hi, opts.pivot); lo = Math.min(lo, opts.pivot); }
    for (const b of d.bases || []) {
      if (b.b >= i0 && (opts.showBases !== false)) { hi = Math.max(hi, b.p); }
    }
    const pad = (hi - lo) * 0.06;
    hi += pad; lo -= pad;
    const useLog = opts.log && lo > 0;
    const ty = (p) => {
      if (useLog) return padT + (Math.log(hi) - Math.log(p)) / (Math.log(hi) - Math.log(lo)) * priceH;
      return padT + (hi - p) / (hi - lo) * priceH;
    };
    const tx = (i) => padL + (i - i0 + 0.5) * bw;
    let vmax = 0;
    for (let i = i0; i < N; i++) vmax = Math.max(vmax, d.v[i] || 0);
    const vTop = padT + priceH + 4;
    const vy = (v) => vTop + volH - (vmax ? v / vmax * volH : 0);

    // ---- grid + price axis
    ctx.font = "10px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.strokeStyle = col.grid; ctx.lineWidth = 1;
    for (const t of niceTicks(lo, hi, opts.compact ? 4 : 6)) {
      const y = Math.round(ty(t)) + 0.5;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke();
      ctx.fillStyle = col.text; ctx.textAlign = "left";
      ctx.fillText(t >= 1000 ? t.toFixed(0) : t.toFixed(t < 10 ? 2 : 1), padL + plotW + 4, y);
    }
    // month ticks
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    let lastM = -1;
    for (let i = i0; i < N; i++) {
      const dt = d.dates[i];
      if (!dt) continue;
      const m = +dt.slice(5, 7);
      if (m !== lastM) {
        if (lastM !== -1) {
          const x = Math.round(tx(i) - bw / 2) + 0.5;
          ctx.strokeStyle = col.grid; ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, vTop + volH); ctx.stroke();
          ctx.fillStyle = col.text;
          const lab = m === 1 ? dt.slice(0, 4) : MONTHS[m - 1];
          if (tx(i) > padL + 12 && tx(i) < padL + plotW - 12) ctx.fillText(lab, tx(i) + bw * 4, vTop + volH + 3);
        }
        lastM = m;
      }
    }

    // ---- bases
    if (opts.showBases !== false) {
      for (const b of d.bases || []) {
        if (b.b < i0) continue;
        const a = Math.max(b.a, i0);
        const x1 = tx(a) - bw / 2, x2 = tx(b.b) + bw / 2;
        const y1 = ty(b.p), y2 = ty(b.lo);
        const inner = b.lvl > 1;
        const c = inner ? col.inner : col.base;
        ctx.globalAlpha = b.forming ? 0.10 : 0.06;
        ctx.fillStyle = c; ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
        ctx.globalAlpha = 0.9;
        ctx.setLineDash([3, 3]); ctx.strokeStyle = c; ctx.lineWidth = 1;
        ctx.strokeRect(Math.round(x1) + 0.5, Math.round(y1) + 0.5, Math.round(x2 - x1), Math.round(y2 - y1));
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        if (b.lab && x2 - x1 > 18) {
          ctx.font = (opts.compact ? "9.5px" : "10.5px") + " system-ui, sans-serif";
          ctx.textAlign = "left"; ctx.textBaseline = "bottom";
          ctx.fillStyle = inner ? col.inner : col.pivot;
          ctx.fillText(b.lab, Math.max(x1 + 2, padL + 2), y1 - 2);
        }
      }
    }

    // ---- contractions (zigzag) of the current base
    if (opts.showCons && d.cons) {
      ctx.strokeStyle = col.squat; ctx.lineWidth = 1.2;
      ctx.font = "9.5px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "top";
      for (const [hiI, loI, dep] of d.cons) {
        if (hiI < i0) continue;
        ctx.beginPath(); ctx.moveTo(tx(hiI), ty(d.h[hiI])); ctx.lineTo(tx(loI), ty(d.l[loI])); ctx.stroke();
        ctx.fillStyle = col.squat; ctx.fillText("-" + Math.round(dep) + "%", tx(loI), ty(d.l[loI]) + 3);
      }
    }

    // ---- moving averages
    lines.forEach((ln, k) => {
      ctx.strokeStyle = col.ma[k % col.ma.length]; ctx.lineWidth = 1.2; ctx.beginPath();
      let started = false;
      for (let i = i0; i < N; i++) {
        const v = ln.v[i];
        if (v === null || v < lo || v > hi) { started = false; continue; }
        if (!started) { ctx.moveTo(tx(i), ty(v)); started = true; } else ctx.lineTo(tx(i), ty(v));
      }
      ctx.stroke();
    });

    // ---- candles + volume
    const cw = Math.max(1, Math.min(9, bw * 0.68));
    for (let i = i0; i < N; i++) {
      const up = d.c[i] >= d.o[i];
      ctx.strokeStyle = ctx.fillStyle = up ? col.up : col.down;
      const x = tx(i);
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, ty(d.h[i])); ctx.lineTo(Math.round(x) + 0.5, ty(d.l[i])); ctx.stroke();
      const yo = ty(d.o[i]), yc = ty(d.c[i]);
      ctx.fillRect(x - cw / 2, Math.min(yo, yc), cw, Math.max(1, Math.abs(yc - yo)));
      ctx.globalAlpha = 0.45;
      ctx.fillRect(x - cw / 2, vy(d.v[i] || 0), cw, vTop + volH - vy(d.v[i] || 0));
      ctx.globalAlpha = 1;
    }
    // HV labels
    ctx.font = "8.5px system-ui, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "bottom"; ctx.fillStyle = col.text;
    for (const k in d.hv || {}) {
      const i = +k;
      if (i < i0) continue;
      ctx.fillText(d.hv[k], tx(i), Math.max(vTop + 8, vy(d.v[i]) - 1));
    }

    // ---- marks
    const m = d.marks || {};
    ctx.lineWidth = 1.5;
    for (const i of m.sq || []) {
      if (i < i0) continue;
      ctx.strokeStyle = col.squat; ctx.beginPath(); ctx.arc(tx(i), ty(d.h[i]) - 6, 3.5, 0, Math.PI * 2); ctx.stroke();
    }
    for (const i of m.fp || []) {
      if (i < i0) continue;
      ctx.fillStyle = col.down; ctx.beginPath(); ctx.arc(tx(i), ty(d.h[i]) - 13, 2.6, 0, Math.PI * 2); ctx.fill();
    }
    for (const i of m.so || []) {
      if (i < i0) continue;
      ctx.fillStyle = col.ma[0]; ctx.beginPath(); ctx.arc(tx(i), ty(d.l[i]) + 6, 2.4, 0, Math.PI * 2); ctx.fill();
    }

    // ---- pivot line + pill
    if (opts.pivot) {
      const y = Math.round(ty(opts.pivot)) + 0.5;
      ctx.setLineDash([5, 4]); ctx.strokeStyle = col.pivot; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + plotW, y); ctx.stroke(); ctx.setLineDash([]);
      const txt = opts.pivot.toFixed(2);
      ctx.font = "bold 10px system-ui, sans-serif";
      const tw = ctx.measureText(txt).width + 8;
      ctx.fillStyle = col.pivot; ctx.fillRect(padL + plotW + 1, y - 8, Math.min(tw, padR - 2), 16);
      ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText(txt, padL + plotW + 4, y);
    }
    // last price tag
    const lc = d.c[N - 1];
    {
      const y = ty(lc);
      ctx.font = "10px system-ui, sans-serif";
      const up = N > 1 ? lc >= d.c[N - 2] : true;
      if (!opts.pivot || Math.abs(y - ty(opts.pivot)) > 14) {
        ctx.fillStyle = up ? col.up : col.down;
        ctx.fillRect(padL + plotW + 1, y - 7, padR - 2, 14);
        ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
        ctx.fillText(lc >= 1000 ? lc.toFixed(0) : lc.toFixed(2), padL + plotW + 4, y);
      }
    }

    // legend
    if (!opts.compact) {
      ctx.font = "10px system-ui, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "top";
      let x = padL + 4;
      lines.forEach((ln, k) => {
        ctx.fillStyle = col.ma[k % col.ma.length];
        const t = ln.name.toUpperCase().replace("SMA", "SMA ").replace("EMA", "EMA ");
        ctx.fillText(t, x, 1); x += ctx.measureText(t).width + 10;
      });
    }

    canvas._geom = { i0, N, tx, ty, bw, padL, plotW, padT, priceH, vTop, volH, lo, hi, d, useLog };
  }

  function attachHover(canvas, d, opts, tip) {
    function move(ev) {
      const g = canvas._geom;
      if (!g) return;
      const r = canvas.getBoundingClientRect();
      const x = ev.clientX - r.left;
      const i = Math.floor((x - g.padL) / g.bw) + g.i0;
      if (i < g.i0 || i >= g.N) { tip.style.display = "none"; return; }
      const prev = i > 0 ? d.c[i - 1] : d.c[i];
      const ch = (d.c[i] / prev - 1) * 100;
      tip.innerHTML = `<b>${d.dates[i] || ""}</b> O ${d.o[i]} H ${d.h[i]} L ${d.l[i]} C <b>${d.c[i]}</b> ` +
        `<span class="${ch >= 0 ? "pos" : "neg"}">${ch >= 0 ? "+" : ""}${ch.toFixed(2)}%</span> Vol ${fmtNum(d.v[i])}`;
      tip.style.display = "block";
      draw(canvas, d, opts);
      const ctx = canvas.getContext("2d");
      ctx.strokeStyle = css("--muted", "#888"); ctx.setLineDash([2, 3]); ctx.lineWidth = 1;
      const cx = Math.round(g.tx(i)) + 0.5;
      ctx.beginPath(); ctx.moveTo(cx, g.padT); ctx.lineTo(cx, g.vTop + g.volH); ctx.stroke(); ctx.setLineDash([]);
    }
    canvas.addEventListener("mousemove", move);
    canvas.addEventListener("mouseleave", () => { tip.style.display = "none"; draw(canvas, d, opts); });
  }

  /** simple line chart for breadth / equity curves: series = [{name, v[], color, axis}] */
  function lines(canvas, xs, series, opts) {
    opts = opts || {};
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
    for (let i = 0; i < n; i += step) ctx.fillText(String(xs[i]).slice(0, 7), Math.min(Math.max(tx(i), 20), padL + pw - 20), H - padB + 3);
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

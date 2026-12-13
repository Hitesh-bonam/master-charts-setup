/* master.charts — single page app. Data: data/results.json (+ charts/, feed, market, breadth, backtest). */
(function () {
  "use strict";

  // ------------------------------------------------------------------ state & storage
  const S = { R: null, rows: [], bySym: {}, feed: null, market: null, breadth: null, charts: {}, bt: {} };
  const store = {
    get(k, d) { try { const v = localStorage.getItem("bp_" + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem("bp_" + k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
  };
  const $ = (sel, el) => (el || document).querySelector(sel);
  const $$ = (sel, el) => Array.from((el || document).querySelectorAll(sel));
  const app = () => $("#app");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const STAGES = ["forming", "fresh", "climbing", "played"];
  const STAGE_NAME = { forming: "Forming", fresh: "Fresh breakout", climbing: "Climbing", played: "Played out" };
  const STAGE_TIP = {
    forming: "An open base that passes the screen today, still under its pivot (the highest close of the base).",
    fresh: "Closed above the pivot of a qualifying base within the last few sessions.",
    climbing: "Broke out earlier and is still holding — has not hit the played-out rule.",
    played: "The breakout fell back: hit the played-out rule (by default a close 8% under the pivot, or a close under the 50-day line).",
  };

  // field labels + explanations (used by tooltips, the screen editor, list view)
  const F = {
    baseWk: ["Base", "wk", "How long the base has lasted, in weeks (sessions ÷ 5), from the day after the pivot day."],
    baseDepth: ["Depth", "%", "How far the base fell from its pivot to its lowest low, in %."],
    pivot: ["Pivot", "₹", "The base's lid: its highest close. A close above it is a breakout."],
    low: ["Base low", "₹", "Lowest low inside the base."],
    coil: ["Tightening", "", "Average daily range in the 2nd half of the base ÷ the 1st half. Under 1 = the price is coiling tighter."],
    dry: ["Dry-up", "", "Average volume in the 2nd half of the base ÷ the 1st half. Under 1 = sellers drying up."],
    ud: ["Up/down vol", "", "Volume on up days ÷ volume on down days inside the base. Above 1 = accumulation."],
    net: ["Up/down net", "", "(up-day volume − down-day volume) ÷ total, from −1 to +1."],
    ext: ["To pivot", "%", "Close vs the pivot, in %. Negative = still under the lid."],
    level: ["Level", "", "1 = the base began at the all-time high (blue sky). 2, 3… = inner bases nested below a higher pivot."],
    overhead: ["Overhead", "%", "Distance from this pivot up to the next pivot above it (resistance)."],
    nested: ["Inner bases", "", "Open bases nested inside this one."],
    squats: ["Squats", "", "Days whose high went above the pivot but closed back under it."],
    shakeouts: ["Shakeouts", "", "New base lows that closed back above the old low and were never closed under again."],
    dryDepth: ["Dryness depth", "", "Quietest 3-day volume ÷ the base's median volume. Low = very quiet."],
    quietAgo: ["Quiet day", "sess ago", "Sessions since the quietest 3-day stretch."],
    tcount: ["Contractions", "", "Number of pullbacks (zigzag) inside the base — the T-count of a VCP."],
    tdecr: ["Each tighter", "", "1 if every pullback was shallower than the one before."],
    tlast: ["Last contraction", "%", "Depth of the latest pullback, in %."],
    rs: ["RS", "", "Relative strength rating 1–99: weighted 3/6/9/12-month return (40/20/20/20) ranked against every NSE stock."],
    rsMom: ["RS Δ1m", "", "Change in RS rating over the last month (21 sessions)."],
    vs50: ["vs 50D", "%", "Close vs the 50-day simple moving average."],
    vs150: ["vs 150D", "%", "Close vs the 150-day simple moving average."],
    vs200: ["vs 200D", "%", "Close vs the 200-day simple moving average."],
    fromHigh: ["Off 52w high", "%", "How far under the 52-week high."],
    aboveLow: ["Above 52w low", "%", "How far above the 52-week low."],
    fromAth: ["Off ATH", "%", "How far under the all-time high close."],
    mcap: ["Mcap", "₹cr", "Market capitalisation in ₹ crore."],
    turn: ["Turnover", "₹cr", "Median daily traded value over 20 sessions, ₹ crore."],
    liquid: ["Liquid", "", "Passes the liquidity floor (price, median turnover, market cap)."],
    listedSess: ["Sessions listed", "", "Trading sessions since listing (or since 2012)."],
    listedWk: ["Weeks listed", "wk", "Weeks since listing."],
    tt: ["Trend template", "", "Minervini trend template: close > 50 > 150 > 200-day, 200-day rising, ≥30% above the 52w low, within 25% of the high, RS ≥ 70."],
    vol1050: ["Vol 10/50", "", "10-day average volume ÷ 50-day average. Under 1 = quieter lately."],
    atr1050: ["ATR 10/50", "", "10-day average true range ÷ 50-day. Under 1 = tightening."],
    ud50: ["U/D vol 50d", "", "Up-day ÷ down-day volume over 50 sessions."],
    price: ["Price", "₹", "Last close."],
  };
  const tipOf = (k) => (F[k] ? F[k][2] : "");
  const labOf = (k) => (F[k] ? F[k][0] : k);

  // ------------------------------------------------------------------ formatting
  const n2 = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? "—" : (+x).toFixed(d));
  const pct = (x, d = 1, plus = true) => (x === null || x === undefined ? "—" : `${plus && x > 0 ? "+" : ""}${(+x).toFixed(d)}%`);
  const inr = (x) => (x === null || x === undefined ? "—" : "₹" + (+x).toLocaleString("en-IN", { maximumFractionDigits: x >= 1000 ? 0 : 2, minimumFractionDigits: x >= 1000 ? 0 : 2 }));
  const crore = (x) => (x === null || x === undefined ? "—" : x >= 100000 ? "₹" + (x / 100000).toFixed(2) + "L cr" : "₹" + Math.round(x).toLocaleString("en-IN") + " cr");
  const cls = (x) => (x > 0 ? "pos" : x < 0 ? "neg" : "");
  const info = (k, extra) => `<i class="i" data-tip="${esc(extra || tipOf(k))}">i</i>`;
  const label = (types, num, wk) => [types && types.length ? types.join("+") : null, num ? "B" + num : null, Math.round(wk) + "w"].filter(Boolean).join(" · ");

  // ------------------------------------------------------------------ data
  async function getJSON(url) {
    const r = await fetch(url, { cache: "no-cache" });
    if (!r.ok) throw new Error(url + " " + r.status);
    return r.json();
  }

  function unpack(arr, fields) { const o = {}; fields.forEach((k, i) => (o[k] = arr[i])); return o; }

  function prepRow(r) {
    r.SM = unpack(r.sm, S.R.fields.sm);
    for (const f of r.f) { f.M = unpack(f.m, S.R.fields.m); f.label = label(f.types, f.num, f.M.baseWk); }
    for (const e of r.e) {
      e.M = unpack(e.m, S.R.fields.m); e.SMb = unpack(e.sm, S.R.fields.sm);
      e.PO = {}; S.R.fields.po.forEach((k, i) => (e.PO[k] = e.po[i]));
      e.label = label(e.types, e.num, e.M.baseWk);
    }
  }

  async function loadMain() {
    S.R = await getJSON("data/results.json");
    S.rows = S.R.rows;
    S.rows.forEach(prepRow);
    S.bySym = {};
    for (const r of S.rows) S.bySym[r.s] = r;
    $("#asof").innerHTML = `Data as of <b>${esc(S.R.asof)}</b> close · updated ${esc(S.R.generated)} · ${S.rows.length.toLocaleString()} stocks`;
    try { S.feed = await getJSON("data/feed.json"); } catch (e) { S.feed = {}; }
  }

  async function chartOf(sym) {
    if (S.charts[sym]) return S.charts[sym];
    const isIdx = sym.startsWith("IDX_") || sym.endsWith("_NS");
    const d = await getJSON(`data/charts/${encodeURIComponent(sym)}.json`);
    if (!d.dates) d.dates = d.c.map((_, i) => S.R.cal[d.g0 - S.R.cal0 + i]);
    d.isIdx = isIdx;
    S.charts[sym] = d;
    return d;
  }

  // ------------------------------------------------------------------ screens
  function allScreens() {
    const out = {};
    for (const [k, v] of Object.entries(S.R.screens)) out[k] = { ...v, preset: true };
    for (const [k, v] of Object.entries(store.get("screens", {}))) out[k] = { ...v, slug: "c-" + slugify(k), preset: false };
    return out;
  }
  const slugify = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  function screenBySlug(slug) {
    const all = allScreens();
    for (const [k, v] of Object.entries(all)) if (v.slug === slug) return [k, v];
    const first = Object.keys(all)[0];
    return [first, all[first]];
  }

  function passes(mm, sc) {
    const floors = store.get("floors", null);
    if (floors) {
      if ((mm.price ?? 0) < floors.price) return false;
      if ((mm.turn ?? 0) < floors.turn) return false;
      if (mm.mcap !== null && mm.mcap !== undefined && mm.mcap < floors.mcap) return false;
    } else if (!mm.liquid) return false;
    if (!sc.ignore_history_floor && (mm.listedSess || 0) < S.R.universe.min_history_days) return false;
    for (const [k, [lo, hi]] of Object.entries(sc.rules || {})) {
      const x = mm[k];
      if (x === null || x === undefined || Number.isNaN(x)) return false;
      if (lo !== null && lo !== undefined && x < lo - 1e-9) return false;
      if (hi !== null && hi !== undefined && x > hi + 1e-9) return false;
    }
    return true;
  }

  function playedRule() { return store.get("played", S.R.stages.played_out); }
  function playedOff(e, rule) {
    const offs = [];
    const P = e.PO;
    if (rule.below_pivot_pct !== null && rule.below_pivot_pct !== undefined && P["d" + rule.below_pivot_pct]) offs.push(P["d" + rule.below_pivot_pct]);
    if (rule.below_ma !== null && rule.below_ma !== undefined && P["m" + rule.below_ma]) offs.push(P["m" + rule.below_ma]);
    if (rule.gain_pct !== null && rule.gain_pct !== undefined && P["g" + rule.gain_pct]) offs.push(P["g" + rule.gain_pct]);
    if (rule.atr_trail_mult !== null && rule.atr_trail_mult !== undefined && P["a" + (+rule.atr_trail_mult).toFixed(1)]) offs.push(P["a" + (+rule.atr_trail_mult).toFixed(1)]);
    if (!offs.length) return null;
    offs.sort((a, b) => a[0] - b[0]);
    return offs[0];
  }
  function playedWhy(e, rule, off) {
    const P = e.PO;
    if (rule.below_pivot_pct && P["d" + rule.below_pivot_pct] && P["d" + rule.below_pivot_pct][0] === off[0]) return `closed ${rule.below_pivot_pct}% under its pivot`;
    if (rule.below_ma && P["m" + rule.below_ma] && P["m" + rule.below_ma][0] === off[0]) return `closed below its ${rule.below_ma}-day line`;
    if (rule.gain_pct && P["g" + rule.gain_pct] && P["g" + rule.gain_pct][0] === off[0]) return `reached +${rule.gain_pct}% (profit target)`;
    return "hit its ATR trailing stop";
  }

  /** stage of one stock for one screen -> {stage, base|ep, M} or null */
  function stageOf(r, sc, rule) {
    const st = S.R.stages;
    let best = null;
    for (const f of r.f) {
      if (passes({ ...r.SM, ...f.M }, sc) && (!best || f.M.level < best.M.level)) best = f;
    }
    const out = [];
    if (best) out.push({ stage: "forming", base: best, M: best.M });
    const byDay = {};
    for (const e of r.e) {
      if (!passes({ ...e.SMb, ...e.M }, sc)) continue;
      if (!byDay[e.bo] || e.pivot < byDay[e.bo].pivot) byDay[e.bo] = e;
    }
    const days = Object.keys(byDay).sort();
    if (days.length) {
      const e = byDay[days[days.length - 1]];
      const off = playedOff(e, rule);
      if (off && off[0] <= e.since) {
        if (e.since - off[0] <= st.played_lookback_sessions) out.push({ stage: "played", ep: e, M: e.M, off, why: playedWhy(e, rule, off) });
      } else if (e.since < st.fresh_sessions) out.push({ stage: "fresh", ep: e, M: e.M });
      else out.push({ stage: "climbing", ep: e, M: e.M });
    }
    return out;
  }

  function earlierBest(r, abbr, rule, before) {
    let best = null;
    for (const e of r.e) {
      if (abbr && !(e.types || []).includes(abbr)) continue;
      if (before && e.bo >= before) continue;
      const off = playedOff(e, rule);
      let gain;
      if (off && off[0] <= e.since) gain = (off[1] / e.pivot - 1) * 100; else gain = e.ext;
      if (gain === null || gain === undefined) continue;
      if (!best || gain > best.gain) best = { num: e.num, gain, bo: e.bo, live: !(off && off[0] <= e.since) };
    }
    return best;
  }

  function computeScreen(sc) {
    const rule = playedRule();
    const res = { forming: [], fresh: [], climbing: [], played: [] };
    for (const r of S.rows) for (const x of stageOf(r, sc, rule)) res[x.stage].push({ r, ...x });
    return res;
  }

  // tags
  function tagsOf(r, x) {
    const t = [];
    const sq = x.base ? (x.base.sq || []) : [];
    const lastSq = sq.length ? sq[sq.length - 1] : null;
    if (lastSq && sessionsSince(lastSq) <= (S.R.tags.squat_lookback_sessions || 20))
      t.push(["amber", "Squat", `Went above the pivot during the day on ${lastSq} but closed back under it (hollow amber ring on the chart).`]);
    if (r.fpd && sessionsSince(r.fpd) <= 10) t.push(["red", "Failed poke", `Closed above the base's highest close on ${r.fpd}, never cleared its highest high and closed back inside within 10 sessions (red dot).`]);
    if (x.base && (x.M.shakeouts || 0) > 0) t.push(["blue", "Shakeout", "Undercut the base's low, closed back above it and never closed under that day's low again (blue dot under the candle)."]);
    const q = quadrant(r.SM.rs, r.SM.rsMom);
    if (q === "pow") t.push(["green", "Powering up", "Strong and gaining: RS at or above 50 and rising over the last month."]);
    if (q === "turn") t.push(["blue", "Turning up", "Weak but improving: RS under 50 and rising over the last month."]);
    if (r.SM.tt) t.push(["green", "Trend template", tipOf("tt")]);
    if (x.base && x.M.level === 1) t.push(["green", "Blue sky", "The base started at the stock's all-time high — no overhead supply."]);
    if (x.M && (x.M.tcount || 0) >= 2 && x.M.tdecr) t.push(["", `${x.M.tcount}T tighter`, "Contractions get shallower one after another — the VCP signature."]);
    return t;
  }
  function quadrant(rs, mom) {
    if (rs === null || mom === null || rs === undefined || mom === undefined) return null;
    const split = 50;
    return rs >= split ? (mom >= 0 ? "pow" : "cool") : (mom >= 0 ? "turn" : "fall");
  }
  function sessionsSince(date) {
    const cal = S.R.cal;
    let i = cal.length - 1;
    while (i >= 0 && cal[i] > date) i--;
    return cal.length - 1 - i;
  }

  // ------------------------------------------------------------------ watchlist
  const wl = () => store.get("watchlist", []);
  function toggleWatch(sym) {
    const w = wl();
    const i = w.indexOf(sym);
    if (i >= 0) w.splice(i, 1); else w.push(sym);
    store.set("watchlist", w);
    updateWlCount();
    $$(`.star[data-sym="${sym}"]`).forEach((b) => b.classList.toggle("on", w.includes(sym)));
  }
  function updateWlCount() { const n = wl().length; $("#wl-count").textContent = n ? n : ""; }
  const star = (sym) => `<button class="star ${wl().includes(sym) ? "on" : ""}" data-sym="${esc(sym)}" title="Watchlist">★</button>`;

  // ------------------------------------------------------------------ cards
  function metricsHTML(r, x) {
    const M = x.M, SM = r.SM;
    const cells = [];
    const c = (k, v, extra) => cells.push(`<div><span>${labOf(k)}${info(k, extra)}</span><b>${v}</b></div>`);
    if (x.stage === "forming") {
      c("pivot", inr(M.pivot)); c("ext", `<span class="${cls(M.ext)}">${pct(M.ext)}</span>`);
      c("baseWk", n2(M.baseWk, 1) + "w"); c("baseDepth", pct(M.baseDepth, 1, false));
      c("coil", n2(M.coil)); c("dry", n2(M.dry)); c("ud", n2(M.ud));
      c("tcount", M.tcount ?? "—", tipOf("tcount") + (M.cons && x.base.cons ? " Depths: " + x.base.cons.map((d) => d + "%").join(" → ") : ""));
    } else {
      const e = x.ep;
      cells.push(`<div><span>Breakout${info("", "The first close above the pivot of a base that passed the screen the day before.")}</span><b>${esc(e.bo.slice(5))}</b></div>`);
      c("pivot", inr(e.pivot));
      cells.push(`<div><span>From pivot${info("", "Today's close vs the pivot it broke out of.")}</span><b class="${cls(e.ext)}">${pct(e.ext)}</b></div>`);
      cells.push(`<div><span>Peak${info("", "Highest high since the breakout, vs the pivot.")}</span><b>${pct(e.peak, 0)}</b></div>`);
      cells.push(`<div><span>BO volume${info("", "Breakout-day volume ÷ the 20-day median volume.")}</span><b>${e.vx ? n2(e.vx, 1) + "×" : "—"}</b></div>`);
      c("baseWk", n2(M.baseWk, 1) + "w"); c("baseDepth", pct(M.baseDepth, 1, false)); c("coil", n2(M.coil));
    }
    c("rs", `${SM.rs ?? "—"} <small class="${cls(SM.rsMom)}">${SM.rsMom > 0 ? "+" : ""}${SM.rsMom ?? ""}</small>`);
    c("vs50", `<span class="${cls(SM.vs50)}">${pct(SM.vs50)}</span>`);
    c("vs200", `<span class="${cls(SM.vs200)}">${pct(SM.vs200)}</span>`);
    c("fromHigh", pct(-SM.fromHigh, 1));
    c("mcap", crore(SM.mcap)); c("turn", SM.turn !== null ? "₹" + n2(SM.turn, SM.turn < 10 ? 2 : 0) + " cr" : "—");
    cells.push(`<div><span>Rel vol${info("", "Today's volume ÷ the 20-day median volume.")}</span><b>${r.rv ? n2(r.rv, 1) + "×" : "—"}</b></div>`);
    cells.push(`<div><span>Price band${info("", "NSE circuit band. T2T = trade-to-trade (BE series): no intraday squaring off.")}</span><b>${r.band ? esc(r.band) + (/^\d/.test(r.band) ? "%" : "") : "—"}${r.ser === "BE" ? " · T2T" : ""}</b></div>`);
    return `<div class="metrics">${cells.join("")}</div>`;
  }

  function cardHTML(x, scName, sc) {
    const r = x.r;
    const lab = x.stage === "forming" ? x.base.label : x.ep.label;
    const eb = earlierBest(r, sc.abbr, playedRule(), x.stage === "forming" ? null : x.ep.bo);
    const tags = tagsOf(r, x).map(([c, t, tip]) => `<span class="pill ${c}" data-tip="${esc(tip)}">${esc(t)}</span>`).join("");
    const playedNote = x.stage === "played" ? `<span class="pill" data-tip="${esc(STAGE_TIP.played)}">Played out: ${esc(x.why)}</span>` : "";
    return `<div class="card scard" data-sym="${esc(r.s)}" data-stage="${x.stage}">
      <div class="hd">
        <div>
          <div class="row" style="gap:6px">${star(r.s)}<a class="sym" href="#/stock/${encodeURIComponent(r.s)}">${esc(r.s)}</a>
            <span class="pill" data-tip="${esc(STAGE_TIP[x.stage])}" style="background:var(--${x.stage});color:#fff">${STAGE_NAME[x.stage]}</span>
            <span class="pill green" data-tip="Pattern types this base matches · base number since the count last reset (a close under the 200-day) · base length">${esc(lab)}</span></div>
          <div class="nm" title="${esc(r.n)}">${esc(r.n)}${r.ind ? " · " + esc(r.ind) : ""}</div>
        </div>
        <div class="px"><b>${inr(r.c)}</b><div class="${cls(r.chg)}">${pct(r.chg, 2)}</div></div>
      </div>
      <canvas data-chart="${esc(r.s)}"></canvas>
      <div class="tags">${playedNote}${tags}</div>
      ${metricsHTML(r, x)}
      <div class="ft">
        <span>${eb && eb.num ? `Earlier bases · <b class="${cls(eb.gain)}" data-tip="Best earlier ${esc(sc.abbr || "")} breakout: pivot → played-out close (or today's close if still live)">B${eb.num} ${eb.gain > 0 ? "+" : ""}${Math.round(eb.gain)}%</b>` : ""}</span>
        <span><a href="#/stock/${encodeURIComponent(r.s)}">Details</a> · <a href="https://www.tradingview.com/chart/?symbol=NSE:${encodeURIComponent(r.s)}" target="_blank" rel="noopener">TradingView ↗</a></span>
      </div>
    </div>`;
  }

  // lazy chart rendering
  let io = null;
  function observeCharts(root, pivotOf) {
    if (io) io.disconnect();
    io = new IntersectionObserver((ents) => {
      for (const en of ents) {
        if (!en.isIntersecting) continue;
        const cv = en.target;
        io.unobserve(cv);
        const sym = cv.dataset.chart;
        chartOf(sym).then((d) => {
          const opts = { bars: S.chartBars || 190, compact: true, pivot: pivotOf(sym), lines: store.get("lines", ["sma50", "sma200"]), showCons: false };
          BChart.draw(cv, d, opts);
          cv._d = d; cv._o = opts;
        }).catch(() => { cv.replaceWith(Object.assign(document.createElement("div"), { className: "muted tiny", textContent: "chart unavailable" })); });
      }
    }, { rootMargin: "300px" });
    $$("canvas[data-chart]", root).forEach((c) => io.observe(c));
  }

  // ------------------------------------------------------------------ SCREENS PAGE
  const SORTS = {
    pivot: ["Nearest the pivot", (x) => Math.abs(x.stage === "forming" ? x.M.ext : x.ep.ext)],
    rs: ["RS rating", (x) => -(x.r.SM.rs || 0)],
    coil: ["Tightest (tightening)", (x) => x.M.coil ?? 9],
    dry: ["Driest volume", (x) => x.M.dry ?? 9],
    recent: ["Newest breakout / base", (x) => (x.ep ? x.ep.since : x.M.baseWk * 5)],
    longest: ["Longest base", (x) => -(x.M.baseWk || 0)],
    shallow: ["Shallowest base", (x) => x.M.baseDepth ?? 99],
    mcap: ["Market cap", (x) => -(x.r.SM.mcap || 0)],
    relvol: ["Volume today", (x) => -(x.r.rv || 0)],
    rsmom: ["RS gaining fastest", (x) => -(x.r.SM.rsMom || -99)],
  };

  function screensPage(slug, q) {
    const [name, sc] = screenBySlug(slug);
    const all = allScreens();
    const res = computeScreen(sc);
    const stage = q.get("stage") || store.get("stage", "forming");
    const view = q.get("view") || store.get("view", "cards");
    const sort = store.get("sort", "pivot");
    const flt = store.get("filters", {});
    const sectors = Array.from(new Set(S.rows.map((r) => r.sec).filter(Boolean))).sort();
    const inds = Array.from(new Set(S.rows.filter((r) => !flt.sec || r.sec === flt.sec).map((r) => r.ind).filter(Boolean))).sort();

    const tabs = Object.entries(all).map(([k, v]) =>
      `<a class="tab ${k === name ? "on" : ""}" href="#/s/${v.slug}">${esc(k)}${v.preset ? "" : " ✎"}</a>`).join("") +
      `<a class="tab" href="#/s/${sc.slug}?edit=new" title="Build your own screen">+ New screen</a>`;
    const rule = playedRule();
    const ruleText = [rule.below_pivot_pct ? `${rule.below_pivot_pct}% under pivot` : null, rule.below_ma ? `under ${rule.below_ma}-day` : null,
      rule.gain_pct ? `+${rule.gain_pct}% target` : null, rule.atr_trail_mult ? `${rule.atr_trail_mult}× ATR trail` : null].filter(Boolean).join(" or ") || "never";

    app().innerHTML = `
      <div class="tabs">${tabs}</div>
      <div class="screen-head">
        <div><h1>${esc(name)}</h1><p class="blurb">${esc(sc.blurb || "")}</p></div>
        <div class="row">
          <button class="btn" id="edit-btn">Edit rules</button>
          ${sc.preset ? `<a class="btn" href="#/backtest?s=${sc.slug}">Backtest this screen</a>` : ""}
          <div class="seg" id="view-seg">${["cards", "list", "breakup"].map((v) => `<button data-v="${v}" class="${v === view ? "on" : ""}">${v[0].toUpperCase() + v.slice(1)}</button>`).join("")}</div>
        </div>
      </div>
      <div id="editor"></div>
      <div class="stages">${STAGES.map((s) => `<div class="card stage ${s} ${s === stage ? "on" : ""}" data-s="${s}" data-tip="${esc(STAGE_TIP[s])}">
          <div class="n">${res[s].length}</div><div class="l">${STAGE_NAME[s]}</div></div>`).join("")}</div>
      <div class="layout">
        <div>
          <div class="toolbar">
            <label>Sort <select id="sort">${Object.entries(SORTS).map(([k, v]) => `<option value="${k}" ${k === sort ? "selected" : ""}>${v[0]}</option>`).join("")}</select></label>
            <label>Sector <select id="f-sec"><option value="">All</option>${sectors.map((s) => `<option ${s === flt.sec ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <label>Industry <select id="f-ind"><option value="">All</option>${inds.map((s) => `<option ${s === flt.ind ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <label>Index <select id="f-ix"><option value="">All</option>${(S.R.index_lists || []).map((s) => `<option ${s === flt.ix ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <label>Min RS <input id="f-rs" type="number" min="1" max="99" style="width:60px" value="${flt.rs || ""}"></label>
            <label>Band <select id="f-band"><option value="">Any</option>${["2", "5", "10", "20", "No Band"].map((b) => `<option value="${b}" ${b === flt.band ? "selected" : ""}>${b === "No Band" ? "No band" : b + "%"}</option>`).join("")}</select></label>
            <label><input type="checkbox" id="f-wl" ${flt.wl ? "checked" : ""}> Watchlist</label>
            <label data-tip="When does a breakout count as played out? Applies to every screen.">Played out <button class="btn small" id="played-btn">${esc(ruleText)}</button></label>
            <label>Chart <select id="bars">${[[63, "3M"], [126, "6M"], [190, "9M"], [252, "1Y"], [500, "2Y"]].map(([b, t]) => `<option value="${b}" ${b === (S.chartBars || 190) ? "selected" : ""}>${t}</option>`).join("")}</select></label>
          </div>
          <div id="played-box"></div>
          <div id="list"></div>
        </div>
        <aside class="card feed" id="feed"></aside>
      </div>`;

    // feed
    const feed = (S.feed || {})[name];
    const fd = $("#feed");
    if (!sc.preset) fd.innerHTML = `<h3>What changed</h3><p class="muted">The daily feed follows the built-in screens. Your screen updates live from today's data.</p>`;
    else if (!feed || !feed.length) fd.innerHTML = `<h3>What changed</h3><p class="muted">No changes recorded yet — the feed fills in from the second daily run.</p>`;
    else {
      let html = `<h3>What changed</h3>`;
      let day = null;
      for (const ev of feed.slice(0, 200)) {
        if (ev.d !== day) { day = ev.d; html += `<div class="day">${esc(day)}</div>`; }
        html += `<div class="ev"><i class="k ${esc(ev.k)}"></i><a href="#/stock/${encodeURIComponent(ev.s)}">${esc(ev.s)}</a> ${esc(ev.t)}</div>`;
      }
      fd.innerHTML = html;
    }

    // filtering + sorting
    let items = res[stage].filter((x) => {
      const r = x.r;
      if (flt.sec && r.sec !== flt.sec) return false;
      if (flt.ind && r.ind !== flt.ind) return false;
      if (flt.ix && !(r.ix || []).includes(flt.ix)) return false;
      if (flt.rs && (r.SM.rs || 0) < +flt.rs) return false;
      if (flt.band && String(r.band || "") !== flt.band) return false;
      if (flt.wl && !wl().includes(r.s)) return false;
      return true;
    });
    const key = (SORTS[sort] || SORTS.pivot)[1];
    items.sort((a, b) => key(a) - key(b));
    const pivotOf = (sym) => { const x = items.find((y) => y.r.s === sym); return x ? (x.stage === "forming" ? x.M.pivot : x.ep.pivot) : null; };

    const list = $("#list");
    if (view === "list") renderList(list, items);
    else if (view === "breakup") renderBreakup(list, res);
    else {
      let shown = 0;
      const PAGE = 24;
      list.innerHTML = `<div class="cards" id="cards"></div><div class="more"></div>`;
      const more = () => {
        const chunk = items.slice(shown, shown + PAGE).map((x) => cardHTML(x, name, sc)).join("");
        $("#cards").insertAdjacentHTML("beforeend", chunk);
        shown += PAGE;
        $(".more", list).innerHTML = shown < items.length ? `<button class="btn" id="more">Show more (${items.length - shown})</button>` : (items.length ? "" : `<p class="muted">Nothing here with these filters.</p>`);
        const mb = $("#more"); if (mb) mb.onclick = more;
        observeCharts(list, pivotOf);
      };
      more();
    }

    // events
    $$(".stage").forEach((el) => (el.onclick = () => { store.set("stage", el.dataset.s); go(`#/s/${sc.slug}?stage=${el.dataset.s}`); }));
    $$("#view-seg button").forEach((b) => (b.onclick = () => { store.set("view", b.dataset.v); go(`#/s/${sc.slug}?stage=${stage}&view=${b.dataset.v}`); }));
    $("#sort").onchange = (e) => { store.set("sort", e.target.value); rerender(); };
    const setF = (k, v) => { const f = store.get("filters", {}); f[k] = v; if (k === "sec") f.ind = ""; store.set("filters", f); rerender(); };
    $("#f-sec").onchange = (e) => setF("sec", e.target.value);
    $("#f-ind").onchange = (e) => setF("ind", e.target.value);
    $("#f-ix").onchange = (e) => setF("ix", e.target.value);
    $("#f-rs").onchange = (e) => setF("rs", e.target.value);
    $("#f-band").onchange = (e) => setF("band", e.target.value);
    $("#f-wl").onchange = (e) => setF("wl", e.target.checked);
    $("#bars").onchange = (e) => { S.chartBars = +e.target.value; rerender(); };
    $("#played-btn").onclick = () => playedEditor($("#played-box"));
    $("#edit-btn").onclick = () => screenEditor($("#editor"), name, sc);
    if (q.get("edit")) screenEditor($("#editor"), q.get("edit") === "new" ? "" : name, q.get("edit") === "new" ? { rules: { ...sc.rules }, blurb: "" } : sc, true);
  }

  function renderList(el, items) {
    const cols = [["s", "Stock"], ["stage", "Stage"], ["lab", "Base"], ["c", "Price"], ["chg", "1d %"], ["pivot", "Pivot"], ["ext", "vs pivot"],
      ["baseWk", "Weeks"], ["baseDepth", "Depth"], ["coil", "Tight."], ["dry", "Dry"], ["rs", "RS"], ["rsMom", "ΔRS"], ["mcap", "Mcap cr"], ["ind", "Industry"]];
    const rows = items.map((x) => ({
      s: x.r.s, stage: STAGE_NAME[x.stage], lab: x.stage === "forming" ? x.base.label : x.ep.label, c: x.r.c, chg: x.r.chg,
      pivot: x.stage === "forming" ? x.M.pivot : x.ep.pivot, ext: x.stage === "forming" ? x.M.ext : x.ep.ext, baseWk: x.M.baseWk,
      baseDepth: x.M.baseDepth, coil: x.M.coil, dry: x.M.dry, rs: x.r.SM.rs, rsMom: x.r.SM.rsMom, mcap: x.r.SM.mcap, ind: x.r.ind || "",
    }));
    sortableTable(el, cols, rows, (k, v, row) => {
      if (k === "s") return `${star(v)} <a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>`;
      if (k === "chg" || k === "ext") return `<span class="${cls(v)}">${pct(v)}</span>`;
      if (k === "c" || k === "pivot") return n2(v);
      if (k === "mcap") return v ? Math.round(v).toLocaleString("en-IN") : "—";
      if (typeof v === "number") return n2(v, k === "rs" || k === "rsMom" ? 0 : 2);
      return esc(v);
    }, "listv");
  }

  function renderBreakup(el, res) {
    const by = store.get("breakup_by", "sec");
    const groups = {};
    for (const s of STAGES) for (const x of res[s]) {
      const keys = by === "ix" ? (x.r.ix || []) : [x.r[by] || "—"];
      for (const g of keys) { groups[g] = groups[g] || { forming: 0, fresh: 0, climbing: 0, played: 0, n: 0 }; groups[g][s]++; groups[g].n++; }
    }
    const total = {};
    for (const r of S.rows) { const keys = by === "ix" ? (r.ix || []) : [r[by] || "—"]; for (const g of keys) total[g] = (total[g] || 0) + 1; }
    const rows = Object.entries(groups).map(([g, v]) => ({ g, ...v, tot: total[g] || 0, share: v.n / Math.max(1, total[g] || 1) * 100 }));
    el.innerHTML = `<div class="card breakup"><div class="row"><b>Stage by</b>
      <div class="seg" id="bu-seg">${[["sec", "Sector"], ["ind", "Industry"], ["nind", "NSE industry"], ["ix", "Index"]].map(([k, t]) => `<button data-k="${k}" class="${k === by ? "on" : ""}">${t}</button>`).join("")}</div>
      <span class="muted tiny">How many stocks of each group are on this screen, by stage.</span></div><div id="bu-tbl"></div></div>`;
    sortableTable($("#bu-tbl"), [["g", "Group"], ["n", "On screen"], ["tot", "Stocks"], ["share", "% of group"], ["forming", "Forming"], ["fresh", "Fresh"], ["climbing", "Climbing"], ["played", "Played"], ["bar", "Mix"]],
      rows.map((r) => ({ ...r, bar: r.n })), (k, v, row) => {
        if (k === "share") return n2(v, 1) + "%";
        if (k === "bar") return `<div class="bar-stack">${STAGES.map((s) => `<i style="width:${row[s] / Math.max(1, row.n) * 100}%;background:var(--${s})"></i>`).join("")}</div>`;
        return esc(v);
      }, "", "n");
    $$("#bu-seg button").forEach((b) => (b.onclick = () => { store.set("breakup_by", b.dataset.k); rerender(); }));
  }

  function sortableTable(el, cols, rows, fmt, klass, defSort) {
    let sk = defSort || null, sd = -1;
    const draw = () => {
      if (sk) rows.sort((a, b) => {
        const x = a[sk], y = b[sk];
        if (typeof x === "number" || typeof y === "number") return ((x ?? -1e18) - (y ?? -1e18)) * sd;
        return String(x ?? "").localeCompare(String(y ?? "")) * sd;
      });
      el.innerHTML = `<div class="card" style="overflow:auto;max-height:75vh"><table class="t ${klass || ""}"><thead><tr>${cols.map(([k, t]) =>
        `<th data-k="${k}" class="${typeof rows[0]?.[k] === "number" ? "num" : ""}">${esc(t)}${sk === k ? (sd < 0 ? " ↓" : " ↑") : ""}</th>`).join("")}</tr></thead><tbody>${
        rows.map((r) => `<tr>${cols.map(([k]) => `<td class="${typeof r[k] === "number" ? "num" : ""}">${fmt(k, r[k], r)}</td>`).join("")}</tr>`).join("")}</tbody></table>
        ${rows.length ? "" : `<p class="muted" style="padding:12px">Nothing to show.</p>`}</div>`;
      $$("th", el).forEach((th) => (th.onclick = () => { const k = th.dataset.k; sd = sk === k ? -sd : -1; sk = k; draw(); }));
    };
    draw();
  }

  function playedEditor(box) {
    if (box.innerHTML) { box.innerHTML = ""; return; }
    const r = playedRule();
    const sel = (id, opts, v) => `<select id="${id}">${opts.map(([val, t]) => `<option value="${val}" ${String(val) === String(v ?? "") ? "selected" : ""}>${t}</option>`).join("")}</select>`;
    box.innerHTML = `<div class="card editor"><b>A breakout has played out when it…</b>
      <div class="row" style="margin-top:8px">
        <label>closes under its pivot by ${sel("po-d", [["", "—"], [3, "3%"], [5, "5%"], [8, "8%"], [10, "10%"], [15, "15%"]], r.below_pivot_pct)}</label>
        <label>or closes under its ${sel("po-m", [["", "—"], [10, "10-day"], [20, "20-day"], [50, "50-day"]], r.below_ma)} line</label>
        <label>or gains ${sel("po-g", [["", "—"], [20, "20%"], [25, "25%"], [30, "30%"], [50, "50%"]], r.gain_pct)}</label>
        <label>or hits an ATR trail ${sel("po-a", [["", "—"], [2, "2×"], [2.5, "2.5×"], [3, "3×"]], r.atr_trail_mult)}</label>
        <button class="btn primary" id="po-save">Apply</button><button class="btn" id="po-reset">Default</button></div>
      <p class="muted tiny">The moving-average rule only counts after the price has closed above the line once. Played-out stocks stay listed for ${S.R.stages.played_lookback_sessions} sessions.</p></div>`;
    const v = (id) => { const x = $(id).value; return x === "" ? null : +x; };
    $("#po-save").onclick = () => { store.set("played", { below_pivot_pct: v("#po-d"), below_ma: v("#po-m"), gain_pct: v("#po-g"), atr_trail_mult: v("#po-a") }); rerender(); };
    $("#po-reset").onclick = () => { try { localStorage.removeItem("bp_played"); } catch (e) { /* */ } rerender(); };
  }

  const EDIT_FIELDS = ["baseWk", "baseDepth", "coil", "dry", "ud", "net", "ext", "level", "overhead", "squats", "shakeouts", "dryDepth", "tcount", "tdecr", "tlast",
    "rs", "rsMom", "vs50", "vs150", "vs200", "fromHigh", "aboveLow", "fromAth", "mcap", "turn", "listedWk", "tt", "vol1050", "atr1050", "ud50", "price"];

  function screenEditor(box, name, sc, isNew) {
    if (box.innerHTML && !isNew) { box.innerHTML = ""; return; }
    const rules = { ...(sc.rules || {}) };
    const draw = () => {
      box.innerHTML = `<div class="card editor">
        <div class="row"><b>${isNew || !name ? "New screen" : sc.preset ? "Copy & edit: " + esc(name) : "Edit: " + esc(name)}</b>
          <input type="text" id="se-name" placeholder="Screen name" value="${esc(sc.preset || isNew ? "" : name)}">
          <input type="text" id="se-blurb" placeholder="Description (optional)" style="flex:1" value="${esc(sc.preset ? "" : sc.blurb || "")}"></div>
        <p class="muted tiny">Each rule keeps stocks whose value is between min and max (leave a side empty for no limit). Base rules are judged on the base; a breakout counts if base + stock passed the day before it broke out. The liquidity floor (₹${S.R.universe.min_mcap_cr} cr market cap, ₹${S.R.universe.min_turnover_cr} cr median turnover, price ≥ ₹${S.R.universe.min_price}) always applies.</p>
        <div class="rules">${Object.entries(rules).map(([k, [lo, hi]]) => `<div class="rule"><span>${labOf(k)}${info(k)}</span>
          <input type="number" step="any" data-k="${k}" data-side="0" value="${lo ?? ""}" placeholder="min">
          <input type="number" step="any" data-k="${k}" data-side="1" value="${hi ?? ""}" placeholder="max"></div>`).join("")}</div>
        <div class="row" style="margin-top:10px"><select id="se-add"><option value="">+ Add a rule…</option>${EDIT_FIELDS.filter((k) => !(k in rules)).map((k) => `<option value="${k}">${labOf(k)}</option>`).join("")}</select>
          <label class="tiny"><input type="checkbox" id="se-ipo" ${sc.ignore_history_floor ? "checked" : ""}> allow stocks listed under ${S.R.universe.min_history_days} sessions</label>
          <span style="flex:1"></span>
          <button class="btn" id="se-cancel">Close</button>
          ${!sc.preset && name ? `<button class="btn" id="se-del">Delete screen</button>` : ""}
          <button class="btn primary" id="se-save">Save screen</button></div></div>`;
      $$(".rule input", box).forEach((inp) => (inp.onchange = () => {
        const k = inp.dataset.k, side = +inp.dataset.side;
        const v = inp.value === "" ? null : +inp.value;
        rules[k] = [...rules[k]]; rules[k][side] = v;
      }));
      $("#se-add").onchange = (e) => { if (e.target.value) { rules[e.target.value] = [null, null]; draw(); } };
      $("#se-cancel").onclick = () => (box.innerHTML = "");
      const del = $("#se-del");
      if (del) del.onclick = () => { const all = store.get("screens", {}); delete all[name]; store.set("screens", all); go("#/"); };
      $("#se-save").onclick = () => {
        const nm = $("#se-name").value.trim();
        if (!nm) { $("#se-name").focus(); return; }
        if (S.R.screens[nm]) { alert("That name is a built-in screen — pick another."); return; }
        const clean = {};
        for (const [k, v] of Object.entries(rules)) if (v[0] !== null || v[1] !== null) clean[k] = v;
        const all = store.get("screens", {});
        if (name && !sc.preset && name !== nm) delete all[name];
        all[nm] = { blurb: $("#se-blurb").value.trim(), rules: clean, ignore_history_floor: $("#se-ipo").checked };
        store.set("screens", all);
        go("#/s/c-" + slugify(nm));
      };
    };
    draw();
  }

  // ------------------------------------------------------------------ STOCK PAGE
  async function stockPage(sym) {
    const r = S.bySym[sym];
    if (!r) {
      app().innerHTML = `<h1>${esc(sym)}</h1><p class="muted">Not in today's universe (too illiquid, too new, or not an NSE EQ/BE stock).
        <a href="https://www.tradingview.com/chart/?symbol=NSE:${encodeURIComponent(sym)}" target="_blank" rel="noopener">Open on TradingView ↗</a></p>`;
      return;
    }
    const rule = playedRule();
    const scr = allScreens();
    const stRows = Object.entries(scr).map(([k, sc]) => {
      const st = stageOf(r, sc, rule);
      return `<tr><td><a href="#/s/${sc.slug}">${esc(k)}</a></td><td>${st.length ? st.map((x) => `<span class="pill" style="background:var(--${x.stage});color:#fff">${STAGE_NAME[x.stage]}</span> ${esc(x.stage === "forming" ? x.base.label : x.ep.label)}${x.why ? " — " + esc(x.why) : ""}`).join("<br>") : '<span class="muted">—</span>'}</td></tr>`;
    }).join("");
    const SM = r.SM;
    app().innerHTML = `
      <div class="stock-top"><div><h1>${star(r.s)} ${esc(r.s)} <span class="muted" style="font-weight:400;font-size:15px">${esc(r.n)}</span></h1>
        <div class="muted">${esc(r.sec || "")}${r.ind ? " · " + esc(r.ind) : ""}${r.nind ? " · NSE: " + esc(r.nind) : ""}${(r.ix || []).length ? " · " + esc(r.ix.slice(0, 4).join(", ")) : ""}</div></div>
        <div style="text-align:right"><b style="font-size:22px">${inr(r.c)}</b> <span class="${cls(r.chg)}">${pct(r.chg, 2)}</span>
        <div class="muted tiny">O ${n2(r.o)} H ${n2(r.h)} L ${n2(r.l)} · Vol ${r.v.toLocaleString("en-IN")} (${n2(r.rv, 1)}× median) · ₹${n2(r.t1)} cr traded</div></div></div>
      <div class="row" style="margin:8px 0">
        <div class="seg" id="rng">${["Fit", "1M", "3M", "6M", "YTD", "1Y", "18M", "3Y", "5Y", "Max"].map((t) => `<button data-r="${t}" class="${t === "1Y" ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="seg" id="mas">${["sma10", "sma20", "ema21", "sma50", "sma150", "sma200"].map((m) => `<button data-m="${m}" class="${["sma50", "sma200"].includes(m) ? "on" : ""}">${m.toUpperCase()}</button>`).join("")}</div>
        <label class="tiny"><input type="checkbox" id="bss" checked> bases</label><label class="tiny"><input type="checkbox" id="cons" checked> contractions</label><label class="tiny"><input type="checkbox" id="logs"> log</label>
        <a class="btn small" href="https://www.tradingview.com/chart/?symbol=NSE:${encodeURIComponent(r.s)}" target="_blank" rel="noopener">TradingView ↗</a>
        <a class="btn small" href="https://www.nseindia.com/get-quotes/equity?symbol=${encodeURIComponent(r.s)}" target="_blank" rel="noopener">NSE ↗</a>
        <a class="btn small" href="https://www.screener.in/company/${encodeURIComponent(r.s)}/" target="_blank" rel="noopener">Screener.in ↗</a>
      </div>
      <div class="card bigchart"><div class="chart-tip" id="ctip"></div><canvas id="big"></canvas>
        <div class="muted tiny" style="padding:4px 6px"><b>Drag</b> to move · <b>scroll / pinch</b> to zoom · <b>double-click</b> for the latest bar · arrow keys. Boxes = bases (pivot to low; green = all-time-high level, grey = inner) · dashed line = current pivot · ○ squat · <span style="color:var(--down)">●</span> failed poke · <span style="color:var(--ma1)">●</span> shakeout · HVQ/HVY/HVE = highest volume of the quarter / year / ever</div></div>
      <div class="grid2" style="margin-top:14px">
        <div class="card"><h3 style="padding:12px 14px 0">On each screen</h3><table class="t">${stRows}</table></div>
        <div class="card"><h3 style="padding:12px 14px 0">Stock</h3><div class="kv">${["rs", "rsMom", "vs50", "vs150", "vs200", "fromHigh", "aboveLow", "fromAth", "mcap", "turn", "listedWk", "vol1050", "atr1050", "ud50", "tt"].map((k) =>
          `<div><span>${labOf(k)}${info(k)}</span><b>${k === "mcap" ? crore(SM[k]) : k === "tt" ? (SM[k] ? "Yes" : "No") : SM[k] ?? "—"}</b></div>`).join("")}
          <div><span>Price band</span><b>${esc(r.band || "—")}${r.ser === "BE" ? " · T2T" : ""}</b></div><div><span>Listed</span><b>${esc(r.lst || "—")}</b></div></div></div>
      </div>
      <h2>Open bases</h2><div id="open"></div>
      <h2>Breakouts in the last year</h2><div id="bos"></div>`;
    const fcols = [["label", "Base"], ["start", "Started"], ["pivot", "Pivot"], ["ext", "vs pivot"], ["baseDepth", "Depth"], ["coil", "Tight."], ["dry", "Dry"], ["ud", "U/D"], ["level", "Level"], ["overhead", "Overhead"], ["squats", "Squats"], ["cons", "Contractions"]];
    sortableTable($("#open"), fcols, r.f.map((f) => ({ label: f.label, start: f.start, pivot: f.M.pivot, ext: f.M.ext, baseDepth: f.M.baseDepth, coil: f.M.coil, dry: f.M.dry, ud: f.M.ud, level: f.M.level, overhead: f.M.overhead, squats: f.M.squats, cons: (f.cons || []).map((d) => d + "%").join(" → ") })),
      (k, v) => (k === "ext" ? `<span class="${cls(v)}">${pct(v)}</span>` : typeof v === "number" ? n2(v, k === "level" || k === "squats" ? 0 : 2) : esc(v)));
    sortableTable($("#bos"), [["bo", "Breakout"], ["label", "Base"], ["pivot", "Pivot"], ["vx", "Volume ×"], ["peak", "Peak %"], ["ext", "Now vs pivot"], ["status", "Status"]],
      r.e.slice().reverse().map((e) => { const off = playedOff(e, rule); return { bo: e.bo, label: e.label, pivot: e.pivot, vx: e.vx, peak: e.peak, ext: e.ext, status: off && off[0] <= e.since ? "Played out: " + playedWhy(e, rule, off) : e.since < S.R.stages.fresh_sessions ? "Fresh" : "Climbing" + (e.fp ? " (failed poke)" : "") }; }),
      (k, v) => (k === "ext" || k === "peak" ? `<span class="${cls(v)}">${pct(v)}</span>` : typeof v === "number" ? n2(v) : esc(v)));
    const d = await chartOf(sym);
    const cv = $("#big");
    const opts = { bars: 252, lines: store.get("biglines", ["sma50", "sma200"]), pivot: r.f.length ? r.f.reduce((a, f) => (f.M.level >= a.M.level ? f : a)).M.pivot : null, showCons: true };
    $$("#mas button").forEach((b) => b.classList.toggle("on", opts.lines.includes(b.dataset.m)));
    const redraw = () => BChart.draw(cv, d, opts);
    const N = d.c.length;
    const span = (t) => {
      if (t === "Max") return N;
      if (t === "YTD") { const y = d.dates[N - 1].slice(0, 4); return Math.max(20, N - d.dates.findIndex((x) => x && x.startsWith(y))); }
      if (t === "Fit") {   // from the start of the oldest open base, with a little room
        const open = (d.bases || []).filter((b) => b.forming).map((b) => b.a);
        return open.length ? Math.min(N, Math.max(40, Math.round((N - Math.min(...open)) * 1.08))) : 252;
      }
      return { "1M": 21, "3M": 63, "6M": 126, "1Y": 252, "18M": 378, "3Y": 756, "5Y": 1260 }[t];
    };
    const tf = store.get("bigrange", "1Y");
    opts.bars = span(tf);
    $$("#rng button").forEach((x) => x.classList.toggle("on", x.dataset.r === tf));
    redraw();
    BChart.attachHover(cv, d, opts, $("#ctip"), () => $$("#rng button").forEach((x) => x.classList.toggle("on", false)));
    $$("#rng button").forEach((b) => (b.onclick = () => {
      opts.bars = span(b.dataset.r); opts.end = null; store.set("bigrange", b.dataset.r);
      $$("#rng button").forEach((x) => x.classList.toggle("on", x === b)); redraw();
    }));
    $("#bss").onchange = (e) => { opts.showBases = e.target.checked; redraw(); };
    $$("#mas button").forEach((b) => (b.onclick = () => {
      b.classList.toggle("on"); opts.lines = $$("#mas button.on").map((x) => x.dataset.m); store.set("biglines", opts.lines); redraw();
    }));
    $("#cons").onchange = (e) => { opts.showCons = e.target.checked; redraw(); };
    $("#logs").onchange = (e) => { opts.log = e.target.checked; redraw(); };
  }

  // ------------------------------------------------------------------ MARKET
  async function marketPage(tab, q) {
    if (!S.market) S.market = await getJSON("data/market.json");
    const tabs = [["breadth", "Breadth"], ["rotation", "Rotation"], ["strength", "Strength"], ["indices", "Indices"], ["compare", "Compare"]];
    tab = tab || "breadth";
    app().innerHTML = `<h1>Market</h1><div class="tabs">${tabs.map(([k, t]) => `<a class="tab ${k === tab ? "on" : ""}" href="#/market/${k}">${t}</a>`).join("")}</div><div id="mk"></div>`;
    const el = $("#mk");
    if (tab === "breadth") return breadthTab(el);
    if (tab === "rotation") return rotationTab(el);
    if (tab === "strength") return strengthTab(el);
    if (tab === "indices") return indicesTab(el);
    if (tab === "compare") return compareTab(el, q);
  }

  async function breadthTab(el) {
    if (!S.breadth) S.breadth = await getJSON("data/breadth.json");
    const B = S.breadth;
    const tf = store.get("btf", 252);
    const N = B.dates.length;
    const i0 = tf === 0 ? 0 : Math.max(0, N - tf);
    const xs = B.dates.slice(i0);
    const s = (k) => (B.series[k] || []).slice(i0);
    const last = (k, back = 0) => { const a = B.series[k] || []; return a[a.length - 1 - back]; };
    const sumRows = [["n", "Stocks in the universe"], ["up", "% up today"], ["sma20", "% above 20-day"], ["sma50", "% above 50-day"], ["sma200", "% above 200-day"], ["uptrend", "% in confirmed uptrend"], ["tt", "% on trend template"], ["nh", "New 52-week highs"], ["nl", "New 52-week lows"], ["ath5", "% within 5% of ATH"], ["bo", "Base breakouts"], ["sq", "Squats"]];
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><div class="seg" id="tf">${[[21, "1M"], [63, "3M"], [126, "6M"], [252, "1Y"], [504, "2Y"], [1260, "5Y"], [0, "Max"]].map(([v, t]) => `<button data-v="${v}" class="${v === tf ? "on" : ""}">${t}</button>`).join("")}</div>
      <span class="muted tiny">Universe: NSE stocks with price ≥ ₹${S.R.universe.min_price} and median turnover ≥ ₹${S.R.universe.min_turnover_cr} cr. Each day's numbers use only that day's data.</span></div>
      <div class="card" style="margin-bottom:14px;overflow:auto"><table class="t"><tr><th></th><th class="num">Today</th><th class="num">1 week ago</th><th class="num">1 month ago</th><th class="num">3 months ago</th></tr>
        ${sumRows.map(([k, t]) => `<tr><td>${t}</td>${[0, 5, 21, 63].map((b) => `<td class="num">${last(k, b) ?? "—"}</td>`).join("")}</tr>`).join("")}</table></div>
      <div class="mgrid">
        <div class="card mcard"><h3>% of stocks above their moving averages <select id="ma-set"><option value="sma">SMA 10/20/50/200</option><option value="sma2">SMA 100/150/200</option><option value="ema">EMA 10/21/50/200</option></select></h3><canvas id="c-ma"></canvas></div>
        <div class="card mcard"><h3>Nifty 500 vs % in confirmed uptrend${info("", "Confirmed uptrend: close above the 150 and 200-day SMAs with the 150 above the 200.")}</h3><canvas id="c-up"></canvas></div>
        <div class="card mcard"><h3>Net new 52-week highs</h3><canvas id="c-nnh"></canvas></div>
        <div class="card mcard"><h3>New highs and new lows</h3><canvas id="c-hl"></canvas></div>
        <div class="card mcard"><h3>% within <select id="ath-x">${[0, 1, 2, 3, 5, 10, 15, 25].map((x) => `<option value="${x}" ${x === 5 ? "selected" : ""}>${x}%</option>`).join("")}</select> of the all-time high</h3><canvas id="c-ath"></canvas></div>
        <div class="card mcard"><h3>Base breakouts and squats (5-day total)</h3><canvas id="c-bo"></canvas></div>
        <div class="card mcard"><h3>12-month range: % in the top / bottom quarter</h3><canvas id="c-rng"></canvas></div>
        <div class="card mcard"><h3>% of stocks up / down each day (10-day average)</h3><canvas id="c-ud"></canvas></div>
      </div>`;
    const avg = (a, n) => a.map((_, i) => { if (i < n - 1) return null; let s2 = 0; for (let j = i - n + 1; j <= i; j++) s2 += a[j] || 0; return +(s2 / n).toFixed(1); });
    const sum = (a, n) => a.map((_, i) => { let s2 = 0; for (let j = Math.max(0, i - n + 1); j <= i; j++) s2 += a[j] || 0; return s2; });
    const C = ["var(--ma1)", "var(--up)", "var(--squat)", "var(--down)"].map((v) => getComputedStyle(document.documentElement).getPropertyValue(v.slice(4, -1)).trim());
    const drawMA = () => {
      const set = $("#ma-set").value;
      const keys = set === "sma" ? ["sma10", "sma20", "sma50", "sma200"] : set === "sma2" ? ["sma100", "sma150", "sma200"] : ["ema10", "ema21", "ema50", "ema200"];
      BChart.lines($("#c-ma"), xs, keys.map((k, i) => ({ name: k.toUpperCase(), v: s(k), color: C[i % 4] })), { min: 0, max: 100, fmt: (t) => t + "%" });
    };
    drawMA();
    $("#ma-set").onchange = drawMA;
    const n5 = s("n500");
    BChart.lines($("#c-up"), xs, [{ name: "% confirmed uptrend", v: s("uptrend"), color: C[1] }, { name: "Nifty 500 (scaled)", v: scaleTo(n5, s("uptrend")), color: C[0], width: 1 }], { fmt: (t) => t + "%" });
    BChart.lines($("#c-nnh"), xs, [{ name: "Net new highs", v: s("nnh"), color: C[0], bars: true }], { zero: 0 });
    BChart.lines($("#c-hl"), xs, [{ name: "New highs", v: s("nh"), color: C[1] }, { name: "New lows", v: s("nl"), color: C[3] }], { min: 0 });
    const drawAth = () => BChart.lines($("#c-ath"), xs, [{ name: "% within " + $("#ath-x").value + "% of ATH", v: s("ath" + $("#ath-x").value), color: C[1] }], { min: 0, fmt: (t) => t + "%" });
    drawAth(); $("#ath-x").onchange = drawAth;
    BChart.lines($("#c-bo"), xs, [{ name: "Breakouts", v: sum(s("bo"), 5), color: C[1] }, { name: "Squats", v: sum(s("sq"), 5), color: C[2] }], { min: 0 });
    BChart.lines($("#c-rng"), xs, [{ name: "Top quarter", v: s("rngTop"), color: C[1] }, { name: "Bottom quarter", v: s("rngBot"), color: C[3] }], { min: 0, fmt: (t) => t + "%" });
    BChart.lines($("#c-ud"), xs, [{ name: "% up", v: avg(s("up"), 10), color: C[1] }, { name: "% down", v: avg(s("down"), 10), color: C[3] }], { fmt: (t) => t + "%" });
    $$("#tf button").forEach((b) => (b.onclick = () => { store.set("btf", +b.dataset.v); breadthTab(el); }));
  }
  function scaleTo(a, ref) {
    const av = a.filter((x) => x !== null && x !== undefined), rv = ref.filter((x) => x !== null && x !== undefined);
    if (!av.length || !rv.length) return a;
    const amin = Math.min(...av), amax = Math.max(...av), rmin = Math.min(...rv), rmax = Math.max(...rv);
    return a.map((x) => (x === null || x === undefined ? null : rmin + (x - amin) / ((amax - amin) || 1) * (rmax - rmin)));
  }

  function rotationTab(el) {
    const by = store.get("rot_by", "industries");
    const minN = store.get("rot_min", 5);
    const groups = (S.market[by] || []).filter((g) => g.n >= minN && g.rs !== null && g.rsMom !== null);
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><div class="seg" id="rot-by">${[["sectors", "Sectors"], ["industries", "Industries"], ["nse_industries", "NSE industries"]].map(([k, t]) => `<button data-k="${k}" class="${k === by ? "on" : ""}">${t}</button>`).join("")}</div>
      <label class="tiny">Min stocks in group <input type="number" id="rot-min" value="${minN}" min="1" style="width:60px"></label>
      <span class="muted tiny">x = the group's median RS rating, y = its median RS change over a month. Top-right = leading and getting stronger.</span></div>
      <div class="card mcard tall"><canvas id="rot"></canvas></div><div id="rot-tbl" style="margin-top:14px"></div><div id="rot-members"></div>`;
    const color = (g) => ({ pow: "#16a34a", turn: "#2563eb", cool: "#d97706", fall: "#dc2626" })[quadrant(g.rs, g.rsMom)];
    BChart.scatter($("#rot"), groups.map((g) => ({ x: g.rs, y: g.rsMom, label: g.g, color: color(g), r: Math.min(10, 3 + Math.sqrt(g.n)) })), { xmin: 1, xmax: 99, ysym: true, xsplit: 50 });
    sortableTable($("#rot-tbl"), [["g", "Group"], ["n", "Stocks"], ["rs", "Median RS"], ["rsMom", "RS Δ1m"], ["chg", "Median 1d %"], ["q", "Quadrant"]],
      groups.map((g) => ({ g: g.g, n: g.n, rs: g.rs, rsMom: g.rsMom, chg: g.chg, q: { pow: "Powering up", turn: "Turning up", cool: "Cooling off", fall: "Falling back" }[quadrant(g.rs, g.rsMom)] })),
      (k, v) => (k === "g" ? `<a href="javascript:void 0" data-g="${esc(v)}">${esc(v)}</a>` : k === "chg" ? `<span class="${cls(v)}">${pct(v, 2)}</span>` : esc(v ?? "—")), "", "rs");
    el.onclick = (e) => {
      const a = e.target.closest("[data-g]");
      if (!a) return;
      const g = groups.find((x) => x.g === a.dataset.g);
      $("#rot-members").innerHTML = `<h2>${esc(g.g)}</h2><div id="rm"></div>`;
      sortableTable($("#rm"), [["s", "Stock"], ["n", "Name"], ["rs", "RS"], ["rsMom", "ΔRS"], ["chg", "1d %"], ["vs200", "vs 200D"]],
        g.members.map((s2) => S.bySym[s2]).filter(Boolean).map((r) => ({ s: r.s, n: r.n, rs: r.SM.rs, rsMom: r.SM.rsMom, chg: r.chg, vs200: r.SM.vs200 })),
        (k, v) => (k === "s" ? `<a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "chg" || k === "vs200" ? `<span class="${cls(v)}">${pct(v)}</span>` : esc(v ?? "—")), "", "rs");
      $("#rot-members").scrollIntoView({ behavior: "smooth" });
    };
    $$("#rot-by button").forEach((b) => (b.onclick = () => { store.set("rot_by", b.dataset.k); rotationTab(el); }));
    $("#rot-min").onchange = (e) => { store.set("rot_min", +e.target.value || 1); rotationTab(el); };
  }

  function strengthTab(el) {
    const sec = store.get("str_sec", "");
    const sectors = Array.from(new Set(S.rows.map((r) => r.sec).filter(Boolean))).sort();
    const pts = S.rows.filter((r) => r.SM.liquid && r.SM.rs !== null && r.SM.rsMom !== null && (!sec || r.sec === sec));
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><label>Sector <select id="str-sec"><option value="">All</option>${sectors.map((s) => `<option ${s === sec ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
      <span class="muted tiny">Every liquid stock: RS rating (x) vs its change over the last month (y). Click a dot to open the stock.</span></div>
      <div class="card mcard tall"><canvas id="str"></canvas></div>
      <div class="stats" style="margin-top:14px">${["pow", "turn", "cool", "fall"].map((qd) => `<div class="card stat"><b>${pts.filter((r) => quadrant(r.SM.rs, r.SM.rsMom) === qd).length}</b><span>${{ pow: "Powering up", turn: "Turning up", cool: "Cooling off", fall: "Falling back" }[qd]}</span></div>`).join("")}</div>`;
    const col = { pow: "#16a34a", turn: "#2563eb", cool: "#d97706", fall: "#dc2626" };
    const cv = $("#str");
    const top = new Set(pts.slice().sort((a, b) => b.SM.rsMom - a.SM.rsMom).slice(0, 25).map((r) => r.s));
    BChart.scatter(cv, pts.map((r) => ({ x: r.SM.rs, y: r.SM.rsMom, label: top.has(r.s) ? r.s : "", color: col[quadrant(r.SM.rs, r.SM.rsMom)], r: 2.5, sym: r.s })), { xmin: 1, xmax: 99, ysym: true });
    cv.onclick = (e) => {
      const g = cv._sc; if (!g) return;
      const rc = cv.getBoundingClientRect();
      let best = null, bd = 64;
      for (const p of g.pts) { const dx = g.tx(p.x) - (e.clientX - rc.left), dy = g.ty(p.y) - (e.clientY - rc.top); const dd = dx * dx + dy * dy; if (dd < bd) { bd = dd; best = p; } }
      if (best) go("#/stock/" + encodeURIComponent(best.sym));
    };
    $("#str-sec").onchange = (e) => { store.set("str_sec", e.target.value); strengthTab(el); };
  }

  function indicesTab(el) {
    const rows = (S.market.indices || []).map((x) => ({ name: x.name, tk: x.tk, c: x.c, r1d: x.r1d, r1w: x.r1w, r1m: x.r1m, r3m: x.r3m, r6m: x.r6m, r1y: x.r1y, rytd: x.rytd, rs: x.rs, rsMom: x.rsMom, vs50: x.vs50, vs200: x.vs200, fromHigh: x.fromHigh }));
    el.innerHTML = `<p class="muted">Every NSE index Yahoo Finance carries with full history. RS = the index's weighted 3/6/9/12-month return ranked against all stocks. Click a name for its chart.</p><div id="ix-tbl"></div><div id="ix-chart"></div>`;
    sortableTable($("#ix-tbl"), [["name", "Index"], ["c", "Close"], ["r1d", "1D"], ["r1w", "1W"], ["r1m", "1M"], ["r3m", "3M"], ["r6m", "6M"], ["r1y", "1Y"], ["rytd", "YTD"], ["rs", "RS"], ["rsMom", "ΔRS"], ["vs50", "vs 50D"], ["vs200", "vs 200D"], ["fromHigh", "Off 52w high"]],
      rows, (k, v, row) => k === "name" ? `<a href="javascript:void 0" data-tk="${esc(row.tk)}">${esc(v)}</a>` : k === "c" ? n2(v) : k === "rs" || k === "rsMom" ? esc(v ?? "—") : k === "fromHigh" ? pct(-v) : `<span class="${cls(v)}">${pct(v)}</span>`, "heat", "r1m");
    el.onclick = async (e) => {
      const a = e.target.closest("[data-tk]");
      if (!a) return;
      const tk = a.dataset.tk;
      const name = tk.replace("^", "IDX_").replace(/\./g, "_").replace(/&/g, "and");
      const d = await chartOf(name);
      $("#ix-chart").innerHTML = `<h2>${esc(a.textContent)}</h2><div class="card bigchart"><div class="chart-tip" id="ictip"></div><canvas id="ixc"></canvas></div>`;
      const opts = { bars: 252, lines: ["sma50", "sma200"] };
      BChart.draw($("#ixc"), d, opts); BChart.attachHover($("#ixc"), d, opts, $("#ictip"));
      $("#ix-chart").scrollIntoView({ behavior: "smooth" });
    };
  }

  async function compareTab(el, q) {
    const syms = (q.get("s") || store.get("cmp", "IDX_CRSLDX,RELIANCE,HDFCBANK")).split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
    const per = +(q.get("p") || store.get("cmp_p", 252));
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><input type="text" id="cmp-in" style="width:420px" value="${esc(syms.join(", "))}" placeholder="Symbols, comma separated (indices: IDX_NSEI, IDX_CRSLDX …)">
      <div class="seg" id="cmp-p">${[[21, "1M"], [63, "3M"], [126, "6M"], [252, "1Y"], [520, "2Y"]].map(([v, t]) => `<button data-v="${v}" class="${v === per ? "on" : ""}">${t}</button>`).join("")}</div>
      <button class="btn primary" id="cmp-go">Compare</button></div>
      <div class="card mcard tall"><canvas id="cmp"></canvas></div><p class="muted tiny">Returns rebased to 0% at the start of the period.</p>`;
    const colors = ["#2563eb", "#16a34a", "#d97706", "#db2777", "#7c3aed", "#0d9488", "#dc2626", "#64748b"];
    const series = [];
    let xs = null;
    for (const [i, s] of syms.entries()) {
      try {
        const d = await chartOf(s);
        const n = Math.min(per, d.c.length - 1);
        const base = d.c[d.c.length - 1 - n];
        const v = d.c.slice(-n - 1).map((x) => +((x / base - 1) * 100).toFixed(2));
        if (!xs || v.length > xs.length) xs = d.dates.slice(-n - 1);
        series.push({ name: s, v, color: colors[i % colors.length] });
      } catch (e) { /* unknown symbol */ }
    }
    const L = xs ? xs.length : 0;
    series.forEach((s) => { while (s.v.length < L) s.v.unshift(null); });
    if (xs) BChart.lines($("#cmp"), xs, series, { zero: 0, fmt: (t) => t + "%" });
    const run = () => { const v = $("#cmp-in").value.replace(/\s/g, ""); store.set("cmp", v); go(`#/market/compare?s=${encodeURIComponent(v)}&p=${per}`); };
    $("#cmp-go").onclick = run;
    $$("#cmp-p button").forEach((b) => (b.onclick = () => { store.set("cmp_p", +b.dataset.v); go(`#/market/compare?s=${encodeURIComponent(syms.join(","))}&p=${b.dataset.v}`); }));
  }

  // ------------------------------------------------------------------ WATCHLIST
  function watchlistPage() {
    const w = wl();
    const rule = playedRule();
    const scr = allScreens();
    app().innerHTML = `<h1>Watchlist</h1><p class="muted">Saved in this browser only (nothing leaves your device). Star any stock to add it.</p><div class="cards" id="cards"></div>`;
    if (!w.length) { $("#cards").outerHTML = `<p class="muted">Your watchlist is empty.</p>`; return; }
    const items = [];
    for (const sym of w) {
      const r = S.bySym[sym];
      if (!r) continue;
      let x = null, scName = null, sc = null;
      for (const [k, v] of Object.entries(scr)) { const st = stageOf(r, v, rule); if (st.length) { x = st[0]; scName = k; sc = v; break; } }
      if (!x) {
        const f = r.f[0];
        if (f) { x = { stage: "forming", base: f, M: f.M }; sc = { abbr: null }; scName = ""; }
      }
      if (x) items.push(cardHTML({ r, ...x }, scName, sc));
      else items.push(`<div class="card scard"><div class="hd"><div>${star(r.s)} <a class="sym" href="#/stock/${encodeURIComponent(r.s)}">${esc(r.s)}</a><div class="nm">${esc(r.n)}</div></div><div class="px"><b>${inr(r.c)}</b><div class="${cls(r.chg)}">${pct(r.chg, 2)}</div></div></div><canvas data-chart="${esc(r.s)}"></canvas><p class="muted tiny">No open base right now — at a new high or extended.</p></div>`);
    }
    $("#cards").innerHTML = items.join("");
    observeCharts(app(), (sym) => { const r = S.bySym[sym]; return r && r.f[0] ? r.f[0].M.pivot : null; });
  }

  // ------------------------------------------------------------------ BACKTEST
  async function backtestPage(q) {
    const presets = Object.entries(S.R.screens);
    const slug = q.get("s") || presets[0][1].slug;
    const entry = presets.find(([, v]) => v.slug === slug) || presets[0];
    app().innerHTML = `<h1>Backtest</h1><div class="tabs">${presets.map(([k, v]) => `<a class="tab ${v.slug === entry[1].slug ? "on" : ""}" href="#/backtest?s=${v.slug}">${esc(k)}</a>`).join("")}</div><div id="bt" class="loading">Loading ${esc(entry[0])} breakouts since ${esc(S.R.screens[entry[0]] ? "" : "")}…</div>`;
    let Fd = S.bt[slug];
    try {
      if (!Fd) { Fd = await getJSON(`data/backtest/${slug}.json`); S.bt[slug] = Fd; }
    } catch (e) {
      $("#bt").outerHTML = `<p class="muted">The backtest files are built by the monthly run (<code>python -m scanner.run --backtest yes</code>). Not available yet.</p>`;
      return;
    }
    const D = Fd.defaults;
    const saved = store.get("bt_opts", {});
    const o = { ...D, chase_pct: null, be_pct: null, target_pct: null, hold_sessions: null, squat_exit: false, from: Fd.dates[Fd.dates_from], to: "", ...saved };
    const sel = (id, opts, v) => `<select id="${id}">${opts.map(([val, t]) => `<option value="${val}" ${String(val) === String(v ?? "") ? "selected" : ""}>${t}</option>`).join("")}</select>`;
    $("#bt").outerHTML = `<div class="bt-grid"><form class="card bt-form" id="btf" onsubmit="return false">
      <label>Entry ${sel("o-entry", [["breakout", "As it breaks out (at the pivot)"], ["next_open", "Next morning's open after a close above"]], o.entry)}</label>
      <label>Chase limit — skip entries more than X% above the pivot ${sel("o-chase", [["", "No limit"], [1, "1%"], [2, "2%"], [3, "3%"], [5, "5%"], [10, "10%"]], o.chase_pct)}</label>
      <label>Stop loss below entry ${sel("o-stop", [["", "No stop"]].concat(Fd.stops.map((s) => [s, s + "%"])), o.stop_pct)}</label>
      <label>Sell on a close below ${sel("o-line", [["", "No line exit"]].concat(Fd.lines.map((l) => [l, l.toUpperCase().replace(/(\D+)(\d+)/, "$1 $2")])), o.line)}</label>
      <label>…sell at ${sel("o-lx", [["next_open", "the next open"], ["close", "that close"]], o.line_exit)}</label>
      <label>Break-even stop after a close up ${sel("o-be", [["", "Off"]].concat(Fd.be.map((b) => [b, b + "%"])), o.be_pct)}</label>
      <label>Take profit at ${sel("o-tgt", [["", "No target"]].concat((Fd.targets || []).map((t) => [t, "+" + t + "%"])), o.target_pct)}</label>
      <label>Sell after holding ${sel("o-hold", [["", "No time limit"]].concat((Fd.holds || []).map((h) => [h, h + " sessions"])), o.hold_sessions)}</label>
      <label class="chk"><input type="checkbox" id="o-sq" ${o.squat_exit ? "checked" : ""}> Sell if the breakout day closes back under the pivot (squat)</label>
      <label>Cost per order (brokerage + taxes + slippage), % <input type="number" step="0.05" id="o-cost" value="${o.cost_pct}"></label>
      <label>Starting capital ₹ <input type="number" step="10000" id="o-cap" value="${o.capital}"></label>
      <label>Max positions <input type="number" id="o-pos" value="${o.positions}" min="1" max="100"></label>
      <label>Position sizing ${sel("o-size", [["risk", "By risk (needs a stop)"], ["equal", "Equal money per slot"]], o.sizing)}</label>
      <label>Risk per trade, % of equity <input type="number" step="0.25" id="o-risk" value="${o.risk_pct}"></label>
      <label>Cap per position, % of equity <input type="number" step="5" id="o-capp" value="${o.cap_pct}"></label>
      <label>Max % of the stock's median daily turnover <input type="number" step="1" id="o-turn" value="${o.turnover_pct}"></label>
      <label>From <input type="date" id="o-from" value="${o.from || ""}"></label>
      <label>To <input type="date" id="o-to" value="${o.to || ""}"></label>
      <div class="row"><button class="btn primary" id="o-run">Run backtest</button><button class="btn" id="o-reset">Defaults</button></div>
      <div class="row"><button class="btn" id="o-cmp" type="button">Compare all screens with these settings</button></div>
      <details><summary class="muted">How this backtest works</summary><div class="tiny" style="color:var(--ink)">
        <p>Daily prices. Every breakout is judged with only what was known the day before it: the base and the stock had to pass the screen that day.</p>
        <p><b>Entry.</b> "As it breaks out" buys at the pivot when the day's high crosses it, or at the open if the stock gaps above. "Next morning's open" buys after a close above the pivot (squat days are not bought). Several pivots crossed the same day count as one trade, at the lowest pivot.</p>
        <p><b>Stop</b> is a resting order X% under the entry: fills at the stop, or the open if the stock gaps below. On the entry day the stop is not hit if the stock closed above its open.</p>
        <p><b>Line exit:</b> a close below the moving average sells next morning (or at that close). The line only counts after the price has closed above it.</p>
        <p><b>Break-even:</b> once a close is X% above entry, the stop moves up to the entry price.</p>
        <p><b>Take profit:</b> a resting sell X% above entry, live from the day after entry; it fills at the target, or at the open if the stock gaps above it. If a stop and the target are both touched the same day, the stop counts (the safe assumption). <b>Time limit:</b> sell at the close N sessions after entry.</p>
        <p>Circuit-locked days (one price all day) allow no entry and no exit. At most N positions; when more breakouts arrive than slots, highest RS first, then the most liquid. One position per stock. Size = risk ÷ stop distance, capped by the per-position cap, cash on hand and the turnover cap. Sale money is usable the next day. Costs are charged on every buy and sell. Open trades are valued at the last close. Equity is marked at month ends.</p>
        <p class="muted">Delisted and suspended NSE stocks are included up to their last trading day, so the results are not flattered by survivors only. Past results don't promise future ones.</p></div></details>
    </form><div id="bt-out"></div></div>`;
    const read = () => {
      const v = (id) => $(id).value;
      const num = (id) => (v(id) === "" ? null : +v(id));
      return { entry: v("#o-entry"), chase_pct: num("#o-chase"), stop_pct: num("#o-stop"), line: v("#o-line") || null, line_exit: v("#o-lx"), be_pct: num("#o-be"),
        target_pct: num("#o-tgt"), hold_sessions: num("#o-hold"), squat_exit: $("#o-sq").checked, cost_pct: +v("#o-cost"), capital: +v("#o-cap"), positions: Math.max(1, +v("#o-pos")), sizing: v("#o-size"),
        risk_pct: +v("#o-risk"), cap_pct: +v("#o-capp"), turnover_pct: num("#o-turn"), from: v("#o-from"), to: v("#o-to") };
    };
    const runIt = () => {
      const opt = read();
      if (!opt.stop_pct && !opt.line) { $("#bt-out").innerHTML = `<p class="neg">Pick a stop, a line exit, or both — otherwise trades never close.</p>`; return; }
      store.set("bt_opts", opt);
      const t0 = performance.now();
      const res = BT.run(Fd, opt);
      renderBT(res, Fd, opt, performance.now() - t0);
    };
    $("#o-run").onclick = runIt;
    $("#o-cmp").onclick = async () => {
      const opt = read();
      if (!opt.stop_pct && !opt.line) { $("#bt-out").innerHTML = `<p class="neg">Pick a stop, a line exit, or both — otherwise trades never close.</p>`; return; }
      const out = $("#bt-out");
      const rows = [];
      for (const [name, v] of presets) {
        out.innerHTML = `<p class="muted">Loading and running ${esc(name)} (${rows.length + 1} of ${presets.length})…</p>`;
        try {
          if (!S.bt[v.slug]) S.bt[v.slug] = await getJSON(`data/backtest/${v.slug}.json`);
        } catch (e) { continue; }
        const r = BT.run(S.bt[v.slug], opt);
        rows.push({ name, slug: v.slug, mult: r.multiple, cagr: r.cagr, dd: r.maxdd, trades: r.trades, win: r.win, gain: r.avgGain, loss: r.avgLoss,
          pf: r.pf, exp: r.stats.expectancy });
      }
      out.innerHTML = `<h2>All screens, same settings</h2><div id="cmp"></div><p class="muted tiny">Click a screen to open its full backtest. Run backtest shows the current screen again.</p>`;
      sortableTable($("#cmp"), [["name", "Screen"], ["mult", "Multiple"], ["cagr", "CAGR"], ["dd", "Max DD"], ["trades", "Trades"], ["win", "Won"], ["gain", "Avg gain"], ["loss", "Avg loss"], ["pf", "Profit factor"], ["exp", "Per trade"]], rows,
        (k, v, r) => (k === "name" ? `<a href="#/backtest?s=${r.slug}">${esc(v)}</a>` : k === "mult" ? n2(v, 2) + "×" : k === "trades" ? v.toLocaleString() : k === "win" ? n2(v, 0) + "%" : k === "pf" ? (v ? n2(v, 2) : "—") : `<span class="${cls(v)}">${pct(v)}</span>`));
    };
    $("#o-reset").onclick = () => { try { localStorage.removeItem("bp_bt_opts"); } catch (e) { /* */ } backtestPage(q); };
    runIt();
  }

  function renderBT(res, Fd, o, ms) {
    const el = $("#bt-out");
    const stat = (v, t, c) => `<div class="card stat"><b class="${c || ""}">${v}</b><span>${t}</span></div>`;
    el.innerHTML = `<div class="stats">
        ${stat(n2(res.multiple, 2) + "×", "Money multiplied")}${stat(pct(res.cagr), "CAGR", cls(res.cagr))}${stat(pct(res.maxdd), "Max drawdown (month-end)", "neg")}${stat(res.pf ? n2(res.pf, 2) : "—", "Profit factor")}
        ${stat(res.trades.toLocaleString(), "Trades (" + res.open + " open)")}${stat(n2(res.win, 0) + "%", "Won")}${stat(pct(res.avgGain), "Average gain", "pos")}${stat(pct(res.avgLoss), "Average loss", "neg")}
      </div>
      <p class="muted tiny">₹${Math.round(o.capital).toLocaleString("en-IN")} → ₹${Math.round(res.final).toLocaleString("en-IN")} · ${res.candidates.toLocaleString()} breakouts considered · average hold ${Math.round(res.avgDays)} sessions · ran in ${Math.round(ms)} ms</p>
      <div class="stats">
        ${stat(pct(res.stats.expectancy), "Average per trade", cls(res.stats.expectancy))}${stat(pct(res.stats.median), "Median trade", cls(res.stats.median))}${stat(res.stats.payoff ? n2(res.stats.payoff, 2) + "×" : "—", "Win size ÷ loss size")}${stat(res.stats.maxLoseStreak, "Longest losing streak")}
        ${stat(pct(res.stats.best), "Best trade", "pos")}${stat(pct(res.stats.worst), "Worst trade", "neg")}${stat(Math.round(res.stats.avgWinDays), "Sessions held, winners")}${stat(Math.round(res.stats.avgLossDays), "Sessions held, losers")}
      </div>
      <div class="card mcard tall" style="margin:14px 0"><h3>Equity vs Nifty 500 (log scale)</h3><canvas id="eq"></canvas></div>
      <div class="card mcard" style="margin:14px 0"><h3>Drawdown from the peak (month-end)</h3><canvas id="ddc"></canvas></div>
      <div class="bt-two"><div><h2>How trades ended</h2><div id="why"></div></div>
        <div><h2>Spread of returns</h2><div id="hist" class="hist"></div></div></div>
      <h2>Year by year</h2><div id="yrs"></div>
      <h2>Trades <span class="muted tiny">newest first</span></h2><div id="trd"></div>`;
    const xs = res.curve.map((c) => c[0]);
    const eq = res.curve.map((c) => c[1]);
    const b0 = Fd.bench[xs[0]];
    const bench = xs.map((m) => (Fd.bench[m] && b0 ? Fd.bench[m] / b0 * o.capital : null));
    BChart.lines($("#eq"), xs, [{ name: "Strategy", v: eq, color: "#16a34a", width: 2 }, { name: "Nifty 500", v: bench, color: "#9ca3af" }],
      { log: true, fmt: (t) => "₹" + (t >= 1e7 ? (t / 1e7).toFixed(1) + "cr" : (t / 1e5).toFixed(1) + "L") });
    const yrs = Object.entries(res.years).map(([y, v]) => {
      const bm = Object.keys(Fd.bench).filter((m) => m.startsWith(y));
      const prevY = Object.keys(Fd.bench).filter((m) => m < y + "-01").pop();
      const bs = prevY ? Fd.bench[prevY] : Fd.bench[bm[0]], be = Fd.bench[bm[bm.length - 1]];
      return { y, ret: (v.end / v.start - 1) * 100, bench: bs && be ? (be / bs - 1) * 100 : null, end: v.end };
    });
    BChart.lines($("#ddc"), res.stats.dd.map((d) => d[0]), [{ name: "Drawdown", v: res.stats.dd.map((d) => d[1]), color: "#dc2626", width: 1.5 }],
      { fmt: (t) => t.toFixed(0) + "%" });
    const WHY = { stop: "Stop loss", line: "Below the line", breakeven: "Break-even stop", target: "Took profit", time: "Time limit", squat: "Squat", end: "End of data" };
    const whys = Object.entries(res.stats.byWhy).map(([k, b]) => ({ why: WHY[k] || k, n: b.n, share: b.n / Math.max(1, res.trades) * 100, avg: b.sum / b.n, win: b.win / b.n * 100, days: b.days / b.n }));
    sortableTable($("#why"), [["why", "Exit"], ["n", "Trades"], ["share", "Share"], ["avg", "Average"], ["win", "Won"], ["days", "Sessions"]], whys,
      (k, v) => (k === "why" ? esc(v) : k === "n" ? v.toLocaleString() : k === "share" || k === "win" ? n2(v, 0) + "%" : k === "days" ? Math.round(v) : `<span class="${cls(v)}">${pct(v)}</span>`));
    const hmax = Math.max(1, ...res.stats.hist.map((h) => h.n));
    const hlab = (h) => (h.lo === -Infinity ? `under ${h.hi}%` : h.hi === Infinity ? `${h.lo}% +` : `${h.lo}% to ${h.hi}%`);
    $("#hist").innerHTML = res.stats.hist.map((h) => `<div class="hrow"><span class="hl">${hlab(h)}</span><span class="hb ${h.hi <= 0 ? "neg-bg" : "pos-bg"}" style="width:${(h.n / hmax * 100).toFixed(1)}%"></span><span class="hn">${h.n}</span></div>`).join("");
    sortableTable($("#yrs"), [["y", "Year"], ["ret", "Strategy"], ["bench", "Nifty 500"], ["end", "Equity at year end"]], yrs,
      (k, v) => (k === "y" ? v : k === "end" ? "₹" + Math.round(v).toLocaleString("en-IN") : `<span class="${cls(v)}">${pct(v)}</span>`));
    const trades = res.trades_list.slice(0, 600).map((t) => ({ sym: t.sym, in: Fd.dates[t.g], out: t.xg === null ? "open" : Fd.dates[Math.min(t.xg, Fd.dates.length - 1)],
      entry: t.entry, exit: t.exit, ret: t.ret, days: t.days, why: t.why, rs: t.rs }));
    sortableTable($("#trd"), [["sym", "Stock"], ["in", "Bought"], ["entry", "At"], ["out", "Sold"], ["exit", "At"], ["ret", "Return"], ["days", "Sessions"], ["why", "Exit"], ["rs", "RS"]], trades,
      (k, v) => (k === "sym" ? `<a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "ret" ? `<span class="${cls(v)}">${pct(v)}</span>` : k === "entry" || k === "exit" ? (v === null ? "—" : n2(v)) : esc(v)));
  }

  // ------------------------------------------------------------------ LEARN
  function learnPage() {
    const scr = S.R.screens;
    const ruleTxt = (rules) => Object.entries(rules).map(([k, [lo, hi]]) => `${labOf(k)} ${lo !== null && lo !== undefined ? (hi !== null && hi !== undefined ? `${lo} to ${hi}` : `≥ ${lo}`) : `≤ ${hi}`}`).join(" · ");
    app().innerHTML = `<div class="learn">
      <h1>How it works</h1>
      <p>Every trading day after the NSE close, a free GitHub Action downloads end-of-day prices for every NSE equity (EQ and BE series — new listings are added automatically the day they appear on NSE's list), finds the bases each stock has built, decides which screens it fits and at what stage, and publishes this site.</p>
      <h2>What is a base?</h2>
      <p>A base starts on a <b>peak close</b> — a close higher than every close after it. That close is the base's <b>pivot</b> (its "lid"). The base lasts until a close goes above the pivot: the <b>breakout</b>. Bases nest: a stock pulling back from an all-time high is in a level-1 base (blue sky — no one above is waiting to sell); a smaller base that forms on the right side of it, with a higher low, is an inner base (level 2, 3…). A close that clears several lids breaks out of all of them. A base needs to be older than ${S.R.stages ? "about 2 weeks" : ""} before it counts.</p>
      <p>Bases are numbered <b>B1, B2 …</b> in the order they broke out; the count starts over whenever the stock closes under its 200-day average. A late-stage base (B5+) fails more often than an early one.</p>
      <h2>The measures</h2>
      <table class="t">${Object.entries(F).map(([k, [t, u, d]]) => `<tr><td><b>${esc(t)}</b>${u ? ` <span class="muted">(${esc(u)})</span>` : ""}</td><td>${esc(d)}</td></tr>`).join("")}</table>
      <h2>Stages</h2><ul>${STAGES.map((s) => `<li><b>${STAGE_NAME[s]}</b> — ${esc(STAGE_TIP[s])}</li>`).join("")}</ul>
      <p>The played-out rule can be changed on the screens page (pivot %, moving average, profit target, ATR trail).</p>
      <h2>Marks on the charts</h2><ul>
        <li><b>Squat</b> (hollow amber ring) — the day's high went above the pivot but the close fell back under it.</li>
        <li><b>Failed poke</b> (red dot) — closed above the base's highest close, never cleared its highest high, and closed back inside within 10 sessions.</li>
        <li><b>Shakeout</b> (blue dot under the candle) — undercut the base's low so far, closed back above it, and was never closed under again.</li>
        <li><b>HVQ / HVY / HVE</b> — the highest volume of the quarter / the year / ever.</li></ul>
      <h2>The screens</h2>${Object.entries(scr).map(([k, v]) => `<h3>${esc(k)}</h3><p>${esc(v.blurb || "")}</p><p class="muted tiny">${esc(ruleTxt(v.rules))}</p>`).join("")}
      <p>Every screen also needs the liquidity floor: market cap ≥ ₹${S.R.universe.min_mcap_cr} cr, median daily turnover ≥ ₹${S.R.universe.min_turnover_cr} cr, price ≥ ₹${S.R.universe.min_price}, and at least ${S.R.universe.min_history_days} sessions of history (IPO base excepted). You can build your own screens with "+ New screen" — they are saved in your browser.</p>
      <h2>RS rating</h2><p>Each stock's 3, 6, 9 and 12-month returns are weighted 40/20/20/20 and ranked against every NSE stock that day, from 1 (weakest) to 99 (strongest).</p>
      <h2>Data</h2><p>Stock list: NSE's EQUITY_L and sec_list (price bands). Index membership: niftyindices.com. Prices, sectors and share counts: Yahoo Finance (free, end of day, sometimes off by a day around splits). All-time highs include monthly history before 2012. Educational only — not investment advice.</p>
    </div>`;
  }

  // ------------------------------------------------------------------ search
  function setupSearch() {
    const inp = $("#search"), box = $("#search-results");
    let sel = 0, hits = [];
    const show = () => {
      const q = inp.value.trim().toUpperCase();
      if (!q) { box.style.display = "none"; return; }
      hits = S.rows.filter((r) => r.s.startsWith(q)).concat(S.rows.filter((r) => !r.s.startsWith(q) && (r.s.includes(q) || (r.n || "").toUpperCase().includes(q)))).slice(0, 12);
      sel = 0;
      box.innerHTML = hits.map((r, i) => `<a href="#/stock/${encodeURIComponent(r.s)}" class="${i === 0 ? "sel" : ""}"><b>${esc(r.s)}</b><span class="muted tiny">${esc((r.n || "").slice(0, 34))}</span></a>`).join("") || `<div class="muted" style="padding:8px">No match</div>`;
      box.style.display = "block";
    };
    inp.addEventListener("input", show);
    inp.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        sel = Math.max(0, Math.min(hits.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1)));
        $$("a", box).forEach((a, i) => a.classList.toggle("sel", i === sel)); e.preventDefault();
      } else if (e.key === "Enter" && hits[sel]) { go("#/stock/" + encodeURIComponent(hits[sel].s)); inp.value = ""; box.style.display = "none"; inp.blur(); }
      else if (e.key === "Escape") { box.style.display = "none"; }
    });
    document.addEventListener("click", (e) => { if (!e.target.closest(".search")) box.style.display = "none"; else if (e.target.closest("a")) { inp.value = ""; box.style.display = "none"; } });
    document.addEventListener("keydown", (e) => { if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); inp.focus(); } });
  }

  // ------------------------------------------------------------------ tooltips, theme, router
  function setupTips() {
    const tip = $("#tooltip");
    document.addEventListener("mouseover", (e) => {
      const t = e.target.closest("[data-tip]");
      if (!t || !t.dataset.tip) { tip.style.display = "none"; return; }
      tip.textContent = t.dataset.tip;
      tip.style.display = "block";
      const r = t.getBoundingClientRect();
      const w = Math.min(300, tip.offsetWidth);
      tip.style.left = Math.max(6, Math.min(window.innerWidth - w - 6, r.left + r.width / 2 - w / 2)) + "px";
      tip.style.top = (r.bottom + 6 + tip.offsetHeight > window.innerHeight ? r.top - tip.offsetHeight - 6 : r.bottom + 6) + "px";
    });
    document.addEventListener("click", (e) => {
      const b = e.target.closest(".star");
      if (b) { e.preventDefault(); toggleWatch(b.dataset.sym); }
    });
  }

  function setupTheme() {
    $("#theme").onclick = () => {
      const dark = document.documentElement.classList.toggle("dark");
      store.set("theme_", dark);
      try { localStorage.setItem("bp_theme", dark ? "dark" : "light"); } catch (e) { /* */ }
      rerender();
    };
  }

  function go(hash) { if (location.hash === hash) rerender(); else location.hash = hash; }
  function rerender() { route(); }

  async function route() {
    const h = location.hash.slice(1) || "/";
    const [path, qs] = h.split("?");
    const q = new URLSearchParams(qs || "");
    const parts = path.split("/").filter(Boolean);
    const section = parts[0] || "s";
    $$(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === ({ s: "screens", stock: "screens", market: "market", backtest: "backtest", watchlist: "watchlist", learn: "learn" }[section] || "")));
    window.scrollTo({ top: section === "s" ? window.scrollY : 0 });
    try {
      if (section === "s") screensPage(parts[1] || Object.values(S.R.screens)[0].slug, q);
      else if (section === "stock") await stockPage(decodeURIComponent(parts[1] || ""));
      else if (section === "market") await marketPage(parts[1], q);
      else if (section === "backtest") await backtestPage(q);
      else if (section === "watchlist") watchlistPage();
      else if (section === "learn") learnPage();
      else screensPage(Object.values(S.R.screens)[0].slug, q);
    } catch (e) {
      console.error(e);
      app().innerHTML = `<p class="neg">Something went wrong: ${esc(e.message)}</p>`;
    }
  }

  let resizeT = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeT);
    resizeT = setTimeout(() => $$("canvas[data-chart]").forEach((c) => { if (c._d) BChart.draw(c, c._d, c._o); }), 150);
  });

  async function start() {
    setupTips(); setupTheme(); setupSearch(); updateWlCount();
    try { await loadMain(); } catch (e) {
      app().innerHTML = `<div class="loading">No data yet. Run <code>python -m scanner.run</code> (or the GitHub Action) to build <code>docs/data/results.json</code>.</div>`;
      return;
    }
    window.addEventListener("hashchange", route);
    route();
  }
  start();
})();

/* Portfolio backtest in the browser — mirrors scanner/backtest.py:simulate.
   Candidate row: [symIdx, g, pivot, entry, gap, rs, turn, S, L, B, Q, E, M]
     S[k]  = [off, px%]            stop k% under entry
     L[k]  = [off, close%, offNext, open%]   close under line k (sell at that close / next open)
     B[k]  = [off, px%]            break-even stop after +be[k]%
     Q     = [0, close%]           squat on the entry day
     E     = [off, close%]         last bar available
     M     = [[off, close%] ...]   month-end marks
     T[k]  = [off, px%]            profit target k% above entry (from the day after entry)
     H[k]  = [off, close%]         close k sessions after entry (time limit)              */
(function () {
  "use strict";

  function exitOf(r, o, F) {
    const E = r[11];
    let best = { off: E[0], px: E[1], why: "end" };
    const c = [];
    if (o.stop_pct !== null && o.stop_pct !== undefined) {
      const k = F.stops.indexOf(+o.stop_pct);
      if (k >= 0 && r[7][k]) c.push({ off: r[7][k][0], px: r[7][k][1], why: "stop", pri: 0 });
    }
    if (o.line) {
      const k = F.lines.indexOf(o.line);
      const x = k >= 0 ? r[8][k] : null;
      if (x) {
        if (o.line_exit === "close") c.push({ off: x[0], px: x[1], why: "line", pri: 2 });
        else c.push({ off: x[2], px: x[3], why: "line", pri: -1 });   // a sale at the open fills before any intraday stop
      }
    }
    if (o.be_pct !== null && o.be_pct !== undefined && o.be_pct !== "") {
      const k = F.be.indexOf(+o.be_pct);
      if (k >= 0 && r[9][k]) c.push({ off: r[9][k][0], px: r[9][k][1], why: "breakeven", pri: 1 });
    }
    const has = (v) => v !== null && v !== undefined && v !== "";
    if (has(o.target_pct) && r[13]) {
      const k = (F.targets || []).indexOf(+o.target_pct);
      if (k >= 0 && r[13][k]) c.push({ off: r[13][k][0], px: r[13][k][1], why: "target", pri: 1.5 });   // same day as a stop: the stop counts
    }
    if (o.squat_exit && r[10]) c.push({ off: r[10][0], px: r[10][1], why: "squat", pri: 3 });
    if (has(o.hold_sessions) && r[14]) {
      const k = (F.holds || []).indexOf(+o.hold_sessions);
      if (k >= 0 && r[14][k]) c.push({ off: r[14][k][0], px: r[14][k][1], why: "time", pri: 4 });
    }
    c.sort((a, b) => a.off - b.off || a.pri - b.pri);
    if (c.length && c[0].off <= best.off) best = c[0];
    return best;
  }

  function run(F, o) {
    const dates = F.dates;
    const lastG = dates.length - 1;
    const rows = (o.entry === "breakout" ? F.bo : F.no).filter((r) => {
      if (o.chase_pct !== null && o.chase_pct !== undefined && o.chase_pct !== "" && r[4] > +o.chase_pct) return false;
      if (o.from && dates[r[1]] < o.from) return false;
      if (o.to && dates[r[1]] > o.to) return false;
      if (o.minRs && r[5] < o.minRs) return false;
      return true;
    }).sort((a, b) => a[1] - b[1] || b[5] - a[5] || b[6] - a[6]);
    const cost = o.cost_pct / 100;
    let cash = +o.capital;
    const pos = new Map();
    let pending = [];
    const done = [];
    const curve = [];
    const monthEnd = [];
    const gFirst = rows.length ? rows[0][1] : lastG;
    for (let g = gFirst; g <= lastG; g++) {
      if (g === lastG || dates[g].slice(0, 7) !== dates[g + 1].slice(0, 7)) monthEnd.push(g);
    }
    const days = Array.from(new Set(rows.map((r) => r[1]).concat(monthEnd))).sort((a, b) => a - b);
    const equity = () => {
      let v = cash;
      for (const p of pending) v += p[1];
      for (const p of pos.values()) v += p.shares * p.mark;
      return v;
    };
    const meSet = new Set(monthEnd);
    let ti = 0;
    for (const g of days) {
      // exits
      for (const [sym, p] of pos) {
        if (p.xg <= g && !(p.why === "end" && p.xg >= lastG)) {
          const px = p.entry * p.xp / 100;
          const net = p.shares * px * (1 - cost);
          pending.push([p.xg, net]);
          done.push({ sym, g: p.g, xg: p.xg, entry: p.entry, exit: px, pivot: p.pivot, ret: (net / p.basis - 1) * 100,
            pnl: net - p.basis, why: p.why, days: p.xg - p.g, rs: p.rs });
          pos.delete(sym);
        }
      }
      if (pending.length) {
        const keep = [];
        for (const p of pending) { if (p[0] < g) cash += p[1]; else keep.push(p); }
        pending = keep;
      }
      // marks
      for (const p of pos.values()) {
        while (p.mi < p.M.length && p.g + p.M[p.mi][0] <= g) { p.mark = p.entry * p.M[p.mi][1] / 100; p.mi++; }
      }
      // entries
      while (ti < rows.length && rows[ti][1] < g) ti++;
      while (ti < rows.length && rows[ti][1] === g) {
        const r = rows[ti++];
        if (pos.size >= o.positions) continue;
        const sym = F.syms[r[0]];
        if (pos.has(sym)) continue;
        const eq = equity();
        let val;
        if (o.sizing === "risk" && o.stop_pct) {
          val = Math.min(eq * o.risk_pct / 100 / (o.stop_pct / 100), eq * o.cap_pct / 100);
        } else {
          val = eq / o.positions;
        }
        if (o.turnover_pct && r[6]) val = Math.min(val, r[6] * 1e7 * o.turnover_pct / 100);
        val = Math.min(val, cash / (1 + cost));
        const shares = Math.floor(val / r[3]);
        if (shares <= 0) continue;
        const spend = shares * r[3] * (1 + cost);
        cash -= spend;
        const x = exitOf(r, o, F);
        pos.set(sym, { g: r[1], entry: r[3], pivot: r[2], shares, basis: spend, xg: r[1] + x.off, xp: x.px, why: x.why,
          mark: r[3], M: r[12], mi: 0, rs: r[5] });
      }
      if (meSet.has(g)) curve.push([dates[g].slice(0, 7), equity()]);
    }
    const finalEq = equity();
    for (const [sym, p] of pos) {
      done.push({ sym, g: p.g, xg: null, entry: p.entry, exit: null, pivot: p.pivot, ret: (p.mark / p.entry - 1) * 100,
        pnl: p.shares * p.mark - p.basis, why: "open", days: lastG - p.g, rs: p.rs });
    }
    const closed = done.filter((t) => t.xg !== null);
    const wins = closed.filter((t) => t.ret > 0), losses = closed.filter((t) => t.ret <= 0);
    const gp = wins.reduce((s, t) => s + t.pnl, 0), gl = -losses.reduce((s, t) => s + t.pnl, 0);
    const first = rows.length ? new Date(dates[rows[0][1]]) : new Date(dates[lastG]);
    const years = Math.max(0.1, (new Date(dates[lastG]) - first) / (365.25 * 864e5));
    const mult = finalEq / o.capital;
    let peak = -Infinity, mdd = 0;
    for (const [, v] of curve) { peak = Math.max(peak, v); mdd = Math.min(mdd, v / peak - 1); }
    const avg = (a) => a.length ? a.reduce((s, t) => s + t.ret, 0) / a.length : 0;
    const years_tbl = {};
    let prevV = +o.capital;
    for (const [m, v] of curve) {
      const y = m.slice(0, 4);
      if (!years_tbl[y]) years_tbl[y] = { start: prevV };
      years_tbl[y].end = v;
      prevV = v;
    }
    // trade statistics
    const rets = closed.map((t) => t.ret).sort((a, b) => a - b);
    const median = rets.length ? (rets.length % 2 ? rets[(rets.length - 1) >> 1] : (rets[rets.length / 2 - 1] + rets[rets.length / 2]) / 2) : 0;
    let streak = 0, maxLoseStreak = 0, wStreak = 0, maxWinStreak = 0;
    for (const t of closed.slice().sort((a, b) => a.xg - b.xg || a.g - b.g)) {
      if (t.ret > 0) { wStreak++; streak = 0; } else { streak++; wStreak = 0; }
      maxLoseStreak = Math.max(maxLoseStreak, streak); maxWinStreak = Math.max(maxWinStreak, wStreak);
    }
    const byWhy = {};
    for (const t of closed) {
      const b = byWhy[t.why] || (byWhy[t.why] = { n: 0, sum: 0, win: 0, days: 0 });
      b.n++; b.sum += t.ret; b.win += t.ret > 0 ? 1 : 0; b.days += t.days;
    }
    const edges = [-Infinity, -10, -5, 0, 5, 10, 20, 50, 100, Infinity];
    const hist = edges.slice(0, -1).map((lo, i) => ({ lo, hi: edges[i + 1], n: 0 }));
    for (const x of rets) { const b = hist.find((h) => x >= h.lo && x < h.hi); if (b) b.n++; }
    let peak2 = -Infinity;
    const dd = curve.map(([m, v]) => { peak2 = Math.max(peak2, v); return [m, (v / peak2 - 1) * 100]; });
    const winRate = wins.length / Math.max(1, closed.length);
    const stats = {
      expectancy: closed.length ? closed.reduce((s, t) => s + t.ret, 0) / closed.length : 0, median,
      best: rets.length ? rets[rets.length - 1] : 0, worst: rets.length ? rets[0] : 0, maxLoseStreak, maxWinStreak,
      payoff: avg(losses) ? Math.abs(avg(wins) / avg(losses)) : null, winRate,
      byWhy, hist, dd, avgWinDays: wins.length ? wins.reduce((s, t) => s + t.days, 0) / wins.length : 0,
      avgLossDays: losses.length ? losses.reduce((s, t) => s + t.days, 0) / losses.length : 0,
    };
    return {
      stats, final: finalEq, multiple: mult, cagr: (Math.pow(mult, 1 / years) - 1) * 100, trades: closed.length,
      open: done.length - closed.length, win: wins.length / Math.max(1, closed.length) * 100,
      avgGain: avg(wins), avgLoss: avg(losses), pf: gl > 0 ? gp / gl : null, maxdd: mdd * 100,
      avgDays: closed.length ? closed.reduce((s, t) => s + t.days, 0) / closed.length : 0,
      curve, trades_list: done.sort((a, b) => b.g - a.g), years: years_tbl, candidates: rows.length,
    };
  }

  window.BT = { run, exitOf };
})();

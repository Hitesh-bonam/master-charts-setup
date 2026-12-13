"""Breakout backtest.

HOW IT WORKS (the same rules the website's interactive backtest uses)
---------------------------------------------------------------------
* Daily open/high/low/close. Every breakout is judged with what was known the day before it:
  the base and the stock had to pass the screen on that day.
* Entry
    - "breakout": buy as it breaks out — at the pivot when the day's high crosses it, or at the
      open if the stock opens above the pivot. A squat day (crossed, closed back under) is bought.
    - "next_open": buy the next morning's open after a close above the pivot (squats are not bought).
  A chase limit (optional) skips entries more than X% above the pivot.
  Several pivots crossed on the same day count as one trade, at the lowest pivot.
* Stop: a resting order X% below the entry price. It fills at the stop, or at the open if the
  stock gaps below it. On the entry day the stop is not hit if the stock closed above its open.
* Line exit: a close below the chosen moving average sells at the next open (or at that close).
  The line only counts once the price has closed above it after entry.
* Break-even stop (optional): once a close is X% above entry, the stop moves up to the entry.
* Profit target (optional): a resting sell X% above entry, from the day after entry (the entry
  day's high may come before the buy). Fills at the target, or at the open if it gaps above.
* Time limit (optional): sell at the close N sessions after entry (or the next day that trades).
* Circuit-locked days (open = high = low = close) allow no entry and no exit.
* Portfolio: at most N positions, highest RS first (then the most liquid). One position per
  stock. Size = risk % of equity ÷ stop distance, capped at Cap % of equity, the cash on hand
  and Turnover-cap % of the stock's median daily turnover (or equal money per slot). Sale
  proceeds are usable from the next day. Costs are charged on entry and exit. Open trades are
  valued at the last close.

Every candidate trade carries its exit for every option on the site (stops, lines, break-even
stops, both entry styles), so the website can re-run the whole portfolio in the browser.
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .bases import screen_pass

log = logging.getLogger("scanner.backtest")


def _ma_lines(cfg: dict) -> list[str]:
    return list(cfg["backtest"].get("lines", ["sma10", "sma20", "sma50", "sma100", "sma150", "sma200",
                                               "ema10", "ema21", "ema50"]))


def _locked(o, h, l, c, i) -> bool:
    return h[i] == l[i]


def _stop_exit(o, h, l, c, e: int, price: float, k_pct: float, last: int, entry_day_rule: bool):
    """First exit of a resting stop k% under `price`, starting on entry day e."""
    L = price * (1 - k_pct / 100)
    for i in range(e, last + 1):
        if h[i] == l[i]:                    # circuit-locked: nothing fills
            continue
        if i == e:
            if entry_day_rule and c[i] > o[i]:
                continue
            if l[i] <= L:
                return i, L
            continue
        if o[i] <= L:
            return i, o[i]
        if l[i] <= L:
            return i, L
    return None


def _be_exit(o, h, l, c, e: int, entry: float, g_pct: float, last: int):
    """Break-even stop: after a close g% above entry, exit when price trades back to entry."""
    trig = entry * (1 + g_pct / 100)
    armed = False
    for i in range(e, last + 1):
        if armed and h[i] != l[i]:
            if o[i] <= entry:
                return i, o[i]
            if l[i] <= entry:
                return i, entry
        if c[i] >= trig:
            armed = True
    return None


def _target_exit(o, h, l, c, e: int, entry: float, t_pct: float, last: int):
    """Resting sell t% above entry, live from the day after entry."""
    T = entry * (1 + t_pct / 100)
    for i in range(e + 1, last + 1):
        if h[i] == l[i]:
            continue
        if o[i] >= T:
            return i, o[i]
        if h[i] >= T:
            return i, T
    return None


def _hold_exit(o, h, l, c, e: int, n: int, last: int):
    """Sell at the close n sessions after entry (the next day that trades if that one is locked)."""
    i = e + n
    while i <= last and h[i] == l[i]:
        i += 1
    return (i, c[i]) if i <= last else None


def _line_exit(o, h, l, c, ma, e: int, last: int):
    """Close under the line after having closed above it (from the entry day on).
    Returns (day of that close, that close, next open) — next open skips circuit-locked days."""
    armed = False
    for i in range(e, last + 1):
        m = ma[i]
        if not math.isfinite(m):
            continue
        if c[i] > m:
            armed = True
        elif armed and c[i] < m:
            j = i + 1
            while j <= last and h[j] == l[j]:
                j += 1
            nxt = o[j] if j <= last else c[i]
            if h[i] == l[i]:
                # locked at the circuit: the close still counts, but it can't be sold at — the exit moves
                # to the next day it trades, at its open (BananaPatterns' rule)
                return (j, nxt, j, nxt) if j <= last else (i, c[i], i, c[i])
            return i, c[i], j if j <= last else i, nxt
    return None


def trade_paths(arr: dict, e: int, entry: float, pivot: float, cfg: dict) -> dict:
    """All exits for a trade entered on day e at `entry`. Offsets are sessions after e;
    prices are % of entry (1 decimal) to keep the file small."""
    o, h, l, c = arr["o"], arr["h"], arr["l"], arr["c"]
    bt = cfg["backtest"]
    last = len(c) - 1
    cap = min(last, e + int(bt.get("max_hold_sessions", 1250)))
    pct = lambda x: round(float(x) / entry * 100, 1)
    out = {"S": [], "L": [], "B": []}
    for k in bt["stops_pct"]:
        x = _stop_exit(o, h, l, c, e, entry, k, cap, True)
        out["S"].append([x[0] - e, pct(x[1])] if x else None)
    for name in _ma_lines(cfg):
        ma = arr.get(name)
        x = _line_exit(o, h, l, c, ma, e, cap) if ma is not None else None
        out["L"].append([x[0] - e, pct(x[1]), x[2] - e, pct(x[3])] if x else None)
    for g in bt["breakeven_pct"]:
        x = _be_exit(o, h, l, c, e, entry, g, cap)
        out["B"].append([x[0] - e, pct(x[1])] if x else None)
    out["T"] = []
    for k in bt.get("targets_pct", []):
        x = _target_exit(o, h, l, c, e, entry, k, cap)
        out["T"].append([x[0] - e, pct(x[1])] if x else None)
    out["H"] = []
    for k in bt.get("hold_sessions", []):
        x = _hold_exit(o, h, l, c, e, int(k), cap)
        out["H"].append([x[0] - e, pct(x[1])] if x else None)
    # squat exit: the entry day closed back under the pivot -> out at that close
    out["Q"] = [0, pct(c[e])] if c[e] < pivot else None
    # the trade's end of data (open trades are valued at the last close)
    out["E"] = [cap - e, pct(c[cap])]
    # month-end marks (close as % of entry) for the equity curve: [offset, pct]
    # marks are only needed up to the latest exit any option can produce (the site requires
    # a stop or a line, so a trade never runs past the latest of them)
    offs = [x[0] for x in out["S"] if x] + [x[2] for x in out["L"] if x]
    horizon = e + max(offs) if offs else cap        # beyond it the curve holds the last mark
    dates = arr["dates"]
    marks = []
    if horizon > e:
        ym = dates[e:horizon + 1].year * 12 + dates[e:horizon + 1].month
        ym = np.asarray(ym)
        ends = np.nonzero(ym[1:] != ym[:-1])[0]          # last session of each month
        for j in ends:
            marks.append([int(j), int(round(float(c[e + j]) / entry * 100))])
    out["M"] = marks
    return out


def candidates_for_stock(res: dict, sym: str, cfg: dict, screens: dict, g_start: int) -> list[dict]:
    """Breakout candidates of one stock for every screen, both entry styles."""
    eng = res["engine"]
    w = res["walk"]
    arr = res["arr"]
    g0 = res["g0"]
    stock_at = res["stock_at"]
    o, h, l, c = arr["o"], arr["h"], arr["l"], arr["c"]
    n = len(c)
    out = []
    start = max(1, g_start - g0)
    memo = {}
    heavy = {"tcount", "tdecr", "tlast", "squats", "shakeouts", "dryDepth", "quietAgo"}
    full = any(heavy & set(sc["rules"]) for sc in screens.values())

    def judge(s, p, d, lvl, over):
        key = (s, d)
        if key not in memo:
            m = eng.metrics(s, p, d - 1, full=full)
            m.update(level=lvl, overhead=round((over / p - 1) * 100, 2) if over else 0.0)
            memo[key] = {**stock_at(d - 1), **m}
        return memo[key]

    # entry style "breakout": every intraday cross of a base's pivot; the first one on which the base
    # passes the screen (judged the day before) is the entry — a base that does not qualify on its
    # first cross can still qualify on a later one (BananaPatterns' rule)
    events = {"bo": [], "no": []}
    for (d, s, p, lvl, over, above) in sorted(w.crosses):
        if d >= start and d < n:
            events["bo"].append((d, s, p, lvl, over))
    for (s, p, b, lvl, over) in w.breakouts:
        if b >= start and b + 1 < n:
            events["no"].append((b, s, p, lvl, over))

    for style, evs in events.items():
        # per screen: one entry per base; same-day events merged at the lowest passing pivot
        for name, scfg in screens.items():
            by_day: dict[int, tuple] = {}
            taken: set = set()
            retry = bool(cfg["backtest"].get("retry_crosses", True))
            for (d, s, p, lvl, over) in evs:
                if s in taken and not retry:
                    continue
                mm = judge(s, p, d, lvl, over)
                if not screen_pass(mm, scfg, cfg):
                    continue
                taken.add(s)
                if d not in by_day or p < by_day[d][2]:
                    by_day[d] = (d, s, p, lvl, over, mm)
            for d, (d, s, p, lvl, over, mm) in by_day.items():
                if style == "bo":
                    e = d
                    if h[e] == l[e]:
                        continue                         # circuit-locked: no entry
                    entry = o[e] if o[e] > p else p
                else:
                    e = d + 1
                    if h[e] == l[e]:
                        continue
                    entry = o[e]
                if not (entry > 0):
                    continue
                out.append({
                    "screen": name, "style": style, "sym": sym, "g": g0 + e, "pivot": round(float(p), 2),
                    "entry": round(float(entry), 2), "gap": round((entry / p - 1) * 100, 2),
                    "rs": mm.get("rs") or 0, "turn": mm.get("turn") or 0,
                    "paths": trade_paths(arr, e, entry, p, cfg),
                })
    return out


# ---------------------------------------------------------------------------
# portfolio simulation (mirrors docs/assets/backtest.js)
# ---------------------------------------------------------------------------
def _exit_of(t: dict, opt: dict, cfg: dict):
    """(offset, price % of entry, why) of a candidate under the chosen options."""
    bt = cfg["backtest"]
    P = t["paths"]
    best = (P["E"][0], P["E"][1], "end")
    cands = []
    if opt.get("stop_pct") is not None:
        i = bt["stops_pct"].index(opt["stop_pct"])
        if P["S"][i]:
            cands.append((P["S"][i][0], P["S"][i][1], "stop", 0))
    if opt.get("line"):
        i = _ma_lines(cfg).index(opt["line"])
        x = P["L"][i]
        if x:
            if opt.get("line_exit", "next_open") == "close":
                cands.append((x[0], x[1], "line", 2))
            else:
                cands.append((x[2], x[3], "line", -1))   # a sale at the open fills before any intraday stop
    if opt.get("be_pct") is not None:
        i = bt["breakeven_pct"].index(opt["be_pct"])
        if P["B"][i]:
            cands.append((P["B"][i][0], P["B"][i][1], "breakeven", 1))
    if opt.get("target_pct") is not None and P.get("T"):
        i = bt["targets_pct"].index(opt["target_pct"])
        if P["T"][i]:
            cands.append((P["T"][i][0], P["T"][i][1], "target", 1.5))   # same day as a stop: the stop counts
    if opt.get("squat_exit") and P.get("Q"):
        cands.append((P["Q"][0], P["Q"][1], "squat", 3))
    if opt.get("hold_sessions") is not None and P.get("H"):
        i = bt["hold_sessions"].index(opt["hold_sessions"])
        if P["H"][i]:
            cands.append((P["H"][i][0], P["H"][i][1], "time", 4))
    for off, px, why, pri in sorted(cands, key=lambda x: (x[0], x[3])):
        if off <= best[0]:
            best = (off, px, why)
        break
    return best


def simulate(cands: list[dict], dates: pd.DatetimeIndex, cfg: dict, opt: dict | None = None) -> dict:
    bt = cfg["backtest"]
    opt = {**bt["defaults"], **(opt or {})}
    style = "bo" if opt["entry"] == "breakout" else "no"
    chase = opt.get("chase_pct")
    trades = [t for t in cands if t["style"] == style and (chase is None or t["gap"] <= chase)]
    trades.sort(key=lambda t: (t["g"], -t["rs"], -t["turn"]))
    cost = opt["cost_pct"] / 100
    cash = float(opt["capital"])
    positions: dict[str, dict] = {}
    pending_cash = []           # (day, amount): proceeds usable from the next day
    done = []
    eq_curve = {}
    i = 0
    days = sorted({t["g"] for t in trades})
    last_g = len(dates) - 1

    def equity(g):
        val = cash + sum(a for (d, a) in pending_cash)
        for p in positions.values():
            val += p["shares"] * p["mark"]
        return val

    # walk day by day over days with any event (entries, exits, month ends)
    exits_by_day: dict[int, list] = {}
    month_end = set(np.nonzero(np.r_[(dates.month[1:] != dates.month[:-1]), True])[0].tolist())
    g_first = days[0] if days else 0
    event_days = sorted(set(days) | {g for g in month_end if g >= g_first})
    ti = 0
    stats = {"passed_full": 0, "skipped_held": 0, "size_risk": 0, "size_cap": 0, "size_turnover": 0, "size_cash": 0}
    for g in event_days:
        # exits due today (or before) — positions keyed by symbol
        for sym in list(positions):
            p = positions[sym]
            if p["xg"] <= g and not (p["why"] == "end" and p["xg"] >= last_g):
                px = p["entry"] * p["xp"] / 100
                gross = p["shares"] * px
                net = gross * (1 - cost)
                pending_cash.append((p["xg"], net))
                pnl = net - p["cost_basis"]
                done.append({"sym": sym, "in": dates[p["g"]].strftime("%Y-%m-%d"),
                             "out": dates[min(p["xg"], last_g)].strftime("%Y-%m-%d"),
                             "entry": round(p["entry"], 2), "exit": round(px, 2),
                             "ret": round((net / p["cost_basis"] - 1) * 100, 2), "pnl": round(pnl),
                             "why": p["why"], "days": p["xg"] - p["g"]})
                del positions[sym]
        # sale proceeds are usable from the day after the sale
        if pending_cash:
            cash += sum(a for (d, a) in pending_cash if d < g)
            pending_cash = [(d, a) for (d, a) in pending_cash if d >= g]
        # mark open positions at month ends
        for p in positions.values():
            for (off, pc) in p["marks"]:
                if p["g"] + off <= g:
                    p["mark"] = p["entry"] * pc / 100
        # entries
        while ti < len(trades) and trades[ti]["g"] < g:
            ti += 1
        todays = []
        while ti < len(trades) and trades[ti]["g"] == g:
            todays.append(trades[ti])
            ti += 1
        for t in todays:
            if t["sym"] in positions:
                stats["skipped_held"] += 1
                continue
            if len(positions) >= opt["positions"]:
                stats["passed_full"] += 1
                continue
            eq = equity(g)
            why = "risk"
            if opt["sizing"] == "risk" and opt.get("stop_pct"):
                val = eq * opt["risk_pct"] / 100 / (opt["stop_pct"] / 100)
                if eq * opt["cap_pct"] / 100 < val:
                    val, why = eq * opt["cap_pct"] / 100, "cap"
            else:
                val = eq / opt["positions"]
            if opt.get("turnover_pct") and t["turn"] and t["turn"] * 1e7 * opt["turnover_pct"] / 100 < val:
                val, why = t["turn"] * 1e7 * opt["turnover_pct"] / 100, "turnover"
            if cash / (1 + cost) < val:
                val, why = cash / (1 + cost), "cash"
            stats["size_" + why] += 1
            shares = math.floor(val / t["entry"])
            if shares <= 0:
                continue
            spend = shares * t["entry"] * (1 + cost)
            cash -= spend
            off, xp, why = _exit_of(t, opt, cfg)
            positions[t["sym"]] = {"g": t["g"], "entry": t["entry"], "shares": shares, "cost_basis": spend,
                                   "xg": t["g"] + off, "xp": xp, "why": why, "mark": t["entry"],
                                   "marks": t["paths"]["M"]}
        if g in month_end:
            eq_curve[dates[g].strftime("%Y-%m")] = round(equity(g))
    # value what is still open at the last close
    final = equity(last_g)
    for sym, p in positions.items():
        done.append({"sym": sym, "in": dates[p["g"]].strftime("%Y-%m-%d"), "out": None,
                     "entry": round(p["entry"], 2), "exit": None,
                     "ret": round((p["mark"] / p["entry"] - 1) * 100, 2), "pnl": None, "why": "open",
                     "days": last_g - p["g"]})
    closed = [t for t in done if t["out"]]
    wins = [t for t in closed if t["ret"] > 0]
    losses = [t for t in closed if t["ret"] <= 0]
    gp = sum(t["pnl"] for t in wins)
    gl = -sum(t["pnl"] for t in losses)
    first = dates[min((t["g"] for t in trades), default=0)]
    years = max(0.1, (dates[-1] - first).days / 365.25)
    mult = final / opt["capital"]
    curve = list(eq_curve.values())
    peak, mdd = -1, 0.0
    for v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return {
        "multiple": round(mult, 2), "cagr": round((mult ** (1 / years) - 1) * 100, 1),
        "trades": len(closed), "open": len(done) - len(closed),
        "win_pct": round(len(wins) / max(1, len(closed)) * 100, 1),
        "avg_gain": round(float(np.mean([t["ret"] for t in wins])) if wins else 0, 1),
        "avg_loss": round(float(np.mean([t["ret"] for t in losses])) if losses else 0, 1),
        "pf": round(sum(t["ret"] for t in wins) / -sum(t["ret"] for t in losses), 2) if losses else None,
        "pf_money": round(gp / gl, 2) if gl > 0 else None, "max_dd": round(mdd * 100, 1), **stats,
        "curve": eq_curve, "list": done,
    }


# ---------------------------------------------------------------------------
# writing the site files
# ---------------------------------------------------------------------------
def pack(cands: list[dict], syms: list[str]) -> list:
    """Compact rows: [symIdx, g, pivot, entry, gap, rs, turn, S, L, B, Q, E, M, T, H]."""
    idx = {s: i for i, s in enumerate(syms)}
    rows = []
    for t in cands:
        P = t["paths"]
        rows.append([idx[t["sym"]], t["g"], t["pivot"], t["entry"], t["gap"], t["rs"], t["turn"],
                     P["S"], P["L"], P["B"], P["Q"], P["E"], P["M"], P.get("T", []), P.get("H", [])])
    return rows


def write_files(all_cands: list[dict], dates: pd.DatetimeIndex, bench: pd.Series, cfg: dict, out_dir: Path,
                slugs: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {}
    g_from = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(cfg["backtest"]["start"]))))
    month_idx = [i for i in range(g_from, len(dates))
                 if i == len(dates) - 1 or dates[i].month != dates[i + 1].month]
    bench_m = {dates[i].strftime("%Y-%m"): (round(float(bench.iloc[i]), 2) if i < len(bench) and
                                              math.isfinite(bench.iloc[i]) else None) for i in month_idx}
    for name, slug in slugs.items():
        cands = [t for t in all_cands if t["screen"] == name]
        syms = sorted({t["sym"] for t in cands})
        payload = {
            "screen": name, "dates_from": g_from,
            "dates": [d.strftime("%Y-%m-%d") for d in dates],
            "syms": syms,
            "stops": cfg["backtest"]["stops_pct"], "lines": _ma_lines(cfg), "be": cfg["backtest"]["breakeven_pct"],
            "targets": cfg["backtest"].get("targets_pct", []), "holds": cfg["backtest"].get("hold_sessions", []),
            "bo": pack([t for t in cands if t["style"] == "bo"], syms),
            "no": pack([t for t in cands if t["style"] == "no"], syms),
            "bench": bench_m, "defaults": cfg["backtest"]["defaults"],
        }
        (out_dir / f"{slug}.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        res = simulate(cands, dates, cfg)
        res.pop("list", None)
        summary[name] = {k: v for k, v in res.items() if k != "curve"} | {"candidates": len(cands)}
        log.info("backtest %-22s %s", name, summary[name])
    summary["_built"] = dates[-1].strftime("%Y-%m-%d")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, default=float), encoding="utf-8")
    return summary

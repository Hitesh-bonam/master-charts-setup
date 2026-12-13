"""Market pages: breadth, industry rotation, indices."""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

from .config import INDICES
from .indicators import Panel

log = logging.getLogger("scanner.market")

BREADTH_MAS = ["sma10", "sma20", "sma50", "sma100", "sma150", "sma200", "ema10", "ema21", "ema50", "ema200"]
ATH_BANDS = [0, 1, 2, 3, 5, 10, 15, 25]


def _r(x, nd=1):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


def breadth(p: Panel, cfg: dict, start: str, events: dict | None = None) -> dict:
    """Daily breadth series over the liquid universe (price & turnover floors)."""
    u = cfg["universe"]
    c = p.close
    pc = p.prev_close
    univ = c.notna() & (c >= u["min_price"]) & (p.turn_med20 >= u["min_turnover_cr"])
    n = univ.sum(axis=1).replace(0, np.nan)

    def pct(mask):
        return ((mask & univ).sum(axis=1) / n * 100)

    out = {"n": univ.sum(axis=1)}
    out["up"] = pct(c > pc)
    out["down"] = pct(c < pc)
    out["aboveOpen"] = pct(c > p.open)
    out["belowOpen"] = pct(c < p.open)
    for ma in BREADTH_MAS:
        out[ma] = pct(c > p.line(ma))
    hi_prev = p.high.rolling(252, min_periods=126).max().shift(1)
    lo_prev = p.low.rolling(252, min_periods=126).min().shift(1)
    out["nh"] = ((p.high > hi_prev) & univ).sum(axis=1)
    out["nl"] = ((p.low < lo_prev) & univ).sum(axis=1)
    out["nnh"] = out["nh"] - out["nl"]
    rng = (c - p.lo52) / (p.hi52 - p.lo52).replace(0, np.nan)
    out["rngTop"] = pct(rng >= 0.75)
    out["rngBot"] = pct(rng <= 0.25)
    out["uptrend"] = pct(p.confirmed_uptrend)
    out["tt"] = pct(p.trend_template)
    fa = p.from_ath
    for b in ATH_BANDS:
        out[f"ath{b}"] = pct(fa <= b + 1e-9)
    df = pd.DataFrame(out)
    if events:
        for k, ser in events.items():
            df[k] = pd.Series(ser, dtype="float64").reindex(df.index)
            if k in ("bo", "sq"):
                df[k] = df[k].fillna(0)
    df = df[df.index >= pd.Timestamp(start)]
    res = {"dates": [d.strftime("%Y-%m-%d") for d in df.index], "series": {}}
    for col in df.columns:
        nd = 0 if col in ("n", "nh", "nl", "nnh", "bo", "sq", "n500") else 1
        res["series"][col] = [_r(x, nd) for x in df[col].to_numpy()]
    return res


def _rets(s: pd.Series) -> dict:
    s = s.dropna()
    if s.empty:
        return {}
    last = s.iloc[-1]
    out = {}
    for k, n in (("1d", 1), ("1w", 5), ("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252)):
        if len(s) > n:
            out[k] = _r((last / s.iloc[-1 - n] - 1) * 100, 2)
    ytd = s[s.index.year < s.index[-1].year]
    if len(ytd):
        out["ytd"] = _r((last / ytd.iloc[-1] - 1) * 100, 2)
    return out


def index_table(idx_prices: dict[str, pd.DataFrame], p: Panel) -> list[dict]:
    """One row per index: returns, RS vs the stock universe, distance from MAs / highs."""
    close = idx_prices["close"]
    rows = []
    wr_cols = {}
    weights = {int(k): float(v) for k, v in p.cfg["indicators"]["rs_weights"].items()}
    for tk in close.columns:
        s = close[tk].reindex(p.dates).ffill()
        num = 0
        den = 0
        for n, w in weights.items():
            r = s / s.shift(n) - 1
            num = num + r.fillna(0) * w
            den = den + r.notna() * w
        wr_cols[tk] = (num / pd.Series(den, index=s.index).replace(0, np.nan))
    for tk in close.columns:
        s = close[tk].dropna()
        if len(s) < 30:
            continue
        rs_series = p.rs_of(wr_cols[tk].iloc[-80:])
        rs = rs_series.iloc[-1]
        rs_m = rs - rs_series.iloc[-22] if len(rs_series) > 22 else None
        sma50 = s.rolling(50).mean().iloc[-1]
        sma200 = s.rolling(200).mean().iloc[-1]
        hi = s.iloc[-252:].max()
        rows.append({
            "tk": tk, "name": INDICES.get(tk, tk), "c": _r(s.iloc[-1], 2), **{f"r{k}": v for k, v in _rets(s).items()},
            "rs": _r(rs, 0), "rsMom": _r(rs_m, 0), "vs50": _r((s.iloc[-1] / sma50 - 1) * 100, 2),
            "vs200": _r((s.iloc[-1] / sma200 - 1) * 100, 2), "fromHigh": _r((1 - s.iloc[-1] / hi) * 100, 2),
            "ath": _r((1 - s.iloc[-1] / s.max()) * 100, 2),
        })
    return rows


def member_returns(p: Panel) -> dict[str, dict]:
    """Each stock's 1-week / 1-month / 3-month return, % (for group tables)."""
    c = p.close.ffill()
    last = c.iloc[-1]
    out = {}
    for k, n in (("r1w", 5), ("r1m", 21), ("r3m", 63)):
        if len(c) > n:
            out[k] = ((last / c.iloc[-1 - n] - 1) * 100).to_dict()
    return out


def groups(rows: list[dict], key: str, sm_idx: dict, min_size: int = 3, rets: dict | None = None) -> list[dict]:
    """Industry / sector rotation: median RS and RS change of the liquid members."""
    by: dict[str, list] = {}
    for r in rows:
        g = r.get(key)
        if not g:
            continue
        sm = r["sm"]
        if not sm[sm_idx["liquid"]]:
            continue
        by.setdefault(g, []).append(r)
    out = []
    for g, rs in by.items():
        if len(rs) < min_size:
            continue
        rsv = [x["sm"][sm_idx["rs"]] for x in rs if x["sm"][sm_idx["rs"]] is not None]
        mom = [x["sm"][sm_idx["rsMom"]] for x in rs if x["sm"][sm_idx["rsMom"]] is not None]
        chg = [x["chg"] for x in rs if x.get("chg") is not None]
        extra = {"up": sum(1 for x in rs if (x.get("chg") or 0) > 0)}
        for k, ser in (rets or {}).items():
            v = [ser.get(x["s"]) for x in rs]
            v = [x for x in v if x is not None and math.isfinite(x)]
            extra[k] = _r(np.median(v), 2) if v else None
        out.append({
            **extra,
            "g": g, "n": len(rs), "rs": _r(np.median(rsv), 0) if rsv else None,
            "rsMom": _r(np.median(mom), 1) if mom else None, "chg": _r(np.median(chg), 2) if chg else None,
            "sector": rs[0].get("sec") if key == "ind" else None,
            "members": [x["s"] for x in sorted(rs, key=lambda x: -(x["sm"][sm_idx["rs"]] or 0))],
        })
    out.sort(key=lambda x: -(x["rs"] or 0))
    return out


def group_history(p: Panel, members: dict[str, list[str]], start: str, every: int = 5) -> dict:
    """Weekly median RS per group (for rotation trails / charts)."""
    rs = p.rs
    rs = rs[rs.index >= pd.Timestamp(start)].iloc[::-1].iloc[::every].iloc[::-1]
    out = {"dates": [d.strftime("%Y-%m-%d") for d in rs.index], "g": {}}
    for g, syms in members.items():
        cols = [s for s in syms if s in rs.columns]
        if not cols:
            continue
        out["g"][g] = [_r(x, 0) for x in rs[cols].median(axis=1).to_numpy()]
    return out

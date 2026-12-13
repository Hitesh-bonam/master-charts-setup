"""Breakouts on weekly and monthly charts.

The same base engine, run on weekly or monthly candles instead of daily ones: a weekly breakout is a
week whose close cleared a base built from weekly bars (at least 11 bars, i.e. a base of 11+ weeks).
The home page counts the breakouts in the week / month that holds the latest session and lists them.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .bases import Engine
from .indicators import Panel, stock_arrays

log = logging.getLogger("scanner.timeframes")


def aggregate(arr: dict, mode: str) -> dict:
    """Daily arrays -> weekly ('W', weeks starting Monday) or monthly ('M') candles."""
    d = pd.DatetimeIndex(arr["dates"])
    key = (d - pd.to_timedelta(d.weekday, unit="D")).normalize() if mode == "W" else d.to_period("M").to_timestamp()
    df = pd.DataFrame({"k": key, "date": d, "o": arr["o"], "h": arr["h"], "l": arr["l"], "c": arr["c"], "v": arr["v"]})
    g = df.groupby("k", sort=True)
    out = g.agg(date=("date", "last"), o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum"))
    return {"dates": out["date"].to_numpy(), "o": out["o"].to_numpy(float), "h": out["h"].to_numpy(float),
            "l": out["l"].to_numpy(float), "c": out["c"].to_numpy(float), "v": out["v"].to_numpy(float)}


def breakouts(p: Panel, symbols: list[str], cfg: dict, ath: dict) -> dict:
    """{'W': [...], 'M': [...]}: breakouts in the current week / month, one per stock (lowest pivot)."""
    out = {"W": [], "M": []}
    for sym in symbols:
        arr = stock_arrays(p, sym)
        if not arr or len(arr["c"]) < 60:
            continue
        for mode in ("W", "M"):
            a = aggregate(arr, mode)
            n = len(a["c"])
            if n < 15:
                continue
            try:
                w = Engine(a, cfg, ath.get(sym)).walk(record_crosses=False)
            except Exception as e:
                log.debug("%s %s: %s", sym, mode, e)
                continue
            hits = [x for x in w.breakouts if x[2] == n - 1]
            if not hits:
                continue
            s, pivot, b, lvl, _ = min(hits, key=lambda x: x[1])
            # crossed on the latest session: no earlier close in this week / month was above the pivot
            d = pd.DatetimeIndex(arr["dates"])
            last = d[-1]
            start = (last - pd.Timedelta(days=last.weekday())).normalize() if mode == "W" else last.replace(day=1).normalize()
            prev = arr["c"][(d >= start) & (d < last)]
            today = int(len(prev) == 0 or float(np.nanmax(prev)) <= pivot)
            out[mode].append({"today": today, "s": sym, "pivot": round(float(pivot), 2), "bars": int(b - s),
                              "lvl": int(lvl), "ext": round(float(a["c"][-1] / pivot - 1) * 100, 2),
                              "start": pd.Timestamp(a["dates"][max(s, 0)]).strftime("%Y-%m-%d")})
    log.info("weekly breakouts %d (%d on the latest day), monthly %d (%d)", len(out["W"]), sum(x["today"] for x in out["W"]),
             len(out["M"]), sum(x["today"] for x in out["M"]))
    return out

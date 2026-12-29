"""Per-stock scan: stock-level measures + base analysis -> one compact row for the site."""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

from . import bases
from .indicators import Panel, stock_arrays

log = logging.getLogger("scanner.scan")

# Field order of the compact arrays written to results.json (the site reads these headers).
M_FIELDS = ["baseWk", "baseDepth", "pivot", "low", "coil", "dry", "ud", "net", "ext", "level", "overhead",
            "nested", "squats", "shakeouts", "dryDepth", "quietAgo", "tcount", "tdecr", "tlast"]
PO_KEYS = ["d3", "d5", "d8", "d10", "d15", "g20", "g25", "g30", "g50", "m10", "m20", "m50", "a2.0", "a2.5", "a3.0"]
EP_MAX_AGE = 260          # breakouts older than this (sessions) are left out of results.json
SM_FIELDS = ["rs", "rsMom", "vs50", "vs150", "vs200", "fromHigh", "aboveLow", "fromAth", "mcap", "turn",
             "liquid", "listedSess", "listedWk", "tt", "vol1050", "atr1050", "ud50", "price"]


def _r(x, nd=2):
    if x is None:
        return None
    try:
        xf = float(x)
    except (TypeError, ValueError):
        return x
    if not math.isfinite(xf):
        return None
    return round(xf, nd)


class StockMeasures:
    """Fast per-symbol access to the stock-level measures on any day."""

    def __init__(self, p: Panel):
        self.p = p
        self.col = {s: i for i, s in enumerate(p.symbols)}
        liq = p.liquid()
        self.mats = {
            "rs": p.rs.to_numpy(),
            "rsMom": p.rs_mom.to_numpy(),
            "close": p.close.to_numpy(),
            "sma50": p.sma(50).to_numpy(),
            "sma150": p.sma(150).to_numpy(),
            "sma200": p.sma(200).to_numpy(),
            "fromHigh": p.from_high.to_numpy(),
            "aboveLow": p.above_low.to_numpy(),
            "fromAth": p.from_ath.to_numpy(),
            "mcap": p.mcap_cr.to_numpy(),
            "turn": p.turn_med20.to_numpy(),
            "liquid": liq.to_numpy(),
            "listed": p.listed_sessions.to_numpy(),
            "listedDays": p.listed_days.to_numpy(),
            "tt": p.trend_template.to_numpy(),
            "vol1050": p.vol1050.to_numpy(),
            "atr1050": p.atr1050.to_numpy(),
            "ud50": p.ud50.to_numpy(),
        }

    def at(self, sym: str, g: int) -> dict:
        """Measures for `sym` on global day index g."""
        j = self.col[sym]
        M = self.mats
        c = M["close"][g, j]

        def pct_vs(ma):
            x = M[ma][g, j]
            return (c / x - 1) * 100 if x and math.isfinite(x) else None

        listed = M["listed"][g, j]
        days = M["listedDays"][g, j] if "listedDays" in M else listed * 1.4
        return {
            "rs": _r(M["rs"][g, j], 0),
            "rsMom": _r(M["rsMom"][g, j], 0),
            "vs50": _r(pct_vs("sma50")),
            "vs150": _r(pct_vs("sma150")),
            "vs200": _r(pct_vs("sma200")),
            "fromHigh": _r(M["fromHigh"][g, j]),
            "aboveLow": _r(M["aboveLow"][g, j]),
            "fromAth": _r(M["fromAth"][g, j]),
            "mcap": _r(M["mcap"][g, j], 1),
            "turn": _r(M["turn"][g, j], 2),
            "liquid": bool(M["liquid"][g, j]),
            "listedSess": int(listed) if math.isfinite(listed) else 0,
            "listedWk": _r(days / 7 if math.isfinite(days) else None, 1),      # calendar weeks
            "tt": int(bool(M["tt"][g, j])),
            "vol1050": _r(M["vol1050"][g, j], 2),
            "atr1050": _r(M["atr1050"][g, j], 2),
            "ud50": _r(M["ud50"][g, j], 2),
            "price": _r(c, 2),
        }


def analyze_symbol(p: Panel, sm: StockMeasures, sym: str, cfg: dict, pre_ath=None, window=None, min_bars: int = 30) -> dict | None:
    arr = stock_arrays(p, sym)
    if not arr or len(arr["c"]) < min_bars:
        return None
    g0 = len(p.dates) - len(arr["c"])

    def stock_at(t: int) -> dict:
        return sm.at(sym, g0 + t)

    res = bases.analyze(arr, cfg, stock_at, pre_ath=pre_ath, window=window)
    res["arr"] = arr
    res["g0"] = g0
    res["stock_at"] = stock_at
    return res


def pack_m(m: dict) -> list:
    return [_r(m.get(k), 3 if k in ("coil", "dry", "ud", "net") else 2) for k in M_FIELDS]


def pack_sm(s: dict) -> list:
    return [(int(s[k]) if k == "liquid" else _r(s.get(k), 2)) for k in SM_FIELDS]


def build_row(sym: str, res: dict, info: dict) -> dict:
    """Compact JSON row for one stock (see M_FIELDS / SM_FIELDS for array orders)."""
    eng = res["engine"]
    arr = res["arr"]
    n = len(arr["c"])
    last = n - 1
    dates = arr["dates"]
    o, h, l, c, v = arr["o"][last], arr["h"][last], arr["l"][last], arr["c"][last], arr["v"][last]
    pc = arr["c"][last - 1] if n > 1 else c
    sm_now = res["stock_at"](last)
    vmed = np.median(arr["v"][max(0, last - 20):last]) if last > 0 else 0
    row = {
        "s": sym,
        **info,
        "d": dates[last].strftime("%Y-%m-%d"),
        "o": _r(o), "h": _r(h), "l": _r(l), "c": _r(c), "v": int(v),
        "chg": _r((c / pc - 1) * 100) if n > 1 else None,      # the first day of trading has no day before
        "rv": _r(v / vmed if vmed > 0 else None),
        "t1": _r(c * v / 1e7, 2),
        "sm": pack_sm(sm_now),
    }
    sq_recent = set(res["marks"].get("sq", []))
    w0 = res["w0"]
    forming = []
    for f in res["forming"]:
        m = f["m"]
        forming.append({
            "start": f["start"], "num": f["num"], "types": f["types"],
            "m": pack_m(m),
            "sq": [dates[i].strftime("%Y-%m-%d") for i in m.get("squatIdx", [])][-12:],
            "so": [dates[i].strftime("%Y-%m-%d") for i in m.get("shakeIdx", [])][-6:],
            "cons": m.get("cons", []),
            "fp": m.get("fp"),
        })
    row["f"] = forming
    eps = []
    for e in res["episodes"]:
        if e["since"] > EP_MAX_AGE:
            continue
        eps.append({
            "start": e["start"], "bo": e["bo"], "pivot": e["pivot"], "num": e["num"], "types": e["types"],
            "m": pack_m(e["m"]), "sm": pack_sm(e["sm"]),
            "boc": e["boClose"], "chg": e["boChg"], "vx": e.get("boVolX"), "since": e["since"],
            "ext": e["ext"], "peak": e["peak"], "fp": e.get("fpoke", 0),
            "po": [e["po"].get(k) for k in PO_KEYS],
        })
    row["e"] = eps
    # most recent failed poke / squat inside the window (for pills)
    fps = res["marks"].get("fp", [])
    row["fpd"] = dates[w0 + fps[-1]].strftime("%Y-%m-%d") if fps else None
    row["sqd"] = dates[w0 + max(sq_recent)].strftime("%Y-%m-%d") if sq_recent else None
    return row

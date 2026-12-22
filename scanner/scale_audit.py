"""One-off check: every cached stock-day against the exchange's own daily file.

    python -m scanner.scale_audit [from YYYY-MM-DD] [--write]

Yahoo sometimes applies a bonus / rights adjustment only to the days just before the ex-date (TRENT: a June 2026
bonus reached back to 1 Jan 2026 and no further, so that day looked like a -33% fall). Seen as our price / the
exchange's price stepping away from 1 and, at the real ex-date, back again: the first step of such a pair is the
error, the second is genuine. --write merges them into scanner/scale_fixes.json:
{"SYMBOL|day": [our move, factor for the history before that day]}. The cache itself is not changed;
scanner/data.py true_scale() applies the list on every run, and only where our move is still the wrong one."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import data as d

TOL = 0.012


def find(df: pd.DataFrame, files: list[pd.DataFrame]) -> dict:
    b = pd.concat(files)[["date", "symbol", "close"]].copy()
    b["close"] = pd.to_numeric(b["close"], errors="coerce").astype("float64")
    m = df.merge(b, on=["date", "symbol"], suffixes=("", "_x")).sort_values(["symbol", "date"])
    m = m[(m["close"] > 0) & (m["close_x"] > 0)]
    k = m["close"] / m["close_x"]
    g = m["symbol"]
    m = m.assign(step=k / k.groupby(g).shift(), move=m["close"] / m.groupby("symbol")["close"].shift())
    out = {}
    for sym, q in m[(m["step"] - 1).abs() > TOL].groupby("symbol"):
        L, used = list(zip(q["date"], q["step"], q["move"])), set()
        for i, (day, step, move) in enumerate(L):
            if i in used or step > 1:                            # an adjustment only ever lowers old prices
                continue
            j = next((j for j in range(i + 1, len(L)) if j not in used and L[j][1] > 1 and abs(step * L[j][1] - 1) < 0.02), None)
            if j is None:
                continue
            used |= {i, j}
            if (L[j][0] - day).days > 4 and day.weekday() < 5:       # (shorter: one odd bar, not a stretch)
                out[f"{sym}|{day:%Y-%m-%d}"] = [round(float(move), 5), round(float(step), 6)]
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    since = pd.Timestamp(next((a for a in argv if not a.startswith("--")), "2025-08-20"))
    until = pd.Timestamp(next((a[8:] for a in argv if a.startswith("--until=")), "2100-01-01"))
    df = d.load_prices()
    df = df[(df["date"] >= since) & (df["date"] <= until) & ~df["symbol"].str.startswith("^")]
    days = sorted(df["date"].unique())
    with ThreadPoolExecutor(8) as ex:
        files = list(ex.map(d.bhavcopy_any, days))
    miss = [str(t)[:10] for t, b in zip(days, files) if b is None or not len(b)]
    out = find(df, [b for b in files if b is not None and len(b)])
    print(f"{len(days)} days, {len(miss)} without a file {miss[:5]}; {len(out)} part-adjusted stretches")
    if "--write" in argv:
        old = json.loads(d.SCALE_FIXES.read_text()) if d.SCALE_FIXES.exists() else {}
        d.SCALE_FIXES.write_text(json.dumps(dict(sorted({**old, **out}.items())), indent=0) + "\n", encoding="utf-8")
    else:
        print(out)


if __name__ == "__main__":
    main()

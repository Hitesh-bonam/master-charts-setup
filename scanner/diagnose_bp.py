"""Why do we miss BananaPatterns bases? Traces each missed base through our engine.

    python -m scanner.diagnose_bp tests/bp_reference_tables.json [--show N]
"""
from __future__ import annotations

import copy
import json
import sys
from collections import Counter

import numpy as np
import pandas as pd

from .bases import Engine
from .compare_bp import match, ours_fast, parse_table
from .config import ATH_FILE, PRICES_FILE, load_config


def pivot_days(c, d, t):
    """Candidate pivot days for a BananaPatterns base: closes equal to its pivot near where its age puts it."""
    last = len(c) - 1
    end = last if t["bo"] is None else int(np.searchsorted(d.values, np.datetime64(pd.Timestamp(t["bo"])))) - 1
    guess = end - int(round((t["wk"] or 0) * 5))
    lo, hi = max(0, guess - 3), min(end, guess + 3)
    exact = [i for i in range(lo, hi + 1) if abs(c[i] - t["pivot"]) <= 0.051]
    anyp = [i for i in range(max(0, guess - 3), end + 1) if abs(c[i] - t["pivot"]) <= 0.051]
    return guess, exact, anyp


def main(argv=None):
    argv = argv or sys.argv[1:]
    tables = json.load(open(argv[0], encoding="utf-8"))
    show = int(argv[argv.index("--show") + 1]) if "--show" in argv else 6
    cfg = copy.deepcopy(load_config())
    prices = pd.read_parquet(PRICES_FILE, filters=[("symbol", "in", list(tables))])
    prices["date"] = pd.to_datetime(prices["date"])
    ath = json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}
    cat, ex = Counter(), {}
    for sym, text in tables.items():
        g = prices[prices["symbol"] == sym].sort_values("date")
        if g.empty:
            continue
        arr = {"dates": g["date"].values, "o": g["open"].values, "h": g["high"].values,
               "l": g["low"].values, "c": g["close"].values, "v": g["volume"].values}
        eng = Engine(arr, cfg, ath.get(sym))
        eng.trace = {}
        eng.walk()
        tr, c, d = eng.trace, eng.c, eng.dates
        pairs, _ = match(parse_table(text), ours_fast(sym, prices, cfg, ath))
        for t, o in pairs:
            if o:
                continue
            guess, exact, anyp = pivot_days(c, d, t)
            if exact:
                s = exact[0]
                ev = tr.get(s)
                if not ev:
                    k = "pivot day absorbed into an older base"
                    det = ""
                else:
                    last = ev[-1]
                    k = f"pivot day is a start; ends: {last[1]}"
                    det = " ".join(f"{d[e[0]].date()}:{e[1]}" for e in ev[-3:])
            elif anyp:
                s = anyp[0]
                ev = tr.get(s, [])
                k = "pivot close is later than the start (lid raised in base)"
                det = f"pivot day {d[s].date()} vs start≈{d[max(guess,0)].date()} " + \
                      " ".join(f"{d[e[0]].date()}:{e[1]}" for e in ev[-2:])
            else:
                k = "pivot close not found (data?)"
                det = ""
            cat[k] += 1
            ex.setdefault(k, []).append(f"{sym} {t['bo'] or 'forming'} p{t['pivot']} {t['wk']}w | {det}")
    for k, n in cat.most_common():
        print(f"\n{n:>4}  {k}")
        for line in ex[k][:show]:
            print("       " + line)


if __name__ == "__main__":
    main()

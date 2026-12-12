"""Why isn't a BananaPatterns backtest trade one of our VCP breakout candidates?

    python -m scanner.diagnose_bt tests/bp_trades_2022.json
Input: [[SYMBOL, breakout date, pivot], ...] copied from BananaPatterns' backtest trade list.
"""
from __future__ import annotations

import json
import sys
from collections import Counter

import numpy as np
import pandas as pd

from .bases import Engine, passes
from .config import load_config
from .debug import load_panel
from .scan import StockMeasures


def main(argv=None):
    argv = argv or sys.argv[1:]
    trades = json.load(open(argv[0], encoding="utf-8"))
    cfg = load_config()
    p = load_panel(cfg)
    sm = StockMeasures(p)
    rules = cfg["screens"]["VCP"]["rules"]
    ath = {}
    try:
        from .config import ATH_FILE
        ath = json.loads(ATH_FILE.read_text())
    except Exception:
        pass
    cat = Counter()
    for sym, day, pivot in trades:
        if sym not in p.symbols:
            cat["stock not in our data"] += 1
            print(f"{sym:<11} {day} p{pivot}: not in our data")
            continue
        arr, g0 = p.stock_arrays(sym) if hasattr(p, "stock_arrays") else (None, None)
        from .scan import analyze_symbol
        res = analyze_symbol(p, sm, sym, cfg, pre_ath=ath.get(sym))
        eng: Engine = res["engine"]
        d = eng.dates
        b = int(np.searchsorted(d.values, np.datetime64(pd.Timestamp(day))))
        if b >= len(d) or d[b] != pd.Timestamp(day):
            cat["no bar that day"] += 1
            print(f"{sym:<11} {day} p{pivot}: no price bar that day")
            continue
        # entries are first intraday crosses: (d, s, p, lvl, over, closed_above) -> (s, p, d, lvl, over)
        cross = [(x[1], x[2], x[0], x[3], x[4]) for x in res["walk"].crosses]

        bos = [x for x in cross if x[2] == b]
        same = [x for x in bos if abs(x[1] / pivot - 1) < 0.01]
        if not same:
            near = [x for x in cross if abs(x[2] - b) <= 5 and abs(x[1] / pivot - 1) < 0.01]
            k = "we break out of it on another day" if near else ("other base that day" if bos else "no breakout that day")
            cat[k] += 1
            extra = (f" ours {d[near[0][2]].date()}" if near else
                     (" ours p" + ",".join(f"{x[1]:.2f}" for x in bos) if bos else ""))
            print(f"{sym:<11} {day} p{pivot}: {k}{extra}")
            continue
        s_, p_, b_, lvl, over = same[0]
        m = eng.metrics(s_, p_, b - 1)
        m.update(level=lvl, overhead=round((over / p_ - 1) * 100, 2) if over else 0.0)
        st = res["stock_at"](b - 1)
        allm = {**st, **m}
        bad = [f"{k}={allm.get(k)}" for k, (lo, hi) in rules.items()
               if allm.get(k) is None or (lo is not None and allm[k] < lo - 1e-9) or (hi is not None and allm[k] > hi + 1e-9)]
        if not st.get("liquid"):
            bad.insert(0, f"not liquid (mcap {st.get('mcap')}, turn {st.get('turn')}, price {st.get('price')})")
        if (st.get("listedSess") or 0) < cfg["universe"]["min_history_days"]:
            bad.insert(0, f"history {st.get('listedSess')} sessions")
        k = "fails: " + (bad[0].split("=")[0].split(" (")[0] if bad else "nothing (should be a candidate)")
        cat[k] += 1
        print(f"{sym:<11} {day} p{pivot}: " + (", ".join(bad) if bad else "PASSES"))
    print()
    for k, n in cat.most_common():
        print(f"{n:>3}  {k}")


if __name__ == "__main__":
    main()

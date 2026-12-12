"""Our VCP backtest trades against BananaPatterns' trade list (tests/bp_trades_all.json, copied from
their backtest page with default settings).

    python -m scanner.compare_bt [screen] [-v]

Matches trades on stock + entry day (±3 days) and prints both sides' numbers, then the biggest winners
only one side has, with the reason ours is missing (not a candidate / candidate but book full).
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from .bt_lab import run
from .config import ROOT


def stats(rets):
    r = np.asarray(rets, float)
    w, l = r[r > 0], r[r <= 0]
    return {"trades": len(r), "won %": round(len(w) / max(len(r), 1) * 100, 1),
            "avg win %": round(w.mean(), 1) if len(w) else None, "median win %": round(float(np.median(w)), 1) if len(w) else None,
            "avg loss %": round(l.mean(), 1) if len(l) else None, "sum of wins": round(w.sum())}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    screen = next((a for a in argv if not a.startswith("-")), "VCP")
    bp = json.load(open(ROOT / "tests" / "bp_trades_all.json", encoding="utf-8"))["trades"]
    res, cands = run(screen)
    ours = res["list"]
    from .bt_lab import load
    dates = load()["dates"]
    cand_days = {}
    for c in cands:
        cand_days.setdefault(c["sym"], []).append(dates[c["g"]])
    near = lambda a, b: abs((pd.Timestamp(a) - pd.Timestamp(b)).days) <= 3
    # their BSE-only stocks show as a company name (or a symbol like A-1); ours use BSE tickers
    syms = {c["sym"] for c in cands} | {o["sym"] for o in ours}
    norm = lambda x: "".join(ch for ch in x.upper() if ch.isalnum())
    by_norm = {norm(x): x for x in syms}
    def alias(name):
        if name in syms:
            return name
        k = norm(name)
        if k in by_norm:
            return by_norm[k]
        hits = [x for n, x in by_norm.items() if len(n) >= 4 and k.startswith(n)]
        return max(hits, key=len) if hits else name
    bp = [[alias(t[0])] + list(t[1:]) for t in bp]
    used, pairs = set(), []
    for t in bp:
        j = next((k for k, o in enumerate(ours) if k not in used and o["sym"] == t[0] and near(o["in"], t[1])), None)
        if j is not None:
            used.add(j)
        pairs.append((t, ours[j] if j is not None else None))
    print("BananaPatterns:", stats([t[7] for t in bp]))
    print("ours          :", stats([o["ret"] for o in ours]))
    both = [(t, o) for t, o in pairs if o]
    print(f"same trade (stock + entry day): {len(both)} of their {len(bp)}; "
          f"same exit day on those: {sum(1 for t, o in both if t[4] == o['out'] or (t[4] == 'open' and o['why'] == 'open'))}")
    print("\ntheir biggest winners we don't hold:")
    for t, o in sorted([p for p in pairs if not p[1]], key=lambda p: -p[0][7])[:20]:
        days = cand_days.get(t[0], [])
        why = "candidate, book full / already held" if any(near(d, t[1]) for d in days) else "not a candidate"
        print(f"   {t[0]:<14}{t[1]}  {t[7]:>6}%  {why}")
    print("\nour biggest winners they don't hold:")
    for k, o in sorted([(k, o) for k, o in enumerate(ours) if k not in used], key=lambda x: -x[1]["ret"])[:10]:
        print(f"   {o['sym']:<14}{o['in']}  {o['ret']:>6}%")
    if "-v" in argv:
        print("\nexit differences on shared trades:")
        for t, o in both:
            if t[4] != o["out"] and t[4] != "open":
                print(f"   {t[0]:<14}in {t[1]}  theirs out {t[4]} {t[7]}%  ours out {o['out']} {o['ret']}% ({o['why']})")


if __name__ == "__main__":
    main()

"""Re-run the backtest simulator on saved candidates (debug/bt_cands.pkl from the last run).

    python -m scanner.bt_lab [screen] [key=value ...]     e.g.  python -m scanner.bt_lab VCP from=2022-01-01
"""
from __future__ import annotations

import pickle
import sys

import pandas as pd

from .backtest import simulate
from .config import ROOT, load_config


def load():
    with open(ROOT / "debug" / "bt_cands.pkl", "rb") as fh:
        return pickle.load(fh)


def run(screen="VCP", start=None, end=None, **opt):
    d = load()
    cfg = load_config()
    dates = d["dates"]
    cands = [t for t in d["cands"] if t["screen"] == screen]
    if start:
        cands = [t for t in cands if dates[t["g"]] >= pd.Timestamp(start)]
    if end:
        cands = [t for t in cands if dates[t["g"]] <= pd.Timestamp(end)]
    return simulate(cands, dates, cfg, opt or None), cands


def main(argv=None):
    argv = argv or sys.argv[1:]
    screen = argv[0] if argv and "=" not in argv[0] else "VCP"
    kw = dict(a.split("=", 1) for a in argv if "=" in a)
    start, end = kw.pop("from", None), kw.pop("to", None)
    for k, v in list(kw.items()):
        try:
            kw[k] = float(v)
        except ValueError:
            pass
    res, cands = run(screen, start, end, **kw)
    res.pop("curve", None)
    lst = res.pop("list", [])
    print(f"{screen}: {len(cands)} candidates")
    print({k: v for k, v in res.items()})
    return lst


if __name__ == "__main__":
    main()

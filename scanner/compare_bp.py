"""Compare our bases with BananaPatterns' "Base characteristics" tables.

Input: a JSON file {SYMBOL: "<table text copied from the stock page>"}.
    python -m scanner.compare_bp bp_tables.json [docs/data/results.json]

For every base BananaPatterns lists (breakouts of the last 12 months + forming bases) it looks for
ours with the same breakout day and a pivot within 1%, then prints the measures side by side.
"""
from __future__ import annotations

import json

import pandas as pd
import re
import sys
from datetime import datetime

from .config import DOCS
from .scan import M_FIELDS

CUTOFF: dict = {}
ROWS = {"Pivot": "pivot", "Breakout date": "bo", "Base age": "wk", "Base max depth": "depth",
        "Tightening": "coil", "Volume dry-up": "dry", "Up/down volume ratio": "ud"}


def _num(x: str):
    x = x.replace("₹", "").replace(",", "").replace("×", "").replace("%", "").strip()
    if x.endswith("yr"):
        return round(float(x[:-2]) * 261 / 5, 1)   # their years are sessions / 261
    if x.endswith("wk"):
        return float(x[:-2])
    try:
        return float(x)
    except ValueError:
        return None


def parse_table(text: str) -> list[dict]:
    lines = [ln.split("\t") for ln in text.strip("\n").split("\n")]
    n = len(lines[0]) - 1
    bases = [{} for _ in range(n)]
    for ln in lines[1:]:
        key = next((v for k, v in ROWS.items() if ln[0].startswith(k)), None)
        if not key:
            continue
        for i, cell in enumerate(ln[1:n + 1]):
            if key == "bo":
                bases[i]["bo"] = None if ("forming" in cell or cell.strip() == "F") else datetime.strptime(cell.strip(), "%d/%m/%Y").strftime("%Y-%m-%d")
            else:
                bases[i][key] = _num(cell)
    return bases


def ours(row: dict, cutoff: str | None = None) -> list[dict]:
    out = []
    for f in row.get("f") or []:
        m = dict(zip(M_FIELDS, f["m"]))
        out.append({"bo": None, "pivot": m["pivot"], "wk": m["baseWk"], "depth": m["baseDepth"],
                    "coil": m["coil"], "dry": m["dry"], "ud": m["ud"], "start": f["start"]})
    eps = row.get("e") or []
    last_day = max([e["bo"] for e in eps] + [""])
    for e in eps:
        if cutoff and e["bo"] < cutoff:
            continue
        m = dict(zip(M_FIELDS, e["m"]))
        out.append({"bo": e["bo"], "pivot": e["pivot"], "wk": m["baseWk"], "depth": m["baseDepth"],
                    "coil": m["coil"], "dry": m["dry"], "ud": m["ud"], "start": e["start"]})
    return out


def ours_fast(sym: str, prices, cfg: dict, ath: dict) -> list[dict]:
    """Our bases straight from the engine (no RS / site build) — for quick rule experiments."""
    from .bases import analyze
    g = prices[prices["symbol"] == sym].sort_values("date")
    if g.empty:
        return []
    arr = {"dates": g["date"].values, "o": g["open"].values, "h": g["high"].values,
           "l": g["low"].values, "c": g["close"].values, "v": g["volume"].values}
    res = analyze(arr, cfg, lambda t: {}, pre_ath=ath.get(sym))
    last = res["n"] - 1
    out = []
    for f in res["forming"]:
        m = f["m"]
        out.append({"bo": None, "pivot": m["pivot"], "wk": m["baseWk"], "depth": m["baseDepth"],
                    "coil": m.get("coil"), "dry": m.get("dry"), "ud": m.get("ud"), "start": f["start"]})
    cutoff = (pd.Timestamp(arr["dates"][-1]) - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
    for e in res["episodes"]:
        if e["bo"] < cutoff:                  # BananaPatterns lists breakouts of the last 12 months
            continue
        m = e["m"]
        out.append({"bo": e["bo"], "pivot": e["pivot"], "wk": m["baseWk"], "depth": m["baseDepth"],
                    "coil": m.get("coil"), "dry": m.get("dry"), "ud": m.get("ud"), "start": e["start"]})
    return out


def score(tables: dict, overrides: dict | None = None) -> tuple[int, int, int]:
    """(BananaPatterns bases, found, ours-only) with optional config overrides for bases.*"""
    import copy

    import pandas as pd

    from .config import ATH_FILE, PRICES_FILE, load_config
    cfg = copy.deepcopy(load_config())
    cfg["bases"].update(overrides or {})
    prices = pd.read_parquet(PRICES_FILE, filters=[("symbol", "in", list(tables))])
    prices["date"] = pd.to_datetime(prices["date"])
    ath = json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}
    tot = found = extra = 0
    for sym, text in tables.items():
        theirs = parse_table(text)
        pairs, ex = match(theirs, ours_fast(sym, prices, cfg, ath))
        tot += len(pairs)
        found += sum(1 for _, o in pairs if o)
        extra += len(ex)
    return tot, found, extra


def match(theirs: list[dict], mine: list[dict]):
    used, pairs = set(), []
    for t in theirs:
        best = None
        for j, o in enumerate(mine):
            if j in used or o["bo"] != t["bo"] or not t.get("pivot") or not o.get("pivot"):
                continue
            d = abs(o["pivot"] / t["pivot"] - 1)
            if d <= 0.01 and (best is None or d < best[0]):
                best = (d, j)
        if best:
            used.add(best[1])
            pairs.append((t, mine[best[1]]))
        else:
            pairs.append((t, None))
    extra = [o for j, o in enumerate(mine) if j not in used]
    return pairs, extra


def main(argv=None):
    argv = argv or sys.argv[1:]
    tables = json.load(open(argv[0], encoding="utf-8"))
    res = json.load(open(argv[1] if len(argv) > 1 else DOCS / "data" / "results.json", encoding="utf-8"))
    rows = {r["s"]: r for r in res["rows"]}
    CUTOFF["d"] = (pd.Timestamp(res.get("asof") or res.get("cal", [None])[-1] or "2100-01-01")
                   - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
    tot = found = extra_n = 0
    diffs = {k: [] for k in ("pivot", "wk", "depth", "coil", "dry", "ud")}
    for sym, text in tables.items():
        theirs = parse_table(text)
        if sym not in rows:
            print(f"\n{sym}: not in our results ({len(theirs)} BananaPatterns bases)")
            tot += len(theirs)
            continue
        pairs, extra = match(theirs, ours(rows[sym], CUTOFF.get("d")))
        print(f"\n{sym}")
        print(f"  {'breakout':<12}{'pivot BP/ours':>22}{'weeks':>13}{'depth %':>15}{'coil':>13}{'dry':>13}{'u/d':>13}")
        for t, o in pairs:
            tot += 1
            bo = t["bo"] or "forming"
            if o is None:
                print(f"  {bo:<12}{t['pivot']:>11.2f} / MISSING")
                continue
            found += 1
            for k in diffs:
                if t.get(k) is not None and o.get(k) is not None:
                    diffs[k].append(abs(t[k] - o[k]) / (abs(t[k]) or 1) if k in ("pivot",) else abs(t[k] - o[k]))
            f = lambda k, w=6, p=2: f"{t.get(k) or 0:>{w}.{p}f}/{o.get(k) or 0:<{w}.{p}f}"
            print(f"  {bo:<12}{f('pivot', 10)} {f('wk', 5, 1)} {f('depth', 6, 1)} {f('coil', 5)} {f('dry', 5)} {f('ud', 5)}")
        for o in extra:
            extra_n += 1
            print(f"  {(o['bo'] or 'forming'):<12}{'ours only':>11} {o['pivot']:.2f} (from {o['start']}, {o['wk']}w)")
    print(f"\nBananaPatterns bases found by us: {found}/{tot} ({found / max(tot, 1):.0%}); bases only we have: {extra_n}")
    for k, v in diffs.items():
        if v:
            v = sorted(v)
            unit = "%" if k == "pivot" else ""
            scale = 100 if k == "pivot" else 1
            print(f"  {k:<6} median gap {v[len(v) // 2] * scale:.3g}{unit}   90th pct {v[int(len(v) * 0.9)] * scale:.3g}{unit}")


if __name__ == "__main__":
    main()

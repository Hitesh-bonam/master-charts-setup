"""How many of BananaPatterns' bases we find with exactly the same start day.

    python -m scanner.compare_starts                      # both reference sets, summary
    python -m scanner.compare_starts -v                   # ... and every base whose start differs
    python -m scanner.compare_starts '{"peak_lookback": 2}'   # try bases.* overrides

A base's age on their pages is sessions / 5 (e.g. 4.2 wk = 21 sessions), so the same age with the same
breakout day and pivot means the same start day. Ages shown in years (sessions / 261, 2 decimals) count within 0.6 wk.
"""
from __future__ import annotations

import copy
import json
import sys
from collections import Counter

import pandas as pd

from .compare_bp import match, ours_fast, parse_table
from .config import ATH_FILE, PRICES_FILE, ROOT, load_config

SETS = {"tuning": "tests/bp_reference_tables.json", "hold-out": "tests/bp_holdout_tables.json",
        "fresh": "tests/bp_extra_tables.json", "set4": "tests/bp_set4_tables.json"}
# the last close each reference set was copied after: later prices would reshape bases that were still open then
ASOF = {"tuning": "2026-12-11", "hold-out": "2026-12-11", "fresh": "2026-12-11", "set4": "2026-12-11"}


def run(overrides: dict | None = None, verbose: bool = False) -> dict:
    sets = {n: json.load(open(ROOT / f, encoding="utf-8")) for n, f in SETS.items()}
    syms = sorted({s for t in sets.values() for s in t})
    prices = pd.read_parquet(PRICES_FILE, filters=[("symbol", "in", syms)])
    prices["date"] = pd.to_datetime(prices["date"])
    ath = json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}
    cfg = copy.deepcopy(load_config())
    cfg["bases"].update(overrides or {})
    out = {}
    asof = {**ASOF, **json.loads(__import__("os").environ.get("CS_ASOF", "{}"))}
    for name, tabs in sets.items():
        px = prices[prices["date"] <= pd.Timestamp(asof[name])] if asof.get(name) else prices
        tot = found = extra = same = 0
        gaps, bad = Counter(), []
        for sym, text in tabs.items():
            pairs, ex = match(parse_table(text), ours_fast(sym, px, cfg, ath))
            tot += len(pairs)
            extra += len(ex)
            for t, o in pairs:
                if not o:
                    continue
                found += 1
                if t["wk"] is None or o["wk"] is None:
                    continue
                d = round((o["wk"] - t["wk"]) * 5)
                ok = abs(t["wk"] - o["wk"]) <= 0.6 if t["wk"] >= 52 else d == 0
                same += ok
                if not ok:
                    gaps[max(-20, min(20, d))] += 1
                    bad.append((sym, t["bo"] or "forming", t["pivot"], t["wk"], o["wk"], o["start"]))
        out[name] = {"theirs": tot, "found": found, "ours_only": extra, "same_start": same}
        print(f"{name:<9} their bases {tot}: found {found} ({found / tot:.1%}), same start {same} "
              f"({same / tot:.1%} of theirs, {same / max(found, 1):.1%} of found); ours only {extra}")
        if verbose:
            print("   start gap (our sessions - theirs):", sorted(gaps.items()))
            for b in bad:
                print(f"   {b[0]:<11}{b[1]:<11} pivot {b[2]:<10} {b[3]}wk theirs / {b[4]}wk ours (ours from {b[5]})")
    return out


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    over = next((json.loads(a) for a in argv if a.startswith("{")), None)
    run(over, verbose="-v" in argv)


if __name__ == "__main__":
    main()

"""Compare our VCP stage lists with BananaPatterns' (tests/bp_vcp_lists.json, copied from their site).

    python -m scanner.compare_lists [tests/bp_vcp_lists.json] [docs/data/results.json]
For each of their names it says whether we have it in the same stage, and if not, why.
"""
from __future__ import annotations

import json
import re
import sys

import pandas as pd

from .config import DATA, DOCS, load_config
from .scan import M_FIELDS, SM_FIELDS
from .stages import all_stages


def norm(s: str) -> str:
    s = s.lower().replace("&", " and ")
    s = re.sub(r"\(india\)|\blimited\b|\bltd\b|\bindia\b|[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def name_map(rows: dict) -> dict:
    """normalised company name -> symbol, from NSE's list and our rows."""
    out = {}
    sy = pd.read_csv(DATA / "symbols.csv", dtype=str)
    for sym, nm in zip(sy["symbol"], sy["name"]):
        out.setdefault(norm(str(nm)), sym)
    for sym, r in rows.items():
        out.setdefault(norm(str(r.get("n", ""))), sym)
    return out


def _compact(s: str) -> str:
    """'R R Kabel' / 'RR Kabel' / 'S.J.S.' -> one spelling: no spaces, no plural s on the last word."""
    return re.sub(r"s$", "", norm(s).replace("-", "").replace(" ", ""))


def find(name: str, nm: dict) -> str | None:
    k = norm(name)
    if k in nm:
        return nm[k]
    if "_compact" not in nm:
        nm["_compact"] = {}
        for kk, v in list(nm.items()):
            if kk != "_compact":
                nm["_compact"].setdefault(_compact(kk), v)
    c = _compact(name)
    if c in nm["_compact"]:
        return nm["_compact"][c]
    cands = [v for kk, v in nm.items() if kk != "_compact" and (kk.startswith(k) or k.startswith(kk))]
    return cands[0] if len(cands) == 1 else (cands[0] if cands else None)


def main(argv=None):
    argv = argv or sys.argv[1:]
    bp = json.load(open(argv[0] if argv else "tests/bp_vcp_lists.json", encoding="utf-8"))
    res = json.load(open(argv[1] if len(argv) > 1 else DOCS / "data" / "results.json", encoding="utf-8"))
    cfg = load_config()
    rows = {r["s"]: r for r in res["rows"]}
    st = all_stages(res["rows"], cfg)["VCP"]
    ours = {k: {s for s, _ in v} for k, v in st.items()}
    nm = name_map(rows)
    rules = cfg["screens"]["VCP"]["rules"]
    total = same = 0
    for stage in ("forming", "fresh", "climbing", "played"):
        names = bp[stage]
        hit, why = 0, []
        for n in names:
            sym = find(n, nm)
            if sym and sym in ours[stage]:
                hit += 1
                continue
            if not sym:
                why.append(f"{n}: no symbol match")
                continue
            r = rows.get(sym)
            other = [k for k, v in ours.items() if sym in v]
            if not r:
                why.append(f"{sym}: not on our site")
                continue
            sm = dict(zip(SM_FIELDS, r["sm"]))
            if other:
                why.append(f"{sym}: ours says {'/'.join(other)}")
                continue
            reason = []
            if not sm.get("liquid"):
                reason.append(f"not liquid (mcap {sm.get('mcap')}, turn {sm.get('turn')})")
            src = r.get("f") if stage == "forming" else r.get("e")
            for b in (src or [])[:3]:
                m = {**(dict(zip(SM_FIELDS, b["sm"])) if b.get("sm") else sm), **dict(zip(M_FIELDS, b["m"]))}
                bad = [f"{k}={m.get(k)}" for k, (lo, hi) in rules.items()
                       if m.get(k) is None or (lo is not None and m[k] < lo) or (hi is not None and m[k] > hi)]
                reason.append(f"p{m.get('pivot')}: " + (", ".join(bad) or "passes"))
            why.append(f"{sym}: " + (" | ".join(reason) or ("no base" if stage == "forming" else "no breakout")))
        total += len(names)
        same += hit
        print(f"\n{stage:<9} BananaPatterns {bp['counts'][stage]:>4} (list {len(names)})   ours {len(ours[stage]):>4}   "
              f"same stage: {hit}/{len(names)} ({hit / max(len(names), 1):.0%})")
        for w in why:
            print("    " + w)
    print(f"\nall listed names in the same stage: {same}/{total} ({same / total:.0%})")


if __name__ == "__main__":
    main()

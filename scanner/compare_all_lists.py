"""Every screen's stage lists vs BananaPatterns' (tests/bp_all_lists.json, copied from their Screens page).

    python -m scanner.compare_all_lists [tests/bp_all_lists.json] [docs/data/results.json] [--json out.json]

For each screen and stage: their count, our count, how many of their names we have in the same stage,
how many we have in another stage, how many we don't list at all, and how many we list that they don't.
"""
from __future__ import annotations

import json
import sys

from .compare_lists import find, name_map
from .config import DOCS, load_config
from .stages import all_stages

STAGES = ("forming", "fresh", "climbing", "played")


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    pos = [a for a in argv if not a.startswith("--")]
    bp = json.load(open(pos[0] if pos else "tests/bp_all_lists.json", encoding="utf-8"))
    res = json.load(open(pos[1] if len(pos) > 1 else DOCS / "data" / "results.json", encoding="utf-8"))
    cfg = load_config()
    rows = {r["s"]: r for r in res["rows"]}
    nm = name_map(rows)
    st_all = all_stages(res["rows"], cfg)
    out = {"asof_theirs": bp["asof"], "asof_ours": res["asof"], "screens": {}}
    for screen, lists in bp["lists"].items():
        ours = {k: {s for s, _ in v} for k, v in st_all[screen].items()}
        anyours = set().union(*ours.values())
        scr = {}
        for stage in STAGES:
            names = [n for n in lists[stage].split("|") if n]
            syms = [find(n, nm) for n in names]
            same = sum(1 for s in syms if s and s in ours[stage])
            other = sum(1 for s in syms if s and s not in ours[stage] and s in anyours)
            missing = [n for n, s in zip(names, syms) if not s or s not in anyours]
            theirs_set = {s for s in syms if s}
            only_ours = sorted(ours[stage] - theirs_set) if len(names) >= bp["counts"][screen][stage] else None
            scr[stage] = {"theirs": bp["counts"][screen][stage], "listed": len(names), "ours": len(ours[stage]),
                          "same": same, "other_stage": other, "not_ours": len(missing),
                          "only_ours": None if only_ours is None else len(only_ours),
                          "missing_names": missing[:40], "only_ours_syms": (only_ours or [])[:40]}
        out["screens"][screen] = scr
    out["ours_only_screens"] = {k: {s: len(v) for s, v in st.items()} for k, st in st_all.items() if k not in bp["lists"]}
    for screen, scr in out["screens"].items():
        print(f"\n{screen}")
        for stage, x in scr.items():
            oo = "" if x["only_ours"] is None else f", ours only {x['only_ours']}"
            print(f"  {stage:<9} theirs {x['theirs']:>4}  ours {x['ours']:>4}  | of their {x['listed']} names: same stage {x['same']} "
                  f"({x['same'] / max(x['listed'], 1):.0%}), other stage {x['other_stage']}, not on our screen {x['not_ours']}{oo}")
    if "--json" in argv:
        p = argv[argv.index("--json") + 1]
        json.dump(out, open(p, "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()

"""Sanity checks on a freshly built site, run before it is published.

    python -m scanner.health            # exit 1 (and print why) if something looks broken

A daily run that downloads half the market, loses the price cache or trips over a changed NSE file
should fail loudly instead of publishing a site full of stale or missing stocks.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime

import pandas as pd

from .config import DATA, DOCS, PRICES_FILE, load_config

DEFAULTS = {"min_rows": 1000, "fresh_share": 0.9, "max_age_days": 6, "max_row_drop_pct": 15}


def check(today: date | None = None) -> list[str]:
    cfg = {**DEFAULTS, **(load_config().get("health") or {})}
    today = today or date.today()
    bad: list[str] = []
    res_file = DOCS / "data" / "results.json"
    if not res_file.exists():
        return [f"{res_file} is missing"]
    res = json.loads(res_file.read_text(encoding="utf-8"))
    asof = datetime.strptime(res["asof"], "%Y-%m-%d").date()
    rows = res.get("rows") or []

    if (today - asof).days > cfg["max_age_days"]:
        bad.append(f"prices are as of {asof}, {(today - asof).days} days old")
    if len(rows) < cfg["min_rows"]:
        bad.append(f"only {len(rows)} stocks on the site (expected at least {cfg['min_rows']})")
    if rows:
        fresh = sum(1 for r in rows if r.get("d") == res["asof"]) / len(rows)
        if fresh < cfg["fresh_share"]:
            bad.append(f"only {fresh:.0%} of stocks have a bar for {asof} (expected {cfg['fresh_share']:.0%}+)")
        broken = [r["s"] for r in rows if not isinstance(r.get("c"), (int, float)) or r["c"] != r["c"] or r["c"] <= 0]
        if broken:
            bad.append(f"{len(broken)} stocks without a valid close, e.g. {', '.join(broken[:5])}")

    prev = DATA / "health.json"          # last published counts, to catch a sudden collapse
    if prev.exists():
        last = json.loads(prev.read_text())
        if last.get("rows") and len(rows) < last["rows"] * (1 - cfg["max_row_drop_pct"] / 100):
            bad.append(f"stock count fell from {last['rows']} to {len(rows)}")

    summ = DOCS / "data" / "backtest" / "summary.json"
    if summ.exists():
        for name, s in json.loads(summ.read_text(encoding="utf-8")).items():
            if isinstance(s, dict) and not s.get("trades"):
                bad.append(f"backtest '{name}' has no trades")

    if PRICES_FILE.exists():
        p = pd.read_parquet(PRICES_FILE, columns=["symbol", "date"])
        last_day = pd.to_datetime(p["date"]).max().date()
        if last_day != asof:
            bad.append(f"price cache ends {last_day} but the site says {asof}")
        dup = int(p.duplicated(["symbol", "date"]).sum())
        if dup:
            bad.append(f"{dup} duplicate (stock, day) bars in the price cache")
    return bad


def main() -> int:
    bad = check()
    if bad:
        print("HEALTH CHECK FAILED:\n  - " + "\n  - ".join(bad))
        return 1
    res = json.loads((DOCS / "data" / "results.json").read_text(encoding="utf-8"))
    (DATA / "health.json").write_text(json.dumps({"asof": res["asof"], "rows": len(res["rows"])}))
    print(f"health check ok: {len(res['rows'])} stocks as of {res['asof']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

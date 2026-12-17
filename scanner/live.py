"""Intraday prices for the website, delayed (Yahoo's free quotes run about 15–20 minutes behind NSE).

Runs every 30 minutes on market days (see .github/workflows/live.yml). It reads the list of stocks
from the published site, asks Yahoo for today's bar so far, and writes one small file, live.json:

    {"t": "2026-12-18 11:47", "day": "2026-12-18", "open": true,
     "q": {"SYM": [open, high, low, last, volume, change % vs the previous close], ...}}

The workflow pushes that file to the `live` branch; the site reads it from there. Nothing here
changes the daily scan: bases, stages and screens still come only from the official end-of-day data.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import urllib.request
from datetime import datetime, time as dtime
from pathlib import Path

from .config import HOLIDAYS_FILE, INDICES
from .data import _setup_yf, is_holiday, now_ist

log = logging.getLogger("scanner.live")

OPEN, CLOSE = dtime(9, 15), dtime(15, 30)


def market_open(now: datetime) -> bool:
    if now.weekday() >= 5 or is_holiday(now.date(), HOLIDAYS_FILE):
        return False
    return OPEN <= now.time() <= CLOSE


def tickers_from_site(site: str) -> dict[str, str]:
    """{yahoo ticker: our symbol} for every stock on the published site, plus the indices."""
    with urllib.request.urlopen(site.rstrip("/") + "/data/results.json", timeout=60) as r:
        res = json.loads(r.read().decode("utf-8"))
    out = {}
    for row in res["rows"]:
        s = row["s"]
        out[(s + ".BO") if row.get("ser") is None else (s + ".NS")] = s
    for tk in INDICES:
        out[tk] = tk
    return out


def quotes(tk_map: dict[str, str], batch: int = 250) -> tuple[str | None, dict]:
    yf = _setup_yf()
    q, days = {}, set()
    tks = list(tk_map)
    for i in range(0, len(tks), batch):
        part = tks[i:i + batch]
        try:
            raw = yf.download(part, period="5d", interval="1d", auto_adjust=False, actions=False, progress=False,
                              threads=True, group_by="ticker", timeout=30)
        except Exception as exc:  # one bad batch should not stop the rest
            log.warning("batch %d failed: %s", i // batch + 1, exc)
            continue
        for tk in part:
            try:
                sub = raw[tk].dropna(subset=["Close"])
            except Exception:
                continue
            if len(sub) < 1:
                continue
            last = sub.iloc[-1]
            prev = float(sub["Close"].iloc[-2]) if len(sub) >= 2 else None
            day = sub.index[-1]
            day = (day.tz_convert("Asia/Kolkata") if getattr(day, "tz", None) else day).strftime("%Y-%m-%d")
            c = float(last["Close"])
            q[tk_map[tk]] = [round(float(last["Open"]), 2), round(float(last["High"]), 2), round(float(last["Low"]), 2),
                             round(c, 2), int(last["Volume"] or 0), round((c / prev - 1) * 100, 2) if prev else None, day]
            days.add(day)
        log.info("quotes: %d/%d", min(i + batch, len(tks)), len(tks))
    return (max(days) if days else None), q


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="https://hitesh-bonam.github.io/master-charts-setup")
    ap.add_argument("--out", default="live.json")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    now = now_ist()
    tk_map = tickers_from_site(a.site)
    if a.limit:
        tk_map = dict(list(tk_map.items())[:a.limit])
    day, q = quotes(tk_map)
    # keep only today's bars: a stock with no trade yet today must not show yesterday's bar as today's
    q = {s: v[:6] for s, v in q.items() if v[6] == day}
    out = {"t": now.strftime("%Y-%m-%d %H:%M"), "day": day, "open": market_open(now), "n": len(q), "q": q}
    Path(a.out).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    log.info("wrote %s: %d quotes for %s, market %s", a.out, len(q), day, "open" if out["open"] else "closed")
    return 0 if q else 1


if __name__ == "__main__":
    sys.exit(main())

"""Intraday prices for the website, delayed (Yahoo's free quotes run about 15–20 minutes behind NSE).

Runs every 15 minutes on market days, started by scanner/clock.py (see .github/workflows/live.yml). It reads the list of stocks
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
import time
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


def trading(now: datetime, day: str | None) -> bool:
    """Open by the clock, and not a holiday nobody listed: half an hour after the opening bell the newest bar must
    be today's (Yahoo runs 15-20 minutes behind)."""
    return market_open(now) and (day == now.strftime("%Y-%m-%d") or now.time() < dtime(9, 45))


# Yahoo keeps today's price of these NSE series under a name of its own: ACCPL-SM.NS, EMBASSY-RR.NS
YAHOO_SERIES = {"SM": "-SM", "ST": "-SM", "RR": "-RR", "IV": "-IV"}


def yahoo_name(symbol: str, series: str | None) -> str:
    return symbol + (".BO" if series is None else YAHOO_SERIES.get(series, "") + ".NS")


def tickers_from_site(site: str) -> tuple[dict[str, str], dict[str, float], str]:
    """{yahoo ticker: our symbol} for every stock on the published site, plus the indices; the
    exchange's last close of each, and the day of those closes."""
    with urllib.request.urlopen(site.rstrip("/") + "/data/results.json", timeout=60) as r:
        res = json.loads(r.read().decode("utf-8"))
    out = {}
    for row in res["rows"]:
        s = row["s"]
        out[yahoo_name(s, row.get("ser"))] = s
    closes = {row["s"]: row["c"] for row in res["rows"] if row.get("c") and row.get("d", res["asof"]) == res["asof"]}
    for tk in INDICES:
        out[tk] = tk
    try:
        with urllib.request.urlopen(site.rstrip("/") + "/data/market.json", timeout=60) as r:
            mk = json.loads(r.read().decode("utf-8"))
        if mk.get("asof") == res["asof"]:
            closes.update({x["tk"]: x["c"] for x in mk["indices"] if x.get("c")})
    except Exception as exc:
        log.warning("index closes: %s", exc)
    return out, closes, res["asof"]


def change_pct(last: float, day: str, bars: list[tuple[str, float]], close: float | None, asof: str) -> float | None:
    """Today's change against the close of the session before.

    In the first hours Yahoo often leaves yesterday's bar out, so its "previous" close can be two days
    old. Our own official close is used whenever Yahoo has nothing newer. On the day of a split or bonus
    our close is still the unadjusted one: a move no price band allows, that Yahoo does not show."""
    before = [(d, c) for d, c in bars if d < day]
    theirs = round((last / before[-1][1] - 1) * 100, 2) if before else None
    if not close or asof >= day or (before and before[-1][0] > asof):
        return theirs
    ours = round((last / close - 1) * 100, 2)
    if abs(ours) > 21 and theirs is not None and abs(theirs) <= 21:
        return theirs
    return ours


def quotes(tk_map: dict[str, str], closes: dict[str, float], asof: str, batch: int = 250,
           waits: tuple = (60, 90, 120)) -> tuple[str | None, dict]:
    """Yahoo allows about 1,250 quotes in one go, then answers "too many requests, try after a while". So the
    indices go first, and when a batch comes back short we wait as asked, then ask only for what is missing."""
    yf = _setup_yf()
    q, days = {}, set()
    tks = sorted(tk_map, key=lambda t: t not in INDICES)
    waits, i = list(waits), 0
    while i < len(tks):
        part = tks[i:i + batch]
        i += batch
        try:
            raw = yf.download(part, period="5d", interval="1d", auto_adjust=False, actions=False, progress=False,
                              threads=True, group_by="ticker", timeout=30)
        except Exception as exc:  # one bad batch should not stop the rest
            log.warning("a batch failed: %s", exc)
            raw = {}
        for tk in part:
            try:
                sub = raw[tk].dropna(subset=["Close"])
            except Exception:
                continue
            if len(sub) < 1:
                continue
            last = sub.iloc[-1]
            ix = sub.index.tz_convert("Asia/Kolkata") if getattr(sub.index, "tz", None) else sub.index
            dd = list(ix.strftime("%Y-%m-%d"))
            day = dd[-1]
            c = float(last["Close"])
            q[tk_map[tk]] = [round(float(last["Open"]), 2), round(float(last["High"]), 2), round(float(last["Low"]), 2),
                             round(c, 2), int(last["Volume"] or 0), 
                             change_pct(c, day, list(zip(dd, sub["Close"].astype(float))), closes.get(tk_map[tk]), asof), day]
            days.add(day)
        short = [tk for tk in part if tk_map[tk] not in q]
        if len(short) > max(12, len(part) * 0.1) and waits:       # a few never have a price at Yahoo; this many is a refusal
            w = waits.pop(0)
            log.info("Yahoo refused %d of %d: waiting %d s", len(short), len(part), w)
            tks += short
            time.sleep(w)
        log.info("quotes: %d of %d", len(q), len(tk_map))
    return (max(days) if days else None), q


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="https://hitesh-bonam.github.io/master-charts-setup")
    ap.add_argument("--out", default="live.json")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args(argv)
    now = now_ist()
    tk_map, closes, asof = tickers_from_site(a.site)
    if a.limit:
        tk_map = dict(list(tk_map.items())[:a.limit])
    day, q = quotes(tk_map, closes, asof)
    # keep only today's bars: a stock with no trade yet today must not show yesterday's bar as today's
    q = {s: v[:6] for s, v in q.items() if v[6] == day}
    out = {"t": now.strftime("%Y-%m-%d %H:%M"), "day": day, "open": trading(now, day), "n": len(q), "q": q}
    Path(a.out).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    log.info("wrote %s: %d quotes for %s, market %s", a.out, len(q), day, "open" if out["open"] else "closed")
    return 0 if q else 1


if __name__ == "__main__":
    sys.exit(main())

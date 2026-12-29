"""Every company share traded on NSE and on BSE, straight from the exchanges' own daily files.

Used for the "NSE · all stocks" and "BSE · all stocks" lists on the Screens page. A share is a row whose ISIN
starts with INE (ETFs and mutual funds start INF, government bonds IN0 / IN1 …); on NSE it must also be in a
share series (EQ, BE, BZ, SM, ST), on BSE its name must read like a company (no bonds, debentures, funds).
The last few sessions are merged, so a stock that didn't trade today still appears with its last price.
"""
from __future__ import annotations

import io
import logging
import zipfile

import pandas as pd

from . import bse as bse_mod
from .data import BHAV_URL

log = logging.getLogger("scanner.exchange_lists")

NSE_SHARE_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}


def _day_before(close_before, open_, high):
    """The price today's move is measured from: the last close, or on the day of a demerger / unadjusted split
    (never traded within 21% of it, beyond any circuit limit) the opening price — as on the stock's own page."""
    cb, o, h = (pd.to_numeric(x, errors="coerce").astype(float) for x in (close_before, open_, high))
    return cb.where(~((cb > 5) & (h < cb * 0.79) & (o > 0)), o)


def nse_day(day) -> pd.DataFrame | None:
    """NSE's daily file, company shares only: isin, symbol, name, close, prev, value (₹ cr). None if unreachable."""
    import requests
    day = pd.Timestamp(day)
    try:
        r = requests.get(BHAV_URL.format(ymd=day.strftime("%Y%m%d")), headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"}, timeout=30)
        if r.status_code == 404:
            return pd.DataFrame()
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        raw = pd.read_csv(z.open(z.namelist()[0]))
    except Exception as exc:
        log.info("NSE file %s: %s", day.date(), exc)
        return None
    raw = raw[raw["SctySrs"].isin(NSE_SHARE_SERIES) & raw["ISIN"].astype(str).str.startswith("INE")
              & ~raw["TckrSymb"].astype(str).str.contains(r"-RE\d*$")]          # rights entitlements are not shares
    return pd.DataFrame({"date": day.normalize(), "isin": raw["ISIN"].astype(str), "symbol": raw["TckrSymb"].astype(str),
                         "name": raw["FinInstrmNm"].astype(str), "close": raw["ClsPric"].astype(float),
                         "prev": _day_before(raw["PrvsClsgPric"], raw["OpnPric"], raw["HghPric"]), "value": raw["TtlTrfVal"].astype(float) / 1e7,
                         "series": raw["SctySrs"].astype(str)})


def bse_day(day) -> pd.DataFrame | None:
    b = bse_mod.bhavcopy(day)
    if b is None:
        return None
    if b.empty:
        return b
    b = b[b["isin"].astype(str).str.startswith("INE")]
    b = b[[bse_mod.is_share(c, n, i) for c, n, i in zip(b["code"], b["name"], b["isin"])]]      # no bonds, rights or block deals
    b = b.assign(prev=_day_before(b["prev"], b["open"], b["high"]))
    return b[["date", "isin", "code", "name", "close", "prev", "value"]]


def same_move_as_pages(rows: list, close: pd.DataFrame, asof: str) -> None:
    """A stock that has its own page shows the page's 1-day % here too (on a split day the exchange file's
    previous close is unadjusted, and the opening price is only a guess). Changes the rows in place."""
    if len(close) < 2:
        return
    last, prev = close.iloc[-1], close.iloc[-2]
    for r in rows:
        if r[0] in close.columns and r[8] == asof:
            c, pv = last[r[0]], prev[r[0]]
            if c == c and pv == pv and pv > 0 and abs(c - r[3]) < 0.02:
                r[4] = round((c / pv - 1) * 100, 2)


def build(days, names: dict, meta: dict, shares, bse_only_syms: dict | None = None) -> dict | None:
    """{rows: [[symbol, name, exchanges (1 NSE, 2 BSE, 3 both), close, 1-day %, value ₹ cr, mcap ₹ cr, sector,
    last trade day, bse code]], counts} from the last `days` sessions; None when an exchange can't be read."""
    days = [pd.Timestamp(d) for d in days]
    nse_parts, bse_parts = [], []
    for d in days:
        n = nse_day(d)
        b = bse_day(d)
        if n is None or b is None:
            return None
        if len(n):
            nse_parts.append(n)
        if len(b):
            bse_parts.append(b)
    if not nse_parts or not bse_parts:
        return None
    # a split gives the share a new ISIN: keep one row per share, its latest
    nse = pd.concat(nse_parts).sort_values("date").drop_duplicates("isin", keep="last").drop_duplicates("symbol", keep="last").set_index("isin")
    bse = pd.concat(bse_parts).sort_values("date").drop_duplicates("isin", keep="last").drop_duplicates("code", keep="last").set_index("isin")
    code_sym = (bse_only_syms or {})
    taken = set(nse["symbol"]) | set(code_sym.values())        # a BSE short name another company has on NSE: show the code
    rows = []
    for isin in sorted(set(nse.index) | set(bse.index)):
        on_n, on_b = isin in nse.index, isin in bse.index
        src = nse.loc[isin] if on_n else bse.loc[isin]
        code = str(bse.loc[isin, "code"]) if on_b else None
        tick = "" if on_n else str(src["name"]).strip()
        sym = src["symbol"] if on_n else code_sym.get(code) or (tick if tick and tick not in taken else code)
        nm = names.get(sym) or (src["name"] if on_n else str(bse.loc[isin, "name"]).title())
        c, pv = float(src["close"]), float(src["prev"] or 0)
        val = (float(nse.loc[isin, "value"]) if on_n else 0) + (float(bse.loc[isin, "value"]) if on_b else 0)
        sh = shares.get(sym) if shares is not None and sym in shares.index else None
        m = meta.get(sym) or {}
        rows.append([sym, nm, (1 if on_n else 0) + (2 if on_b else 0), round(c, 2), round((c / pv - 1) * 100, 2) if pv else None,
                     round(val, 2), round(float(sh) * c / 1e7, 1) if sh and sh == sh else None, m.get("sector"),
                     pd.Timestamp(src["date"]).strftime("%Y-%m-%d"), code])
    counts = {"nse": int(sum(1 for r in rows if r[2] & 1)), "bse": int(sum(1 for r in rows if r[2] & 2)),
              "both": int(sum(1 for r in rows if r[2] == 3)), "days": [d.strftime("%Y-%m-%d") for d in days]}
    log.info("exchange lists: NSE %d shares, BSE %d shares, %d on both (last %d sessions)",
             counts["nse"], counts["bse"], counts["both"], len(days))
    return {"rows": rows, "counts": counts}

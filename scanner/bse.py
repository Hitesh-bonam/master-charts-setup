"""BSE's daily files (free, public): traded value for every stock, and prices for the years before a
stock listed on NSE.

BananaPatterns measures liquidity as "the MEDIAN day's traded value over the stock's own last 20 trading
days, NSE and BSE added together", and charts a stock on BSE while it is not on NSE. NSE alone misses
both, so a liquid stock can look thin (TANLA in 2020) and a recent NSE listing has no history before it
moved over (KPL, SHILCTECH).

The cache (data/bse.parquet) keeps, per day and NSE symbol (matched on ISIN):
  value  BSE traded value, ₹ crore
  open/high/low/close/volume/prev  BSE prices as traded (used only before the stock's first NSE bar)

Three file formats: EQddmmyy_CSV.ZIP (to 2016, no ISIN — matched on BSE's scrip code), EQ_ISINCODE_ddmmyy.zip
(2017 to Jul 2024) and BhavCopy_BSE_CM_0_0_0_YYYYMMDD_F_0000.CSV (since Jul 2024).
"""
from __future__ import annotations

import io
import json
import logging
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from .config import DATA

log = logging.getLogger("scanner.bse")

BSE_FILE = DATA / "bse.parquet"
BSE_DAYS = DATA / "bse_days.json"          # days already fetched (traded or not)
CODES_FILE = DATA / "bse_codes.json"       # BSE scrip code -> ISIN (for the pre-2017 files)
CODE_SYM_FILE = DATA / "bse_code_symbols.json"   # BSE scrip code -> our NSE symbol
BASE = "https://www.bseindia.com/download/BhavCopy/Equity/"
HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bseindia.com/", "Accept": "*/*"}
COLS = ["date", "isin", "code", "name", "open", "high", "low", "close", "prev", "volume", "value"]
NEW_FROM = pd.Timestamp("2024-07-08")
ISIN_FROM = pd.Timestamp("2017-01-01")
REREAD = ("2022-02-07", "2022-07-15", "2022-07-22")      # BSE's file with ISINs is damaged: marked fetched without prices
EQ_GROUPS = {"A", "B", "T", "X", "XT", "Z", "ZP", "M", "MT", "MS", "P", "R", "W", "IF", "IT", "XD"}


def _get(url: str) -> bytes | None:
    """File bytes; b"" when BSE has no file for the day; None when BSE can't be reached."""
    import requests

    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEAD, timeout=30)
            if r.status_code == 404:
                return b""
            r.raise_for_status()
            c = r.content
            if c[:2] == b"PK" or url.upper().endswith(".CSV") and c[:5] != b"<!DOC" and b"<html" not in c[:300].lower():
                return c
            return b""                                   # BSE answers a missing day with an HTML page
        except Exception as e:
            log.info("BSE %s: %s", url.rsplit("/", 1)[1], e)
            time.sleep(2 * (attempt + 1))
    return None


def _csv(content: bytes) -> pd.DataFrame:
    if content[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(content))
        return pd.read_csv(z.open(z.namelist()[0]))
    return pd.read_csv(io.BytesIO(content))


def bhavcopy(day) -> pd.DataFrame | None:
    """BSE equity prices for one day (COLS); empty when there's no file; None when unreachable."""
    day = pd.Timestamp(day).normalize()
    plain = f"EQ{day:%d%m%y}_CSV.ZIP"
    if day >= NEW_FROM:
        files = [f"BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV"]
    elif day >= ISIN_FROM:
        files = [f"EQ_ISINCODE_{day:%d%m%y}.zip", plain]      # the plain file (no ISINs) when the first is damaged (REREAD)
    else:
        files = [plain]
    raw = None
    for name in files:
        c = _get(BASE + name)
        if c is None:
            return None
        if not c:
            return pd.DataFrame(columns=COLS)
        try:
            raw = _csv(c)
            break
        except Exception as e:
            log.info("BSE %s: %s unreadable (%s)", day.date(), name, str(e).strip())
    if raw is None:
        return pd.DataFrame(columns=COLS)
    raw.columns = [str(x).strip() for x in raw.columns]
    num = lambda s: pd.to_numeric(s, errors="coerce").astype("float64")
    if "TckrSymb" in raw:                                # 2024-07 onwards
        raw = raw[raw["FinInstrmTp"].astype(str).str.strip().eq("STK")]
        out = pd.DataFrame({"isin": raw["ISIN"].astype(str).str.strip(), "code": raw["FinInstrmId"].astype(str).str.strip(),
                            "name": raw["TckrSymb"].astype(str).str.strip(),
                            "open": num(raw["OpnPric"]), "high": num(raw["HghPric"]), "low": num(raw["LwPric"]),
                            "close": num(raw["ClsPric"]), "prev": num(raw["PrvsClsgPric"]),
                            "volume": num(raw["TtlTradgVol"]), "value": num(raw["TtlTrfVal"]) / 1e7})
    else:
        raw = raw[raw["SC_TYPE"].astype(str).str.strip().eq("Q")]       # Q = equity
        out = pd.DataFrame({"isin": raw["ISIN_CODE"].astype(str).str.strip() if "ISIN_CODE" in raw else "",
                            "code": raw["SC_CODE"].astype(str).str.strip(),
                            "name": raw["SC_NAME"].astype(str).str.strip(),
                            "open": num(raw["OPEN"]), "high": num(raw["HIGH"]), "low": num(raw["LOW"]),
                            "close": num(raw["CLOSE"]), "prev": num(raw["PREVCLOSE"]),
                            "volume": num(raw["NO_OF_SHRS"]), "value": num(raw["NET_TURNOV"]) / 1e7})
    out.insert(0, "date", day)
    return out[COLS].reset_index(drop=True)


def _symbol_map(symbols: pd.DataFrame) -> dict:
    return {str(i).strip(): s for s, i in zip(symbols["symbol"], symbols["isin"]) if isinstance(i, str) and i.strip()}


def update(symbols: pd.DataFrame, start: str, end=None, workers: int = 6) -> pd.DataFrame | None:
    """Fetch BSE days not fetched yet (weekdays from `start`; every day once inside the last 60) and
    return the cache. Keeps only stocks in our universe (matched on ISIN; pre-2017 on scrip code)."""
    end = pd.Timestamp(end or pd.Timestamp.today()).normalize()
    if BSE_FILE.exists() and not CODE_SYM_FILE.exists():
        # cache built before rows were matched on scrip code (old-ISIN history was dropped): rebuild once
        log.info("BSE cache predates scrip-code matching — fetching it again once")
        BSE_FILE.unlink(); BSE_DAYS.unlink(missing_ok=True)
    done = set(json.loads(BSE_DAYS.read_text())) if BSE_DAYS.exists() else set()
    from .data import _special_state                # weekend sessions (Muhurat, Budget day) traded on BSE too
    special = set(_special_state()["dates"])
    cache = pd.read_parquet(BSE_FILE) if BSE_FILE.exists() else pd.DataFrame(columns=["date", "symbol", "open", "high", "low", "close", "prev", "volume", "value"])
    # self-repair: a recent weekday marked done but with no BSE prices saved was fetched before BSE
    # published it (an early run) — fetch it again
    have = set(pd.to_datetime(cache["date"]).dt.strftime("%Y-%m-%d")) if len(cache) else set()
    for d in pd.date_range(end - pd.Timedelta(days=7), end):
        k = d.strftime("%Y-%m-%d")
        if d.weekday() < 5 and k in done and k not in have:
            done.discard(k)
            log.info("BSE %s was marked fetched but has no prices — fetching it again", k)
    done -= {k for k in REREAD if k not in have}
    days = [d for d in pd.date_range(start, end) if (d.weekday() < 5 or d >= end - pd.Timedelta(days=60)
            or d.strftime("%Y-%m-%d") in special) and d.strftime("%Y-%m-%d") not in done]
    if not days:
        return cache
    log.info("BSE daily files: %d days to fetch", len(days))
    isin2sym = _symbol_map(symbols)
    codes = json.loads(CODES_FILE.read_text()) if CODES_FILE.exists() else {}
    frames, unreachable, raw_days = [], 0, []
    nse_isins = set(isin2sym)
    # a split changes a stock's ISIN, never its BSE scrip code: learn code -> symbol from the newest
    # files (processed first) and use it for older rows under an old ISIN (RAJRATAN, EBIX)
    code2sym = json.loads(CODE_SYM_FILE.read_text()) if CODE_SYM_FILE.exists() else {}
    days.sort(reverse=True)                    # newest first: the ISIN files teach the codes for older ones
    for i in range(0, len(days), 120):
        chunk = days[i:i + 120]
        with ThreadPoolExecutor(workers) as ex:
            got = list(ex.map(bhavcopy, chunk))
        for d, b in zip(chunk, got):
            if b is None:
                unreachable += 1
                continue
            if b.empty:
                # no file: a holiday, or a day BSE has not published yet. Only an old day counts as done;
                # a recent one is tried again next run (a run before BSE published once lost two days)
                if (end - d).days > 7:
                    done.add(d.strftime("%Y-%m-%d"))
                continue
            done.add(d.strftime("%Y-%m-%d"))
            has = b["isin"].str.startswith("IN")
            for c_, i_ in zip(b.loc[has, "code"], b.loc[has, "isin"]):
                codes[c_] = i_
            b.loc[~has, "isin"] = b.loc[~has, "code"].map(codes)
            if len(days) <= 60 and d >= end - pd.Timedelta(days=60):      # (old days say nothing about today's turnover)
                raw_days.append(b.copy())
            b["symbol"] = b["isin"].map(isin2sym)
            known = b["symbol"].notna()
            for c_, s_ in zip(b.loc[known, "code"], b.loc[known, "symbol"]):
                code2sym.setdefault(c_, s_)
            b.loc[~known, "symbol"] = b.loc[~known, "code"].map(code2sym)
            b = b.dropna(subset=["symbol"])
            frames.append(b.drop(columns=["isin", "code", "name"]))
        log.info("BSE: %d/%d days", min(i + 120, len(days)), len(days))
    if unreachable:
        log.warning("BSE: %d days unreachable — will retry next run", unreachable)
    if frames:
        new = pd.concat(frames, ignore_index=True)
        cache = pd.concat([cache, new], ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")
        cache["date"] = pd.to_datetime(cache["date"])
        cache["symbol"] = cache["symbol"].astype("string")
        cache = cache.sort_values(["symbol", "date"]).reset_index(drop=True)
        DATA.mkdir(parents=True, exist_ok=True)
        cache.to_parquet(BSE_FILE, index=False, compression="zstd")
    CODES_FILE.write_text(json.dumps(codes), encoding="utf-8")
    CODE_SYM_FILE.write_text(json.dumps(code2sym), encoding="utf-8")
    BSE_DAYS.write_text(json.dumps(sorted(done)), encoding="utf-8")
    try:
        from .data import DELISTED_FILE
        gone = set(pd.read_parquet(DELISTED_FILE, columns=["symbol"])["symbol"]) if DELISTED_FILE.exists() else set()
        update_only(raw_days, nse_isins, set(symbols["symbol"].astype(str)), gone)
        backfill_new_only()
    except Exception as e:
        log.warning("BSE-only stocks not updated this run: %s", e)
    return cache


def carry_over(symbols: pd.DataFrame) -> list[str]:
    """A BSE-only stock that has just listed on NSE: hand its BSE history to the cache that is joined to NSE.

    Its bars were kept in the BSE-only file, and the daily update only adds BSE days from the listing on, so the
    stock would start again as one a few days old and leave every screen (TANFACIND, on NSE since 16 Dec 2026).
    Returns the NSE symbols that got their history back."""
    if not (ONLY_META.exists() and ONLY_FILE.exists() and CODE_SYM_FILE.exists()):
        return []
    meta = json.loads(ONLY_META.read_text(encoding="utf-8"))
    code2sym, on_nse = json.loads(CODE_SYM_FILE.read_text()), set(symbols["symbol"].astype(str))
    moved = {c: code2sym[c] for c in meta.get("symbols", {}) if code2sym.get(c) in on_nse}
    if not moved:
        return []
    only = pd.read_parquet(ONLY_FILE)
    mine = only[only["code"].isin(set(moved))]
    cols = ["date", "symbol", "open", "high", "low", "close", "prev", "volume", "value"]
    old = mine.assign(symbol=mine["code"].map(moved))[cols]
    cache = pd.read_parquet(BSE_FILE) if BSE_FILE.exists() else None
    allr = pd.concat([x for x in (cache, old) if x is not None and len(x)], ignore_index=True)
    allr["date"] = pd.to_datetime(allr["date"])
    allr["symbol"] = allr["symbol"].astype("string")
    allr = allr.drop_duplicates(["symbol", "date"], keep="first").sort_values(["symbol", "date"]).reset_index(drop=True)
    allr.to_parquet(BSE_FILE, index=False, compression="zstd")            # saved there first, only then dropped here
    only[~only["code"].isin(set(moved))].to_parquet(ONLY_FILE, index=False, compression="zstd")
    for k in ("symbols", "names"):
        meta[k] = {c: v for c, v in meta.get(k, {}).items() if c not in moved}
    meta["backfill"] = [c for c in meta.get("backfill") or [] if c not in moved]
    ONLY_META.write_text(json.dumps(meta), encoding="utf-8")
    log.info("now on NSE, BSE history carried over: %s", ", ".join(sorted(moved.values())))
    return sorted(moved.values())


def value_panel(cache: pd.DataFrame | None, dates, symbols) -> pd.DataFrame | None:
    """BSE traded value (₹ cr) as a dates x symbols frame (0 where BSE didn't trade it)."""
    if cache is None or cache.empty:
        return None
    v = cache.pivot_table(index="date", columns="symbol", values="value", aggfunc="sum")
    return v.reindex(index=pd.DatetimeIndex(dates), columns=list(symbols)).astype("float64")


def pre_nse_bars(cache: pd.DataFrame, prices: pd.DataFrame, min_days: int = 20, splits: dict | None = None) -> pd.DataFrame:
    """BSE bars for the days before each stock's first NSE bar, scaled to the NSE history.

    Splits/bonuses inside the BSE stretch show as BSE's previous close disagreeing with the day
    before's close; earlier bars are scaled by that ratio. The stretch is then joined to NSE on the
    stock's first NSE day (both exchanges' closes that day, or BSE's last close before it)."""
    if cache is None or cache.empty:
        return pd.DataFrame(columns=["date", "symbol", "open", "high", "low", "close", "volume"])
    first = prices[~prices["symbol"].str.startswith("^")].groupby("symbol")["date"].min()
    nse_close = prices.set_index(["symbol", "date"])["close"]
    out = []
    for sym, g in cache.groupby("symbol"):
        if sym not in first.index:
            continue
        f = first[sym]
        g = g[(g["date"] <= f) & (g["close"] > 0)].sort_values("date")
        pre = g[g["date"] < f]
        if len(pre) < min_days:
            continue
        adj = _adj_factors(g["date"].values, g["close"].to_numpy(float), g["prev"].to_numpy(float),
                           (splits or {}).get(sym), upto=f)
        c = g["close"].to_numpy(float)
        g = g.assign(close=c * adj, open=g["open"] * adj, high=g["high"] * adj, low=g["low"] * adj,
                     volume=g["volume"] / adj)
        # join to NSE on the first NSE day
        same = g[g["date"] == f]
        nse_f = nse_close.get((sym, f))
        if nse_f is None or not np.isfinite(nse_f):
            continue
        k = nse_f / float(same["close"].iloc[0]) if len(same) else nse_f / float(g["close"].iloc[-1])
        if not np.isfinite(k) or k <= 0:
            continue
        if abs(k - 1) < 0.004:
            k = 1.0
        p = g[g["date"] < f].copy()
        for col in ("open", "high", "low", "close"):
            p[col] = (p[col] * k).round(4)
        p["volume"] = (p["volume"] / k).round()
        out.append(p[["date", "symbol", "open", "high", "low", "close", "volume"]])
    if not out:
        return pd.DataFrame(columns=["date", "symbol", "open", "high", "low", "close", "volume"])
    res = pd.concat(out, ignore_index=True)
    res["symbol"] = res["symbol"].astype(str)
    return res


HOLE_DAYS = 25           # an NSE history with no bar for longer than this has a hole ...
HOLE_MIN_BARS = 10       # ... filled when BSE traded at least this many days in it


def nse_holes(prices: pd.DataFrame, cache: pd.DataFrame) -> dict:
    """{symbol: [(last NSE day before, first NSE day after), ...]} for stocks that left NSE for a while but
    kept trading on BSE (Kovai, Force Motors, Kennametal: off NSE from 26 Oct 2023 until they listed again).
    Lone NSE bars between two holes (a special session) don't end a hole."""
    p = prices.loc[~prices["symbol"].astype(str).str.startswith("^"), ["symbol", "date"]].sort_values(["symbol", "date"])
    gap = p.groupby("symbol", observed=True)["date"].diff().dt.days
    names = set(p.loc[gap > HOLE_DAYS, "symbol"].astype(str))
    if not names:
        return {}
    days = {str(s): g["date"].to_numpy() for s, g in p[p["symbol"].astype(str).isin(names)].groupby("symbol", observed=True)}
    traded = cache[cache["symbol"].astype(str).isin(names) & (cache["volume"] > 0)]
    out = {}
    for sym, g in traded.groupby("symbol", observed=True):
        d, b = pd.DatetimeIndex(days[str(sym)]), np.sort(g["date"].to_numpy())
        cut = np.nonzero(np.diff(d).astype("timedelta64[D]").astype(int) > HOLE_DAYS)[0]
        holes = []
        for i in cut:
            if holes and i - holes[-1][1] < 5:              # fewer than 5 NSE bars since the last hole: one hole
                holes[-1][1] = i + 1
            else:
                holes.append([i, i + 1])
        ok = [(d[a], d[z]) for a, z in holes if ((b > d[a].to_datetime64()) & (b < d[z].to_datetime64())).sum() >= HOLE_MIN_BARS]
        if ok:
            out[str(sym)] = ok
    return out


def fill_holes(prices: pd.DataFrame, cache: pd.DataFrame, holes: dict, splits: dict | None = None) -> pd.DataFrame:
    """The prices with BSE's bars in those holes, joined to NSE on the first day back. A split inside the hole
    is applied to everything before it, so both sides are on one scale."""
    if not holes:
        return prices
    names = prices["symbol"].astype(str)
    keep, parts = prices[~names.isin(holes)], []
    mine = prices[names.isin(holes)].assign(symbol=lambda x: x["symbol"].astype(str))
    ohlc = ["open", "high", "low", "close"]
    bse = {str(s): g.sort_values("date") for s, g in cache[cache["symbol"].astype(str).isin(holes)].groupby("symbol", observed=True)}
    for sym, g in mine.groupby("symbol"):
        g = g.sort_values("date").astype({"volume": "float64"})
        for a, z in sorted(holes[sym], reverse=True):       # newest first: older bars take every later scale
            b = bse[sym]
            b = b[(b["date"] >= a - pd.Timedelta(days=10)) & (b["date"] <= z) & (b["close"] > 0)]
            adj = _adj_factors(b["date"].values, b["close"].to_numpy(float), b["prev"].to_numpy(float), (splits or {}).get(sym), upto=z)
            b = b.assign(volume=b["volume"] / adj, **{k: b[k] * adj for k in ohlc})
            inside = b[(b["date"] > a) & (b["date"] < z) & (b["volume"] > 0)]
            if inside.empty:
                continue
            same = b[b["date"] == z]
            back = float(g.loc[g["date"] == z, "close"].iloc[0])
            k = back / float((same if len(same) else inside)["close"].iloc[-1])
            if not np.isfinite(k) or k <= 0:
                continue
            k = 1.0 if abs(k - 1) < 0.03 else k            # the two exchanges' closes differ a little
            inside = inside.assign(volume=(inside["volume"] / k).round(), **{c: (inside[c] * k).round(4) for c in ohlc})
            old, new = g[g["date"] <= a], g[g["date"] >= z]
            before = b[b["date"] <= a]
            if len(before) and len(old):
                r = float(before["close"].iloc[-1]) * k / float(old["close"].iloc[-1])
                if np.isfinite(r) and r > 0 and abs(r - 1) > 0.03:
                    old = old.assign(volume=(old["volume"] / r).round(), **{c: old[c] * r for c in ohlc})
            g = pd.concat([old, inside.assign(symbol=sym)[["date", "symbol", *ohlc, "volume"]], new], ignore_index=True)
        parts.append(g)
    filled = pd.concat(parts, ignore_index=True)
    filled["symbol"] = filled["symbol"].astype(prices["symbol"].dtype)
    return pd.concat([keep, filled], ignore_index=True)


def attach(stocks: pd.DataFrame, cal, cfg: dict, asof=None):
    """BSE for the pipeline: (stocks + BSE bars before each NSE listing, BSE cache or None, first NSE day)."""
    # dates can arrive as numbers when a day falls back to Yahoo: make them real dates first
    nse_first = pd.to_datetime(stocks.groupby("symbol")["date"].min(), errors="coerce")
    if not cfg["data"].get("bse", True) or not BSE_FILE.exists():
        return stocks, None, nse_first
    cache = pd.read_parquet(BSE_FILE)
    cache = cache[cache["symbol"].isin(set(nse_first.index))]
    if asof is not None:
        cache = cache[cache["date"] <= pd.Timestamp(asof)]
    if cfg["data"].get("bse_history", True):
        first = nse_first
        stretch = cache.groupby("symbol")["date"].min()
        need = [s_ for s_ in stretch.index if s_ in first.index and stretch[s_] < first[s_] - pd.Timedelta(days=28)]
        holes = nse_holes(stocks, cache)
        need = sorted(set(need) | set(holes))
        try:
            splits = yahoo_splits({s_: f"{s_}.BO" for s_ in need}) if cfg["data"].get("bse_splits_yahoo", True) else {}
        except Exception as e:
            log.warning("Yahoo split lists unavailable: %s", e)
            splits = {}
        if holes:
            before = len(stocks)
            real = set(pd.DatetimeIndex(cal))
            stocks = fill_holes(stocks, cache[cache["date"].isin(real)], holes, splits)
            log.info("BSE prices for the years off NSE: %d bars for %d stocks", len(stocks) - before, len(holes))
        pre = pre_nse_bars(cache, stocks, splits=splits)
        pre = pre[pre["date"].isin(set(cal))]
        if len(pre):
            log.info("BSE history before the NSE listing: %d bars for %d stocks", len(pre), pre["symbol"].nunique())
            stocks = pd.concat([stocks, pre], ignore_index=True)
    return stocks, cache, nse_first


# ---------------------------------------------------------------------------
# BSE-only stocks (BananaPatterns scans them too: A-1, Yash Highvoltage, Concord Control ...)
# ---------------------------------------------------------------------------
ONLY_FILE = DATA / "bse_only.parquet"
ONLY_META = DATA / "bse_only.json"
ONLY_MIN_MED = 0.5        # keep a BSE-only stock once its 20-day median turnover reaches this (₹ cr)


def _only_symbols(meta: dict) -> dict:
    return meta.get("symbols", {})


def scan_only(nse_isins: set, nse_symbols: set, start: str, end=None, workers: int = 6) -> None:
    """One-time scan of every BSE file: keep the full history of BSE-only stocks that were ever liquid."""
    import tempfile
    end = pd.Timestamp(end or pd.Timestamp.today()).normalize()
    from .data import _special_state
    special = set(_special_state()["dates"])
    days = [d for d in pd.date_range(start, end) if d.weekday() < 5 or d >= end - pd.Timedelta(days=60)
            or d.strftime("%Y-%m-%d") in special]
    tmp = tempfile.mkdtemp(prefix="bse-only-")
    codes = json.loads(CODES_FILE.read_text()) if CODES_FILE.exists() else {}
    names: dict = {}
    vals, parts = [], []
    for i in range(0, len(days), 120):
        chunk = days[i:i + 120]
        with ThreadPoolExecutor(workers) as ex:
            got = list(ex.map(bhavcopy, chunk))
        rows = []
        for d, b in zip(chunk, got):
            if b is None or b.empty:
                continue
            has = b["isin"].str.startswith("IN")
            for c_, i_ in zip(b.loc[has, "code"], b.loc[has, "isin"]):
                codes[c_] = i_
            b.loc[~has, "isin"] = b.loc[~has, "code"].map(codes)
            b = b[~b["isin"].isin(nse_isins)]
            for c_, n_ in zip(b["code"], b["name"]):
                if d >= NEW_FROM or c_ not in names:
                    names[c_] = n_
            rows.append(b)
        if rows:
            r = pd.concat(rows, ignore_index=True)
            vals.append(r[["date", "code", "value"]])
            f = f"{tmp}/p{i}.parquet"
            r.to_parquet(f, index=False)
            parts.append(f)
        log.info("BSE-only scan: %d/%d days", min(i + 120, len(days)), len(days))
    v = pd.concat(vals, ignore_index=True).sort_values("date")
    med = v.groupby("code")["value"].transform(lambda x: x.rolling(20, min_periods=10).median())
    keep = set(v.loc[med >= ONLY_MIN_MED, "code"])
    linked = nse_linked_codes(nse_isins, end)
    keep = {c_ for c_ in keep if c_ not in linked and is_share(c_, names.get(c_, ""), codes.get(c_))}
    log.info("BSE-only stocks ever liquid: %d", len(keep))
    sym = {}
    for c_ in sorted(keep):
        n = "".join(ch for ch in str(names.get(c_, c_)).upper() if ch.isalnum() or ch in "&-")[:20] or c_
        if n in nse_symbols:
            continue                                  # an NSE company under an old ISIN
        if n in sym.values():
            n = f"{n}.B"
        sym[c_] = n
    keep = set(sym)
    data = pd.concat([pd.read_parquet(f) for f in parts], ignore_index=True)
    data = data[data["code"].isin(keep)].copy()
    data["symbol"] = data["code"].map(sym)
    data = data.drop(columns=["name"]).drop_duplicates(["symbol", "date"]).sort_values(["symbol", "date"])
    data.to_parquet(ONLY_FILE, index=False, compression="zstd")
    ONLY_META.write_text(json.dumps({"symbols": sym, "names": {c_: names.get(c_) for c_ in keep},
                                     "scanned_to": end.strftime("%Y-%m-%d"), "watch": {}}), encoding="utf-8")
    CODES_FILE.write_text(json.dumps(codes), encoding="utf-8")


NEW_LISTINGS = (544870, 589999)      # BSE codes of companies listed since mid-August 2026


def update_only(days_frames: list, nse_isins: set, nse_symbols: set, gone_symbols: set = frozenset()) -> None:
    """Daily: add the new days' bars of kept BSE-only stocks, and start keeping any other BSE-only stock
    whose 20-day median turnover reaches ₹1 cr (its earlier history comes from Yahoo's BSE quote).

    A newly listed company joins on its first day, whatever it trades (BSE numbers its listings in order). It leaves
    again after 11 months if it never became liquid, before it would have a year of prices and count in the RS ranking."""
    if not ONLY_META.exists() or not days_frames:
        return
    meta = json.loads(ONLY_META.read_text(encoding="utf-8"))
    sym, watch = meta["symbols"], meta.setdefault("watch", {})
    new = meta.setdefault("new", {})                    # {code: first day seen} of the new listings not yet liquid
    new_rows = []
    for b in sorted(days_frames, key=lambda x: x["date"].iloc[0]):
        b = b[~b["isin"].isin(nse_isins)]
        kept = b[b["code"].isin(sym)]
        if len(kept):
            new_rows.append(kept.assign(symbol=kept["code"].map(sym)))
        for c_, v_, n_, i_ in zip(b["code"], b["value"], b["name"], b["isin"]):
            if (c_ in sym and c_ not in new) or not is_share(c_, n_, i_):
                continue
            w = (watch.get(c_) or [])[-19:] + [float(v_)]
            watch[c_] = w
            liquid = len(w) >= 10 and float(np.median(w)) >= 1.0
            if c_ in new:
                if liquid:
                    del new[c_]                       # stays for good, like any other liquid stock
                continue
            fresh = len(str(c_)) == 6 and NEW_LISTINGS[0] <= int(c_) <= NEW_LISTINGS[1]
            if liquid or (fresh and c_ not in meta.setdefault("left", [])):
                n = "".join(ch for ch in str(n_).upper() if ch.isalnum() or ch in "&-")[:20] or c_
                if n in nse_symbols:
                    continue                          # an NSE company under an old ISIN
                if n in sym.values() or (fresh and n in gone_symbols):      # a new company using a dead NSE company's symbol
                    n = f"{n}.B"
                sym[c_] = n
                meta.setdefault("names", {})[c_] = n_
                meta.setdefault("backfill", []).append(c_)
                new_rows.append(b[b["code"] == c_].assign(symbol=n))
                if not liquid:
                    new[c_] = f"{pd.Timestamp(b['date'].iloc[0]):%Y-%m-%d}"
                log.info("BSE-only stock %s (%s) %s — added", n, c_, "is now liquid enough" if liquid else "is a new listing")
    day = max(pd.Timestamp(x["date"].iloc[0]) for x in days_frames)
    for c_ in [k for k, d in new.items() if (day - pd.Timestamp(d)).days > 330]:
        del new[c_], sym[c_]
        meta.setdefault("left", []).append(c_)
    if new_rows:
        add = pd.concat(new_rows, ignore_index=True).drop(columns=["name"])
        old = pd.read_parquet(ONLY_FILE) if ONLY_FILE.exists() else None
        allr = pd.concat([old, add], ignore_index=True) if old is not None else add
        allr = allr.drop_duplicates(["symbol", "date"], keep="last").sort_values(["symbol", "date"])
        allr.to_parquet(ONLY_FILE, index=False, compression="zstd")
    meta["watch"] = {k: v for k, v in watch.items() if v and max(v) > 0.05}
    ONLY_META.write_text(json.dumps(meta), encoding="utf-8")


def fill_only_days(nse_isins: set, workers: int = 6) -> int:
    """Sessions the main BSE cache has and the BSE-only stocks lack: weekend sessions the one-time scan skipped
    (1 Feb 2025, 1 Feb 2026 ...) and days whose file could not be read then. Returns the number of days filled."""
    if not (ONLY_META.exists() and ONLY_FILE.exists() and BSE_FILE.exists()):
        return 0
    have = set(pd.read_parquet(ONLY_FILE, columns=["date"])["date"].unique())
    days = [pd.Timestamp(d) for d in sorted(set(pd.read_parquet(BSE_FILE, columns=["date"])["date"].unique()) - have)
            if min(have) < d < max(have)]
    if not days:
        return 0
    sym = json.loads(ONLY_META.read_text(encoding="utf-8"))["symbols"]
    codes = json.loads(CODES_FILE.read_text()) if CODES_FILE.exists() else {}
    with ThreadPoolExecutor(workers) as ex:
        got = [b for b in ex.map(bhavcopy, days) if b is not None and len(b)]
    rows = []
    for b in got:
        b = b[b["code"].isin(sym)].copy()
        b["isin"] = b["isin"].where(b["isin"].str.startswith("IN"), b["code"].map(codes))
        b = b[~b["isin"].isin(nse_isins)]
        rows.append(b.assign(symbol=b["code"].map(sym)).drop(columns=["name"]))
    rows = [r for r in rows if len(r)]
    if rows:
        allr = pd.concat([pd.read_parquet(ONLY_FILE), *rows], ignore_index=True)
        allr = allr.drop_duplicates(["symbol", "date"], keep="first").sort_values(["symbol", "date"])
        allr.to_parquet(ONLY_FILE, index=False, compression="zstd")
    log.info("BSE-only stocks: %d missing sessions filled (%s)", len(rows), ", ".join(f"{r['date'].iloc[0]:%Y-%m-%d}" for r in rows[:12]))
    return len(rows)


def only_bars() -> tuple[pd.DataFrame, dict]:
    """BSE-only stocks as price bars (split-adjusted with Yahoo's split list) + {symbol: name}."""
    if not ONLY_FILE.exists():
        return pd.DataFrame(columns=["date", "symbol", "open", "high", "low", "close", "volume"]), {}
    d = pd.read_parquet(ONLY_FILE)
    meta = json.loads(ONLY_META.read_text(encoding="utf-8")) if ONLY_META.exists() else {}
    syms = only_symbols()
    d = d[d["symbol"].isin(set(syms.values()))]
    names = {syms[c]: n for c, n in meta.get("names", {}).items() if c in syms}
    try:
        splits = yahoo_splits({s_: yahoo_ticker(s_) for s_ in syms.values()})
    except Exception as e:
        log.warning("Yahoo split lists unavailable: %s", e)
        splits = {}
    out = []
    for s_, g in d.groupby("symbol"):
        g = g.sort_values("date")
        c = g["close"].to_numpy(float)
        adj = _adj_factors(g["date"].values, c, g["prev"].to_numpy(float), (splits or {}).get(s_))
        adj = adj * _band_breaks(g["date"].values, g["open"].to_numpy(float) * adj, c * adj)
        out.append(pd.DataFrame({"date": g["date"].values, "symbol": s_, "open": g["open"].values * adj,
                                 "high": g["high"].values * adj, "low": g["low"].values * adj, "close": c * adj,
                                 "volume": g["volume"].values / adj}))
    res = pd.concat(out, ignore_index=True) if out else pd.DataFrame()
    return res, names


def backfill_new_only() -> None:
    """History for BSE-only stocks added by the daily check: Yahoo's BSE quote (scrip code + .BO)."""
    if not ONLY_META.exists():
        return
    meta = json.loads(ONLY_META.read_text(encoding="utf-8"))
    todo = meta.get("backfill") or []
    if not todo:
        return
    import tempfile

    import yfinance as yf
    yf.set_tz_cache_location(tempfile.mkdtemp(prefix="yf-tz-"))
    old = pd.read_parquet(ONLY_FILE) if ONLY_FILE.exists() else None
    add, left = [], []
    for c_ in todo:
        try:
            h = yf.Ticker(yahoo_ticker(meta["symbols"][c_])).history(period="max", auto_adjust=False)
        except Exception:
            h = None
        if h is None or h.empty:
            left.append(c_)
            continue
        h.index = pd.DatetimeIndex(h.index).tz_localize(None).normalize()
        if c_ in meta.get("new", {}):
            meta["new"][c_] = min(meta["new"][c_], f"{h.index.min():%Y-%m-%d}")      # its real first day
        add.append(pd.DataFrame({"date": h.index, "isin": "", "code": c_, "open": h["Open"].values, "high": h["High"].values,
                                 "low": h["Low"].values, "close": h["Close"].values, "prev": h["Close"].shift(1).values,
                                 "volume": h["Volume"].values, "value": (h["Close"] * h["Volume"] / 1e7).values,
                                 "symbol": meta["symbols"][c_]}))
    if add:
        allr = pd.concat(([old] if old is not None else []) + add, ignore_index=True)
        allr = allr.drop_duplicates(["symbol", "date"], keep="first").sort_values(["symbol", "date"])
        allr.to_parquet(ONLY_FILE, index=False, compression="zstd")
    meta["backfill"] = left
    ONLY_META.write_text(json.dumps(meta), encoding="utf-8")


SPLITS_FILE = DATA / "bse_splits.json"


def yahoo_ticker(symbol: str) -> str:
    """Yahoo's BSE quote for one of our symbols (Yahoo knows BSE stocks by ticker, not scrip code)."""
    return (symbol[:-2] if symbol.endswith(".B") else symbol) + ".BO"


def yahoo_splits(tickers: dict, max_age_days: int = 30) -> dict:
    """{our symbol: [[date, ratio], ...]} from Yahoo's BSE quotes ({symbol: 'XYZ.BO'}), cached.
    BSE's own previous close does not always show bonuses (SHILCTECH's 2023 and 2025 ones), Yahoo does."""
    import tempfile

    import yfinance as yf
    cache = json.loads(SPLITS_FILE.read_text(encoding="utf-8")) if SPLITS_FILE.exists() else {}
    today = pd.Timestamp.today().normalize()
    todo = [s_ for s_ in tickers if s_ not in cache or
            (today - pd.Timestamp(cache[s_].get("ts", "2000-01-01"))).days > max_age_days]
    if todo:
        yf.set_tz_cache_location(tempfile.mkdtemp(prefix="yf-tz-"))
        log.info("split lists from Yahoo's BSE quotes: %d stocks", len(todo))
        def one(s_):
            for _ in range(2):
                try:
                    sp = yf.Ticker(tickers[s_]).splits
                    return s_, [[d.strftime("%Y-%m-%d"), float(r)] for d, r in sp.items() if r and r > 0 and r != 1]
                except Exception:
                    time.sleep(2)
            return s_, None
        with ThreadPoolExecutor(4) as ex:
            for s_, sp in ex.map(one, todo):
                # a failed lookup is remembered too (as no splits), so it is retried monthly, not every run
                cache[s_] = {"ts": today.strftime("%Y-%m-%d"), "splits": sp or []}
        DATA.mkdir(parents=True, exist_ok=True)
        SPLITS_FILE.write_text(json.dumps(cache), encoding="utf-8")
    return {s_: cache[s_]["splits"] for s_ in tickers if s_ in cache}


SAME_DAY = (1, 2, 3, 4, 5, 10, 20)       # 1 = nothing left over


def _adj_factors(dates: np.ndarray, close: np.ndarray, prev: np.ndarray, splits, upto=None) -> np.ndarray:
    """Multiplier per bar so the series is split-adjusted: Yahoo's split list when known (only splits up to
    `upto`), else BSE's own previous close where it jumps more than 20%."""
    dates = pd.DatetimeIndex(dates)
    adj = np.ones(len(dates))
    if splits:
        for d, r in splits:
            d = pd.Timestamp(d)
            if upto is not None and d > pd.Timestamp(upto):
                continue
            if r < 0.05:             # Yahoo books a capital cut in a rescue plan as a 1:335 merger of shares (Sejal Glass);
                continue             # the quoted price never moved that way
            adj[dates < d] /= r
        # A split and a bonus on one day: Yahoo often lists only one of them (Algoquant, 18 Aug 2025: 9 of the real 18).
        # What is left after all listed ones is a fall no price band allows, on a plain ratio give or take one day's move.
        for d in sorted({pd.Timestamp(d) for d, r in splits if r > 1}):
            t = int(dates.searchsorted(d))
            if (upto is not None and d > pd.Timestamp(upto)) or not 0 < t < len(dates) \
                    or (dates[t] - dates[t - 1]).days > 10 or not (close[t - 1] > 0 and close[t] > 0):
                continue
            left = close[t] * adj[t] / (close[t - 1] * adj[t - 1])
            n = min(SAME_DAY, key=lambda q: abs(np.log(left * q)))
            if abs(left * n - 1) <= 0.12:
                adj[:t] /= n
        return adj
    step = np.ones(len(dates))
    rr = prev[1:] / close[:-1]
    bad = np.isfinite(rr) & (rr > 0) & (np.abs(rr - 1) > 0.2)
    step[:-1][bad] = rr[bad]
    return np.cumprod(step[::-1])[::-1]


def _band_breaks(dates: np.ndarray, o: np.ndarray, c: np.ndarray, down: float = 0.3, up: float = 0.4,
                 max_gap_days: int = 10, relist: float = 0.02) -> np.ndarray:
    """Extra multiplier for one-day moves no BSE price band allows (BSE-only stocks trade in 2–20% bands):
    a split or bonus the split list missed. The history before it is scaled by (that day's open ÷ the
    close before), so the day keeps only its own intraday move. Moves after a long suspension are left alone,
    unless the stock came back at under `relist` of its old price: a rescue plan's share merger that the split list
    books but the price never followed (Lord's Mark: 669.70, a 1:20 merger on paper = 13,394, relisted at 60)."""
    dates = pd.DatetimeIndex(dates)
    step = np.ones(len(c))
    for t in range(1, len(c)):
        if not (c[t - 1] > 0 and o[t] > 0):
            continue
        if (dates[t] - dates[t - 1]).days > max_gap_days and o[t] / c[t - 1] >= relist:
            continue
        r = c[t] / c[t - 1] - 1
        if r < -down or r > up:
            step[t - 1] = o[t] / c[t - 1]
    return np.cumprod(step[::-1])[::-1]


_NOT_STOCK = ("ETF", "BEES", "INVIT", "REIT", "GOLD", "LIQUID", "NIFTY", "SENSEX")


def is_equity_name(name: str) -> bool:
    n = str(name).upper()
    return bool(n) and not n[0].isdigit() and not any(k in n for k in _NOT_STOCK)


def is_share(code: str, name: str = "x", isin: str | None = None) -> bool:
    """A company's ordinary listing on BSE. Shares have codes starting with 5; 6 and 1 are block deals, 7 rights,
    8 gold bonds, government securities and partly paid shares, 9 company bonds. Funds have an ISIN starting INF."""
    return str(code).startswith("5") and not str(isin or "").startswith("INF") and is_equity_name(name)


def only_symbols() -> dict:
    """{BSE code: our symbol} of the BSE-only companies we keep, without the bonds, rights and funds in the saved list."""
    if not ONLY_META.exists():
        return {}
    meta = json.loads(ONLY_META.read_text(encoding="utf-8"))
    codes = json.loads(CODES_FILE.read_text()) if CODES_FILE.exists() else {}
    names = meta.get("names", {})
    return {c: s_ for c, s_ in meta.get("symbols", {}).items() if is_share(c, names.get(c) or s_, codes.get(c))}


def nse_linked_codes(nse_isins: set, day=None) -> set:
    """BSE scrip codes whose CURRENT ISIN is on NSE (a split changes the ISIN, never the code)."""
    day = pd.Timestamp(day or pd.Timestamp.today()).normalize()
    for _ in range(10):
        b = bhavcopy(day)
        if b is not None and len(b):
            return set(b.loc[b["isin"].isin(nse_isins), "code"])
        day -= pd.Timedelta(days=1)
    return set()


def clean_only(nse_isins: set, nse_symbols: set) -> int:
    """Drop from the BSE-only file what is not a BSE-only stock (NSE stocks under an old ISIN, bonds, ETFs)."""
    if not ONLY_META.exists():
        return 0
    meta = json.loads(ONLY_META.read_text(encoding="utf-8"))
    linked = nse_linked_codes(nse_isins)
    names = meta.get("names", {})
    keep = {c: s_ for c, s_ in meta["symbols"].items()
            if c not in linked and is_share(c, names.get(c) or s_) and s_.rstrip(".B") not in nse_symbols
            and not s_.endswith(".B")}
    dropped = len(meta["symbols"]) - len(keep)
    meta["symbols"] = keep
    meta["names"] = {c: names.get(c) for c in keep}
    ONLY_META.write_text(json.dumps(meta), encoding="utf-8")
    if ONLY_FILE.exists():
        d = pd.read_parquet(ONLY_FILE)
        d[d["code"].isin(set(keep))].to_parquet(ONLY_FILE, index=False, compression="zstd")
    return dropped

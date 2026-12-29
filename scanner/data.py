"""Download and cache daily OHLCV for NSE stocks and indices.

The cache is one long-format parquet file (date, symbol, open, high, low, close, volume).
Full histories (first run, new listings, splits) come from Yahoo Finance ('.NS' tickers).
Daily runs read NSE's own end-of-day files (one bhavcopy + one index file per day) and fall
back to Yahoo if NSE can't be reached. A symbol whose previous close no longer matches the
cache (a split or bonus) is re-downloaded in full from Yahoo, which adjusts the history.
Failures are logged and skipped — a bad symbol never stops the run.
"""
from __future__ import annotations

import json
import logging
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import ATH_FILE, DATA, FAILED_FILE, INDICES, PRICES_FILE

log = logging.getLogger("scanner.data")

FIELDS = ["open", "high", "low", "close", "volume"]


def _no_rows() -> pd.DataFrame:
    """An empty price table whose columns have their real types. A plain empty table has none, and joining one
    to the prices turns every date into a plain object: that stopped the scan of 28 Dec 2026, the first evening
    with no new stock and no split to download."""
    return pd.DataFrame({"date": pd.Series(dtype="datetime64[us]"), "symbol": pd.Series(dtype="str"),
                         **{f: pd.Series(dtype="float64") for f in FIELDS}})


def yahoo(sym: str) -> str:
    """NSE symbol -> Yahoo ticker (indices are passed through)."""
    return sym if sym.startswith("^") or sym.endswith(".NS") else sym + ".NS"


def unyahoo(tk: str) -> str:
    if tk in INDICES:
        return tk
    return tk[:-3] if tk.endswith(".NS") else tk


def _setup_yf():
    import yfinance as yf

    yf.set_tz_cache_location(tempfile.mkdtemp(prefix="yf-tz-"))
    return yf


def _frame_from_download(raw: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
    """yf.download(group_by='ticker') output -> long frame."""
    if raw is None or raw.empty:
        return _no_rows()
    parts = []
    multi = isinstance(raw.columns, pd.MultiIndex)
    for tk in tickers:
        try:
            sub = raw[tk] if multi else raw
        except KeyError:
            continue
        if sub is None or sub.empty:
            continue
        sub = sub.rename(columns=str.lower)
        if "close" not in sub.columns:
            continue
        sub = sub[["open", "high", "low", "close", "volume"]].copy()
        sub = sub.dropna(subset=["close"])
        if sub.empty:
            continue
        idx = pd.DatetimeIndex(sub.index)
        if idx.tz is not None:
            idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
        sub.index = idx.normalize()
        sub = sub[~sub.index.duplicated(keep="last")]
        sub["symbol"] = unyahoo(tk)
        sub.index.name = "date"
        parts.append(sub.reset_index())
    if not parts:
        return _no_rows()
    out = pd.concat(parts, ignore_index=True)
    for f in FIELDS:
        out[f] = pd.to_numeric(out[f], errors="coerce").astype("float64")
    return out


def download(symbols: list[str], cfg: dict, start: str | None = None, period: str | None = None,
             interval: str = "1d", label: str = "prices") -> tuple[pd.DataFrame, list[str]]:
    """Batched, retried yfinance download. Returns (long frame, failed symbols)."""
    yf = _setup_yf()
    dcfg = cfg["data"]
    bs = int(dcfg.get("batch_size", 50))
    pause = float(dcfg.get("batch_sleep_sec", 2))
    retries = int(dcfg.get("retries", 3))
    end = (date.today() + timedelta(days=1)).isoformat()
    todo = list(dict.fromkeys(symbols))
    frames: list[pd.DataFrame] = []
    for attempt in range(retries + 1):
        if not todo:
            break
        got: set[str] = set()
        nb = (len(todo) + bs - 1) // bs
        for i in range(0, len(todo), bs):
            batch = todo[i:i + bs]
            tks = [yahoo(s) for s in batch]
            try:
                kw = dict(auto_adjust=False, actions=False, progress=False, threads=True,
                          group_by="ticker", interval=interval, timeout=30)
                if period:
                    raw = yf.download(tks, period=period, **kw)
                else:
                    raw = yf.download(tks, start=start, end=end, **kw)
                fr = _frame_from_download(raw, tks)
            except Exception as exc:  # yfinance raises on odd payloads
                log.warning("%s batch %d/%d failed: %s", label, i // bs + 1, nb, exc)
                fr = _no_rows()
            if not fr.empty:
                frames.append(fr)
                got.update(fr["symbol"].unique())
            if (i // bs + 1) % 10 == 0:
                log.info("%s: batch %d/%d (attempt %d)", label, i // bs + 1, nb, attempt + 1)
            if i + bs < len(todo):
                time.sleep(pause)
        todo = [s for s in todo if s not in got]
        if todo and attempt < retries:
            log.info("%s: retrying %d symbols", label, len(todo))
            time.sleep(pause * 2)
    out = pd.concat(frames, ignore_index=True) if frames else _no_rows()
    out = out.drop_duplicates(["symbol", "date"], keep="last")
    return out, todo


BHAV_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"
BHAV_SERIES = ["EQ", "BE", "BZ", "SM", "ST"]          # preferred first when a symbol trades in two


def bhavcopy(day) -> pd.DataFrame | None:
    """NSE's official end-of-day file for one day (free, public): every stock in one ~200 KB file.
    Empty frame when NSE has no file for the day (holiday / not published yet); None when NSE
    could not be reached. `prev` is NSE's previous close, already adjusted for splits and bonuses
    on their ex-date — used to spot them."""
    import io
    import zipfile

    import requests

    day = pd.Timestamp(day)
    url = BHAV_URL.format(ymd=day.strftime("%Y%m%d"))
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"}, timeout=30)
            if r.status_code == 404:
                return _no_rows()
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            raw = pd.read_csv(z.open(z.namelist()[0]))
            break
        except Exception as e:
            log.info("NSE bhavcopy %s: %s", day.date(), e)
            time.sleep(3 * (attempt + 1))
    else:
        return None
    raw = raw[raw["SctySrs"].isin(BHAV_SERIES)].copy()
    raw["rank"] = raw["SctySrs"].map({s: i for i, s in enumerate(BHAV_SERIES)})
    raw = raw.sort_values("rank").drop_duplicates("TckrSymb")
    out = pd.DataFrame({
        "date": day.normalize(), "symbol": raw["TckrSymb"].astype(str),
        "open": raw["OpnPric"], "high": raw["HghPric"], "low": raw["LwPric"],
        "close": raw["ClsPric"], "volume": raw["TtlTradgVol"].astype("float64"),
        "prev": raw["PrvsClsgPric"],
        "isin": raw["ISIN"].astype(str).str.strip() if "ISIN" in raw else "",
    })
    return out.reset_index(drop=True)


BHAV_OLD_URL = ("https://nsearchives.nseindia.com/content/historical/EQUITIES/{y}/{mon}/"
                "cm{dmy}bhav.csv.zip")
UDIFF_FROM = pd.Timestamp("2024-01-01")


def bhavcopy_old(day) -> pd.DataFrame | None:
    """NSE's bhavcopy in its pre-2024 format (same output as `bhavcopy`)."""
    import io
    import zipfile

    import requests

    day = pd.Timestamp(day)
    url = BHAV_OLD_URL.format(y=day.year, mon=day.strftime("%b").upper(), dmy=day.strftime("%d%b%Y").upper())
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"}, timeout=30)
            if r.status_code == 404:
                return pd.DataFrame(columns=["date", "symbol", *FIELDS, "prev"])
            r.raise_for_status()
            z = zipfile.ZipFile(io.BytesIO(r.content))
            raw = pd.read_csv(z.open(z.namelist()[0]))
            break
        except Exception as e:
            log.info("NSE bhavcopy (old format) %s: %s", day.date(), e)
            time.sleep(3 * (attempt + 1))
    else:
        return None
    raw.columns = [str(c).strip() for c in raw.columns]
    raw = raw[raw["SERIES"].astype(str).str.strip().isin(BHAV_SERIES)].copy()
    raw["rank"] = raw["SERIES"].astype(str).str.strip().map({s: i for i, s in enumerate(BHAV_SERIES)})
    raw = raw.sort_values("rank").drop_duplicates("SYMBOL")
    return pd.DataFrame({
        "date": day.normalize(), "symbol": raw["SYMBOL"].astype(str).str.strip(),
        "open": raw["OPEN"], "high": raw["HIGH"], "low": raw["LOW"], "close": raw["CLOSE"],
        "volume": raw["TOTTRDQTY"].astype("float64"), "prev": raw["PREVCLOSE"],
        "isin": raw["ISIN"].astype(str).str.strip() if "ISIN" in raw else "",
    }).reset_index(drop=True)


def bhavcopy_any(day) -> pd.DataFrame | None:
    day = pd.Timestamp(day)
    return bhavcopy(day) if day >= UDIFF_FROM else bhavcopy_old(day)


# NSE sessions held on a Saturday / Sunday (Muhurat trading, Budget days, special live sessions).
# Yahoo misses most of them, but BananaPatterns counts them: a base that spans one is a session
# longer. Found by probing every weekend in NSE's archives; the daily update adds new ones to
# data/special_sessions.json.
SPECIAL_SESSIONS = [
    "2012-01-07", "2012-03-03", "2012-04-28", "2012-09-08", "2012-11-11", "2013-05-11", "2013-11-03",
    "2014-03-22", "2015-02-28", "2016-10-30", "2019-10-27", "2020-02-01", "2020-11-14", "2023-11-12",
    "2024-01-20", "2024-03-02", "2024-05-18", "2025-02-01", "2026-02-01", "2026-11-08",
]
SPECIAL_FILE = DATA / "special_sessions.json"


def _special_state() -> dict:
    try:
        st = json.loads(SPECIAL_FILE.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("dates", [])
    st.setdefault("filled", [])
    st["dates"] = sorted(set(st["dates"]) | set(SPECIAL_SESSIONS))
    return st


def note_special_session(day) -> None:
    """Remember a weekend session found by the daily update (it is already in the cache)."""
    d = pd.Timestamp(day).strftime("%Y-%m-%d")
    st = _special_state()
    if d not in st["dates"] or d not in st["filled"]:
        st["dates"] = sorted(set(st["dates"]) | {d})
        st["filled"] = sorted(set(st["filled"]) | {d})
        DATA.mkdir(parents=True, exist_ok=True)
        SPECIAL_FILE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def add_special_sessions(df: pd.DataFrame, only: set[str] | None = None) -> pd.DataFrame:
    """Add NSE's weekend sessions that the cache is missing.

    `only`: fill just these symbols (freshly downloaded histories); None fills every symbol for the
    sessions not filled before. Bhavcopy prices are as traded that day, so each bar is scaled to
    the cache's split-adjusted history by (cached close of the day before / NSE's previous close)."""
    if df.empty:
        return df
    st = _special_state()
    first, last = df["date"].min(), df["date"].max()
    todo = [d for d in st["dates"] if first < pd.Timestamp(d) <= last and (only is not None or d not in st["filled"])]
    if not todo or (only is not None and not only):
        return df
    adds = []
    for d in todo:
        day = pd.Timestamp(d)
        have = df.loc[df["date"] == day, "symbol"]
        before = df[df["date"] < day].sort_values("date").groupby("symbol")["close"].last()
        after = set(df.loc[df["date"] > day, "symbol"])
        need = [s for s in before.index if s in after and not s.startswith("^")]
        need = set(need) - set(have)
        if only is not None:
            need &= only
        b = bhavcopy_any(day) if need else pd.DataFrame()
        if b is None:
            log.warning("NSE weekend session %s: archive unreachable — will retry next run", d)
            continue
        if len(b):
            b = b[b["symbol"].isin(need)].copy()
            ref = pd.to_numeric(b["symbol"].map(before), errors="coerce").astype("float64")
            for k in ("open", "high", "low", "close", "volume", "prev"):
                b[k] = pd.to_numeric(b[k], errors="coerce").astype("float64")
            f = (ref / b["prev"]).where(lambda x: np.isfinite(x) & (x > 0), 1.0)
            f = f.where((f - 1).abs() > 0.004, 1.0)          # rounding noise is not a split
            for k in ("open", "high", "low", "close"):
                b[k] = (b[k] * f).round(4)
            b["volume"] = (b["volume"] / f).round()
            adds.append(b.drop(columns=["prev", "isin"], errors="ignore"))
            ix_have = set(df.loc[(df["date"] == day) & df["symbol"].isin(INDICES), "symbol"])
            if only is None and len(ix_have) < len(INDICES):
                ix = nse_index_closes(day)
                if len(ix):
                    adds.append(ix[~ix["symbol"].isin(ix_have)].dropna(subset=["close"]))
            log.info("NSE weekend session %s: added %d stock bars", d, len(b))
        if only is None:
            st["filled"] = sorted(set(st["filled"]) | {d})
    if only is None:
        DATA.mkdir(parents=True, exist_ok=True)
        SPECIAL_FILE.write_text(json.dumps(st, indent=1), encoding="utf-8")
    return pd.concat([df, *adds], ignore_index=True) if adds else df


SPLIT_FILE = DATA / "split_checks.json"


def _forget_split_checks(symbols: set | None) -> None:
    if not SPLIT_FILE.exists():
        return
    if symbols is None:
        SPLIT_FILE.unlink()
        return
    if not symbols:
        return
    st = json.loads(SPLIT_FILE.read_text(encoding="utf-8"))
    st = {k: v for k, v in st.items() if k.split("|")[0] not in symbols}
    SPLIT_FILE.write_text(json.dumps(st), encoding="utf-8")


def repair_splits(df: pd.DataFrame, jump_down: float = 0.4, jump_up: float = 0.9) -> pd.DataFrame:
    """Fix splits / bonuses Yahoo left unadjusted (GPIL's 1:5 in 2024 showed as a -80% day) and single
    bars on the wrong scale (some Muhurat-session bars).

    For every one-day move beyond the thresholds, NSE's bhavcopy for that day gives the true move
    (NSE's close / NSE's previous close, which NSE adjusts for an action on that day). If our move
    differs by more than 3%, f = our move / true move:
      * the next bar undoes it (a spike): only that bar is scaled by 1/f;
      * otherwise the history before the day is scaled by f (volume the other way).
    Days checked are remembered in data/split_checks.json."""
    st = json.loads(SPLIT_FILE.read_text(encoding="utf-8")) if SPLIT_FILE.exists() else {}
    stock = df[~df["symbol"].str.startswith("^")].sort_values(["symbol", "date"])
    g = stock.groupby("symbol")["close"]
    prev, nxt = g.shift(1), g.shift(-1)
    pday = stock.groupby("symbol")["date"].shift(1)
    r = stock["close"] / prev - 1
    ev = stock.loc[(r < -jump_down) | (r > jump_up), ["date", "symbol", "close"]].assign(prev=prev, nxt=nxt, pday=pday)
    ev = ev.assign(date=pd.to_datetime(ev["date"])).dropna(subset=["date"])
    todo = ev[[f"{s}|{pd.Timestamp(d):%Y-%m-%d}" not in st for s, d in zip(ev["symbol"], ev["date"])]]
    if todo.empty:
        return df
    log.info("checking %d big one-day moves against NSE's own move that day", len(todo))
    fixes, spikes, spiked = [], [], set()
    for day, grp in todo.groupby("date"):
        b = bhavcopy_any(day)
        if b is None:
            continue                                  # NSE unreachable: try again next run
        nse = {s_: (pd.to_numeric(c_, errors="coerce"), pd.to_numeric(p_, errors="coerce"))
               for s_, c_, p_ in zip(b["symbol"], b["close"], b["prev"])} if len(b) else {}
        for sym, cl, pv, nx, pd_ in zip(grp["symbol"], grp["close"], grp["prev"], grp["nxt"], grp["pday"]):
            key = f"{sym}|{day:%Y-%m-%d}"
            st[key] = 1.0
            if (sym, pd.Timestamp(pd_)) in spiked:
                continue                              # the day after a spike: its move back is not a split
            if sym not in nse or not (pv and cl):
                continue
            nc, npv = nse[sym]
            if not (np.isfinite(nc) and np.isfinite(npv) and nc > 0 and npv > 0):
                continue
            f = (cl / pv) / (nc / npv)
            if abs(f - 1) <= 0.03:
                continue
            st[key] = round(float(f), 6)
            spike = np.isfinite(nx) and nx > 0 and abs(nx / (cl / f) - 1) < abs(nx / cl - 1) and abs(nx / cl - 1) > 0.25
            (spikes if spike else fixes).append((sym, day, f))
            if spike:
                spiked.add((sym, day))
    if fixes or spikes:
        df = df.copy()
        for sym, day, f in spikes:
            m = (df["symbol"] == sym) & (df["date"] == day)
            for k in ("open", "high", "low", "close"):
                df.loc[m, k] = df.loc[m, k] / f
            df.loc[m, "volume"] = (df.loc[m, "volume"] * f).round()
            log.info("%s: the %s bar was on the wrong scale — scaled by %.4f", sym, day.date(), 1 / f)
        for sym, day, f in fixes:
            m = (df["symbol"] == sym) & (df["date"] < day)
            for k in ("open", "high", "low", "close"):
                df.loc[m, k] = df.loc[m, k] * f
            df.loc[m, "volume"] = (df.loc[m, "volume"] / f).round()
            log.info("%s: history before %s scaled by %.4f (split/bonus Yahoo had not adjusted)", sym, day.date(), f)
    DATA.mkdir(parents=True, exist_ok=True)
    SPLIT_FILE.write_text(json.dumps(st), encoding="utf-8")
    return df


SCALE_FIXES = Path(__file__).with_name("scale_fixes.json")      # found by scanner/scale_audit.py


def official_special_sessions(df: pd.DataFrame, since: str = "2023-11-01") -> pd.DataFrame:
    """Weekend sessions carry the exchange's own bar, also where Yahoo has one (for many small stocks its bar of
    such a day is not the official price). The cache is not touched.

    The scale of the day comes from the session after it, so a later split stays adjusted. A history that
    fill_listing_gaps() joined on at Yahoo's wrong close of that day is off by the same factor: it is moved too,
    but only when it is off by exactly that factor."""
    from concurrent.futures import ThreadPoolExecutor

    cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    days = [pd.Timestamp(d) for d in _special_state()["dates"] if pd.Timestamp(d) >= pd.Timestamp(since)]
    days = [d for d in days if d in cal and cal[0] < d < cal[-1]]
    if not days:
        return df
    pos = {d: cal.get_loc(d) for d in days}
    want = [(d, cal[pos[d] - 1], cal[pos[d] + 1]) for d in days]
    with ThreadPoolExecutor(4) as ex:
        files = list(ex.map(bhavcopy_any, [x for d, _, nx in want for x in (d, nx)]))
    df = df.sort_values(["symbol", "date"], kind="stable").reset_index(drop=True)
    for k in ("open", "high", "low", "close", "volume"):
        df[k] = df[k].astype("float64")
    num = lambda b, k: pd.to_numeric(b.drop_duplicates("symbol").set_index("symbol")[k], errors="coerce").astype("float64")
    n_bar = n_hist = 0
    for j in range(len(want) - 1, -1, -1):                       # newest first: each step stands on a correct later side
        d, before, after = want[j]
        b, nx = files[2 * j], files[2 * j + 1]
        if b is None or nx is None or not len(b) or not len(nx):
            log.warning("weekend session %s: the exchange's file was not read, its bars stay as they are", d.date())
            continue
        at = {x: df.index[df["date"] == x] for x in (d, before, after)}
        ix = pd.DataFrame({k: pd.Series(at[x], index=df.loc[at[x], "symbol"]) for k, x in (("i", d), ("p", before), ("n", after))})
        ix = ix.dropna(subset=["i", "n"])
        ix = ix[~ix.index.str.startswith("^")]
        k = df["close"].reindex(ix["n"]).to_numpy() / num(nx, "close").reindex(ix.index).to_numpy()
        k = np.where(np.abs(k - 1) < 0.004, 1.0, k)              # later splits
        r = num(nx, "prev").reindex(ix.index).to_numpy() / num(b, "close").reindex(ix.index).to_numpy()
        k = np.where(np.abs(r - 1) < 0.004, k, np.nan)           # base price changed on the next session: leave the stock alone
        off = num(b, "close").reindex(ix.index).to_numpy() * k
        ours = df["close"].reindex(ix["i"]).to_numpy()
        prev = num(b, "prev").reindex(ix.index).to_numpy() * k
        pc = df["close"].reindex(ix["p"]).to_numpy()
        wrong = np.isfinite(off) & (off > 0) & (np.abs(ours / off - 1) > 0.001)
        for c in ("open", "high", "low", "close"):
            v = num(b, c).reindex(ix.index).to_numpy() * k
            df.loc[ix["i"][wrong].astype(int), c] = v[wrong].round(4)
        df.loc[ix["i"][wrong].astype(int), "volume"] = (num(b, "volume").reindex(ix.index).to_numpy() / k)[wrong].round()
        n_bar += int(wrong.sum())
        g = off / ours
        moved = wrong & np.isfinite(pc) & (np.abs(g - 1) > 0.004) & (np.abs(prev / pc / g - 1) < 0.003)
        for s, i, f in zip(ix.index[moved], ix["i"][moved].astype(int), g[moved]):
            lo = df["symbol"].searchsorted(s)
            for c in ("open", "high", "low", "close"):
                df.loc[lo:i - 1, c] *= f
            df.loc[lo:i - 1, "volume"] /= f
            n_hist += 1
    log.info("weekend sessions: %d bars set to the exchange's prices, %d older histories moved with them", n_bar, n_hist)
    return df


def fill_missing_days(df: pd.DataFrame, since: str = "2016-01-01", min_missing: int = 100, min_share: float = 0.05) -> pd.DataFrame:
    """Sessions Yahoo has no bar of for many stocks at once (18 Mar 2025: 2,200 stocks, 15 Jan 2024: 700), from NSE's
    own files. Without them the day shows as a flat bar with no volume. The cache is not touched.

    A day counts when at least `min_missing` stocks (and `min_share` of those trading around it) have the sessions just
    before and after it but not the day itself. A bar is added only when the stock's scale is the same on both sides:
    ours ÷ NSE's close the day before, and the day after. A split on either day fails that, and the stock is left alone."""
    from concurrent.futures import ThreadPoolExecutor

    st = df.loc[~df["symbol"].astype(str).str.startswith("^"), ["symbol", "date", "close"]]
    per_day = st.groupby("date").size()
    cal = pd.DatetimeIndex(sorted(per_day.index[per_day > 50]))
    special = {pd.Timestamp(d) for d in _special_state()["dates"]}      # (have their own filler)
    recent = [i for i in range(1, len(cal) - 1) if cal[i] >= pd.Timestamp(since) and cal[i] not in special]
    closes = {d: g.set_index("symbol")["close"] for d, g in st[st["date"] >= pd.Timestamp(since) - pd.Timedelta(days=15)].groupby("date")}
    todo = []
    for i in recent:
        a, d, z = cal[i - 1], cal[i], cal[i + 1]
        if a not in closes:
            continue
        around = closes[a].index.intersection(closes[z].index)
        gone = around.difference(closes[d].index)
        if len(gone) >= max(min_missing, min_share * len(around)):
            todo.append((a, d, z, gone))
    if not todo:
        return df
    with ThreadPoolExecutor(4) as ex:
        files = list(ex.map(bhavcopy_any, [x for _, d, z, _ in todo for x in (d, z)]))
    num = lambda b, k: pd.to_numeric(b.drop_duplicates("symbol").set_index("symbol")[k], errors="coerce").astype("float64")
    adds = []
    for j, (a, d, z, gone) in enumerate(todo):
        b, nx = files[2 * j], files[2 * j + 1]
        if b is None or nx is None or not len(b) or not len(nx):
            log.warning("missing session %s: the exchange's file was not read, the day stays empty for %d stocks", d.date(), len(gone))
            continue
        k0 = closes[a].reindex(gone) / num(b, "prev").reindex(gone)
        k1 = closes[z].reindex(gone) / num(nx, "close").reindex(gone)
        # the file's own chain has to join up too: NSE's previous close on the next day is this day's close
        joins = (num(nx, "prev").reindex(gone) / num(b, "close").reindex(gone) - 1).abs() < 0.004
        ok = ((k0 / k1 - 1).abs() < 0.006) & joins & (num(b, "volume").reindex(gone) > 0)
        k = k1[ok].where((k1[ok] - 1).abs() >= 0.004, 1.0)
        if not len(k):
            continue
        add = pd.DataFrame({"date": d, "symbol": k.index.astype(str), "volume": (num(b, "volume").reindex(k.index) / k).round().to_numpy()})
        for c in ("open", "high", "low", "close"):
            add[c] = (num(b, c).reindex(k.index) * k).round(4).to_numpy()
        adds.append(add[["date", "open", "high", "low", "close", "volume", "symbol"]].dropna())
        log.info("missing session %s: %d of %d stocks filled from NSE's file", d.date(), len(adds[-1]), len(gone))
    return pd.concat([df, *adds], ignore_index=True) if adds else df


def true_scale(df: pd.DataFrame, reset_gap: float = 0.21, max_gap_days: int = 30) -> tuple[pd.DataFrame, dict]:
    """(bars on one scale per stock, {symbol: [(day, factor)]}). The cache is not touched.

      * days listed in scale_fixes.json, where Yahoo adjusted only part of the history for a bonus / rights issue:
        the history before the day is scaled so the day shows the exchange's own move;
      * price resets — a demerger, or an SME split nobody adjusted: a stock that never traded within `reset_gap`
        of its last close. Circuit limits (20%) make that impossible on a normal day; the exchange held a price
        discovery session. The history before is scaled so that day's open continues from the last close, as
        BananaPatterns does (DCMSRIND 172 -> 51, HEGAM 728 -> 260, VEDL 774 -> 290 are not crashes);
      * a bonus or split in NSE's own list (actions.py) that our prices still show as a fall: its exact ratio."""
    fixes = json.loads(SCALE_FIXES.read_text(encoding="utf-8")) if SCALE_FIXES.exists() else {}
    df = df.sort_values(["symbol", "date"], kind="stable").reset_index(drop=True)
    same = df["symbol"].eq(df["symbol"].shift()).fillna(False).astype(bool)
    pc = df["close"].shift().where(same)
    days = (df["date"] - df["date"].shift()).dt.days.where(same)
    f = np.ones(len(df))
    if fixes:
        near = df.index[df["symbol"].isin({k.split("|")[0] for k in fixes})]
        for i, s, t, mv in zip(near, df.loc[near, "symbol"], df.loc[near, "date"], (df["close"] / pc).loc[near]):
            fx = fixes.get(f"{s}|{t:%Y-%m-%d}")
            if fx and abs(mv / fx[0] - 1) < 0.004:           # still the wrong move (a later re-download may have cured it)
                f[i] = fx[1]
    idx = df["symbol"].str.startswith("^")
    reset = (~idx & (pc > 5) & (df["high"] < pc * f * (1 - reset_gap)) & (days <= max_gap_days)
             & (df["open"] > 0)).to_numpy()
    f = np.where(reset, (df["open"] / pc).to_numpy(), f)
    from . import actions
    known = actions.load()["f"]
    near = df.index[df["symbol"].isin({k.split("|")[0] for k in known}) & ~idx & (pc > 0) & (df["open"] > 0)]
    for i, s, t, mo, mc in zip(near, df.loc[near, "symbol"], df.loc[near, "date"], (df["open"] / pc).loc[near], (df["close"] / pc).loc[near]):
        r = known.get(f"{s}|{t:%Y-%m-%d}")
        if r and r <= 0.8 and max(mo, mc) < r ** 0.5:          # both prices sit nearer the ratio than "no change": not adjusted yet
            f[i] = r
    hit = np.nonzero(np.isfinite(f) & (f != 1.0))[0]
    if not len(hit):
        return df, {}
    log_, scale = {}, np.ones(len(df))
    start = df.index.to_series().where(~same).ffill().astype(int).to_numpy()
    for i in hit:
        scale[start[i]:i] *= f[i]                             # every bar of the stock before that day
        log_.setdefault(df.at[i, "symbol"], []).append((df.at[i, "date"], float(f[i])))
    for k in ("open", "high", "low", "close"):
        df[k] = df[k].to_numpy(dtype="float64") * scale
    df["volume"] = df["volume"].to_numpy(dtype="float64") / scale
    log.info("history put on one scale: %d stocks (%d part-adjusted days, %d price resets)",
             len(log_), len(hit) - int(reset.sum()), int(reset.sum()))
    return df, log_


def scale_ath(ath: dict, changes: dict) -> dict:
    """All-time highs from before the price history, moved to the same scale."""
    out = dict(ath)
    for s, ch in changes.items():
        if out.get(s) and out[s][1]:
            out[s] = [out[s][0], float(out[s][1]) * float(np.prod([x for _, x in ch])), *out[s][2:]]
    return out


GAPS_FILE = DATA / "listing_gaps.json"


def fill_listing_gaps(df: pd.DataFrame, eq: pd.DataFrame, since: str = "2016-01-01", min_gap_days: int = 5) -> pd.DataFrame:
    """NSE bars Yahoo doesn't have, from NSE's own daily files (complete since 2024):
      * a recent listing whose Yahoo history starts late (KPL listed 20 Apr 2026, Yahoo from 18 Aug) —
        scaled to the cache on the first day both have;
      * a listed stock Yahoo has nothing for at all (most SME stocks) — its whole history since 2024.
    Stocks filled are remembered in data/listing_gaps.json (a stock with no data is retried each run
    until NSE's files give it bars)."""
    from concurrent.futures import ThreadPoolExecutor

    done = json.loads(GAPS_FILE.read_text(encoding="utf-8")) if GAPS_FILE.exists() else {}
    if done.get("_window") != since:
        done = {"_window": since}                 # the window changed: check every stock again
    first = df.groupby("symbol")["date"].min()
    lst = pd.to_datetime(eq.set_index("symbol")["listed"], errors="coerce")
    cal = sorted(set(df.loc[df["symbol"] == "^NSEI", "date"]))
    if not cal:
        return df
    lo = pd.Timestamp(since)
    todo = {}
    for sym, ld in lst.items():
        if sym in done or pd.isna(ld):
            continue
        st0 = max(ld, lo)
        if sym not in first.index:
            todo[sym] = (st0, None)                              # nothing at all from Yahoo
        elif (first[sym] - st0).days > min_gap_days:
            todo[sym] = (st0, first[sym])
    if not todo:
        return df
    days = sorted({d for st, f in todo.values() for d in cal if st <= d and (f is None or d <= f)})
    log.info("NSE bars Yahoo lacks: %d stocks, %d daily files", len(todo), len(days))
    with ThreadPoolExecutor(6) as ex:
        files = list(ex.map(bhavcopy_any, days))
    if any(b is None for b in files):
        log.warning("NSE unreachable for some days — missing bars will be filled next run")
        return df
    allb = pd.concat([b[b["symbol"].isin(set(todo))] for b in files if len(b)], ignore_index=True) if files else pd.DataFrame()
    adds = []
    for sym, (st, f) in todo.items():
        rows = allb[(allb["symbol"] == sym) & (allb["date"] >= st)] if len(allb) else pd.DataFrame()
        if f is not None:
            rows = rows[rows["date"] <= f]
        if rows.empty:
            if f is not None:
                done[sym] = 0
            continue
        rows = rows.sort_values("date").copy()
        for k in ("open", "high", "low", "close", "volume", "prev"):
            rows[k] = pd.to_numeric(rows[k], errors="coerce").astype("float64")
        # splits inside the stretch: NSE's previous close is adjusted on the ex-date
        c_, pv_ = rows["close"].to_numpy(float), rows["prev"].to_numpy(float)
        step = np.ones(len(rows))
        rr = pv_[1:] / c_[:-1]
        bad = np.isfinite(rr) & (rr > 0) & (np.abs(rr - 1) > 0.03)
        step[:-1][bad] = rr[bad]
        adj = np.cumprod(step[::-1])[::-1]
        for k in ("open", "high", "low", "close"):
            rows[k] = rows[k] * adj
        rows["volume"] = rows["volume"] / adj
        if f is not None:
            if f not in set(rows["date"]):
                done[sym] = 0
                continue
            ours = float(df.loc[(df["symbol"] == sym) & (df["date"] == f), "close"].iloc[0])
            k_ = ours / float(rows.loc[rows["date"] == f, "close"].iloc[0])
            k_ = 1.0 if abs(k_ - 1) < 0.015 else k_              # a slightly different close is not a split
            rows = rows[rows["date"] < f]
            for c_ in ("open", "high", "low", "close"):
                rows[c_] = (rows[c_] * k_).round(4)
            rows["volume"] = (rows["volume"] / k_).round()
        adds.append(rows.drop(columns=["prev", "isin"], errors="ignore"))
        done[sym] = len(rows)
    DATA.mkdir(parents=True, exist_ok=True)
    GAPS_FILE.write_text(json.dumps(done), encoding="utf-8")
    if adds:
        log.info("NSE bars added for stocks Yahoo lacks: %d bars, %d stocks", sum(len(a_) for a_ in adds), len(adds))
        return pd.concat([df, *adds], ignore_index=True)
    return df


INDEX_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{dmy}.csv"
NSE_INDEX_NAME = {"Nifty Consumption": "Nifty India Consumption"}


def nse_index_closes(day) -> pd.DataFrame:
    """NSE's official closing values of every index for one day, keyed by our index tickers."""
    import io

    import requests

    day = pd.Timestamp(day)
    try:
        r = requests.get(INDEX_URL.format(dmy=day.strftime("%d%m%Y")),
                         headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"}, timeout=30)
        if not r.ok:
            return _no_rows()
        raw = pd.read_csv(io.StringIO(r.text))
    except Exception as e:
        log.info("NSE index closes %s: %s", day.date(), e)
        return _no_rows()
    by_name = {str(n).strip().lower(): row for n, row in raw.set_index("Index Name").iterrows()}
    rows = []
    for tk, name in INDICES.items():
        row = by_name.get(NSE_INDEX_NAME.get(name, name).lower())
        if row is None:
            continue
        num = lambda k: pd.to_numeric(row.get(k), errors="coerce")
        vol = num("Volume")
        rows.append({"date": day.normalize(), "symbol": tk, "open": num("Open Index Value"),
                     "high": num("High Index Value"), "low": num("Low Index Value"),
                     "close": num("Closing Index Value"), "volume": float(vol) if vol and vol > 0 else 1.0})
    return pd.DataFrame(rows, columns=["date", "symbol", *FIELDS])


YAHOO_ONLY_INDICES = ["^BSESN"]


def backfill_indices(df: pd.DataFrame, sessions: int = 520, min_bars: int = 400) -> pd.DataFrame:
    """Indices Yahoo has no history for (Nifty Midcap 150, Smallcap 250, Microcap 250 …): fill
    their last `sessions` trading days from NSE's daily index files, once."""
    import io

    import requests

    counts = df[df["symbol"].isin(INDICES)].groupby("symbol").size()
    thin = [tk for tk in INDICES if tk not in YAHOO_ONLY_INDICES and counts.get(tk, 0) < min_bars]
    if not thin:
        return df
    cal = sorted(df.loc[df["symbol"] == "^NSEI", "date"].unique())[-sessions:]
    have = set(zip(df.loc[df["symbol"].isin(thin), "symbol"], df.loc[df["symbol"].isin(thin), "date"]))
    days = [pd.Timestamp(d) for d in cal if any((tk, d) not in have for tk in thin)]
    log.info("back-filling %d indices from NSE's daily index files (%d days, once): %s",
             len(thin), len(days), ", ".join(INDICES[t] for t in thin))
    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
    adds, misses = [], 0
    for d in days:
        try:
            r = sess.get(INDEX_URL.format(dmy=d.strftime("%d%m%Y")), timeout=20)
            if not r.ok:
                misses += 1
                continue
            raw = pd.read_csv(io.StringIO(r.text))
        except Exception:
            misses += 1
            if misses > 40:
                break
            continue
        by_name = {str(n).strip().lower(): row for n, row in raw.set_index("Index Name").iterrows()}
        for tk in thin:
            if (tk, d) in have:
                continue
            row = by_name.get(NSE_INDEX_NAME.get(INDICES[tk], INDICES[tk]).lower())
            if row is None:
                continue
            num = lambda k: pd.to_numeric(row.get(k), errors="coerce")
            adds.append({"date": d.normalize(), "symbol": tk, "open": num("Open Index Value"),
                         "high": num("High Index Value"), "low": num("Low Index Value"),
                         "close": num("Closing Index Value"), "volume": 1.0})
    log.info("back-filled %d index bars (%d days unavailable)", len(adds), misses)
    if not adds:
        return df
    add = pd.DataFrame(adds).dropna(subset=["close"])
    return pd.concat([df, add], ignore_index=True)


def repair_index_days(df: pd.DataFrame, sessions: int = 270, min_volume: float = 2e6) -> pd.DataFrame:
    """Give every index each recent session, with the exchange's own volume.

    Yahoo skips days of some indices and reports volumes in other units (thousands, or nothing). A day
    with a missing bar or such a volume is read once from NSE's daily index file; a bar that is already
    there keeps its prices and only gets the volume. The result stays in the price cache."""
    from concurrent.futures import ThreadPoolExecutor

    tks = [tk for tk in INDICES if tk not in YAHOO_ONLY_INDICES]
    ix = df[df["symbol"].isin(tks)]
    cal = sorted(ix.loc[ix["symbol"] == "^NSEI", "date"].unique())[-sessions:]
    if not cal:
        return df
    first = ix.groupby("symbol")["date"].min()
    vol = {(s, d): v for s, d, v in zip(ix["symbol"], ix["date"], ix["volume"])}
    no_volume = {"^INDIAVIX"}                                      # a volatility index trades nothing

    def needs(tk, d) -> bool:
        if tk not in first or d < first[tk]:
            return False
        return (tk, d) not in vol or (tk not in no_volume and not vol[(tk, d)] >= min_volume)

    # one odd index alone is not worth a download: a day counts when a bar is missing or several volumes are off
    days = [d for d in cal if any((tk, d) not in vol and needs(tk, d) for tk in tks) or sum(needs(tk, d) for tk in tks) > 3]
    if not days:
        return df
    with ThreadPoolExecutor(6) as ex:
        got = [g for g in ex.map(nse_index_closes, days) if len(g)]
    if not got:
        return df
    new = pd.concat(got, ignore_index=True).dropna(subset=["close"])
    new = new[[tk in first and d >= first[tk] for tk, d in zip(new["symbol"], new["date"])]]
    have = [(s, d) in vol for s, d in zip(new["symbol"], new["date"])]
    fix = {(s, d): v for s, d, v, h in zip(new["symbol"], new["date"], new["volume"], have)
           if h and v > 1 and not vol[(s, d)] >= v * 0.5}            # (a volume in thousands is far below the real one)
    add = new[[not h for h in have]]
    if fix:
        df = df.copy()
        rows = df.index[df["symbol"].isin(tks) & df["date"].isin({d for _, d in fix})]
        df.loc[rows, "volume"] = [fix.get((s, d), v) for s, d, v in
                                  zip(df.loc[rows, "symbol"], df.loc[rows, "date"], df.loc[rows, "volume"])]
    log.info("index history: %d missing bars added, %d volumes set to NSE's (%d days read)", len(add), len(fix), len(days))
    return pd.concat([df, add], ignore_index=True) if len(add) else df


def _fill_from_nse(df: pd.DataFrame, since: pd.Timestamp, want: set[str]) -> pd.DataFrame:
    """Add NSE bhavcopy bars for recent weekdays where Yahoo gave most stocks no price."""
    stock = df[~df["symbol"].str.startswith("^") & (df["date"] >= since)]
    counts = stock.groupby("date").size()
    full = int(counts.max()) if len(counts) else 0
    today = now_ist()
    # weekdays from `since` to today (today only once NSE has had time to publish, ~18:00 IST)
    end = pd.Timestamp(today.date()) - (pd.Timedelta(days=1) if today.hour < 18 else pd.Timedelta(0))
    days = [d for d in pd.date_range(since, end) if counts.get(d, 0) < max(50, full * 0.6)]
    adds = []
    for d in days:
        b = bhavcopy(d)
        if b is None or b.empty:
            continue                                   # holiday / not published yet / unreachable
        b = b[b["symbol"].isin(want)].drop(columns=["prev", "isin"], errors="ignore")
        have = set(stock.loc[stock["date"] == d, "symbol"])
        b = b[~b["symbol"].isin(have)]
        log.info("Yahoo had no prices for %d stocks on %s — filled from NSE's bhavcopy", len(b), d.date())
        adds.append(b)
        have_ix = set(df.loc[(df["date"] == d) & df["symbol"].isin(INDICES), "symbol"])
        if len(have_ix) < len(INDICES):
            ix = nse_index_closes(d)
            ix = ix[~ix["symbol"].isin(have_ix)].dropna(subset=["close"])
            if len(ix):
                log.info("filled %d index closes for %s from NSE", len(ix), d.date())
                adds.append(ix)
    return pd.concat([df, *adds], ignore_index=True) if adds else df


def clean(df: pd.DataFrame, calendar: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """Drop junk rows and repair impossible bars."""
    if df.empty:
        return df
    df = df.dropna(subset=["close"]).copy()
    df = df[df["close"] > 0]
    df["volume"] = df["volume"].fillna(0)
    stock = ~df["symbol"].str.startswith("^")
    # Yahoo pads holidays / untraded days with zero-volume flat bars
    flat = (df["volume"] <= 0) & stock
    df = df[~flat]
    for f in ("open", "high", "low"):
        df[f] = df[f].where(df[f] > 0, df["close"])
    df["high"] = df[["high", "open", "close"]].max(axis=1)
    df["low"] = df[["low", "open", "close"]].min(axis=1)
    if calendar is not None:
        is_index = df["symbol"].str.startswith("^") | df["symbol"].str.endswith(".NS")
        df = df[df["date"].isin(calendar) | is_index]
    return df


def trading_calendar(df: pd.DataFrame) -> pd.DatetimeIndex:
    """Trading days = Nifty 50 days plus any day with plenty of stock rows."""
    idx = df.loc[df["symbol"].isin(["^NSEI", "^CRSLDX"]), "date"].unique()
    counts = df.loc[~df["symbol"].str.startswith("^")].groupby("date").size()
    busy = counts[counts >= max(50, int(counts.max() * 0.25))].index if len(counts) else []
    cal = pd.DatetimeIndex(sorted(set(pd.DatetimeIndex(idx)) | set(pd.DatetimeIndex(busy))))
    return cal


def load_prices() -> pd.DataFrame | None:
    if not PRICES_FILE.exists():
        return None
    df = pd.read_parquet(PRICES_FILE)
    df["date"] = pd.to_datetime(df["date"])
    return df


def save_prices(df: pd.DataFrame) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    out = df.sort_values(["symbol", "date"]).reset_index(drop=True)
    out["symbol"] = out["symbol"].astype("string")
    out.to_parquet(PRICES_FILE, index=False, compression="zstd")


def _steady_refetch(cached: pd.DataFrame, fresh: pd.DataFrame, suspects: set) -> pd.DataFrame:
    """A split / bonus moves a stock's whole history by one factor. When Yahoo's new download moved only part of
    it, keep our own history and scale all of it by the factor of the newest day both have."""
    if fresh.empty or not suspects:
        return fresh
    m = fresh[fresh["symbol"].isin(suspects)].merge(cached, on=["symbol", "date"], suffixes=("", "_c"))
    m = m[(m["close_c"] > 0) & (m["close"] > 0)].sort_values("date")
    if m.empty:
        return fresh
    m["f"] = m["close"] / m["close_c"]
    parts = []
    for s, g in m.groupby("symbol"):
        last = float(g["f"].iloc[-5:].median())
        if len(g) < 20 or ((g["f"] / last - 1).abs() > 0.015).mean() < 0.02:
            continue                                          # one factor throughout: Yahoo's history is fine
        own = cached[(cached["symbol"] == s) & (cached["date"] <= g["date"].iloc[-1])].copy()
        for k in ("open", "high", "low", "close"):
            own[k] = own[k] * last
        own["volume"] = (own["volume"] / last).round()
        parts.append((s, g["date"].iloc[-1], own))
        log.info("%s: Yahoo adjusted only part of the history — ours scaled by %.4f instead", s, last)
    for s, day, own in parts:
        fresh = pd.concat([fresh[(fresh["symbol"] != s) | (fresh["date"] > day)], own], ignore_index=True)
    return fresh


def _complete_refetch(cached: pd.DataFrame, recent: pd.DataFrame, fresh: pd.DataFrame, suspects: list[str]) -> pd.DataFrame:
    """A stock whose history is read again (a split) must not lose anything Yahoo doesn't return just then:
      * nothing returned at all: the history we hold stays (the next run asks again);
      * the newest day missing (BOSCHLTD on the morning of 24 Dec 2026, which took it off the site): the bar of
        the exchange's own file is used."""
    if not suspects:
        return fresh
    lost = sorted(set(suspects) - set(fresh["symbol"].unique()))
    if lost:
        log.warning("Yahoo returned no history for %s — keeping what we have and the exchange's own bars", ", ".join(lost[:10]))
        fresh = pd.concat([fresh, cached[cached["symbol"].isin(lost)]], ignore_index=True)
    last = fresh.groupby("symbol")["date"].max()
    r = recent[recent["symbol"].isin(suspects)].dropna(subset=["close"])
    add = r[r["date"] > pd.to_datetime(r["symbol"].map(dict(last))).fillna(pd.Timestamp("1900-01-01"))]      # dict: also works when nothing was fetched
    if len(add):
        log.info("newest bar from the exchange's file for %s", ", ".join(sorted(set(add["symbol"]))[:10]))
        fresh = pd.concat([fresh, add[[c for c in fresh.columns if c in add.columns]]], ignore_index=True)
    return fresh


def _split_suspects(cached: pd.DataFrame, fresh: pd.DataFrame, tol_pct: float) -> list[str]:
    """Symbols whose freshly downloaded closes disagree with the cache on overlapping days."""
    m = cached.merge(fresh, on=["symbol", "date"], suffixes=("_c", "_f"))
    if m.empty:
        return []
    m["dev"] = (m["close_f"] / m["close_c"] - 1).abs() * 100
    bad = m.groupby("symbol")["dev"].median()
    return bad[bad > tol_pct].index.tolist()


def _mark_provisional(day) -> None:
    """`day` is being published without all of NSE's own files: tonight's next runs must do it again."""
    day = pd.Timestamp(day)
    if day.weekday() < 5 and market_closed_for(day):
        PROVISIONAL_DAYS.add(day.strftime("%Y-%m-%d"))


def _recent_from_nse(cached: pd.DataFrame, old: list[str], cfg: dict):
    """New daily bars from NSE's own files: one bhavcopy + one index file per day, from the cache's
    last day (re-read, so a bar that came from Yahoo is replaced by NSE's official one) to today.
    Returns (bars, split/bonus suspects, first day) — or None if NSE can't be reached, so the
    caller falls back to Yahoo."""
    last = cached["date"].max().normalize()
    today = pd.Timestamp(now_ist().date())
    days = pd.date_range(last, today)                # every day: NSE sometimes trades on a weekend
    if len(days) > 56:
        log.info("cache is %d sessions behind — using Yahoo", len(days))
        return None
    want = set(old)
    frames = []
    for d in days:
        b = bhavcopy(d)
        if b is None:
            log.warning("NSE archives unreachable — falling back to Yahoo for the daily update")
            _mark_provisional(today)
            return None
        if b.empty:
            if d == today and d.weekday() < 5 and market_closed_for(d):   # NSE publishes in the evening; Yahoo is often earlier
                y, _ = download(old, cfg, start=today.strftime("%Y-%m-%d"), label="today")
                y = y[y["date"] == today].dropna(subset=["close"])
                if len(y) > len(want) * 0.5:
                    log.info("NSE has not published %s yet — %d bars from Yahoo for now "
                             "(swapped for NSE's next run)", d.date(), len(y))
                    frames.append(y)
                    PROVISIONAL_DAYS.add(d.strftime("%Y-%m-%d"))
            continue                           # holiday
        ix = nse_index_closes(d)
        if ix.empty and d == today:            # the stock file is out before the index file (23 Dec 2026): keep NSE's
            _mark_provisional(d)               # stocks (Yahoo has no SME closes), take only the indices from Yahoo for now
            y, _ = download([tk for tk in INDICES if tk in want and tk not in YAHOO_ONLY_INDICES], cfg,
                            start=d.strftime("%Y-%m-%d"), label="today's indices")
            ix = y[y["date"] == d].dropna(subset=["close"])
            if "^NSEI" in set(ix["symbol"]):
                log.info("NSE has not published the indices of %s yet — %d from Yahoo for now", d.date(), len(ix))
            else:
                ix = ix.iloc[0:0]
        if ix.empty:
            log.warning("NSE index file for %s missing — falling back to Yahoo", d.date())
            return None
        frames += [b[b["symbol"].isin(want)], ix]
        log.info("NSE %s: %d stocks", d.date(), int(b["symbol"].isin(want).sum()))
        if d.weekday() >= 5:
            log.info("NSE traded on %s (a weekend special session)", d.date())
            note_special_session(d)
    if not frames:
        return _no_rows(), [], days[0]
    not_nse = [tk for tk in YAHOO_ONLY_INDICES if tk in want]
    if not_nse:                                 # indices NSE's file does not carry (BSE Sensex)
        try:
            y, _ = download(not_nse, cfg, start=days[0].strftime("%Y-%m-%d"), label="bse-index")
            frames.append(y.dropna(subset=["close"]))
        except Exception as e:
            log.info("Sensex from Yahoo: %s", e)
    recent = pd.concat(frames, ignore_index=True)
    if "prev" not in recent:
        recent["prev"] = np.nan
    # a split / bonus shows as NSE's adjusted previous close disagreeing with ours
    tol = float(cfg["data"].get("split_tolerance_pct", 1.5))
    base = cached[cached["date"] < days[0]].sort_values("date").groupby("symbol")["close"].last()
    r = recent.sort_values(["symbol", "date"])
    exp = r.groupby("symbol")["close"].shift(1).fillna(r["symbol"].map(base))
    dev = (r["prev"] / exp - 1).abs() * 100
    # ... or as a move no stock makes in a day: NSE's file of 23 Dec 2026 gave BOSCHLTD's previous close
    # before its 1:20 split (54,735 against 3,270). Yahoo's history, adjusted for it, is read again
    move = r["close"] / exp - 1
    jump = ((move < -0.4) | (move > 0.9)) & ~r["symbol"].str.startswith("^")
    suspects = sorted(set(r.loc[(dev > tol) | jump, "symbol"]))
    return recent.drop(columns=["prev", "isin"], errors="ignore"), suspects, days[0]


def update_prices(symbols: list[str], cfg: dict, full: bool = False) -> pd.DataFrame:
    """Bring the parquet cache up to date for `symbols` (+ indices) and return it."""
    dcfg = cfg["data"]
    start = dcfg.get("start", "2012-01-01")
    want = list(dict.fromkeys(list(symbols) + list(INDICES)))
    cached = None if full else load_prices()
    failed: list[str] = []
    if cached is None or cached.empty:
        log.info("price cache empty — full download of %d symbols since %s", len(want), start)
        fresh, failed = download(want, cfg, start=start, label="full")
        df = add_special_sessions(fresh, only=set(want))
        _forget_split_checks(None)
        df = repair_splits(df)
    else:
        have = set(cached["symbol"].unique())
        new = [s for s in want if s not in have]
        old = [s for s in want if s in have]
        last = cached["date"].max()
        nse = _recent_from_nse(cached, want, cfg) if dcfg.get("daily_source", "nse") == "nse" else None
        if nse is not None:
            recent, suspects, since = nse
            f1 = []
            log.info("price cache: %d symbols to %s; NSE daily files from %s (+%d new symbols)",
                     len(have), last.date(), since.date(), len(new))
        else:
            since = (last - timedelta(days=int(dcfg.get("update_lookback_days", 10)))).strftime("%Y-%m-%d")
            log.info("price cache: %d symbols to %s; Yahoo since %s (+%d new symbols)",
                     len(have), last.date(), since, len(new))
            recent, f1 = download(old, cfg, start=since, label="update")
            recent = recent.dropna(subset=["close"])     # Yahoo's blank latest bars must not wipe good ones
            suspects = _split_suspects(cached[cached["date"] >= since], recent,
                                       float(dcfg.get("split_tolerance_pct", 1.5)))
        if suspects:
            log.info("history changed for %d symbols (split/bonus?) — re-downloading: %s",
                     len(suspects), ", ".join(suspects[:20]))
        refetch = list(dict.fromkeys(new + suspects))
        full_new, f2 = (download(refetch, cfg, start=start, label="new") if refetch
                        else (cached.iloc[0:0], []))
        failed = f1 + f2
        full_new = _steady_refetch(cached, full_new.dropna(subset=["close"]), set(suspects))
        full_new = _complete_refetch(cached, recent, full_new, refetch)      # a company's first day can reach Yahoo late
        keep = cached[~cached["symbol"].isin(suspects)]
        fresh = recent[~recent["symbol"].isin(refetch)]
        # a fresh bar replaces the cached bar of the same symbol and day; cached days Yahoo
        # no longer returns are kept
        key = lambda d: d["symbol"].astype(str) + "|" + d["date"].dt.strftime("%Y%m%d")
        keep = keep[~key(keep).isin(set(key(fresh)))]
        df = pd.concat([keep, fresh, full_new], ignore_index=True)
        df = df[df["symbol"].isin(set(want))]
        if nse is None and dcfg.get("nse_fill", True):
            df = _fill_from_nse(df, pd.Timestamp(since), set(want))
        df = add_special_sessions(df)                     # weekend sessions not added yet
        df = add_special_sessions(df, only=set(refetch))  # ... and for the fresh full histories
        _forget_split_checks(set(refetch))                # fresh histories: their big moves are checked again
        df = repair_splits(df)
    # never keep a bar for a day whose session is still running (Yahoo serves it live during the day)
    today_ts = pd.Timestamp(now_ist().date())
    if not market_closed_for(today_ts):
        n_before = len(df)
        df = df[df["date"] < today_ts]
        if len(df) < n_before:
            log.info("dropped %d unfinished bars for %s (the market has not closed yet)", n_before - len(df), today_ts.date())
    if dcfg.get("index_backfill", True):
        try:
            df = repair_index_days(backfill_indices(df))
        except Exception as e:
            log.warning("index back-fill skipped: %s", e)
    cal = trading_calendar(df)
    df = clean(df, cal).drop_duplicates(["symbol", "date"], keep="last")
    save_prices(df)
    if failed:
        FAILED_FILE.write_text("\n".join(sorted(set(failed))) + "\n", encoding="utf-8")
        log.warning("%d symbols failed to download (see data/failed_symbols.txt)", len(set(failed)))
    log.info("price cache saved: %d rows, %d symbols, last day %s",
             len(df), df["symbol"].nunique(), df["date"].max().date())
    return df


def monthly_high(g: pd.DataFrame, start: pd.Timestamp) -> list | None:
    """[month, highest monthly close before `start`, {month: close} of the first months after it] from one stock's
    monthly bars. Months without trading, and a lone month far above both its neighbours, are bad data
    (Tata Steel: 645.85 in April 2006 between 60 and 53; Morepen: 162.04 for years of no trading)."""
    g = g.sort_values("date")
    c = g["close"]
    lone = (c > 2.5 * c.shift(1).fillna(np.inf)) & (c > 2.5 * c.shift(-1).fillna(np.inf))
    old = g[(g["date"] < start) & (g["volume"] > 0) & ~lone]
    if old.empty:
        return None
    i = old["close"].idxmax()
    after = g[(g["date"] >= start) & (g["date"] < start + pd.DateOffset(months=6)) & (g["close"] > 0)]
    return [old.loc[i, "date"].strftime("%Y-%m-%d"), round(float(old.loc[i, "close"]), 4),
            {d.strftime("%Y-%m"): round(float(x), 4) for d, x in zip(after["date"], after["close"])}]


def ath_on_daily_scale(ath: dict, df: pd.DataFrame) -> dict:
    """The old monthly highs moved to the scale of our daily bars: Yahoo adjusts its monthly and daily history
    differently (Swan Defence: 21,725 against 396 for the same month), and a split after the high was stored
    changes only the daily bars. Both are compared on the first months they share."""
    ref = {s: v[2] for s, v in ath.items() if v and len(v) > 2 and v[2]}
    if not ref:
        return ath
    first = pd.Timestamp(min(m for r in ref.values() for m in r))
    d = df[(df["date"] >= first) & (df["date"] < first + pd.DateOffset(months=6))]
    d = d[d["symbol"].astype(str).isin(ref)].sort_values("date")
    last = d.assign(symbol=d["symbol"].astype(str), m=d["date"].dt.strftime("%Y-%m")).groupby(["symbol", "m"])["close"].last().to_dict()
    out, moved = dict(ath), 0
    for s, r in ref.items():
        k = [last[(s, m)] / c for m, c in r.items() if c > 0 and last.get((s, m), 0) > 0]
        k = float(np.median(k)) if k else 1.0
        if np.isfinite(k) and abs(k - 1) > 0.03:
            out[s] = [ath[s][0], float(ath[s][1]) * k, *ath[s][2:]]
            moved += 1
    log.info("all-time highs from before the daily history: %d moved to the daily scale", moved)
    return out


def fetch_ath_before_start(symbols: list[str], cfg: dict) -> dict:
    """Highest monthly close before data.start (true all-time highs for old listings). Cached."""
    cache = json.loads(ATH_FILE.read_text(encoding="utf-8")) if ATH_FILE.exists() else {}
    if not cfg["data"].get("ath_before_start", True):
        return cache
    # (an entry of two values is from before the reference months were stored: fetch it again)
    todo = [s for s in symbols if not s.startswith("^") and (s not in cache or (cache[s] and len(cache[s]) < 3))]
    if not todo:
        return cache
    start = pd.Timestamp(cfg["data"].get("start", "2012-01-01"))
    log.info("all-time highs: fetching monthly history for %d symbols", len(todo))
    df, failed = download(todo, cfg, period="max", interval="1mo", label="ath")
    for sym, g in df.groupby("symbol"):
        cache[sym] = monthly_high(g, start)
    for sym in todo:
        cache.setdefault(sym, None)
    ATH_FILE.write_text(json.dumps(cache), encoding="utf-8")
    return cache


def panels(df: pd.DataFrame, symbols: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """Long frame -> {field: wide DataFrame (dates x symbols)} on the trading calendar."""
    if symbols is not None:
        df = df[df["symbol"].isin(symbols)]
    # every date a real date: a source that hands back numbers (seen on a Yahoo fallback day) would
    # otherwise mix numbers into the trading calendar and break every date comparison downstream
    if not pd.api.types.is_datetime64_any_dtype(df["date"]):
        d = pd.to_datetime(df["date"], errors="coerce")
        bad = d.isna() | (d < pd.Timestamp("1990-01-01"))
        if bad.any():
            log.warning("panels: dropped %d rows with unreadable dates (symbols: %s)", int(bad.sum()),
                        ", ".join(sorted(set(df.loc[bad, "symbol"].astype(str)))[:10]))
        df = df.assign(date=d)[~bad]
    out = {}
    for f in FIELDS:
        w = df.pivot(index="date", columns="symbol", values=f).sort_index()
        out[f] = w.astype("float64")
    cols = out["close"].columns
    for f in FIELDS:
        out[f] = out[f].reindex(columns=cols)
    return out


def last_trading_day(df: pd.DataFrame) -> pd.Timestamp:
    idx = df.loc[df["symbol"] == "^NSEI", "date"]
    return (idx.max() if len(idx) else df["date"].max()).normalize()


def is_holiday(today: date, holidays_csv) -> bool:
    if today.weekday() >= 5:
        return True
    try:
        h = pd.read_csv(holidays_csv, comment="#")
        days = set(pd.to_datetime(h["date"]).dt.date)
        return today in days
    except Exception:
        return False


def latest_index_day() -> date | None:
    """Latest day the market traded: Yahoo's last Nifty 50 bar with a price, or today if NSE has
    already published today's bhavcopy (None if neither answers)."""
    _setup_yf()
    import yfinance as yf

    for _ in range(3):
        try:
            h = yf.Ticker("^NSEI").history(period="5d", interval="1d", auto_adjust=False)
            h = h.dropna(subset=["Close"])
            if len(h):
                last = pd.Timestamp(h.index[-1]).date()
                break
        except Exception as e:                  # network hiccup: try again
            log.warning("Nifty check failed: %s", e)
        time.sleep(3)
    else:
        last = None
    today = now_ist().date()
    if (last is None or last < today) and today.weekday() < 5 and not bhavcopy(today).empty:
        return today                            # Yahoo is late or blank, but NSE has published the day
    return last


CLOSE_READY = (16, 0)        # IST: the day's closing prices are taken only after this time
PROVISIONAL_DAYS: set = set()  # days whose bars came from Yahoo because NSE had not published yet


def market_closed_for(day, now=None) -> bool:
    """True once `day`'s closing prices can be trusted (any past day, or today after 16:00 IST)."""
    now = now or now_ist()
    d = pd.Timestamp(day).date()
    return d < now.date() or (d == now.date() and (now.hour, now.minute) >= CLOSE_READY)


def now_ist() -> datetime:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata"))


__all__ = ["update_prices", "load_prices", "panels", "fetch_ath_before_start", "download",
           "last_trading_day", "is_holiday", "now_ist", "np"]


# ---------------------------------------------------------------------------
# Stocks that stopped trading on NSE (BananaPatterns keeps them: "companies that later stopped trading
# are included"). Their history is rebuilt from NSE's daily files.
# ---------------------------------------------------------------------------
DELISTED_FILE = DATA / "nse_delisted.parquet"


def really_delisted(dl: pd.DataFrame) -> pd.DataFrame:
    """Only the companies that stopped trading. The file is made from "not on NSE's equity list", which is also true of
    every exchange-traded fund: those still traded on the file's last day, and must not be ranked against stocks."""
    if dl.empty:
        return dl
    return dl[dl.groupby("symbol")["date"].transform("max") < dl["date"].max()]


def build_delisted(listed_symbols: set, listed_isins: set, start: str = "2016-01-01", end: str = "2024-01-01", workers: int = 6) -> pd.DataFrame:
    """History of every stock in NSE's daily files from `start` that is not on NSE's list today,
    split-adjusted with NSE's previous close (NSE adjusts it on the ex-date). Saved to DELISTED_FILE."""
    from concurrent.futures import ThreadPoolExecutor

    days = [d for d in pd.date_range(start, pd.Timestamp.today().normalize()) if d.weekday() < 5 or
            d.strftime("%Y-%m-%d") in set(_special_state()["dates"])]
    frames = []
    for i in range(0, len(days), 120):
        with ThreadPoolExecutor(workers) as ex:
            got = list(ex.map(bhavcopy_any, days[i:i + 120]))
        for b in got:
            if b is not None and len(b):
                frames.append(b[~b["symbol"].isin(listed_symbols) & ~b["isin"].isin(listed_isins)
                                & ~b["isin"].astype(str).str.startswith("INF")])        # (INF = a fund's units)
        log.info("NSE files for stocks no longer listed: %d/%d days", min(i + 120, len(days)), len(days))
    allb = pd.concat(frames, ignore_index=True)
    for k in ("open", "high", "low", "close", "volume", "prev"):
        allb[k] = pd.to_numeric(allb[k], errors="coerce").astype("float64")
    out = []
    for sym, g in allb.dropna(subset=["close"]).groupby("symbol"):
        g = g.sort_values("date")
        if len(g) < 60:
            continue
        c, pv = g["close"].to_numpy(float), g["prev"].to_numpy(float)
        step = np.ones(len(g))
        r = pv[1:] / c[:-1]
        bad = np.isfinite(r) & (r > 0) & (np.abs(r - 1) > 0.03)
        step[:-1][bad] = r[bad]
        adj = np.cumprod(step[::-1])[::-1]
        out.append(pd.DataFrame({"date": g["date"].values, "symbol": sym, "open": g["open"].values * adj,
                                 "high": g["high"].values * adj, "low": g["low"].values * adj, "close": c * adj,
                                 "volume": g["volume"].values / adj}))
    res = pd.concat(out, ignore_index=True)
    res["symbol"] = res["symbol"].astype(str)
    DATA.mkdir(parents=True, exist_ok=True)
    res.to_parquet(DELISTED_FILE, index=False, compression="zstd")
    log.info("stocks no longer on NSE: %d with history (%d bars)", res["symbol"].nunique(), len(res))
    return res

"""The stock universe: NSE equity list, price bands, index members and company metadata.

Everything downloaded here is cached under data/ so a failed download never stops a run:
the previous copy is used instead.
"""
from __future__ import annotations

import io
import json
import logging
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from .config import DATA, INDEX_MEMBERS_FILE, META_FILE, SYMBOLS_FILE

log = logging.getLogger("scanner.universe")

NSE_EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_SECLIST_URL = "https://nsearchives.nseindia.com/content/equities/sec_list.csv"
NSE_SME_URL = "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
NIFTY_LIST_URL = "https://niftyindices.com/IndexConstituent/{}"

# Index constituent files published by NSE Indices (name -> file).
INDEX_LISTS = {
    "Nifty 50": "ind_nifty50list.csv",
    "Nifty Next 50": "ind_niftynext50list.csv",
    "Nifty 100": "ind_nifty100list.csv",
    "Nifty 200": "ind_nifty200list.csv",
    "Nifty 500": "ind_nifty500list.csv",
    "Nifty Midcap 150": "ind_niftymidcap150list.csv",
    "Nifty Smallcap 250": "ind_niftysmallcap250list.csv",
    "Nifty Microcap 250": "ind_niftymicrocap250_list.csv",
    "Nifty Total Market": "ind_niftytotalmarket_list.csv",
    "Nifty Bank": "ind_niftybanklist.csv",
    "Nifty IT": "ind_niftyitlist.csv",
    "Nifty Pharma": "ind_niftypharmalist.csv",
    "Nifty Auto": "ind_niftyautolist.csv",
    "Nifty FMCG": "ind_niftyfmcglist.csv",
    "Nifty Metal": "ind_niftymetallist.csv",
    "Nifty Realty": "ind_niftyrealtylist.csv",
    "Nifty Energy": "ind_niftyenergylist.csv",
    "Nifty PSU Bank": "ind_niftypsubanklist.csv",
    "Nifty PSE": "ind_niftypselist.csv",
    "Nifty MNC": "ind_niftymnclist.csv",
    "Nifty Consumption": "ind_niftyconsumptionlist.csv",
    "Nifty Financial Services": "ind_niftyfinancelist.csv",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/csv,text/plain,application/octet-stream,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


def http_get(url: str, tries: int = 3, timeout: int = 30) -> str | None:
    for attempt in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.ok and len(r.content) > 100:
                return r.content.decode("utf-8", errors="replace")
            log.debug("GET %s -> %s", url, r.status_code)
        except requests.RequestException as exc:  # network hiccup
            log.debug("GET %s failed: %s", url, exc)
        time.sleep(1.5 * (attempt + 1))
    return None


def _clean_cols(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip() for c in df.columns]
    return df


# ---------------------------------------------------------------------------
# Equity list
# ---------------------------------------------------------------------------
def fetch_equity_list(cfg: dict) -> pd.DataFrame:
    """NSE's list of listed equities -> symbol, name, series, listed, isin.

    Falls back to the bundled data/symbols.csv when NSE can't be reached."""
    text = http_get(NSE_EQUITY_URL)
    df = None
    if text:
        try:
            raw = _clean_cols(pd.read_csv(io.StringIO(text)))
            df = pd.DataFrame(
                {
                    "symbol": raw["SYMBOL"].astype(str).str.strip(),
                    "name": raw["NAME OF COMPANY"].astype(str).str.strip(),
                    "series": raw["SERIES"].astype(str).str.strip(),
                    "listed": pd.to_datetime(raw["DATE OF LISTING"].astype(str).str.strip(),
                                             format="%d-%b-%Y", errors="coerce").dt.strftime("%Y-%m-%d"),
                    "isin": raw["ISIN NUMBER"].astype(str).str.strip(),
                }
            )
            log.info("NSE equity list: %d rows downloaded", len(df))
            if cfg["universe"].get("include_sme", True):
                sme = _fetch_sme_list()
                if sme is not None:
                    df = pd.concat([df, sme[~sme["symbol"].isin(set(df["symbol"]))]], ignore_index=True)
                else:                                   # keep yesterday's SME names rather than drop them
                    try:
                        old_sme = pd.read_csv(SYMBOLS_FILE, dtype=str)
                        old_sme = old_sme[old_sme["series"].isin(["SM", "ST"])]
                        df = pd.concat([df, old_sme[~old_sme["symbol"].isin(set(df["symbol"]))]], ignore_index=True)
                    except Exception:
                        pass
            DATA.mkdir(parents=True, exist_ok=True)
            df.to_csv(SYMBOLS_FILE, index=False)
        except Exception as exc:  # unexpected format
            log.warning("NSE equity list unreadable (%s) — using bundled copy", exc)
            df = None
    if df is None:
        if not SYMBOLS_FILE.exists():
            raise RuntimeError("NSE equity list unavailable and no bundled data/symbols.csv")
        df = pd.read_csv(SYMBOLS_FILE, dtype=str)
        log.warning("Using bundled symbols.csv (%d rows)", len(df))
    series = set(cfg["universe"].get("series", ["EQ"]))
    df = df[df["series"].isin(series)].copy()
    extra = cfg["universe"].get("extra_symbols") or []
    for sym in extra:
        if sym not in set(df["symbol"]):
            df.loc[len(df)] = [sym, sym, "EQ", None, None]
    df = df.drop_duplicates("symbol").reset_index(drop=True)
    return df


def _fetch_sme_list() -> pd.DataFrame | None:
    """NSE Emerge (SME platform) companies — series SM / ST. None if NSE can't be reached."""
    text = http_get(NSE_SME_URL)
    if not text:
        log.warning("NSE SME list unavailable")
        return None
    try:
        raw = _clean_cols(pd.read_csv(io.StringIO(text)))
        df = pd.DataFrame({
            "symbol": raw["SYMBOL"].astype(str).str.strip(),
            "name": raw["NAME_OF_COMPANY"].astype(str).str.strip(),
            "series": raw["SERIES"].astype(str).str.strip(),
            "listed": pd.to_datetime(raw["DATE_OF_LISTING"].astype(str).str.strip(),
                                     format="%d-%b-%y", errors="coerce").dt.strftime("%Y-%m-%d"),
            "isin": raw["ISIN_NUMBER"].astype(str).str.strip(),
        })
        log.info("NSE SME list: %d rows downloaded", len(df))
        return df
    except Exception as exc:
        log.warning("NSE SME list unreadable (%s)", exc)
        return None


def fetch_price_bands() -> dict:
    """symbol -> {"band": "5", "series": "BE"} from NSE's security list (daily price bands)."""
    cache = DATA / "price_bands.json"
    text = http_get(NSE_SECLIST_URL)
    if text:
        try:
            raw = _clean_cols(pd.read_csv(io.StringIO(text), dtype=str))
            out = {}
            for _, r in raw.iterrows():
                sym = str(r.get("Symbol", "")).strip()
                if not sym:
                    continue
                band = str(r.get("Band", "")).strip()
                out[sym] = {"band": band, "series": str(r.get("Series", "")).strip()}
            cache.write_text(json.dumps(out), encoding="utf-8")
            return out
        except Exception as exc:
            log.warning("price band list unreadable: %s", exc)
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    return {}


def fetch_index_members(max_age_days: int = 7) -> dict:
    """{"members": {index name: [symbols]}, "nse_industry": {symbol: industry}} (cached weekly)."""
    cached = None
    if INDEX_MEMBERS_FILE.exists():
        cached = json.loads(INDEX_MEMBERS_FILE.read_text(encoding="utf-8"))
        age = datetime.now(timezone.utc) - datetime.fromisoformat(cached.get("fetched", "2000-01-01T00:00:00+00:00"))
        if age < timedelta(days=max_age_days) and cached.get("members"):
            return cached
    members, industry = {}, {}
    for name, fname in INDEX_LISTS.items():
        text = http_get(NIFTY_LIST_URL.format(fname), tries=2)
        if not text:
            continue
        try:
            df = _clean_cols(pd.read_csv(io.StringIO(text), dtype=str))
            syms = df["Symbol"].astype(str).str.strip().tolist()
            members[name] = syms
            if "Industry" in df.columns:
                for s, ind in zip(syms, df["Industry"].astype(str).str.strip()):
                    industry.setdefault(s, ind)
        except Exception as exc:
            log.debug("index list %s unreadable: %s", name, exc)
    if not members and cached:
        return cached
    out = {"fetched": datetime.now(timezone.utc).isoformat(), "members": members, "nse_industry": industry}
    INDEX_MEMBERS_FILE.write_text(json.dumps(out), encoding="utf-8")
    log.info("index members: %d indices, %d symbols with an NSE industry", len(members), len(industry))
    return out


# ---------------------------------------------------------------------------
# Company metadata (sector, industry, shares) from yfinance — cached, refreshed weekly
# ---------------------------------------------------------------------------
def load_meta() -> dict:
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("meta.json corrupt — starting fresh")
    return {}


def save_meta(meta: dict) -> None:
    META_FILE.write_text(json.dumps(meta, indent=0, sort_keys=True), encoding="utf-8")


NSE_SHARES_URL = "https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{dmy}.zip"


def fetch_nse_shares(days_back: int = 7) -> int:
    """Share counts from NSE's own daily market-cap file (every NSE stock, SME included) into meta.json as
    `nse_shares`. Yahoo has none for ~290 small stocks, which used to drop them from every screen.
    Never stops the run: with no file reachable the last known counts stay."""
    import zipfile

    today = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
    for back in range(days_back):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        try:
            r = requests.get(NSE_SHARES_URL.format(dmy=day.strftime("%d%m%y")), headers=HEADERS, timeout=40)
            if not r.ok:
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))
            raw = pd.read_csv(z.open(next(n for n in z.namelist() if n.lower().startswith("mcap"))))
            raw.columns = [c.strip() for c in raw.columns]
            raw = raw[raw["Series"].astype(str).str.strip().isin(["EQ", "BE", "BZ", "SM", "ST", "SZ"])]
            n = pd.to_numeric(raw["Issue Size"], errors="coerce")
        except Exception as exc:
            log.warning("NSE share counts for %s: %s", day.date(), exc)
            continue
        if (n > 0).sum() < 1000:
            continue
        meta = load_meta()
        for s, x in zip(raw["Symbol"].astype(str).str.strip(), n):
            if x > 0:
                meta.setdefault(s, {})["nse_shares"] = int(x)
        save_meta(meta)
        log.info("share counts from NSE's file of %s: %d stocks", day.date(), int((n > 0).sum()))
        return int((n > 0).sum())
    log.warning("no NSE market-cap file reachable — keeping the last known share counts")
    return 0


def share_counts(meta: dict) -> pd.Series:
    """Shares in issue per stock: NSE's figure, else Yahoo's."""
    return pd.Series({s: (m or {}).get("nse_shares") or (m or {}).get("shares") for s, m in meta.items()}, dtype="float64")


BSE_TICKERS: dict[str, str] = {}      # BSE-only stocks: our symbol -> Yahoo's BSE quote (scrip code + .BO)


def _fetch_info(symbol: str, tries: int = 4) -> dict | None:
    """Name, sector, industry and share count from Yahoo. Retries with back-off: Yahoo answers
    a burst of requests with empty / rate-limited replies."""
    import time

    import yfinance as yf

    for attempt in range(tries):
        try:
            info = yf.Ticker(BSE_TICKERS.get(symbol, symbol + ".NS")).info or {}
            answered = True
        except Exception:                       # rate limit / network: worth another try
            info, answered = {}, False
        shares = info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
        if not shares:                          # Yahoo's quick quote often has it when the full one doesn't
            for tk in (BSE_TICKERS.get(symbol, symbol + ".NS"), symbol + ".BO"):
                try:
                    shares = getattr(yf.Ticker(tk).fast_info, "shares", None)
                except Exception:
                    shares = None
                if shares:
                    answered = True
                    break
        if info.get("sector") or shares or info.get("longName"):
            return {
                "name": info.get("longName") or info.get("shortName"),
                "sector": info.get("sector"),
                "industry": info.get("industry"),
                "shares": shares,
                "mcap": info.get("marketCap"),
                "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            }
        if answered and attempt >= 1:           # Yahoo answered twice with nothing: it has no data
            return None
        time.sleep(2 + 4 * attempt)
    return None


def refresh_meta(symbols: list[str], cfg: dict, meta: dict | None = None, workers: int = 4) -> dict:
    """Fill / refresh metadata for `symbols`; at most meta_max_per_run lookups per call."""
    import yfinance as yf

    yf.set_tz_cache_location(tempfile.mkdtemp())
    meta = meta if meta is not None else load_meta()
    max_age = timedelta(days=int(cfg["universe"].get("meta_refresh_days", 7)))
    limit = int(cfg["universe"].get("meta_max_per_run", 900))
    today = datetime.now(timezone.utc)

    def stale(sym):
        m = meta.get(sym)
        if not m:
            return True
        if not (m.get("shares") or m.get("sector")):
            # Yahoo had nothing last time: try again once a week, not every run
            tried = m.get("tried") or m.get("ts")
            if not tried:
                return True
            try:
                return today - datetime.fromisoformat(tried).replace(tzinfo=timezone.utc) > max_age
            except ValueError:
                return True
        if not m.get("ts"):
            return True
        try:
            return today - datetime.fromisoformat(m["ts"]).replace(tzinfo=timezone.utc) > max_age
        except ValueError:
            return True

    # never-fetched first, then the oldest
    todo = [s for s in symbols if s not in meta or set(meta[s]) <= {"nse_shares"}]
    n_new = len(todo)                   # brand-new listings are always looked up, whatever the budget
    first = set(todo)
    todo += sorted([s for s in symbols if s in meta and s not in first and stale(s)], key=lambda s: meta[s].get("ts", ""))
    todo = todo[:limit]
    if not todo:
        return meta
    import time
    budget = float(cfg["universe"].get("meta_time_budget_sec", 0)) or float("inf")
    t0 = time.time()
    log.info("metadata: %d symbols due for refresh (time budget %ss)", len(todo),
             "none" if budget == float("inf") else int(budget))
    done = tried = 0
    chunk = workers * 6
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(0, len(todo), chunk):
            if i >= n_new and time.time() - t0 > budget:
                log.info("metadata: time budget used — the other %d wait for the next run", len(todo) - i)
                break
            part = todo[i:i + chunk]
            futs = {pool.submit(_fetch_info, s): s for s in part}
            for fut in as_completed(futs):
                sym = futs[fut]
                res = fut.result()
                tried += 1
                if res:
                    old = meta.get(sym, {})
                    # keep old values when Yahoo returns blanks
                    for k, v in res.items():
                        if v in (None, "") and old.get(k) not in (None, ""):
                            res[k] = old[k]
                    if old.get("nse_shares"):
                        res["nse_shares"] = old["nse_shares"]
                    meta[sym] = res
                    done += 1
                else:
                    meta.setdefault(sym, {})["tried"] = today.strftime("%Y-%m-%d")
            if tried % 240 < chunk:
                save_meta(meta)
    log.info("metadata: %d/%d refreshed in %.0fs", done, tried, time.time() - t0)
    save_meta(meta)
    return meta

"""Every bar since 2024 against the exchange's own daily file.

Most of the older history comes from Yahoo. What was wrong with it on the live site on 26 Dec 2026:
  * older prices joined on at a close that was not the official one, so all of them were off by one factor (RTL and
    ECOLINE 4%, FUSIONCX 0.9%);
  * a rights issue applied only to the days just before the ex-date (CAMLINFINE 11-17 Dec 2026);
  * closes that are not the official ones (2 May 2025: 1,500 stocks);
  * single days without a bar, shown flat (ETERNAL on 11 and 15 Apr 2025, SERVOTECH 14-17 Jan 2025).

A stock's scale (our price / the exchange's) may only change on the ex-date of a corporate action (actions.py). So the
scale is known for every day, and each bar has to be the exchange's bar on that scale. match() puts it there."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from . import data as d
from .config import DATA

log = logging.getLogger("scanner.exchange")
FILE = DATA / "nse_days.parquet"
SINCE = "2024-01-01"
TOL = 0.0015
SMALL = (0.9, 1.6)          # older scale / newer scale. Outside it: a split nobody announced to us, never an error of Yahoo's
OHLC = ["open", "high", "low", "close"]


def load(sessions, offline: bool = False) -> pd.DataFrame:
    """NSE's bars of these sessions. Days read once are kept in data/nse_days.parquet."""
    want = pd.DatetimeIndex(sorted({pd.Timestamp(x) for x in sessions if pd.Timestamp(x) >= pd.Timestamp(SINCE)}))
    old = pd.read_parquet(FILE) if FILE.exists() else None
    todo = [x for x in want if old is None or x not in set(old["date"].unique())]
    if todo and not offline:
        with ThreadPoolExecutor(8) as ex:
            got = list(ex.map(d.bhavcopy_any, todo))
        lost = [f"{x:%Y-%m-%d}" for x, b in zip(todo, got) if b is None or not len(b)]
        if lost:
            log.warning("no exchange file for %d sessions (%s): their bars stay as they are", len(lost), ", ".join(lost[:5]))
        new = [b[["date", "symbol", "isin", *OHLC, "volume", "prev"]] for b in got if b is not None and len(b)]
        if new:
            new = pd.concat(new, ignore_index=True)
            for c in (*OHLC, "volume", "prev"):
                new[c] = pd.to_numeric(new[c], errors="coerce").astype("float64")
            new["date"] = pd.to_datetime(new["date"])
            new[["symbol", "isin"]] = new[["symbol", "isin"]].astype(str)
            old = new if old is None else pd.concat([old, new], ignore_index=True)
            DATA.mkdir(parents=True, exist_ok=True)
            old.to_parquet(FILE, index=False, compression="zstd")
            log.info("exchange files: %d sessions read", len(todo) - len(lost))
    if old is None:
        return pd.DataFrame(columns=["date", "symbol", "isin", *OHLC, "volume", "prev"])
    return old[old["date"].isin(want)].reset_index(drop=True)


def renamed(nse: pd.DataFrame, symbols: set) -> tuple[pd.DataFrame, dict]:
    """(rows with a stock's earlier symbol (ZOMATO) under today's (ETERNAL), {earlier: today's}): the same ISIN, before
    the new symbol's first day."""
    now = nse[nse["symbol"].isin(symbols)]
    first = now.groupby("symbol")["date"].min()
    owner = now.drop_duplicates("isin").set_index("isin")["symbol"]
    before = nse[~nse["symbol"].isin(symbols)]
    s = before["isin"].map(owner)
    ok = s.notna() & (before["date"] < s.map(first))
    alias = dict(zip(before.loc[ok, "symbol"], s[ok]))
    return pd.concat([now, before[ok].assign(symbol=s[ok])], ignore_index=True).drop_duplicates(["symbol", "date"]), alias


def scales(days: np.ndarray, k: np.ndarray, breaks: np.ndarray) -> np.ndarray | None:
    """The scale each day should have, from our scale `k` (our close / the exchange's), newest to oldest. breaks[i]:
    a corporate action between day i and the day after it. None when the newest prices are not on the exchange's scale."""
    n = len(k)
    if abs(k[-1] - 1) > TOL and np.all(np.abs(k[-3:] / k[-1] - 1) <= TOL):
        return None                                             # (another company under the same name)
    out, cur = np.empty(n), 1.0
    for i in range(n - 1, -1, -1):
        r = k[i] / cur
        if abs(r - 1) > TOL:
            big = not SMALL[0] <= r <= SMALL[1]
            if big or (i < n - 1 and breaks[i]):
                level = float(np.median(k[max(0, i - 4):i + 1]))    # one odd bar beside the ex-date is not the level
                if abs(level / cur - 1) > TOL:
                    cur = level
        out[i] = cur
    return out


def match(df: pd.DataFrame, nse: pd.DataFrame, events: set, symbols: set) -> tuple[pd.DataFrame, dict]:
    """(bars that agree with the exchange, {symbol: [(day, factor)]} for the histories moved as a whole)."""
    nse = nse[(nse["close"] > 0) & (nse["volume"] > 0)]
    symbols = symbols & set(df["symbol"].unique())
    if not nse["symbol"].isin(symbols).any():
        return df, {}
    nse, alias = renamed(nse, symbols)
    df = df.sort_values(["symbol", "date"], kind="stable").reset_index(drop=True)
    for c in (*OHLC, "volume"):
        df[c] = df[c].astype("float64")
    nse = nse[nse["date"] <= df["date"].max()].sort_values(["symbol", "date"], kind="stable").reset_index(drop=True)
    ex_days: dict[str, list] = {}
    for key in events:
        s, _, day = key.partition("|")
        ex_days.setdefault(alias.get(s, s), []).append(np.datetime64(day, "ns"))
    first = df.groupby("symbol", sort=False).indices
    vals = {c: df[c].to_numpy(copy=True) for c in (*OHLC, "volume")}
    dates = df["date"].to_numpy().astype("datetime64[ns]")
    nd = nse["date"].to_numpy().astype("datetime64[ns]")
    nv = {c: nse[c].to_numpy() for c in (*OHLC, "volume", "prev")}
    adds, moved, n_bars, n_stocks, skipped = [], {}, 0, 0, []
    for s, at in nse.groupby("symbol", sort=False).indices.items():
        ix = first.get(s)
        if ix is None:
            continue
        mine, theirs = dates[ix], nd[at]
        _, a, b = np.intersect1d(mine, theirs, return_indices=True)
        if len(a) < 3:
            continue
        i, j = ix[a], at[b]
        k = vals["close"][i] / nv["close"][j]
        cuts = np.array(sorted(ex_days.get(s, [])), dtype="datetime64[ns]")
        between = lambda lo, hi: np.searchsorted(cuts, hi, side="right") > np.searchsorted(cuts, lo, side="right")   # in (lo, hi]
        t = mine[a]
        rebased = np.zeros(len(a), dtype=bool)
        cont = np.diff(b) == 1                                    # NSE's own previous close was changed that day
        rebased[:-1] = cont & (np.abs(nv["prev"][j][1:] / nv["close"][j][:-1] - 1) > TOL)
        breaks = rebased | np.append(between(t[:-1], t[1:]), False)
        K = scales(t, k, breaks)
        if K is None:
            skipped.append(s)
            continue
        off = np.zeros(len(a), dtype=bool)
        for c in OHLC:
            w = nv[c][j] * K
            off |= (np.abs(vals[c][i] - w) > np.maximum(TOL * w, 0.003 * K)) & (w > 0)
        off |= np.abs(vals["volume"][i] * K / nv["volume"][j] - 1) > 0.02
        # the history from before the first common day hangs on the level of the first days
        head = k[:10]
        g = 1.0
        steady = np.mean(np.abs(head / np.median(head) - 1) <= TOL / 3) >= 0.8     # (BSE's prices of a thin stock are not)
        if steady and np.all(K[:min(len(head), 5)] == K[0]):
            g = float(K[0] / np.median(head))
        if abs(g - 1) > TOL:
            old = ix[mine < t[0]]
            for c in OHLC:
                vals[c][old] *= g
            vals["volume"][old] /= g
            moved[s] = [(pd.Timestamp(t[0]), g)]
        for c in OHLC:
            vals[c][i[off]] = (nv[c][j] * K)[off]
        vals["volume"][i[off]] = np.round((nv["volume"][j] / K)[off])
        # days we have no bar of
        gone = np.setdiff1d(np.arange(len(at)), b)
        gone = gone[(theirs[gone] > mine[0]) & (theirs[gone] < mine[-1])]
        n_new = 0
        if len(gone):
            nx = np.searchsorted(t, theirs[gone])
            for q, p in zip(gone, nx):
                if p < len(t) and not between(theirs[q], t[p]):
                    f = K[p]
                elif 0 < p and not between(t[p - 1], theirs[q]):
                    f = K[p - 1]
                else:
                    continue
                r = at[q]
                adds.append((pd.Timestamp(theirs[q]), s, *(nv[c][r] * f for c in OHLC), round(nv["volume"][r] / f)))
                n_new += 1
        n_bars += int(off.sum())
        n_stocks += bool(off.any() or n_new or s in moved)
    for c in (*OHLC, "volume"):
        df[c] = vals[c]
    if adds:
        df = pd.concat([df, pd.DataFrame(adds, columns=["date", "symbol", *OHLC, "volume"])], ignore_index=True)
        df = df.sort_values(["symbol", "date"], kind="stable").reset_index(drop=True)
    log.info("matched with the exchange's files: %d bars corrected, %d missing bars added, %d histories moved, in %d stocks%s",
             n_bars, len(adds), len(moved), n_stocks, f"; left alone: {', '.join(skipped[:8])}" if skipped else "")
    return df, moved


def repair(df: pd.DataFrame, symbols, offline: bool = False) -> tuple[pd.DataFrame, dict]:
    """match() on what a run holds. The price cache is not touched, and a failure leaves the bars as they were."""
    from . import actions
    try:
        per_day = df[~df["symbol"].astype(str).str.startswith("^")].groupby("date").size()
        return match(df, load(per_day.index[per_day > 50], offline), actions.load()["ex"], set(symbols))
    except Exception as exc:
        log.warning("bars not compared with the exchange's files this run: %s", exc)
        return df, {}

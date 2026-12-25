"""Panel indicators: every stock, every day, as wide DataFrames (dates x symbols).

All moving averages are simple unless named ema*. Prices are split-adjusted (not dividend-adjusted)
closes, so pivots match the prices you see on an exchange chart.
"""
from __future__ import annotations

import logging
from functools import cached_property

import numpy as np
import pandas as pd

log = logging.getLogger("scanner.indicators")

SMA_LENS = (10, 20, 50, 100, 150, 200)
EMA_LENS = (10, 20, 21, 50, 200)


class Panel:
    """Lazily computed indicator panels over the price panels."""

    def __init__(self, prices: dict[str, pd.DataFrame], cfg: dict, shares: pd.Series | None = None,
                 ath_before: dict | None = None, bse_value: pd.DataFrame | None = None,
                 nse_first: pd.Series | None = None):
        self.cfg = cfg
        # BSE traded value (₹ cr, dates x symbols) and each stock's first NSE day: bars before it
        # come from BSE, so their own close x volume already is BSE's traded value
        self.bse_value = bse_value
        self.nse_first = nse_first
        self.open = prices["open"]
        self.high = prices["high"]
        self.low = prices["low"]
        self.close = prices["close"]
        # a stock's missing sessions (suspensions, data gaps) carry the last close forward so that
        # a single gap does not blank its moving averages for the next 200 days
        self.closef = self.close.ffill()
        self.volume = prices["volume"].fillna(0)
        self.dates = self.close.index
        self.symbols = list(self.close.columns)
        self.shares = (shares if shares is not None else pd.Series(dtype=float)).reindex(self.symbols)
        self.ath_before = ath_before or {}
        self._cache: dict[str, pd.DataFrame] = {}

    # ------------------------------------------------------------------ basics
    def sma(self, n: int) -> pd.DataFrame:
        k = f"sma{n}"
        if k not in self._cache:
            mp = 1 if self.cfg["indicators"].get("ma_partial_history", False) else n
            self._cache[k] = self.closef.rolling(n, min_periods=mp).mean()
        return self._cache[k]

    def ema(self, n: int) -> pd.DataFrame:
        k = f"ema{n}"
        if k not in self._cache:
            mp = 1 if self.cfg["indicators"].get("ma_partial_history", False) else n
            self._cache[k] = self.closef.ewm(span=n, adjust=False, min_periods=mp).mean()
        return self._cache[k]

    def line(self, name: str) -> pd.DataFrame:
        """'sma50' / 'ema21' -> panel."""
        kind, n = name[:3], int(name[3:])
        return self.sma(n) if kind == "sma" else self.ema(n)

    @cached_property
    def prev_close(self) -> pd.DataFrame:
        return self.closef.shift(1)

    @cached_property
    def true_range(self) -> pd.DataFrame:
        pc = self.prev_close
        tr = np.maximum(self.high - self.low, np.maximum((self.high - pc).abs(), (self.low - pc).abs()))
        return tr.where(pc.notna(), self.high - self.low)

    @cached_property
    def atr14(self) -> pd.DataFrame:
        return self.true_range.rolling(14, min_periods=10).mean()

    @cached_property
    def atr1050(self) -> pd.DataFrame:
        tr = self.true_range
        return tr.rolling(10, min_periods=7).mean() / tr.rolling(50, min_periods=35).mean()

    @cached_property
    def hi52(self) -> pd.DataFrame:
        return self.high.rolling(252, min_periods=1).max()

    @cached_property
    def lo52(self) -> pd.DataFrame:
        return self.low.rolling(252, min_periods=1).min()

    @cached_property
    def from_high(self) -> pd.DataFrame:
        """% below the 52-week high close (0 = at the high). BananaPatterns measures it on closes:
        HDFIRE's 321.55 close is 1.17% under its 325.35 high close, not 5.4% under the 340 intraday high."""
        hc = self.close.rolling(252, min_periods=1).max()
        return (hc - self.close) / hc * 100

    @cached_property
    def above_low(self) -> pd.DataFrame:
        return (self.close / self.lo52 - 1) * 100

    @cached_property
    def ath_close(self) -> pd.DataFrame:
        """Highest close ever (including monthly history before the daily data starts)."""
        cm = self.close.cummax()
        pre = pd.Series({s: (v[1] if v else np.nan) for s, v in self.ath_before.items()}).reindex(self.symbols)
        return np.maximum(cm.fillna(0), pre.fillna(0).values[None, :]).where(cm.notna())

    @cached_property
    def from_ath(self) -> pd.DataFrame:
        return (self.ath_close - self.close) / self.ath_close * 100

    @cached_property
    def turnover_cr(self) -> pd.DataFrame:
        """Daily traded value, ₹ crore — NSE and BSE added together (BananaPatterns' measure)."""
        own = self.close * self.volume / 1e7
        if self.bse_value is None:
            return own
        b = self.bse_value.reindex(index=self.dates, columns=self.symbols)
        if self.nse_first is not None:
            first = pd.to_datetime(self.nse_first.reindex(self.symbols), errors="coerce")
            on_nse = pd.DataFrame(self.dates.values[:, None] >= first.values[None, :].astype("datetime64[ns]"),
                                  index=self.dates, columns=self.symbols)
            b = b.where(on_nse)
        return own.add(b.where(own.notna()), fill_value=0).where(own.notna())

    @cached_property
    def turn_med20(self) -> pd.DataFrame:
        return self.turnover_cr.rolling(20, min_periods=10).median()

    @cached_property
    def turn_med_liq(self) -> pd.DataFrame:
        """Median daily turnover used for the liquidity floor (window: universe.liquidity_sessions)."""
        n = int(self.cfg["universe"].get("liquidity_sessions", 20))
        return self.turnover_cr.rolling(n, min_periods=max(5, n // 2)).median()

    @cached_property
    def vol_med20(self) -> pd.DataFrame:
        n = int(self.cfg["indicators"].get("relvol_median_sessions", 20))
        return self.volume.rolling(n, min_periods=max(5, n // 2)).median().shift(1)

    @cached_property
    def relvol(self) -> pd.DataFrame:
        return self.volume / self.vol_med20.replace(0, np.nan)

    @cached_property
    def vol1050(self) -> pd.DataFrame:
        v = self.volume
        return v.rolling(10, min_periods=10).mean() / v.rolling(50, min_periods=50).mean().replace(0, np.nan)

    @cached_property
    def ud50(self) -> pd.DataFrame:
        n = int(self.cfg["indicators"].get("updown_sessions", 50))
        up = self.volume.where(self.close > self.prev_close, 0)
        dn = self.volume.where(self.close < self.prev_close, 0)
        return up.rolling(n, min_periods=n // 2).sum() / dn.rolling(n, min_periods=n // 2).sum().replace(0, np.nan)

    @cached_property
    def listed_sessions(self) -> pd.DataFrame:
        return self.close.notna().cumsum().where(self.close.notna())

    @cached_property
    def listed_days(self) -> pd.DataFrame:
        """Calendar days since the first bar. BananaPatterns' "weeks listed" are calendar weeks: KSH International
        (listed 23 Dec 2025) left its IPO base screen between 4 and 11 Dec 2026, at 50 weeks."""
        has = self.close.notna()
        day = pd.Series((self.dates - self.dates[0]).days.astype(float), index=self.dates)
        first = has.idxmax().map(day)
        return pd.DataFrame(day.to_numpy()[:, None] - first.to_numpy(dtype=float)[None, :], index=self.dates, columns=self.symbols).where(has)

    @cached_property
    def mcap_cr(self) -> pd.DataFrame:
        """Market cap in ₹ crore = today's share count x close (approximate further back)."""
        return self.close * (self.shares.values[None, :] / 1e7)

    # ------------------------------------------------------------------ RS rating
    @cached_property
    def weighted_return(self) -> pd.DataFrame:
        """The return the RS rating ranks. As on BananaPatterns, a stock needs every lookback (a full year of prices),
        and a stock that stops trading stays in the ranking, at its last close, for `rs_active_sessions`."""
        ind = self.cfg["indicators"]
        c = self.closef
        wr = sum(float(w) * (c / c.shift(int(n)) - 1) for n, w in ind["rs_weights"].items())
        active = self.close.notna().rolling(int(ind.get("rs_active_sessions", 252)), min_periods=1).sum() > 0
        return wr.where(active)

    @staticmethod
    def _rating(below, n):
        """1-99 from the number of stocks below and the number ranked (the small amount guards float noise)."""
        return (1 + np.floor(98 * below / n + 1e-9)).clip(1, 99)

    @cached_property
    def rs(self) -> pd.DataFrame:
        """RS rating 1-99: the share of all ranked stocks this one beats that day (matches BananaPatterns' numbers)."""
        wr = self.weighted_return
        return self._rating(wr.rank(axis=1, method="min").sub(1), wr.notna().sum(axis=1).replace(0, np.nan).to_numpy()[:, None])

    def rs_of(self, wr_series: pd.Series) -> pd.Series:
        """RS rating of an outside series (an index) against the stock universe, day by day."""
        wr_all = self.weighted_return.reindex(wr_series.index)
        out = pd.Series(np.nan, index=wr_series.index)
        vals = wr_all.to_numpy()
        for i, x in enumerate(wr_series):
            if not np.isfinite(x):
                continue
            row = vals[i]
            row = row[np.isfinite(row)]
            if len(row) < 50:
                continue
            out.iloc[i] = self._rating((row < x).sum(), len(row))
        return out

    @cached_property
    def rs_mom(self) -> pd.DataFrame:
        n = int(self.cfg["indicators"].get("rs_momentum_sessions", 21))
        return self.rs - self.rs.shift(n)

    def quadrant(self, rs: pd.Series, mom: pd.Series) -> pd.Series:
        split = float(self.cfg["indicators"].get("quadrant_rs_split", 50))
        q = np.where(rs >= split, np.where(mom >= 0, "pow", "cool"), np.where(mom >= 0, "turn", "fall"))
        return pd.Series(q, index=rs.index).where(rs.notna() & mom.notna())

    # ------------------------------------------------------------------ trend template
    @cached_property
    def trend_template(self) -> pd.DataFrame:
        c = self.close
        s50, s150, s200 = self.sma(50), self.sma(150), self.sma(200)
        ok = (c > s50) & (s50 > s150) & (s150 > s200) & (s200 > s200.shift(20))
        ok &= (c >= 1.3 * self.lo52) & (c >= 0.75 * self.hi52) & (self.rs >= 70)
        return ok

    @cached_property
    def confirmed_uptrend(self) -> pd.DataFrame:
        """Breadth's 'confirmed uptrend': above the 150 & 200-day SMAs, 150 above 200."""
        s150, s200 = self.sma(150), self.sma(200)
        return (self.close > s150) & (self.close > s200) & (s150 > s200)

    # ------------------------------------------------------------------ floors
    def liquid(self, turnover_cr: float | None = None, mcap_cr: float | None = None,
               min_price: float | None = None) -> pd.DataFrame:
        u = self.cfg["universe"]
        t = u["min_turnover_cr"] if turnover_cr is None else turnover_cr
        m = u["min_mcap_cr"] if mcap_cr is None else mcap_cr
        p = u["min_price"] if min_price is None else min_price
        mc = self.mcap_cr
        ok = (self.close >= p) & (self.turn_med_liq >= t)
        if u.get("unknown_mcap", "fail") == "fail":
            ok &= mc >= m                     # no share count -> no market cap -> fails the floor (as BananaPatterns)
        else:
            ok &= (mc >= m) | mc.isna()      # unknown share count: judge on turnover alone
        return ok

    def drop(self, *keys: str) -> None:
        for k in keys:
            self._cache.pop(k, None)
            self.__dict__.pop(k, None)


def stock_arrays(p: Panel, sym: str, lines=("sma10", "sma20", "sma50", "sma150", "sma200")) -> dict:
    """Per-stock numpy arrays (trimmed to the days it traded) for the base engine."""
    c = p.close[sym]
    ok = c.notna().to_numpy()
    if not ok.any():
        return {}
    first = int(np.argmax(ok))
    sl = slice(first, None)
    arr = {
        "dates": p.dates[sl],
        "o": p.open[sym].to_numpy()[sl],
        "h": p.high[sym].to_numpy()[sl],
        "l": p.low[sym].to_numpy()[sl],
        "c": c.to_numpy()[sl],
        "v": p.volume[sym].to_numpy()[sl],
    }
    # forward-fill gaps (untraded days inside the history) so the engine sees continuous bars
    c_ = pd.Series(arr["c"]).ffill().to_numpy()
    for k in ("o", "h", "l"):
        a = arr[k]
        arr[k] = np.where(np.isfinite(a), a, c_)
    arr["c"] = c_
    arr["v"] = np.nan_to_num(arr["v"], nan=0.0)
    for name in lines:
        arr[name] = p.line(name)[sym].to_numpy()[sl]
    arr["atr14"] = p.atr14[sym].to_numpy()[sl]
    return arr

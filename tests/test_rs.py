"""RS rating: who is ranked, and the 1-99 scale (no network)."""
import numpy as np
import pandas as pd

from scanner.config import load_config
from scanner.data import really_delisted
from scanner.indicators import Panel


def _panel(close: pd.DataFrame) -> Panel:
    return Panel({k: close for k in ("open", "high", "low", "close", "volume")}, load_config())


def test_rating_is_the_share_of_stocks_beaten():
    days = pd.bdate_range("2024-01-01", periods=300)
    up = np.linspace(0, 1, 300)[:, None]
    close = pd.DataFrame(100 * (1 + up * np.arange(100) / 100), index=days, columns=[f"S{i}" for i in range(100)])
    rs = _panel(close).rs.iloc[-1]
    assert rs["S0"] == 1 and rs["S99"] == 1 + int(98 * .99) and rs["S50"] == 50


def test_young_and_long_dead_stocks_are_not_ranked():
    days = pd.bdate_range("2023-01-02", periods=600)
    close = pd.DataFrame(100.0 + np.arange(600)[:, None] * np.arange(1, 6) / 50, index=days, columns=list("ABCDE"))
    close.loc[days[:400], "B"] = np.nan        # listed 200 sessions ago: not a full year
    close.loc[days[300:], "C"] = np.nan        # stopped trading 300 sessions ago
    close.loc[days[500:], "D"] = np.nan        # stopped 100 sessions ago: still ranked
    rs = _panel(close).rs.iloc[-1]
    assert rs[["B", "C"]].isna().all() and rs[["A", "D", "E"]].notna().all()


def test_index_uses_the_same_scale():
    days = pd.bdate_range("2024-01-01", periods=300)
    close = pd.DataFrame(100 * (1 + np.linspace(0, 1, 300)[:, None] * np.arange(60) / 60), index=days, columns=[f"S{i}" for i in range(60)])
    p = _panel(close)
    assert (p.rs_of(p.weighted_return["S42"].iloc[-5:]) == p.rs["S42"].iloc[-5:]).all()


def test_funds_are_not_delisted_companies():
    d = pd.DataFrame({"symbol": ["GOLDFUND", "GOLDFUND", "DEADCO"], "date": pd.to_datetime(["2026-12-10", "2026-12-11", "2020-01-01"])})
    assert set(really_delisted(d)["symbol"]) == {"DEADCO"}

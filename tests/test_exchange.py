"""Every bar against the exchange's own file (scanner/exchange.py)."""
import numpy as np
import pandas as pd

from scanner import actions, exchange as e

DAYS = pd.bdate_range("2026-01-05", periods=40)


def frames(ours_scale, nse_symbol="AAA", seed=1):
    """(our bars = the exchange's × ours_scale, the exchange's bars)."""
    c = 100 * np.cumprod(1 + np.random.default_rng(seed).normal(0, 0.01, len(DAYS))).round(4)
    c = c.round(2)
    nse = pd.DataFrame({"date": DAYS, "symbol": nse_symbol, "isin": "INE000A01010", "open": c - 0.5, "high": c + 1.0,
                        "low": c - 1.0, "close": c, "volume": 1000.0, "prev": np.r_[c[0], c[:-1]]})
    k = np.asarray(ours_scale, dtype=float)
    ours = nse.drop(columns=["isin", "prev"]).assign(symbol="AAA")
    for x in ("open", "high", "low", "close"):
        ours[x] = ours[x] * k
    ours["volume"] = ours["volume"] / k
    return ours, nse


def scale_of(out, nse):
    return (out.set_index("date")["close"] / nse.set_index("date")["close"]).round(4).tolist()


def test_a_history_joined_on_at_a_wrong_close_is_moved_back():
    ours, nse = frames([0.9658] * 25 + [1.0] * 15)
    before = ours.iloc[[0]].assign(date=pd.Timestamp("2020-01-01"), close=96.58, open=96.58, high=96.58, low=96.58)
    out, moved = e.match(pd.concat([before, ours]), nse, set(), {"AAA"})
    assert np.isclose(out["close"].iloc[0], 100.0)                       # also what lies before the exchange's files
    assert scale_of(out.iloc[1:], nse) == [1.0] * 40
    assert np.isclose(moved["AAA"][0][1], 1 / 0.9658)


def test_a_bonus_or_rights_issue_keeps_its_scale():
    for k in (0.5, 0.9695):
        ours, nse = frames([k] * 25 + [1.0] * 15)
        out, moved = e.match(ours, nse, {f"AAA|{DAYS[25]:%Y-%m-%d}"}, {"AAA"})
        assert scale_of(out, nse) == [k] * 25 + [1.0] * 15 and not moved
    ours, nse = frames([0.2] * 25 + [1.0] * 15)                          # a split nobody announced is no error either
    assert scale_of(e.match(ours, nse, set(), {"AAA"})[0], nse) == [0.2] * 25 + [1.0] * 15


def test_a_rights_issue_reaches_the_whole_history():
    ours, nse = frames([1.0] * 20 + [0.95] * 5 + [1.0] * 15)             # Yahoo: only the last week before the ex-date
    out, moved = e.match(ours, nse, {f"AAA|{DAYS[25]:%Y-%m-%d}"}, {"AAA"})
    assert scale_of(out, nse) == [0.95] * 25 + [1.0] * 15
    assert np.isclose(moved["AAA"][0][1], 0.95)


def test_wrong_and_missing_bars_come_from_the_exchange():
    ours, nse = frames([0.5] * 25 + [1.0] * 15)
    ours.loc[10, "close"] *= 1.01
    ours.loc[30, ["high", "volume"]] = [500.0, 10.0]
    ours = ours.drop(index=[5, 6, 24, 25, 35])                           # 24 / 25: both sides of the ex-date
    out, moved = e.match(ours, nse, {f"AAA|{DAYS[25]:%Y-%m-%d}"}, {"AAA"})
    assert out["date"].tolist() == list(DAYS) and not moved
    assert scale_of(out, nse) == [0.5] * 25 + [1.0] * 15
    assert out["high"].iloc[30] == nse["high"].iloc[30] and out["volume"].iloc[30] == 1000
    assert out["volume"].iloc[5] == 2000


def test_no_bar_is_added_outside_the_stocks_own_history():
    ours, nse = frames([1.0] * 40)
    assert len(e.match(ours.iloc[5:30], nse, set(), {"AAA"})[0]) == 25


def test_an_earlier_symbol_counts_with_its_actions():
    ours, nse = frames([0.95] * 10 + [1.0] * 30)
    nse.loc[:19, "symbol"] = "OLD"                                       # renamed on day 20
    out, _ = e.match(ours, nse, {f"OLD|{DAYS[10]:%Y-%m-%d}"}, {"AAA"})
    assert scale_of(out, nse) == [0.95] * 10 + [1.0] * 30


def test_another_company_or_another_exchange_is_left_alone():
    ours, nse = frames([0.15] * 40)                                      # same name, other company
    out, moved = e.match(ours, nse, set(), {"AAA"})
    assert scale_of(out, nse) == [0.15] * 40 and not moved
    ours, nse = frames([0.97] * 25 + [1.0] * 15)                         # not a stock of the NSE list
    assert scale_of(e.match(ours, nse, set(), set())[0], nse) == [0.97] * 25 + [1.0] * 15


def test_a_failure_leaves_the_bars_as_they_were(monkeypatch):
    ours, _ = frames([1.0] * 40)
    monkeypatch.setattr(e, "load", lambda *a: (_ for _ in ()).throw(OSError("no network")))
    out, moved = e.repair(ours, ["AAA"])
    assert out is ours and moved == {}


def test_days_read_once_are_kept(tmp_path, monkeypatch):
    _, nse = frames([1.0] * 40)
    asked = []

    def one_day(day):
        asked.append(day)
        return None if day == DAYS[3] else nse[nse["date"] == day].copy()
    monkeypatch.setattr(e, "FILE", tmp_path / "n.parquet")
    monkeypatch.setattr(e, "DATA", tmp_path)
    monkeypatch.setattr(e.d, "bhavcopy_any", one_day)
    assert len(e.load(DAYS[:6])) == 5 and len(asked) == 6
    asked.clear()
    assert len(e.load(DAYS[:7])) == 6 and set(asked) == {DAYS[3], DAYS[6]}     # the unread day is asked for again


def test_ex_dates_of_both_file_formats():
    head = "SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE\n"
    row = "EQ,{},X Limited,{d}, , ,{d}, , ,{} \n"
    text = head + row.format("UPL", "RIGHTS 1:8 @PRM RS 358/-", d="26/11/2024") + row.format("JTEKTINDIA", "RIGHTS1:11 @PRM RS107.10", d="2025-07-25") \
        + row.format("BDL", "FVSPLT FRM RS 10 TO RS 5", d="24/05/2024") + row.format("TCS", "INTDIV - RS 10 PER SH", d="2026-01-16")
    assert actions.ex_dates(text) == {"UPL|2024-11-26", "JTEKTINDIA|2025-07-25", "BDL|2024-05-24"}

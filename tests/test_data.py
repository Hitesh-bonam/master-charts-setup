"""Price-cache update rules (no network: downloads are faked)."""
import numpy as np
import pandas as pd

from scanner import data


def _bars(sym, days, close):
    return pd.DataFrame({"date": pd.to_datetime(days), "symbol": sym, "open": close, "high": close,
                         "low": close, "close": close, "volume": 1000.0})


def test_blank_yahoo_bar_keeps_cached_bar(monkeypatch, tmp_path):
    days = pd.bdate_range("2026-11-02", "2026-12-11")
    syms = [f"S{i}" for i in range(60)]
    cached = pd.concat([_bars(s, days, 100.0) for s in syms] + [_bars("^NSEI", days, 25000.0)], ignore_index=True)
    # Yahoo now: the last day comes back with no prices, the day before with a corrected close
    def fake_download(symbols, cfg, start=None, **kw):
        recent = days[days >= start]
        out = []
        for s in symbols:
            c = 25000.0 if s.startswith("^") else 100.0
            f = _bars(s, recent, c)
            f.loc[f["date"] == recent[-2], "close"] = c + 1
            f.loc[f["date"] == recent[-1], ["open", "high", "low", "close"]] = np.nan
            out.append(f)
        return pd.concat(out, ignore_index=True), []

    saved = {}
    monkeypatch.setattr(data, "SPECIAL_FILE", tmp_path / "special.json")
    monkeypatch.setattr(data, "SPLIT_FILE", tmp_path / "splits.json")
    monkeypatch.setattr(data, "bhavcopy_any", lambda d: pd.DataFrame(columns=["date", "symbol", *data.FIELDS, "prev"]))
    monkeypatch.setattr(data, "download", fake_download)
    monkeypatch.setattr(data, "load_prices", lambda: cached.copy())
    monkeypatch.setattr(data, "save_prices", lambda df: saved.setdefault("df", df))
    monkeypatch.setattr(data, "FAILED_FILE", tmp_path / "failed.txt")
    monkeypatch.setattr(data, "INDICES", {"^NSEI": "Nifty 50"})
    cfg = {"data": {"start": "2026-01-01", "update_lookback_days": 7, "nse_fill": False, "daily_source": "yahoo"}}
    df = data.update_prices(syms, cfg)
    last = df[df["date"] == days[-1]]
    assert len(last) == len(syms) + 1                       # nothing lost on the blank day
    assert (last.loc[last["symbol"] == "S0", "close"] == 100.0).all()
    prev = df[(df["date"] == days[-2]) & (df["symbol"] == "S0")]
    assert prev["close"].iloc[0] == 101.0                    # a real correction is applied
    assert df["date"].max() == days[-1]


def test_nse_daily_update_and_split(monkeypatch, tmp_path):
    days = pd.bdate_range("2026-11-02", "2026-12-10")
    syms = [f"S{i}" for i in range(60)]
    cached = pd.concat([_bars(s, days, 100.0) for s in syms] + [_bars("^NSEI", days, 25000.0)], ignore_index=True)
    new_day = pd.Timestamp("2026-12-11")

    def fake_bhav(d):
        d = pd.Timestamp(d)
        if d not in (days[-1], new_day):
            return pd.DataFrame(columns=["date", "symbol", *data.FIELDS, "prev"])
        b = pd.concat([_bars(s, [d], 100.0) for s in syms], ignore_index=True)
        b["prev"] = 100.0
        if d == new_day:                                     # S7 had a 1:2 split: NSE halves its previous close
            b.loc[b["symbol"] == "S7", ["open", "high", "low", "close", "prev"]] = 50.0
        return b

    full = {}

    def fake_download(symbols, cfg, start=None, **kw):
        full["syms"] = list(symbols)
        return pd.concat([_bars(s, pd.bdate_range(start, new_day), 50.0) for s in symbols], ignore_index=True), []

    monkeypatch.setattr(data, "bhavcopy", fake_bhav)
    monkeypatch.setattr(data, "SPECIAL_FILE", tmp_path / "special.json")
    monkeypatch.setattr(data, "SPLIT_FILE", tmp_path / "splits.json")
    monkeypatch.setattr(data, "nse_index_closes", lambda d: _bars("^NSEI", [d], 25100.0))
    monkeypatch.setattr(data, "now_ist", lambda: pd.Timestamp("2026-12-11 20:00"))
    monkeypatch.setattr(data, "download", fake_download)
    monkeypatch.setattr(data, "load_prices", lambda: cached.copy())
    monkeypatch.setattr(data, "save_prices", lambda df: None)
    monkeypatch.setattr(data, "FAILED_FILE", tmp_path / "failed.txt")
    monkeypatch.setattr(data, "INDICES", {"^NSEI": "Nifty 50"})
    df = data.update_prices(syms, {"data": {"start": "2026-11-02"}})
    assert df["date"].max() == new_day
    assert len(df[df["date"] == new_day]) == len(syms) + 1
    assert full["syms"] == ["S7"]                            # only the split stock is re-downloaded
    assert (df.loc[df["symbol"] == "S7", "close"] == 50.0).all()   # its whole history is split-adjusted


def test_weekend_session_is_added_split_adjusted(monkeypatch, tmp_path):
    """NSE sometimes trades on a weekend (Muhurat, Budget day). Those bars are added from the
    bhavcopy, scaled to the cache's split-adjusted history; a base spanning one is a session longer."""
    days = pd.bdate_range("2026-11-02", "2026-11-13")
    sun = pd.Timestamp("2026-11-08")
    cached = pd.concat([_bars("AAA", days, 50.0), _bars("BBB", days, 200.0)], ignore_index=True)

    def fake_bhav(d):
        assert pd.Timestamp(d) == sun
        b = pd.concat([_bars("AAA", [sun], 102.0), _bars("BBB", [sun], 201.0)], ignore_index=True)
        b["prev"] = [100.0, 200.0]          # AAA split 1:2 later: the cache holds it at half price
        return b

    monkeypatch.setattr(data, "SPECIAL_FILE", tmp_path / "special.json")
    monkeypatch.setattr(data, "SPECIAL_SESSIONS", ["2026-11-08"])
    monkeypatch.setattr(data, "bhavcopy_any", fake_bhav)
    monkeypatch.setattr(data, "INDICES", {})
    df = data.add_special_sessions(cached)
    a = df[(df["symbol"] == "AAA") & (df["date"] == sun)].iloc[0]
    b = df[(df["symbol"] == "BBB") & (df["date"] == sun)].iloc[0]
    assert a["close"] == 51.0 and a["volume"] == 2000.0      # scaled by 50/100
    assert b["close"] == 201.0 and b["volume"] == 1000.0     # no split: as traded
    # filled once: a second call does not fetch again
    monkeypatch.setattr(data, "bhavcopy_any", lambda d: (_ for _ in ()).throw(AssertionError("refetched")))
    assert len(data.add_special_sessions(df)) == len(df)


def test_unadjusted_split_is_repaired_from_nse_prev_close(monkeypatch, tmp_path):
    """Yahoo sometimes leaves a split unadjusted (a -80% day). NSE's adjusted previous close that day
    tells the factor; every earlier bar is scaled by it. A real crash (NSE agrees) is left alone."""
    days = pd.bdate_range("2024-01-01", periods=6)
    a = _bars("AAA", days, 500.0); a.loc[a["date"] >= days[3], ["open", "high", "low", "close"]] = 100.0   # 1:5 split
    b = _bars("BBB", days, 500.0); b.loc[b["date"] >= days[3], ["open", "high", "low", "close"]] = 100.0   # real fall
    df = pd.concat([a, b], ignore_index=True)

    def fake(d):
        assert pd.Timestamp(d) == days[3]
        x = pd.concat([_bars("AAA", [d], 100.0), _bars("BBB", [d], 100.0)], ignore_index=True)
        x["prev"] = [100.0, 500.0]          # AAA: NSE's move that day was 0% (ex-split); BBB really fell
        return x

    monkeypatch.setattr(data, "SPLIT_FILE", tmp_path / "splits.json")
    monkeypatch.setattr(data, "bhavcopy_any", fake)
    out = data.repair_splits(df)
    aa = out[out["symbol"] == "AAA"]
    assert (aa["close"] == 100.0).all() and aa["volume"].iloc[0] == 5000.0
    assert (out[(out["symbol"] == "BBB") & (out["date"] < days[3])]["close"] == 500.0).all()
    monkeypatch.setattr(data, "bhavcopy_any", lambda d: (_ for _ in ()).throw(AssertionError("refetched")))
    data.repair_splits(df)                       # checked days are not fetched again


def test_single_bar_on_wrong_scale_is_fixed_alone(monkeypatch, tmp_path):
    days = pd.bdate_range("2024-01-01", periods=5)
    a = _bars("AAA", days, 100.0); a.loc[a["date"] == days[2], ["open", "high", "low", "close"]] = 200.0
    def fake(d):
        x = _bars("AAA", [d], 100.0); x["prev"] = 100.0
        return x
    monkeypatch.setattr(data, "SPLIT_FILE", tmp_path / "splits.json")
    monkeypatch.setattr(data, "bhavcopy_any", fake)
    out = data.repair_splits(a)
    assert (out["close"] == 100.0).all()


def _stock(sym, closes, start="2026-01-01", **over):
    d = pd.bdate_range(start, periods=len(closes)); c = np.array(closes, float)
    f = pd.DataFrame({"date": d, "symbol": sym, "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1000.0})
    return f.assign(**over)


def test_true_scale_demerger_partial_bonus_and_real_falls(monkeypatch, tmp_path):
    fx = tmp_path / "fixes.json"
    monkeypatch.setattr(data, "SCALE_FIXES", fx)
    dem = _stock("DEMERGED", [172.0] * 5 + [52.0, 53.0]); dem.loc[5, "open"] = 51.0
    crash = _stock("CRASHED", [100.0] * 5 + [75.0, 70.0]); crash.loc[5, ["open", "high"]] = [95.0, 96.0]     # traded all the way down
    bonus = _stock("BONUS", [300.0] * 5 + [201.0, 202.0]); cured = _stock("CURED", [200.0] * 5 + [201.0, 202.0])
    day = f"{bonus['date'][5]:%Y-%m-%d}"
    fx.write_text(data.json.dumps({f"BONUS|{day}": [0.67, 0.6666667], f"CURED|{day}": [0.67, 0.6666667]}))
    df = pd.concat([dem, crash, bonus, cured], ignore_index=True); before = df.copy()
    out, ch = data.true_scale(df)
    pd.testing.assert_frame_equal(df, before)                                  # the cache itself is untouched
    c = {s: g["close"].to_numpy() for s, g in out.groupby("symbol")}
    assert np.allclose(c["DEMERGED"], [51] * 5 + [52, 53]) and np.allclose(c["BONUS"], [200] * 5 + [201, 202])
    assert np.allclose(c["CRASHED"], [100] * 5 + [75, 70]) and np.allclose(c["CURED"], [200] * 5 + [201, 202])
    assert set(ch) == {"DEMERGED", "BONUS"}
    v = out[out["symbol"] == "BONUS"]["volume"].to_numpy()
    assert np.allclose(v[:5], 1500) and v[5] == 1000                           # traded value stays the same
    ath = data.scale_ath({"DEMERGED": ["2010-01-01", 344.0], "CRASHED": ["2010-01-01", 200.0], "NEW": None}, ch)
    assert np.isclose(ath["DEMERGED"][1], 102.0) and ath["CRASHED"][1] == 200.0 and ath["NEW"] is None


def test_partly_adjusted_download_is_replaced_by_our_history():
    old = _stock("X", [300.0] * 60); good = _stock("X", [150.0] * 60); part = _stock("X", [300.0] * 50 + [150.0] * 10)
    assert np.allclose(data._steady_refetch(old, good, {"X"})["close"], 150)
    assert np.allclose(data._steady_refetch(old, part, {"X"})["close"], 150)


def test_scale_audit_finds_the_error_not_the_ex_date():
    from scanner import scale_audit
    true = [300.0] * 20 + [150.0] * 10                                         # 1:1 bonus, ex-date = day 20
    ours = [300.0] * 12 + [150.0] * 18                                         # adjusted back to day 12 only
    f = scale_audit.find(_stock("X", ours), [_stock("X", true)])
    assert list(f) == [f"X|{pd.bdate_range('2026-01-01', periods=30)[12]:%Y-%m-%d}"] and f[next(iter(f))][1] == 0.5
    assert scale_audit.find(_stock("X", [150.0] * 30), [_stock("X", true)]) == {}


def test_weekend_session_takes_the_exchange_bar(monkeypatch):
    """Yahoo's wrong close on a weekend session: the bar is corrected, a history joined on at it moves with it,
    and a stock whose base price changed the next day is left alone."""
    import numpy as np
    import pandas as pd
    from scanner import data as d
    days = pd.to_datetime(["2026-11-05", "2026-11-06", "2026-11-08", "2026-11-09", "2026-11-10"])
    true = np.array([100.0, 102.0, 105.0, 104.0, 106.0])
    got = {"GOOD": true, "BAR": true * [1, 1, 1.05, 1, 1], "JOINED": true * [1.05, 1.05, 1.05, 1, 1],
           "SPLIT2": true / 2 * [1, 1, 1.05, 1, 1], "BASE": true}
    df = pd.concat([pd.DataFrame({"date": days, "symbol": s, "open": c, "high": c, "low": c, "close": c, "volume": 1000.0})
                    for s, c in got.items()], ignore_index=True)

    def file(day):
        i = list(days).index(pd.Timestamp(day))
        b = pd.DataFrame({"symbol": list(got), "open": true[i], "high": true[i], "low": true[i], "close": true[i],
                          "volume": 1000.0, "prev": true[i - 1]})
        if i == 3:
            b.loc[b["symbol"] == "BASE", "prev"] = true[2] * 0.85
        return b
    monkeypatch.setattr(d, "bhavcopy_any", file)
    out = d.official_special_sessions(df, since="2026-11-01").pivot(index="date", columns="symbol", values="close")
    for s in ("GOOD", "BAR", "JOINED", "BASE"):
        assert np.allclose(out[s], true), s
    assert np.allclose(out["SPLIT2"], true / 2)
    monkeypatch.setattr(d, "bhavcopy_any", lambda day: None)       # exchange not reachable: nothing changes
    same = d.official_special_sessions(df, since="2026-11-01").pivot(index="date", columns="symbol", values="close")
    assert np.allclose(same["JOINED"], got["JOINED"])


def test_index_days_are_completed_from_the_exchange_file(monkeypatch):
    """A day Yahoo skipped is added, a volume in the wrong units is replaced, prices already there stay."""
    days = pd.bdate_range("2026-12-01", "2026-12-04")
    names = {"^NSEI": "Nifty 50", "AAA.NS": "Aaa", "BBB.NS": "Bbb", "CCC.NS": "Ccc", "^BSESN": "BSE Sensex"}
    old = pd.concat([_bars(s, days, 100.0) for s in names], ignore_index=True)
    old["volume"] = 250_000.0
    old = old[~((old["symbol"] == "AAA.NS") & (old["date"] == days[1]))]
    monkeypatch.setattr(data, "INDICES", names)

    def exchange(d):
        x = pd.concat([_bars(s, [d], 101.0) for s in names if s != "^BSESN"], ignore_index=True)
        x["volume"] = 3e8
        return x

    monkeypatch.setattr(data, "nse_index_closes", exchange)
    out = data.repair_index_days(old).set_index(["symbol", "date"])
    assert out.loc[("AAA.NS", days[1]), "close"] == 101.0                 # the skipped day
    assert out.loc[("^NSEI", days[0]), "close"] == 100.0                  # an existing price is not touched
    assert (out.drop("^BSESN", level=0)["volume"] == 3e8).all()
    assert (out.loc["^BSESN", "volume"] == 250_000.0).all()               # not in NSE's file
    assert not out.index.duplicated().any()
    monkeypatch.setattr(data, "nse_index_closes", lambda d: (_ for _ in ()).throw(AssertionError("read again")))
    assert len(data.repair_index_days(out.reset_index())) == len(out)     # nothing left to do: no download


def test_stock_file_before_index_file_keeps_nse_stocks(monkeypatch):
    """23 Dec 2026, 16:36: NSE's stock file was out, its index file was not. All prices came from Yahoo,
    which has no SME closes: 132 stocks left the site, and the day was not marked to be done again."""
    days = pd.to_datetime(["2026-12-22", "2026-12-23"])
    cached = pd.concat([_bars("AAA", days[:1], 100.0), _bars("SMECO", days[:1], 50.0), _bars("SPLIT", days[:1], 1000.0), _bars("^NSEI", days[:1], 25000.0)], ignore_index=True)

    def bhav(d):
        k = int(pd.Timestamp(d) == days[1])
        b = pd.concat([_bars("AAA", [d], 100.0 + k), _bars("SMECO", [d], 50.0 + k), _bars("SPLIT", [d], [1000.0, 52.0][k])], ignore_index=True)
        b["prev"] = [100.0, 50.0, 1000.0]                      # SPLIT, 1:20: NSE's previous close not adjusted
        return b
    asked = []

    def yahoo(syms, cfg, **k):
        asked.append(list(syms))
        return _bars("^NSEI", [days[1]], 25100.0), []
    monkeypatch.setattr(data, "bhavcopy", bhav)
    monkeypatch.setattr(data, "nse_index_closes", lambda d: _bars("^NSEI", [d], 25000.0) if pd.Timestamp(d) == days[0] else _bars("^NSEI", [], 1.0))
    monkeypatch.setattr(data, "now_ist", lambda: pd.Timestamp("2026-12-23 16:36"))
    monkeypatch.setattr(data, "download", yahoo)
    monkeypatch.setattr(data, "INDICES", {"^NSEI": "Nifty 50"})
    monkeypatch.setattr(data, "PROVISIONAL_DAYS", set())
    recent, suspects, _ = data._recent_from_nse(cached, ["AAA", "SMECO", "SPLIT", "^NSEI"], {"data": {}})
    today = recent[recent["date"] == days[1]].set_index("symbol")["close"]
    assert today.to_dict() == {"AAA": 101.0, "SMECO": 51.0, "SPLIT": 52.0, "^NSEI": 25100.0}
    assert asked == [["^NSEI"]] and suspects == ["SPLIT"] and data.PROVISIONAL_DAYS == {"2026-12-23"}
    monkeypatch.setattr(data, "download", lambda *a, **k: (_bars("^NSEI", [], 1.0), []))      # Yahoo has no index either
    assert data._recent_from_nse(cached, ["AAA", "SMECO", "^NSEI"], {"data": {}}) is None


def test_old_highs_skip_bad_months_and_follow_the_daily_scale():
    from scanner import data as d
    m = pd.date_range("2006-01-01", periods=80, freq="MS")
    close = pd.Series(60.0, index=m)
    close["2006-04-01"], close["2007-12-01"], close["2008-03-01"] = 645.85, 89.12, 162.0
    close["2007-11-01"], close["2008-01-01"] = 78.0, 75.0
    vol = pd.Series(1000, index=m); vol["2008-03-01"] = 0
    g = pd.DataFrame({"date": m, "close": close.values, "volume": vol.values})
    hi = d.monthly_high(g, pd.Timestamp("2012-01-01"))
    assert hi[:2] == ["2007-12-01", 89.12], "the lone spike and the month without trading don't count"
    days = pd.bdate_range("2012-01-02", "2012-06-29")
    bars = lambda s, c: pd.DataFrame({"date": days, "symbol": s, "close": c})
    ath = {"SAME": hi, "SPLIT": hi, "NONE": None, "OLD": ["2007-12-01", 5.0]}
    out = d.ath_on_daily_scale(ath, pd.concat([bars("SAME", 60.0), bars("SPLIT", 3.0)]))
    assert out["SAME"][1] == 89.12 and abs(out["SPLIT"][1] - 89.12 / 20) < 1e-9
    assert out["NONE"] is None and out["OLD"] == ath["OLD"] and ath["SPLIT"][1] == 89.12


def test_weeks_listed_are_calendar_weeks():
    from scanner.indicators import Panel
    days = pd.bdate_range("2026-01-05", periods=60).delete([20, 21, 22])       # three holidays
    c = pd.DataFrame({"A": range(1, 58), "B": [np.nan] * 10 + list(range(1, 48))}, index=days, dtype=float)
    p = Panel({k: c for k in ("open", "high", "low", "close", "volume")}, {"indicators": {}, "universe": {}})
    assert p.listed_days["A"].iloc[-1] == (days[-1] - days[0]).days
    assert p.listed_days["B"].iloc[-1] == (days[-1] - days[10]).days and np.isnan(p.listed_days["B"].iloc[5])


def test_split_stock_survives_yahoo_with_the_newest_day_missing(monkeypatch, tmp_path):
    """BOSCHLTD, 24 Dec 2026: read again after its 1:20 split while Yahoo had no bar of the 23rd yet: it vanished
    from the site. GONE: Yahoo returns nothing at all."""
    days = pd.bdate_range("2026-11-02", "2026-12-22")
    new_day = pd.Timestamp("2026-12-23")
    syms = ["BOSCHLTD", "GONE", *[f"S{i}" for i in range(60)]]
    px = lambda s: 2736.0 if s == "BOSCHLTD" else 100.0
    cached = pd.concat([_bars(s, days, px(s)) for s in syms] + [_bars("^NSEI", days, 25000.0)], ignore_index=True)

    def fake_bhav(d):
        d = pd.Timestamp(d)
        if d not in (days[-1], new_day):
            return pd.DataFrame(columns=["date", "symbol", *data.FIELDS, "prev"])
        b = pd.concat([_bars(s, [d], 3270.0 if (s == "BOSCHLTD" and d == new_day) else px(s)) for s in syms], ignore_index=True)
        b["prev"] = b["close"]
        if d == new_day:                          # the exchange's previous close is on another scale: both are read again
            b.loc[b["symbol"] == "BOSCHLTD", "prev"] = 54735.0
            b.loc[b["symbol"] == "GONE", "prev"] = 50.0
        return b

    def fake_download(symbols, cfg, start=None, **kw):
        assert sorted(symbols) == ["BOSCHLTD", "GONE"]
        return _bars("BOSCHLTD", days, 2736.0), ["GONE"]

    for name, v in {"bhavcopy": fake_bhav, "bhavcopy_any": fake_bhav, "SPECIAL_FILE": tmp_path / "special.json",
                    "SPLIT_FILE": tmp_path / "splits.json", "nse_index_closes": lambda d: _bars("^NSEI", [d], 25100.0),
                    "now_ist": lambda: pd.Timestamp("2026-12-24 08:00"), "download": fake_download, "load_prices": lambda: cached.copy(),
                    "save_prices": lambda df: None, "FAILED_FILE": tmp_path / "failed.txt", "INDICES": {"^NSEI": "Nifty 50"}}.items():
        monkeypatch.setattr(data, name, v)
    df = data.update_prices(syms, {"data": {"start": "2026-11-02"}})
    b = df[df["symbol"] == "BOSCHLTD"].sort_values("date")
    assert b["date"].iloc[-1] == new_day and b["close"].iloc[-1] == 3270 and b["close"].iloc[-2] == 2736
    g = df[df["symbol"] == "GONE"]
    assert g["date"].max() == new_day and len(g) == len(days) + 1
    assert not df.duplicated(["symbol", "date"]).any()


def test_official_bonus_and_split_ratios(monkeypatch, tmp_path):
    from scanner import actions
    f = actions.factor
    assert f("BONUS 1:1") == 0.5 and f("BONUS 3:1") == 0.25 and f("FVSPLT FRM RS 10 TO RE 1") == 0.1
    assert f("FV SPLT FRM RS 10 TO 2") == 0.2 and f("BON 1:1/FV SPLT RS10TORE1") == 0.05 and f("FV SPLIT RS.10/- TO RE.1/-") == 0.1
    for p in ("DEMERGER", "RIGHTS 1:5@PRM RS 10/-", "SPLDIV - RS 5 PER SH", "AGM/DIV-FIN RS 2+SPL RS 5", "SCH AGMT-BONUS NCRPS 4:1",
              "AGM/DIV-RS3/BON DEB 1:1", "SCHEME OF ARRANGEMENT"):
        assert f(p) is None, p
    text = "SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE\n" \
           "SM,SHETHJI,Shreeji,2026-12-14,,,2026-12-14,,,BONUS 1:1 \nN0,BOND,x,2026-12-14,,,2026-12-14,,,BONUS 1:1\n"
    assert actions.parse(text) == {"SHETHJI|2026-12-14": 0.5}
    both = "h\n" + "".join(f"{s},BOSCHLTD,Bosch,2026-12-23,,,2026-12-23,,,{p}\n" for s in ("EQ", "BE") for p in ("BONUS 3:1", "FVSPLT FRM RS 10 TO RS 2"))
    assert actions.parse(both) == {"BOSCHLTD|2026-12-23": 0.05}
    # a bonus day that opens 13% up is scaled by the ratio, not by its open; one already adjusted is left alone
    monkeypatch.setattr(data, "SCALE_FIXES", tmp_path / "none.json"); monkeypatch.setattr(actions, "FILE", tmp_path / "a.json")
    raw = _stock("RAW", [273.6] * 5 + [164.15, 166.4]); raw.loc[5, ["open", "high"]] = [154.95, 164.15]
    done = _stock("DONE", [136.8] * 5 + [132.0, 131.0]); small = _stock("SMALL", [100.0] * 5 + [78.0, 79.0]); small.loc[5, ["open", "high"]] = [77.0, 82.0]
    day = f"{raw['date'][5]:%Y-%m-%d}"
    (tmp_path / "a.json").write_text(data.json.dumps({"days": [], "f": {f"RAW|{day}": 0.5, f"DONE|{day}": 0.5, f"SMALL|{day}": 0.75}}))
    out, ch = data.true_scale(pd.concat([raw, done, small], ignore_index=True))
    c = {s: g["close"].to_numpy() for s, g in out.groupby("symbol")}
    assert np.allclose(c["RAW"][:5], 136.8) and np.allclose(c["DONE"], done["close"]) and np.allclose(c["SMALL"][:5], 75)
    assert ch["RAW"][0][1] == 0.5 and "DONE" not in ch


def test_a_session_lost_for_many_stocks_is_filled_from_the_exchange(monkeypatch):
    """18 Mar 2025: Yahoo has no bar for ~2,200 stocks. Only a stock on one scale on both sides gets NSE's bar."""
    days = pd.to_datetime(["2025-03-13", "2025-03-17", "2025-03-18", "2025-03-19", "2025-03-20"])
    names = [f"S{i}" for i in range(200)]                      # S140 on have a bar that day
    raw = {d: 100.0 + i for i, d in enumerate(days)}
    rows = []
    for s in names:
        k = 0.5 if s == "S1" else 1.0                          # S1: a later 1:2 split, our prices are halved
        for d in days:
            if d == days[2] and int(s[1:]) < 140:
                continue
            k_ = 0.5 if s == "S2" and d < days[3] else k       # S2: split on the next session, ours halved before it
            rows.append((d, *[raw[d] * k_] * 4, 1000.0 / k_, s))
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume", "symbol"])

    def official(d):
        i = list(days).index(pd.Timestamp(d))
        b = pd.DataFrame({"symbol": names, "open": raw[days[i]] - 1, "high": raw[days[i]] + 2, "low": raw[days[i]] - 2,
                          "close": raw[days[i]], "volume": 500.0, "prev": raw[days[i - 1]]})
        if i == 2:
            b.loc[b["symbol"] == "S3", "volume"] = 0.0         # S3 did not trade that day
            b = b[b["symbol"] != "S4"]                         # S4 is not in the file
        return b.assign(date=d)

    monkeypatch.setattr(data, "bhavcopy_any", official)
    monkeypatch.setattr(data, "_special_state", lambda: {"dates": []})
    out = data.fill_missing_days(df)
    got = out[out["date"] == days[2]].set_index("symbol")
    assert got.loc["S0", ["open", "high", "low", "close", "volume"]].tolist() == [101.0, 104.0, 100.0, 102.0, 500.0]
    assert got.loc["S1", ["close", "volume"]].tolist() == [51.0, 1000.0]
    assert got.loc["S150", "close"] == 102.0 and got.index.is_unique
    assert not {"S2", "S3", "S4"} & set(got.index)
    assert len(out) == len(df) + 137                             # 140 without a bar, three of them left alone
    few = df[df["symbol"].isin(names[60:])]                    # a few untraded stocks are no lost session
    assert len(data.fill_missing_days(few)) == len(few)
    monkeypatch.setattr(data, "bhavcopy_any", lambda d: None)  # exchange unreachable: nothing changes
    assert len(data.fill_missing_days(df)) == len(df)


def test_a_day_with_nothing_to_download_again_keeps_real_dates(monkeypatch, tmp_path):
    """28 Dec 2026: no new stock and no split, so the empty download joined to the prices made every date a
    plain object, and the scan stopped at the check for stocks that had left NSE for a while."""
    from scanner import bse
    days = pd.bdate_range("2026-12-01", "2026-12-24")
    bars = lambda s, ds: pd.DataFrame({"date": ds, "symbol": s, "open": 10.0, "high": 11.0, "low": 9.0,
                                       "close": 10.0, "volume": 1000.0})
    cached = pd.concat([bars("AAA", days), bars("^NSEI", days)], ignore_index=True)
    monkeypatch.setattr(data, "PRICES_FILE", tmp_path / "p.parquet")
    monkeypatch.setattr(data, "DATA", tmp_path)
    monkeypatch.setattr(data, "INDICES", {"^NSEI": "Nifty 50"})
    monkeypatch.setattr(data, "market_closed_for", lambda *a, **k: True)
    monkeypatch.setattr(data, "add_special_sessions", lambda df, only=None: df)
    monkeypatch.setattr(data, "repair_splits", lambda df: df)
    new_day = [pd.Timestamp("2026-12-28")]
    fresh = pd.concat([bars("AAA", new_day), bars("^NSEI", new_day)], ignore_index=True)
    monkeypatch.setattr(data, "_recent_from_nse", lambda c, old, cfg: (fresh, [], new_day[0]))
    cached.to_parquet(tmp_path / "p.parquet")
    df = data.update_prices(["AAA"], {"data": {"index_backfill": False}})
    assert pd.api.types.is_datetime64_any_dtype(df["date"])
    assert df["close"].dtype == "float64" and len(df) == len(cached) + 2
    assert bse.nse_holes(df, cached) == {}                      # this call crashed
    empty = data._no_rows()
    assert pd.api.types.is_datetime64_any_dtype(pd.concat([cached, empty])["date"])

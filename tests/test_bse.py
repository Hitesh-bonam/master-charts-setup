"""BSE files: parsing, pre-NSE history and NSE+BSE turnover (no network)."""
import io
import zipfile

import numpy as np
import pandas as pd

from scanner import bse
from scanner.indicators import Panel

CFG = {"universe": {"liquidity_sessions": 20}, "indicators": {}}


def _zip(name, text):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(name, text)
    return b.getvalue()


def test_reads_all_three_formats(monkeypatch):
    old = "SC_CODE,SC_NAME,SC_GROUP,SC_TYPE,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,NO_TRADES,NO_OF_SHRS,NET_TURNOV,TDCLOINDI\n" \
          "532790,TANLA,B ,Q,70,72,69,71,71,70,10,100000,7100000,\n500001,SOMEBOND,F ,D,1,1,1,1,1,1,1,1,1,\n"
    mid = "SC_CODE,SC_NAME,SC_GROUP,SC_TYPE,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,NO_TRADES,NO_OF_SHRS,NET_TURNOV,TDCLOINDI,ISIN_CODE,TRADING_DATE\n" \
          "532790,TANLA,B ,Q,70,72,69,71,71,70,10,100000,7100000,,INE483C01032,29-Jun-20\n"
    new = "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp," \
          "FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst," \
          "TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4\n" \
          "2024-11-22,2024-11-22,CM,BSE,STK,532790,INE483C01032,TANLA,B,,,,,TANLA,700,720,690,710,710,700,,,,,10000,7100000,5,F1,1,,,,,\n"
    files = {"EQ150616_CSV.ZIP": _zip("EQ150616.CSV", old), "EQ_ISINCODE_290620.zip": _zip("x.CSV", mid),
             "BhavCopy_BSE_CM_0_0_0_20241122_F_0000.CSV": new.encode()}
    monkeypatch.setattr(bse, "_get", lambda url: files.get(url.rsplit("/", 1)[1], b""))
    for d in ("2016-06-15", "2020-06-29", "2024-11-22"):
        b = bse.bhavcopy(d)
        assert len(b) == 1 and b["code"].iloc[0] == "532790", d       # bonds etc. are dropped
        assert abs(b["value"].iloc[0] - 0.71) < 1e-9, d                # ₹ crore
    assert bse.bhavcopy("2016-06-15")["isin"].iloc[0] == ""             # pre-2017: matched on the scrip code
    assert bse.bhavcopy("2024-11-23").empty


def test_pre_nse_history_is_split_adjusted_and_joined():
    d = pd.bdate_range("2024-01-01", periods=30)
    # BSE: 200 for 10 days, a 1:2 split (prev close halves), then 100; NSE listing on day 25 at 101
    close = np.r_[np.full(10, 200.0), np.full(20, 100.0)]
    prev = np.r_[close[0], close[:-1]]
    prev[10] = 100.0
    cache = pd.DataFrame({"date": d, "symbol": "XYZ", "open": close, "high": close, "low": close,
                          "close": close, "prev": prev, "volume": 1000.0, "value": close * 1000 / 1e7})
    nse = pd.DataFrame({"date": d[25:], "symbol": "XYZ", "open": 101.0, "high": 101.0, "low": 101.0,
                        "close": 101.0, "volume": 5.0})
    pre = bse.pre_nse_bars(cache, nse)
    assert pre["date"].max() < d[25] and len(pre) == 25
    assert np.allclose(pre["close"].iloc[:10], 101.0)          # 200 -> split-adjusted 100 -> joined at 101
    assert np.allclose(pre["close"].iloc[10:], 101.0)
    assert np.allclose(pre["volume"].iloc[:10], 2000 / 1.01, rtol=1e-3)


def test_turnover_adds_bse_only_while_on_nse():
    d = pd.bdate_range("2024-01-01", periods=6)
    px = {k: pd.DataFrame({"A": [10.0] * 6}, index=d) for k in ("open", "high", "low", "close")}
    px["volume"] = pd.DataFrame({"A": [1e6] * 6}, index=d)                # 1 cr a day from its own bars
    bv = pd.DataFrame({"A": [0.5] * 6}, index=d)                          # BSE adds 0.5 cr a day
    first = pd.Series({"A": d[3]})                                        # bars before day 3 came from BSE
    p = Panel(px, CFG, bse_value=bv, nse_first=first)
    t = p.turnover_cr["A"].round(6).tolist()
    assert t == [1.0, 1.0, 1.0, 1.5, 1.5, 1.5]


def test_bse_only_daily_update_adds_newly_liquid_stock(monkeypatch, tmp_path):
    import json
    monkeypatch.setattr(bse, "ONLY_FILE", tmp_path / "only.parquet")
    monkeypatch.setattr(bse, "ONLY_META", tmp_path / "only.json")
    (tmp_path / "only.json").write_text(json.dumps({"symbols": {"500111": "KEPT"}, "names": {"500111": "KEPT"}, "watch": {}}))
    frames = []
    for d in pd.bdate_range("2026-11-02", periods=12):
        frames.append(pd.DataFrame({"date": d, "isin": ["INE1", "INE2", "INE3"], "code": ["500111", "500222", "500333"],
                                    "name": ["KEPT", "NEWBIE", "NSESTK"], "open": 10.0, "high": 10.0, "low": 10.0,
                                    "close": 10.0, "prev": 10.0, "volume": 1.0, "value": [0.2, 1.5, 9.0]}))
    bse.update_only(frames, nse_isins={"INE3"}, nse_symbols={"NSESTK"})
    meta = json.loads((tmp_path / "only.json").read_text())
    assert meta["symbols"] == {"500111": "KEPT", "500222": "NEWBIE"}       # liquid newcomer added; NSE stock never
    assert meta["backfill"] == ["500222"]
    d = pd.read_parquet(tmp_path / "only.parquet")
    assert (d["symbol"] == "KEPT").sum() == 12
    assert (d["symbol"] == "NEWBIE").sum() == 2     # kept from the day after it qualified; Yahoo fills the rest


def test_band_breaks_adjusts_impossible_bse_moves():
    import numpy as np
    import pandas as pd
    from scanner.bse import _band_breaks
    d = pd.bdate_range("2022-07-18", periods=5).values
    o = np.array([240.0, 245.0, 255.0, 17.45, 19.2])
    c = np.array([243.25, 249.55, 248.25, 17.45, 19.2])     # a 1:14 split nobody listed
    f = _band_breaks(d, o, c)
    adj = c * f
    assert abs(adj[2] - 17.45) < 1e-9 and f[3] == 1 and f[4] == 1
    assert np.all(np.abs(np.diff(adj) / adj[:-1]) < 0.3)
    gap = pd.DatetimeIndex(list(d[:3]) + [pd.Timestamp("2022-12-01"), pd.Timestamp("2022-12-02")]).values
    assert np.all(_band_breaks(gap, o, c) == 1)            # after a long suspension: left alone


def test_exchange_lists_use_names_other_sites_know(monkeypatch):
    """A BSE-only company shows BSE's short name (TradingView has no number codes); bonds and rights are left out."""
    from scanner import exchange_lists as xl
    day = pd.Timestamp("2026-12-22")
    monkeypatch.setattr(xl, "nse_day", lambda d: pd.DataFrame({"date": [day], "isin": ["INE1"], "symbol": ["MACH"], "name": ["Mach NSE"],
                                                               "close": [10.0], "prev": [10.0], "value": [1.0], "series": ["EQ"]}))
    b = pd.DataFrame({"date": day, "isin": ["INE2", "INE3", "INE4", "INE5"], "code": ["513303", "541973", "974634", "750723"],
                      "name": ["MDRNSTL", "MACH", "EELZC27", "SANDUMA-RE"], "open": 10.0, "high": 10.0, "low": 10.0,
                      "close": 10.0, "prev": 10.0, "volume": 1.0, "value": 1.0})
    monkeypatch.setattr(xl.bse_mod, "bhavcopy", lambda d: b)
    out = xl.build([day], {}, {}, None, {})
    assert {r[0]: r[2] for r in out["rows"]} == {"MACH": 1, "MDRNSTL": 2, "541973": 2}


def test_years_off_nse_are_filled_from_bse():
    """Listed on NSE, gone for a while (one lone special session in between), back later, with a 1:1 bonus while
    it was away: BSE's bars fill the hole and the older NSE bars move to today's scale."""
    days = pd.bdate_range("2023-01-02", periods=200)
    full = np.r_[np.full(100, 200.0), np.full(100, 100.0)] * (1 + 0.001 * np.arange(200))      # bonus on day 100
    row = lambda i, s, c: {"date": days[i], "symbol": s, "open": c, "high": c * 1.01, "low": c * .99, "close": c, "volume": 1000.0}
    nse_days = [*range(0, 60), 110, *range(150, 200)]
    prices = pd.DataFrame([row(i, "GONE", full[i]) for i in nse_days] + [row(i, "STAYS", 50.0) for i in range(200)]
                          + [row(i, "HALTED", 9.0) for i in nse_days])
    cache = pd.DataFrame([{**row(i, "GONE", full[i]), "prev": full[i - 1] / (2 if i == 100 else 1) if i else full[0]} for i in range(200)]
                         + [{**row(i, "HALTED", 9.0), "prev": 9.0} for i in nse_days])
    holes = bse.nse_holes(prices, cache)
    assert holes == {"GONE": [(days[59], days[150])]}, "a stock BSE didn't trade either stays as it is"
    out = bse.fill_holes(prices, cache, holes, {"GONE": [[str(days[100].date()), 2.0]]})
    g = out[out["symbol"] == "GONE"].sort_values("date")
    assert list(g["date"]) == list(days)
    assert g["close"].pct_change().abs().max() < 0.01, "one scale: no jump at the seams or on the bonus day"
    assert abs(g["close"].iloc[0] - 100) < 0.5 and g["close"].iloc[-1] == full[-1]
    for s in ("STAYS", "HALTED"):
        assert out[out["symbol"] == s]["close"].tolist() == prices[prices["symbol"] == s]["close"].tolist()


def test_exchange_lists_show_the_pages_move():
    from scanner.exchange_lists import same_move_as_pages
    close = pd.DataFrame({"SPLIT": [2736.75, 3270.0], "OLD": [10.0, 11.0]}, index=pd.to_datetime(["2026-12-22", "2026-12-23"]))
    mk = lambda s, c, chg, d: [s, s, 1, c, chg, 1.0, 1.0, None, d, None]
    rows = [mk("SPLIT", 3270.0, 16.16, "2026-12-23"), mk("OLD", 10.0, 3.0, "2026-12-22"), mk("NOPAGE", 5.0, 1.0, "2026-12-23")]
    same_move_as_pages(rows, close, "2026-12-23")
    assert [r[4] for r in rows] == [19.48, 3.0, 1.0]


def test_a_split_does_not_list_the_share_twice(monkeypatch):
    """Bosch's 1:10-style split gave it a new ISIN: the old row stayed beside the new one for five sessions."""
    from scanner import exchange_lists as x
    old = {"isin": "INE323A01026", "close": 54735.0, "prev": 56600.0}
    new = {"isin": "INE323A01034", "close": 3270.0, "prev": 2736.75}
    def day(d, key):
        r = new if pd.Timestamp(d).day == 23 else old
        other = {"isin": "INE000A01011", "close": 10.0, "prev": 10.0}
        ids = {"symbol": ("BOSCHLTD", "OTHER")} if key == "symbol" else {"code": ("500530", "500001")}
        return pd.DataFrame([{**q, "date": pd.Timestamp(d), "name": n, "value": 1.0, **{k: v[i] for k, v in ids.items()}}
                             for i, (q, n) in enumerate(((r, "BOSCH"), (other, "OTHER")))])
    monkeypatch.setattr(x, "nse_day", lambda d: day(d, "symbol"))
    monkeypatch.setattr(x, "bse_day", lambda d: day(d, "code"))
    out = x.build(["2026-12-22", "2026-12-23"], {}, {}, None)
    assert [(r[0], r[2], r[3], r[8]) for r in sorted(out["rows"])] == [("BOSCHLTD", 3, 3270.0, "2026-12-23"), ("OTHER", 3, 10.0, "2026-12-23")]
    assert out["counts"]["both"] == 2


def test_relisting_far_under_a_paper_merger_is_not_a_crash():
    """Lord's Mark: 669.70, suspended, a 1:20 merger on the split list (13,394), relisted at 60."""
    d = pd.to_datetime(["2025-10-15", "2025-10-16", "2026-07-10", "2026-07-13"]).values
    f = bse._band_breaks(d, np.array([13000.0, 13394, 60, 63]), np.array([13000.0, 13394, 63, 66]))
    assert np.isclose(13394 * f[1], 60) and f[2] == f[3] == 1
    # an ordinary relisting after a long suspension keeps its real move
    f = bse._band_breaks(d, np.array([130.0, 130, 55, 52]), np.array([130.0, 130, 52, 53]))
    assert (f == 1).all()


def test_history_is_carried_over_when_a_bse_stock_lists_on_nse(monkeypatch, tmp_path):
    """TANFACIND listed on NSE on 16 Dec 2026 and lost ten years of prices: it left every screen."""
    for name, f in (("BSE_FILE", "bse.parquet"), ("ONLY_FILE", "only.parquet"), ("ONLY_META", "only.json"), ("CODE_SYM_FILE", "cs.json")):
        monkeypatch.setattr(bse, name, tmp_path / f)
    days = pd.bdate_range("2026-01-01", periods=60)
    bars = lambda d, sym, **k: pd.DataFrame({"date": d, "symbol": sym, "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.0,
                                             "prev": 10.0, "volume": 100.0, "value": 1.0, **k})
    bars(days[50:], "TAN").to_parquet(tmp_path / "bse.parquet", index=False)
    pd.concat([bars(days[:52], "TANOLD", code="5001", isin="INE1"), bars(days, "STAYS", code="5002", isin="INE2")]) \
        .to_parquet(tmp_path / "only.parquet", index=False)
    (tmp_path / "only.json").write_text('{"symbols": {"5001": "TANOLD", "5002": "STAYS"}, "names": {"5001": "Tan", "5002": "Stays"}, "watch": {}}')
    (tmp_path / "cs.json").write_text('{"5001": "TAN", "5009": "OTHER"}')
    eq = pd.DataFrame({"symbol": ["TAN", "OTHER"], "isin": ["INE1", "INE9"]})
    assert bse.carry_over(eq) == ["TAN"]
    c = pd.read_parquet(tmp_path / "bse.parquet")
    assert len(c) == 60 and set(c["symbol"]) == {"TAN"} and not c.duplicated(["symbol", "date"]).any()
    assert set(pd.read_parquet(tmp_path / "only.parquet")["symbol"]) == {"STAYS"}
    assert bse.json.loads((tmp_path / "only.json").read_text())["symbols"] == {"5002": "STAYS"}
    assert bse.carry_over(eq) == []                                    # once only
    nse = bars(days[50:], "TAN")[["date", "symbol", "open", "high", "low", "close", "volume"]]
    assert len(bse.pre_nse_bars(c, nse)) == 50                         # the join now sees the years before NSE


def test_split_and_bonus_on_one_day_when_only_one_is_listed():
    d = pd.date_range("2025-08-11", periods=5, freq="D")
    f = lambda c, sp, dates=d: bse._adj_factors(dates, np.array(c, float), np.array(c, float), sp)
    algo = [1390.0, 1399, 1376.9, 83.8, 83.1]                                        # 1:2 split + 8:1 bonus = 1:18
    assert np.allclose(f(algo, [["2025-08-14", 9.0]]), [1 / 18] * 3 + [1, 1])
    assert np.allclose(f(algo, [["2025-08-14", 9.0], ["2025-08-14", 2.0]]), [1 / 18] * 3 + [1, 1])     # both listed: not twice
    assert np.allclose(f([1000, 1010, 1000, 104, 105], [["2025-08-14", 2.0]]), [1 / 10] * 3 + [1, 1])
    assert np.allclose(f([100, 101, 100, 52, 53], [["2025-08-14", 2.0]]), [1 / 2] * 3 + [1, 1])        # a plain split
    assert np.allclose(f([100, 101, 100, 33, 34], [["2025-08-14", 2.0]]), [1 / 2] * 3 + [1, 1])        # 0.66 left: no plain ratio
    late = pd.DatetimeIndex(["2025-06-01", "2025-06-02", "2025-06-03", "2025-08-14", "2025-08-15"])
    assert np.allclose(f(algo, [["2025-08-14", 9.0]], late), [1 / 9] * 3 + [1, 1])                    # after a long suspension


def _bse_zip(text):
    import io
    import zipfile
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("EQ.CSV", text)
    return f.getvalue()


def test_a_damaged_isin_file_is_replaced_by_the_plain_one(monkeypatch):
    head = "SC_CODE,SC_NAME,SC_GROUP,SC_TYPE,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,NO_TRADES,NO_OF_SHRS,NET_TURNOV,TDCLOINDI"
    row = "500002,ABB LTD.    ,A ,Q,10,12,9,11,11,10,5,100,1100,"
    asked = []

    def get(url):
        asked.append(url.rsplit("/", 1)[1])
        broken = head + ",ISIN_CODE\r\n" + row + "INE1\r\n" + row + "INE1," + row + "\r\n"
        return _bse_zip(broken if "ISINCODE" in url else head + "\r\n" + row + "\r\n")
    monkeypatch.setattr(bse, "_get", get)
    b = bse.bhavcopy("2022-02-07")
    assert asked == ["EQ_ISINCODE_070222.zip", "EQ070222_CSV.ZIP"]
    assert b[["code", "close", "volume"]].values.tolist() == [["500002", 11.0, 100.0]] and not b["isin"].str.startswith("IN").any()


def test_sessions_missing_from_the_bse_only_stocks_are_filled(monkeypatch, tmp_path):
    import json
    for k, n in (("ONLY_FILE", "only.parquet"), ("ONLY_META", "only.json"), ("BSE_FILE", "bse.parquet"), ("CODES_FILE", "codes.json")):
        monkeypatch.setattr(bse, k, tmp_path / n)
    days = pd.to_datetime(["2026-01-29", "2026-01-30", "2026-02-01", "2026-02-02"])            # 1 Feb: a Sunday
    bar = {"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "prev": 10.0, "volume": 5.0, "value": 0.1}
    pd.DataFrame([{"date": d, "symbol": "NSESTK", **bar} for d in days]).to_parquet(tmp_path / "bse.parquet")
    pd.DataFrame([{"date": d, "isin": "INE1", "code": "500111", "symbol": "KEPT", **bar} for d in days if d != days[2]]).to_parquet(tmp_path / "only.parquet")
    (tmp_path / "only.json").write_text(json.dumps({"symbols": {"500111": "KEPT", "500444": "MOVED"}, "watch": {"500222": [0.1]}}))
    (tmp_path / "codes.json").write_text(json.dumps({"500444": "INE4"}))
    asked = []

    def one(day):
        asked.append(str(day)[:10])
        return pd.DataFrame([{"date": day, "isin": i, "code": c, "name": "X", **bar, "close": 11.0}
                             for i, c in (("INE1", "500111"), ("INE2", "500222"), ("", "500444"))])
    monkeypatch.setattr(bse, "bhavcopy", one)
    assert bse.fill_only_days({"INE4"}) == 1 and asked == ["2026-02-01"]
    d = pd.read_parquet(tmp_path / "only.parquet")
    assert d["symbol"].tolist() == ["KEPT"] * 4 and d["close"].tolist() == [10.0, 10.0, 11.0, 10.0]   # other stocks stay out
    assert json.loads((tmp_path / "only.json").read_text())["watch"] == {"500222": [0.1]}
    assert bse.fill_only_days({"INE4"}) == 0                                                    # nothing left to do

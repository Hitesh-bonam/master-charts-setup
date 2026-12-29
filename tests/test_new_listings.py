"""A company that has just listed: its page and chart from the first day, and no effect on the screens."""
import json

import numpy as np
import pandas as pd
import pytest

from scanner import bse, data, run
from scanner.config import load_config
from scanner.indicators import Panel
from scanner.scan import SM_FIELDS, StockMeasures
from scanner.stages import all_stages

CFG = load_config()


def _panel(ages: dict, sessions=320, volume=2e6):
    days = pd.bdate_range("2025-10-01", periods=sessions)
    rng = np.random.default_rng(3)
    parts = []
    for s, n in ages.items():
        c = 200 * np.cumprod(1 + rng.normal(0.001, 0.02, n))
        parts.append(pd.DataFrame({"date": days[-n:], "symbol": s, "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": volume}))
    return Panel(data.panels(pd.concat(parts, ignore_index=True)), CFG, shares=pd.Series({s: 5e7 for s in ages})), days


def _rows(ages, volume=2e6):
    p, days = _panel(ages, volume=volume)
    run._CTX.clear()
    run._CTX.update(p=p, sm=StockMeasures(p), cfg=CFG, u=CFG["universe"], ath={}, do_bt=True, bt_screens=CFG["screens"], g_bt=0, meta={},
                    names={}, im={}, bands={}, member_of={}, listed={}, n_dates=len(p.dates))
    return {s: run._scan_one(s) for s in ages}


def test_a_new_company_has_a_page_from_its_first_day():
    out = _rows({"OLD": 320, "DAY1": 1, "DAY5": 5, "DAY21": 21, "DAY29": 29})
    for s, n in {"DAY1": 1, "DAY5": 5, "DAY21": 21, "DAY29": 29}.items():
        bo, sq, cands, row, chart = out[s]
        assert row["s"] == s and len(chart["c"]) == n and row["f"] == [] and row["e"] == []
        assert row["sm"][SM_FIELDS.index("listedSess")] == n
        assert not bo and not sq and not cands                       # nothing for breadth or the backtest to count
        json.dumps(run._clean_nan(row), allow_nan=False), json.dumps(run._clean_nan(chart), allow_nan=False)
    assert out["DAY1"][3]["chg"] is None and out["DAY5"][3]["chg"] is not None
    st = all_stages([out[s][3] for s in out if out[s][3]], CFG)
    for screen in st.values():
        assert not any(x[0].startswith("DAY") for k in ("forming", "fresh", "climbing", "played") for x in screen[k])


def test_a_new_company_stays_however_little_it_trades_and_rights_do_not():
    out = _rows({"OLDTHIN": 320, "NEWTHIN": 40, "ABC-RE": 5, "ABC-RE1": 5}, volume=100)
    assert out["NEWTHIN"][3] is not None and out["OLDTHIN"][3] is None
    assert out["ABC-RE"][3] is None and out["ABC-RE1"][3] is None


def _bse_day(day, rows):
    return pd.DataFrame([{"date": pd.Timestamp(day), "isin": i, "code": c, "name": n, "open": 10.0, "high": 11.0, "low": 9.0,
                          "close": 10.0, "prev": 10.0, "volume": 100.0, "value": v} for c, n, i, v in rows])


@pytest.fixture
def only(monkeypatch, tmp_path):
    for k, f in {"ONLY_META": "m.json", "ONLY_FILE": "o.parquet", "CODES_FILE": "c.json"}.items():
        monkeypatch.setattr(bse, k, tmp_path / f)
    (tmp_path / "m.json").write_text(json.dumps({"symbols": {"500001": "KEPT"}, "names": {"500001": "KEPT LTD"}}))
    return lambda: json.loads((tmp_path / "m.json").read_text())


def test_a_new_bse_company_joins_on_its_first_day_and_leaves_before_a_year(only):
    new, old = ("545090", "NEWCO LTD", "INE000A01010", 0.02), ("531999", "OLDTHIN LTD", "INE000B01010", 0.02)
    bse.update_only([_bse_day("2026-12-28", [new, old])], set(), set())
    m = only()
    assert m["symbols"]["545090"] == "NEWCOLTD" and "531999" not in m["symbols"] and m["new"] == {"545090": "2026-12-28"}
    bars = pd.read_parquet(bse.ONLY_FILE)
    assert (bars["symbol"] == "NEWCOLTD").sum() == 1                 # its first day is kept, whatever Yahoo has
    bse.update_only([_bse_day("2027-06-28", [new])], set(), set())
    assert "545090" in only()["symbols"] and len(pd.read_parquet(bse.ONLY_FILE)) == 2
    bse.update_only([_bse_day("2027-11-29", [new])], set(), set())
    assert "545090" not in only()["symbols"]                         # never liquid: gone before it would count in the RS ranking
    bse.update_only([_bse_day("2027-11-30", [new])], set(), set())
    assert "545090" not in only()["symbols"]                         # and it does not come back as "new"


def test_a_new_bse_company_with_a_dead_companys_symbol_is_not_hidden_by_it(only):
    bse.update_only([_bse_day("2026-12-28", [("545053", "CLOUD", "INE000C01018", 0.02)])], set(), set(), {"CLOUD"})
    assert only()["symbols"]["545053"] == "CLOUD.B"


def test_a_new_bse_company_that_becomes_liquid_stays(only):
    for d in pd.bdate_range("2026-12-28", periods=12):
        bse.update_only([_bse_day(d, [("545090", "NEWCO LTD", "INE000A01010", 3.0)])], set(), set())
    assert only()["new"] == {} and "545090" in only()["symbols"]


def test_a_first_day_yahoo_does_not_have_comes_from_the_exchange(monkeypatch, tmp_path):
    days = pd.bdate_range("2026-12-01", "2026-12-24")
    bars = lambda s, ds: pd.DataFrame({"date": ds, "symbol": s, "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.0, "volume": 1000.0})
    pd.concat([bars("AAA", days), bars("^NSEI", days)], ignore_index=True).to_parquet(tmp_path / "p.parquet")
    monkeypatch.setattr(data, "PRICES_FILE", tmp_path / "p.parquet"); monkeypatch.setattr(data, "DATA", tmp_path)
    monkeypatch.setattr(data, "FAILED_FILE", tmp_path / "f.txt"); monkeypatch.setattr(data, "INDICES", {"^NSEI": "Nifty 50"})
    monkeypatch.setattr(data, "market_closed_for", lambda *a, **k: True)
    monkeypatch.setattr(data, "add_special_sessions", lambda df, only=None: df); monkeypatch.setattr(data, "repair_splits", lambda df: df)
    monkeypatch.setattr(data, "_forget_split_checks", lambda s: None)
    d1 = [pd.Timestamp("2026-12-28")]
    asked = []
    monkeypatch.setattr(data, "_recent_from_nse", lambda c, want, cfg: (asked.append(want), pd.concat([bars(s, d1) for s in ("AAA", "IPO", "^NSEI")], ignore_index=True), [], d1[0])[1:])
    monkeypatch.setattr(data, "download", lambda *a, **k: (data._no_rows(), ["IPO"]))
    df = data.update_prices(["AAA", "IPO"], {"data": {"index_backfill": False}})
    assert "IPO" in asked[0] and len(df[df["symbol"] == "IPO"]) == 1 and len(df[df["symbol"] == "AAA"]) == len(days) + 1

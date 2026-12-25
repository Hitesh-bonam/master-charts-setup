"""Unit tests for scanner/bases.py on synthetic price series.

    pytest -q
"""
import numpy as np
import pandas as pd
import pytest

from scanner.bases import Engine, analyze, passes, zigzag_contractions
from scanner.config import load_config

CFG = load_config()


def make_arr(closes, vols=None, spread=0.01):
    c = np.asarray(closes, float)
    n = len(c)
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + spread)
    l = np.minimum(o, c) * (1 - spread)
    v = np.asarray(vols if vols is not None else np.full(n, 1e6), float)
    dates = pd.bdate_range("2024-01-01", periods=n)
    s = pd.Series(c)
    arr = {"dates": dates, "o": o, "h": h, "l": l, "c": c, "v": v}
    for k in (10, 20, 50, 150, 200):
        arr[f"sma{k}"] = s.rolling(k).mean().to_numpy()
    arr["atr14"] = pd.Series(h - l).rolling(14).mean().to_numpy()
    return arr


def stock_at_factory(arr):
    c = arr["c"]

    def stock_at(t):
        return {"rs": 90, "rsMom": 5, "vs50": 5.0, "vs150": 8.0, "vs200": 10.0, "fromHigh": 10.0, "aboveLow": 60.0,
                "fromAth": 10.0, "mcap": 5000.0, "turn": 20.0, "liquid": True, "listedSess": 1000, "listedWk": 200,
                "tt": 1, "vol1050": 0.7, "atr1050": 0.7, "ud50": 1.2, "price": float(c[t])}
    return stock_at


def vcp_series():
    """Uptrend to 100, then a VCP: -20%, -10%, -5% pullbacks on falling volume, still under 100."""
    up = list(np.linspace(40, 100, 200))
    base = (list(np.linspace(99, 80, 10)) + list(np.linspace(81, 97, 10)) +      # T1 -20%
            list(np.linspace(96, 87.5, 6)) + list(np.linspace(88, 96.5, 6)) +    # T2 ~-10%
            list(np.linspace(96, 91.8, 4)) + list(np.linspace(92, 97, 4)))       # T3 ~-5%
    closes = up + base
    vols = [2e6] * len(up) + list(np.linspace(1.8e6, 5e5, len(base)))
    return closes, vols


def test_clear_vcp_is_found():
    closes, vols = vcp_series()
    arr = make_arr(closes, vols, spread=0.004)
    res = analyze(arr, CFG, stock_at_factory(arr))
    assert res["forming"], "expected an open base"
    f = res["forming"][0]
    m = f["m"]
    assert m["level"] == 1
    assert abs(m["pivot"] - 100) < 0.01
    assert 18 <= m["baseDepth"] <= 22
    assert m["dry"] < 0.9, "volume should dry up"
    assert m["tcount"] >= 2
    assert "VCP" in f["types"], f"types: {f['types']} m: {m}"


def test_straight_uptrend_has_no_base():
    closes = list(np.linspace(40, 120, 260))
    arr = make_arr(closes)
    res = analyze(arr, CFG, stock_at_factory(arr))
    assert res["forming"] == []
    assert res["episodes"] == []


def test_failed_poke_raises_the_lid():
    """A close over the pivot that falls back under it the next day is a failed poke, not a
    breakout: the base goes on and its lid becomes the poke's close (BananaPatterns' rule)."""
    closes, vols = vcp_series()
    tail = [100.15, 99.0, 98.5, 99.2]
    arr = make_arr(closes + tail, vols + [3e6] * len(tail), spread=0.004)
    b = len(closes)
    res = analyze(arr, CFG, stock_at_factory(arr))
    assert not [e for e in res["episodes"] if e["b"] == b and abs(e["pivot"] - 100) < 0.01], \
        "a one-day poke is not a breakout of the 100 base"
    assert res["forming"], "the base is still forming"
    assert abs(res["forming"][-1]["m"]["pivot"] - 100.15) < 1e-6, "lid rose to the poke's close"
    assert b - res["w0"] in res["marks"]["fp"], "the poke is marked on the chart"


def test_breakout_then_played_out():
    closes, vols = vcp_series()
    # breakout over 100 that holds for two days, then collapses back under the pivot
    tail = [100.6, 100.3, 100.2, 99.0, 95.0, 91.0, 88.0, 86.0, 85.0]
    arr = make_arr(closes + tail, vols + [3e6] * len(tail), spread=0.004)
    b = len(closes)
    res = analyze(arr, CFG, stock_at_factory(arr))
    eps = [e for e in res["episodes"] if abs(e["pivot"] - 100) < 0.01]
    assert eps and eps[0]["b"] == b, "the next two closes held above 100 -> a breakout"
    e = eps[0]
    assert e["po"]["d8"] is not None, "closed 8% under the pivot -> played out"
    assert e["types"], "the base passed a screen the day before the breakout"


def test_inner_base_needs_higher_low():
    """A lower peak on the way down is not a base; a right-side base with a higher low is."""
    down = list(np.linspace(100, 60, 30))                    # decline from the ATH
    bounce = list(np.linspace(61, 75, 8)) + list(np.linspace(74, 66, 8)) + list(np.linspace(67, 74, 8))
    arr = make_arr(list(np.linspace(30, 100, 120)) + down + bounce)
    eng = Engine(arr, CFG)
    w = eng.walk()
    starts = [s for s, p in w.stack]
    # the ATH base is open; the 75 peak on the right side (higher low than 60) is an inner base
    assert any(abs(arr["c"][s] - 100) < 0.01 for s in starts)
    assert any(abs(arr["c"][s] - 75) < 0.01 for s in starts)
    # no falling close from the decline counts as a base
    assert not any(60 < arr["c"][s] < 99 and s < 150 for s in starts)


def test_zigzag_counts_pullbacks():
    h = np.array([100, 98, 90, 85, 88, 95, 97, 93, 90, 92, 96, 95, 94, 96], float)
    l = h - 0.5
    cons = zigzag_contractions(h, l, 0, len(h) - 1, 4.0)
    assert len(cons) >= 2
    assert cons[0]["depth"] > cons[1]["depth"]


def test_rules_check():
    assert passes({"rs": 80, "coil": 0.5}, {"rs": [70, 99], "coil": [None, 0.9]})
    assert not passes({"rs": 60}, {"rs": [70, 99]})
    assert not passes({"rs": None}, {"rs": [70, 99]})


def _walk(closes, highs):
    c = np.asarray(closes, float)
    arr = make_arr(closes, spread=0.0)
    arr["h"] = np.maximum(np.asarray(highs, float), c)
    return Engine(arr, CFG).walk(), c


def test_young_base_lid_rises_under_its_high():
    """A base too young to break out: a close over its lid that stays under the base's highest
    high only raises the lid (the start stays); a close over that high starts a new base."""
    up = list(np.linspace(50, 100, 60))
    # pivot 100 with an intraday high of 104; pullback; close 102 (under 104): lid rises
    closes = up + [98, 97, 99, 102, 99, 98]
    highs = closes[:60] + [99, 98, 100, 103, 100, 99]
    highs[59] = 104.0
    w, c = _walk(closes, highs)
    assert [s for s, p in w.stack if abs(p - 102) < 1e-9] == [59], "same start (day 59), lid now 102"
    # the same, but the close clears 104: the young base ends and a new one starts that day
    closes2 = up + [98, 97, 99, 105, 99, 98]
    highs2 = closes2[:60] + [99, 98, 100, 106, 100, 99]
    highs2[59] = 104.0
    w2, _ = _walk(closes2, highs2)
    assert [s for s, p in w2.stack if abs(p - 105) < 1e-9] == [63]


def test_young_base_ends_when_a_close_over_its_lid_holds():
    """Under the base's highest high, a close over a young base's lid ends it if the next five closes stay at or above
    the old lid; one close back under it and only the lid rises (SCPL, 1 Dec 2026)."""
    up = list(np.linspace(50, 100, 60))

    def starts(after, hold=5):
        closes = up + [98, 97, 99, 102] + after                              # 102: over the 100 lid, under the 104 high
        highs = [x + 0.5 for x in closes]
        highs[59] = 104.0
        cfg = {**CFG, "bases": {**CFG["bases"], "breakout_holds_sessions": hold}}
        w = Engine({**make_arr(closes), "h": np.array(highs)}, cfg).walk()
        return [s for s, p in w.stack if abs(p - 102) < 1e-9]
    assert starts([101, 100.5, 101, 100.2, 100.1, 99]) == [63], "held five closes: a new base starts that day"
    assert starts([101, 100.5, 101, 100.2, 99.9, 99]) == [59], "the fifth close fell back: the same base, a higher lid"
    assert starts([101, 100.5]) == [63] and starts([101, 99.5]) == [59], "too new to be proven: as things stand today"
    assert starts([101, 100.5, 101, 100.2, 100.1, 99], hold=6) == [59], "a sixth close would have fallen back"


def test_strong_close_over_base_high_breaks_out_at_once():
    """An old base: a close over the lid AND over the base's highest high is a breakout even if the
    next closes slip back; over the lid but under that high it needs two closes to hold."""
    up = list(np.linspace(50, 100, 60))
    body = [97, 95, 93, 94, 96, 95, 94, 96, 97, 96, 95, 96, 97, 98]      # 14 sessions under 100
    hb = [x + 0.5 for x in body]
    hb[3] = 103.0                                                       # the base's highest high
    def run(poke, poke_high):
        closes = up + body + [poke, 99.0, 98.0]
        highs = closes[:60] + hb + [poke_high, 99.5, 98.5]
        w, _ = _walk(closes, highs)
        return [b for (s, p, b, lvl, o) in w.breakouts if s == 59]
    assert run(104.0, 104.5), "over the lid and the base high: a breakout"
    assert not run(101.0, 101.5), "under the base high and the next closes fail: a failed poke"


def test_equal_close_moves_the_start():
    up = list(np.linspace(50, 100, 60))
    closes = up + [100.0, 97, 96, 98, 97, 96, 95, 96, 97, 96, 95, 96, 97]
    w, c = _walk(closes, [x + 0.5 for x in closes])
    assert [s for s, p in w.stack if abs(p - 100) < 1e-9] == [60], "the pivot is the LAST highest close"


def test_history_floors_and_share_counts():
    from scanner.bases import screen_pass
    from scanner.universe import share_counts
    cfg = {"universe": {"min_history_days": 252}, "ma_rules_need_full_days": True}
    m = {"liquid": 1, "vs50": 5.0, "rs": 90}
    normal, ipo = {"rules": {"rs": [70, 99]}}, {"ignore_history_floor": True, "rules": {"vs50": [0, None]}}
    assert not screen_pass({**m, "listedSess": 251}, normal, cfg) and screen_pass({**m, "listedSess": 252}, normal, cfg)
    assert not screen_pass({**m, "listedSess": 49}, ipo, cfg) and screen_pass({**m, "listedSess": 50}, ipo, cfg)
    s = share_counts({"A": {"shares": 5}, "B": {"nse_shares": 7}, "C": {"shares": 5, "nse_shares": 6}, "D": {}, "E": None})
    assert s["A"] == 5 and s["B"] == 7 and s["C"] == 6 and s.isna().sum() == 2


def test_the_page_gets_every_rule_switch():
    """The page judges the screens again in the browser: each switch it reads must be written by the daily run."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "templates/assets/app.js").read_text(encoding="utf-8")
    run = (root / "scanner/run.py").read_text(encoding="utf-8")
    for key in ("ma_full_days", "round_shown", "universe", "stages", "screens"):
        assert re.search(rf"S\.R\.{key}\b", js) and f'"{key}":' in run, key


def test_a_base_is_young_until_its_tenth_session():
    """On the 9th session a close over the lid (under the base's highest high) still only raises it. From the
    10th on the same close ends the base: too short to list, so the next close is no breakout either."""
    up = list(np.linspace(50, 100, 60))

    def run(quiet):
        body = [97, 95, 94, 95, 96, 95, 94, 96, 97, 96][:quiet]
        closes = up + body + [101.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0]
        highs = [x + 0.2 for x in closes]
        highs[59] = 102.0                                                   # over the 101 close, under the 103 one
        w, _ = _walk(closes, highs)
        return [(s, b) for (s, p, b, lvl, o) in w.breakouts if s == 59]
    assert run(10) == [(59, 70)], "11 sessions: a listed breakout on the day it clears the lid"
    assert run(9) == [], "10 sessions: the base ended there and is not listed"


def test_outer_breakout_ends_the_young_base_inside_it():
    """The base around it breaks out: a young inner base does not live on with a higher lid."""
    up = list(np.linspace(50, 100, 60))
    closes = up + [96, 93, 91, 92, 93, 92, 93, 94, 95, 96, 97, 99.0, 98.0, 98.5, 98.0, 101.0, 100.5, 101.9, 101.5, 101.0, 101.2]
    highs = [x + 0.2 for x in closes]
    highs[71] = 103.0                                                       # the inner base's pivot day (99) ran to 103
    w = Engine({**make_arr(closes), "h": np.array(highs)}, CFG).walk()
    assert 59 in [x[0] for x in w.breakouts], "the outer base broke out"
    assert 71 not in [s for s, p in w.stack], "and the young base inside it ended with it"


def _bo(closes, highs=None, **rules):
    arr = make_arr(closes, spread=0.001)
    for i, x in (highs or {}).items():
        arr["h"][i] = x
    e = Engine(arr, {**CFG, "bases": {**CFG["bases"], **rules}})
    return e.walk(), e


def test_clearing_the_base_high_before_falling_under_the_lid_confirms_a_breakout():
    """A close over the lid (100) but under the base's highest high (102): two closes later it clears that high without
    having closed under the lid. That is the breakout, even though the week then ends under the lid."""
    up = list(np.linspace(60, 100, 60))
    base = [97, 95, 93, 92, 93, 94, 95, 96, 97, 98, 98.5, 99]
    closes = up + base + [101, 100.5, 103, 98, 97, 96, 95, 94, 93, 92]
    b = len(up) + len(base)
    assert [x[2] for x in _bo(closes, {len(up) + 2: 102})[0].breakouts if x[0] == len(up) - 1] == [b]
    back = up + base + [101, 99.5, 103, 98, 97, 96, 95, 94, 93, 92]           # back under the lid first: only a poke
    assert b not in [x[2] for x in _bo(back, {len(up) + 2: 102})[0].breakouts]


def test_a_poke_stands_as_the_breakout_when_the_base_then_breaks_down():
    """An inner base (lid 95) in an outer one (lid 100, low 80): it pokes over 95, falls back, and then closes under the
    outer base's low without a higher close. The base is gone, so the poke was its breakout (it shows as played out)."""
    up = list(np.linspace(60, 100, 60))
    fall = list(np.linspace(98, 80, 8)) + list(np.linspace(82, 95, 8))
    inner = [93, 91, 90, 89, 90, 91, 92, 93, 94, 94.2, 94.5, 94.6]
    head = up + fall + inner
    s, b = len(up) + len(fall) - 1, len(head)
    hi = {s + 3: 96.5}                                                        # the poke stays under the base's highest high
    down = head + [95.6, 94, 92, 88, 84, 78, 74, 72, 71, 70]
    has = lambda c, on: (s, b) in [(x[0], x[2]) for x in _bo(c, hi, poke_stands_if_base_dies=on)[0].breakouts]
    assert not has(down, False) and has(down, True)
    w, _ = _bo(down, hi, poke_stands_if_base_dies=True)
    assert w.died[(s, b)] > b and (b, s) not in [(x[0], x[1]) for x in w.fpokes]       # ...and has no failed-poke dot
    held = head + [95.6, 94, 92, 91, 90, 91, 92, 93, 94, 95]                  # the base goes on: still only a poke
    assert not has(held, True)
    regained = head + [95.6, 94, 92, 93, 97, 96.8, 97.2, 97.4, 98, 78, 74, 72]   # a higher close first: the base had carried on
    assert not has(regained, True)


def test_a_breakout_leaves_the_lists_when_the_base_around_it_breaks_down():
    """Three bases deep: lid 100 (low 70), inside it lid 95 (low 80), inside that lid 90, which breaks out to 92. Then the
    price closes under 70: the middle base is gone and the 92 breakout with it. The walk keeps it for backtests."""
    up = list(np.linspace(40, 100, 60))
    mid = list(np.linspace(97, 70, 10)) + list(np.linspace(72, 95, 12))
    low = list(np.linspace(92, 80, 6)) + list(np.linspace(82, 90, 5))
    inner = [88, 87, 86, 85.5, 86, 87, 88, 88.5, 89, 89.2, 89.4, 89.6]
    head = up + mid + low + inner
    s, b = len(up) + len(mid) + len(low) - 1, len(head)
    down = [80, 74, 69, 65, 62, 60]
    on = dict(drop_if_outer_base_dies=True, drop_if_gain_under_pct=4)
    w, _ = _bo(head + [92, 92.5, 92.2, 91, 90.5, 90.2] + down, **on)
    assert (s, b) in [(x[0], x[2]) for x in w.breakouts] and (s, b) in w.orphans
    assert not _bo(head + [92, 92.5, 92.2, 91, 90.5, 90.2] + down, drop_if_outer_base_dies=False)[0].orphans
    assert (s, b) not in _bo(head + [92, 93, 94, 94.5, 93, 92] + down, **on)[0].orphans              # it had gained 5%
    assert (s, b) not in _bo(head + [92, 92.5, 92.2, 96, 97, 98, 97, 96, 96, 96] + down, **on)[0].orphans   # the middle base broke out first


@pytest.mark.parametrize("days,listed", [(9, False), (10, True)])
def test_a_base_is_forming_once_it_is_two_weeks_old(days, listed):
    """10 sessions after its peak: BananaPatterns says 'a new base is forming — 2 wks' that day."""
    arr = make_arr(list(np.linspace(40, 100, 200)) + [96 + (i % 2) for i in range(days)])
    res = analyze(arr, CFG, stock_at_factory(arr))
    assert any(abs(f["m"]["pivot"] - 100) < 1e-9 for f in res["forming"]) is listed


def test_a_failed_poke_belongs_to_the_base_that_was_poked():
    """M&M, 24 Dec 2026: a days-old base near the bottom raised its lid, and the alert named the main base's far higher lid.
    Only a base old enough to break out has failed pokes, and each base carries its own: day, lid, day back under it."""
    from scanner.bases import analyze
    up = list(np.linspace(60, 100, 260))
    big = [97, 95, 93, 91, 89, 87, 85, 84, 83, 82]
    young = big + [85, 84, 83.5, 85.2, 84.5, 84.2]                             # 85 -> 85.2: a 3-day-old base raises its lid
    old = big + [84, 86, 88, 90, 92, 94, 96, 98, 100.1, 100.05, 99, 98]        # over the 100 lid, under its 101 high, back on day 3

    def fp(tail):
        arr = make_arr(up + tail, spread=0.001)
        arr["h"][259] = 101.0
        r = analyze(arr, CFG, lambda t: {})
        return r["walk"].fpokes, {f["s"]: f["m"]["fp"] for f in r["forming"]}, [str(x)[:10] for x in r["engine"].dates]
    pokes, by, _ = fp(young)
    assert pokes == [] and not any(by.values())
    pokes, by, days = fp(old)
    assert [(p[0], p[1]) for p in pokes] == [(278, 259)]
    assert by[259] == [days[278], 100.0, days[280]]


def test_poke_days_count_in_a_young_bases_highest_price():
    """Subex, Dec 2026: lid 21.14 (high 22.00), a poke to 21.18 whose day ran to 22.20, then a close at 22.01. That is over
    the first high but under the poke's: only another poke. The base keeps its start, as on BananaPatterns."""
    up = list(np.linspace(12, 21.14, 60))
    closes = up + [20.52, 20.30, 20.02, 20.01, 21.18, 20.17, 19.65, 22.01, 21.65, 21.14, 21.0, 20.73, 19.55, 19.19]
    highs = {59: 22.00, 64: 22.20, 67: 22.39}
    w, _ = _bo(closes, highs)
    assert (59, 22.01) in [(s, round(p, 2)) for s, p in w.stack]

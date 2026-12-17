"""Recent alerts: a stock is alerted on the day it starts a stage, not again while it stays there."""
from scanner.changes import events_for


def _stages(climbing):
    return {"VCP": {"forming": [], "fresh": [], "played": [],
                    "climbing": [(s, {"ep": {"label": "VCP · B3 · 5w", "pivot": 100.0, "bo": "2026-12-01"}, "m": {}})
                                 for s in climbing]}}


def test_climbing_alert_fires_once():
    rows = {"AAA": {"c": 112.0}, "BBB": {"c": 105.0}}
    prev = {"VCP": {"AAA": {"fresh": [100.0, "VCP · B3 · 5w"]}, "BBB": {"climbing": [100.0, "VCP · B3 · 5w"]}}}
    ev = events_for(_stages(["AAA", "BBB"]), prev, rows, "2026-12-18")["VCP"]
    climbs = [e for e in ev if e["k"] == "climb"]
    assert [e["s"] for e in climbs] == ["AAA"]          # BBB was already climbing yesterday
    assert "+12.0%" in climbs[0]["t"] and climbs[0]["d"] == "2026-12-18"


def test_no_climbing_alerts_without_a_previous_day():
    ev = events_for(_stages(["AAA"]), {}, {"AAA": {"c": 110.0}}, "2026-12-18")["VCP"]
    assert not [e for e in ev if e["k"] == "climb"]


def test_every_breakout_judged_on_its_own():
    """An older breakout that played out stays under Played out while a newer one climbs (as BananaPatterns lists them)."""
    from scanner.config import load_config
    from scanner.scan import M_FIELDS, PO_KEYS, SM_FIELDS
    from scanner.stages import stock_stages
    cfg = load_config()
    sm = {k: None for k in SM_FIELDS}
    sm.update(liquid=1, listedSess=999, rs=90, level=1)
    m = {k: 0 for k in M_FIELDS}
    m.update(level=1, ext=-5, baseWk=5)
    po_played = [None] * len(PO_KEYS)
    po_played[PO_KEYS.index("m50")] = [3, 95.0]
    ep = lambda bo, since, po: {"bo": bo, "since": since, "pivot": 100.0, "num": 1, "types": [], "po": po,
                                "m": [m[k] for k in M_FIELDS], "sm": [sm[k] for k in SM_FIELDS]}
    row = {"sm": [sm[k] for k in SM_FIELDS], "f": [],
           "e": [ep("2026-09-01", 60, po_played), ep("2026-11-20", 15, [None] * len(PO_KEYS))]}
    scfg = {"rules": {"rs": [70, 99]}}
    out = stock_stages(row, scfg, cfg)
    assert set(out) == {"played", "climbing"}
    assert out["played"]["ep"]["bo"] == "2026-09-01" and out["climbing"]["ep"]["bo"] == "2026-11-20"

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

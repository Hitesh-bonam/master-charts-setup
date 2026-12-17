"""Profit-target and time-limit exits."""
import numpy as np

from scanner.backtest import _exit_of, _hold_exit, _target_exit


def _bars(rows):
    a = np.array(rows, dtype=float)
    return a[:, 0], a[:, 1], a[:, 2], a[:, 3]


def test_target_fills_at_target_or_gap_open_and_skips_entry_day():
    #            o     h     l     c
    o, h, l, c = _bars([[100, 125, 99, 101],    # entry day: high over the target is ignored
                        [101, 104, 100, 103],
                        [104, 121, 103, 119],   # touches 120 -> fills at 120
                        [130, 131, 129, 130]])
    assert _target_exit(o, h, l, c, 0, 100.0, 20, 3) == (2, 120.0)
    o2, h2, l2, c2 = _bars([[100, 101, 99, 100], [125, 126, 124, 125]])   # gaps over the target
    assert _target_exit(o2, h2, l2, c2, 0, 100.0, 20, 1) == (1, 125.0)


def test_hold_exit_skips_locked_days():
    o, h, l, c = _bars([[100, 101, 99, 100], [101, 102, 100, 101], [105, 105, 105, 105], [106, 108, 104, 107]])
    assert _hold_exit(o, h, l, c, 0, 1, 3) == (1, 101.0)
    assert _hold_exit(o, h, l, c, 0, 2, 3) == (3, 107.0)      # day 2 is locked at the circuit
    assert _hold_exit(o, h, l, c, 0, 5, 3) is None


def test_stop_beats_target_on_the_same_day():
    cfg = {"backtest": {"stops_pct": [8], "breakeven_pct": [], "targets_pct": [20], "hold_sessions": [10],
                        "lines": []}}
    t = {"paths": {"S": [[3, 92.0]], "L": [], "B": [], "T": [[3, 120.0]], "H": [[10, 110.0]], "Q": None, "E": [50, 130.0]}}
    assert _exit_of(t, {"stop_pct": 8, "target_pct": 20}, cfg) == (3, 92.0, "stop")
    assert _exit_of(t, {"target_pct": 20, "hold_sessions": 10}, cfg) == (3, 120.0, "target")
    assert _exit_of(t, {"hold_sessions": 10}, cfg) == (10, 110.0, "time")


def test_health_check_flags_stale_and_small_builds(tmp_path, monkeypatch):
    import json
    from datetime import date

    from scanner import health
    docs = tmp_path / "docs"
    (docs / "data").mkdir(parents=True)
    rows = [{"s": f"S{i}", "d": "2026-12-01", "c": 10.0} for i in range(5)]
    (docs / "data" / "results.json").write_text(json.dumps({"asof": "2026-12-01", "rows": rows}))
    monkeypatch.setattr(health, "DOCS", docs)
    monkeypatch.setattr(health, "DATA", tmp_path)
    monkeypatch.setattr(health, "PRICES_FILE", tmp_path / "none.parquet")
    monkeypatch.setattr(health, "load_config", lambda: {"health": {"min_rows": 3}})
    assert health.check(date(2026, 12, 3)) == []
    bad = health.check(date(2026, 12, 20))
    assert any("days old" in b for b in bad)
    (tmp_path / "health.json").write_text(json.dumps({"rows": 100}))
    assert any("fell from 100" in b for b in health.check(date(2026, 12, 3)))


def test_market_closed_for_waits_for_the_close():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from scanner.data import market_closed_for

    ist = ZoneInfo("Asia/Kolkata")
    assert not market_closed_for("2026-12-17", datetime(2026, 12, 17, 10, 39, tzinfo=ist))   # mid-session
    assert not market_closed_for("2026-12-17", datetime(2026, 12, 17, 15, 59, tzinfo=ist))
    assert market_closed_for("2026-12-17", datetime(2026, 12, 17, 16, 0, tzinfo=ist))
    assert market_closed_for("2026-12-16", datetime(2026, 12, 17, 9, 31, tzinfo=ist))         # yesterday is final

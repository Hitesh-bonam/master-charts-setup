"""Today's change of the delayed live prices is measured from the right close."""
from scanner.live import change_pct


def test_yesterday_missing_at_yahoo_uses_our_close():
    # AARTIIND, 23 Dec 2026: Yahoo's bars went 21 Dec -> 23 Dec, so its change was -4.62%
    assert change_pct(439.25, "2026-12-23", [("2026-12-21", 460.55), ("2026-12-23", 439.25)], 437.35, "2026-12-22") == 0.43


def test_yahoo_newer_than_the_site_wins():
    # the site is a day behind: Yahoo's close of the session in between is the right one
    assert change_pct(110.0, "2026-12-23", [("2026-12-22", 100.0), ("2026-12-23", 110.0)], 90.0, "2026-12-21") == 10.0


def test_split_day_keeps_the_adjusted_close():
    assert change_pct(51.0, "2026-12-23", [("2026-12-22", 50.0), ("2026-12-23", 51.0)], 100.0, "2026-12-22") == 2.0


def test_after_the_daily_update_the_day_before_is_used():
    # the site already has today's close: it must not be compared with itself
    assert change_pct(110.0, "2026-12-23", [("2026-12-22", 100.0), ("2026-12-23", 110.0)], 110.0, "2026-12-23") == 10.0


def test_no_close_anywhere():
    assert change_pct(10.0, "2026-12-23", [("2026-12-23", 10.0)], None, "2026-12-22") is None


def test_quotes_waits_and_asks_again_when_yahoo_refuses(monkeypatch):
    import pandas as pd
    from scanner import live
    asked, slept = [], []

    class YF:
        @staticmethod
        def download(part, **k):
            asked.append(list(part))
            ok = part if len(asked) != 2 else part[:5]                    # the second batch is refused after five
            ix = pd.to_datetime(["2026-12-22", "2026-12-23"])
            return {t: pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": [10.0, 11.0], "Volume": 5}, index=ix) for t in ok}
    monkeypatch.setattr(live, "_setup_yf", lambda: YF)
    monkeypatch.setattr(live.time, "sleep", slept.append)
    tk = {f"S{i}.NS": f"S{i}" for i in range(60)} | {"^NSEI": "^NSEI"}
    day, q = live.quotes(tk, {}, "2026-12-22", batch=30, waits=(1, 2))
    assert day == "2026-12-23" and len(q) == 61 and slept == [1]
    assert asked[0][0] == "^NSEI"                                         # indices first
    assert not set(asked[-1]) & set(asked[0])                             # only the missing ones again


def test_quotes_gives_up_after_the_last_wait(monkeypatch):
    from scanner import live
    slept = []

    class YF:
        @staticmethod
        def download(part, **k):
            raise RuntimeError("Too Many Requests")
    monkeypatch.setattr(live, "_setup_yf", lambda: YF)
    monkeypatch.setattr(live.time, "sleep", slept.append)
    day, q = live.quotes({f"S{i}.NS": f"S{i}" for i in range(40)}, {}, "2026-12-22", batch=40, waits=(1, 2))
    assert (day, q, slept) == (None, {}, [1, 2])


def test_yahoo_names_by_series():
    from scanner.live import yahoo_name
    assert [yahoo_name("X", s) for s in ("EQ", "BE", None, "SM", "ST", "RR", "IV")] == \
        ["X.NS", "X.NS", "X.BO", "X-SM.NS", "X-SM.NS", "X-RR.NS", "X-IV.NS"]


def test_a_holiday_nobody_listed_is_not_open():
    from datetime import datetime
    from scanner.live import trading
    at = lambda h, m, d=25: datetime(2026, 12, d, h, m)
    assert not trading(at(9, 45), "2026-12-24") and not trading(at(12, 0), "2026-12-24") and not trading(at(12, 0), None)
    assert trading(at(9, 20), "2026-12-24")                       # Yahoo is still behind this early
    assert trading(at(12, 0, 24), "2026-12-24") and not trading(at(15, 45, 24), "2026-12-24")
    assert not trading(at(12, 0, 26), "2026-12-26")               # Saturday


def test_listed_holidays_are_weekdays():
    from datetime import date
    from scanner.config import load_config
    h = load_config()["site"]["holidays"]
    assert len(h) >= 11 and all(date.fromisoformat(d).weekday() < 5 and n for d, n in h.items())

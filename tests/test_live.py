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

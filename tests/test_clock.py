from datetime import datetime, timedelta

from scanner import clock


def day(hh=0, mm=0, d=22):
    return datetime(2026, 12, d, hh, mm, tzinfo=clock.IST)


def simulate(start, publish_at=None):
    """Every start the clock makes from `start` to midnight, minute by minute."""
    now, last, out = start, {}, []
    while now.day == start.day:
        if clock.awake(now, set()):
            pub = publish_at is not None and now >= publish_at
            if pub:
                break
            for j in clock.due(now, last, pub):
                last[j] = clock.slot(j, now)
                out.append((j, now.strftime("%H:%M")))
        now += timedelta(minutes=1)
    return out


def test_full_day():
    s = simulate(day(1, 20), publish_at=day(18, 50))
    live = [t for j, t in s if j == "live.yml"]
    assert live[0] == "09:20" and live[-1] == "15:50" and len(live) == 27
    assert [t for j, t in s if j == "daily.yml"] == ["16:35", "17:05", "17:35", "18:05", "18:35"]


def test_holiday_tries_are_few():
    s = [t for j, t in simulate(day(9, 0)) if j == "daily.yml"]
    assert len(s) <= 8


def test_late_start_catches_up_at_once():
    assert simulate(day(20, 3))[0][1] == "20:03"
    assert ("daily.yml", "20:03") in simulate(day(20, 3))


def test_sleeps_on_weekends_and_holidays():
    assert not clock.awake(day(12, 0, d=26), set())
    assert not clock.awake(day(12, 0, d=25), {"2026-12-25"})
    assert not clock.awake(day(0, 10), set())

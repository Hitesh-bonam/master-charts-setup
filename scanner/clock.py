"""Market-day clock: starts the other GitHub jobs on time.

GitHub's own scheduler delays or drops most scheduled runs of this repository (on 21 and 22 Dec 2026 it
started none of the evening updates). One run of this clock stays awake through the market day and starts
the jobs itself, so only ONE scheduled run has to arrive between midnight and the market's opening.
A job may last 6 hours, so after about 5 hours the clock hands over to a fresh run of itself.
It stops once the day's close is on the site.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_RUN = timedelta(hours=5, minutes=15)
TICK = 60                      # seconds between looks at the time
START, END = 30, 23 * 60 + 45  # 00:30 to 23:45 IST

# workflow file: (first minute of the day, last minute, every n minutes)
JOBS = {
    "live.yml": (9 * 60 + 20, 15 * 60 + 50, 15),
    "price-alerts.yml": (9 * 60 + 28, 15 * 60 + 58, 30),
    "announcements.yml": (8 * 60 + 30, 23 * 60, 30),
    "daily.yml": (16 * 60 + 35, 23 * 60 + 30, 30),
}
DAILY_FAST = 4                 # after this many tries (e.g. an unlisted market holiday) try only every 90 minutes


def minute(now: datetime) -> int:
    return now.hour * 60 + now.minute


def slot(job: str, now: datetime) -> int | None:
    """Number of the time slot `now` falls in for this job, None outside its hours."""
    a, b, every = JOBS[job]
    m = minute(now)
    if not a <= m <= b:
        return None
    n = (m - a) // every
    if job == "daily.yml" and n >= DAILY_FAST:
        n = DAILY_FAST + (n - DAILY_FAST) // 3
    return n


def awake(now: datetime, holidays: set[str]) -> bool:
    return now.weekday() < 5 and START <= minute(now) <= END and now.strftime("%Y-%m-%d") not in holidays


def due(now: datetime, last: dict[str, int], published: bool) -> list[str]:
    """Jobs whose slot has not been started yet. Marks nothing: the caller records what it started."""
    return [j for j in JOBS
            if (n := slot(j, now)) is not None and last.get(j) != n and not (j == "daily.yml" and published)]


def load_holidays() -> set[str]:
    f = Path(__file__).resolve().parent.parent / "data" / "nse_holidays.csv"
    try:
        return {ln.split(",")[0].strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln[:2] == "20"}
    except OSError:
        return set()


def gh(*args: str) -> tuple[bool, str]:
    r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    return r.returncode == 0, (r.stdout or r.stderr).strip()


def is_published(repo: str, day: str) -> bool:
    """Today's close is on the live site, from NSE's official file (not Yahoo's provisional prices)."""
    owner, name = repo.split("/")
    url = f"https://{owner.lower()}.github.io/{name}/data/results.json?t={int(time.time())}"
    with urllib.request.urlopen(url, timeout=60) as r:
        if json.loads(r.read().decode("utf-8")).get("asof") != day:
            return False
    ok, out = gh("api", f"repos/{repo}/contents/data/history", "--jq", ".[].name")
    return ok and f"{day}.provisional" not in out.split()


def busy(workflow: str) -> bool:
    ok, out = gh("run", "list", "--workflow", workflow, "--limit", "5", "--json", "status", "--jq", ".[].status")
    return ok and any(s != "completed" for s in out.split())


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    holidays = load_holidays()
    began = datetime.now(IST)
    last: dict[str, int] = {}
    while True:
        now = datetime.now(IST)
        if not awake(now, holidays):
            print(f"{now:%a %H:%M} IST: nothing to do now")
            return 0
        if now - began > MAX_RUN:
            ok, out = gh("workflow", "run", "clock.yml")
            print(f"{now:%H:%M} IST: handing over to a new run", "" if ok else out)
            return 0 if ok else 1
        published = False
        if minute(now) >= JOBS["daily.yml"][0]:
            # look at the site only when a daily try is due, or every 5 minutes to know when to stop
            if last.get("daily.yml") != slot("daily.yml", now) or minute(now) % 5 == 0:
                try:
                    published = is_published(repo, now.strftime("%Y-%m-%d"))
                except Exception as e:                      # a network hiccup must not stop the clock
                    print(f"{now:%H:%M} IST: site not readable ({type(e).__name__})")
        if published:
            print(f"{now:%H:%M} IST: today's close is on the site, done")
            gh("workflow", "run", "price-alerts.yml")       # check the alerts on the final candles
            return 0
        for job in due(now, last, published):
            try:
                if busy(job):
                    print(f"{now:%H:%M} IST: {job} is already running")
                    last[job] = slot(job, now)
                    continue
                ok, out = gh("workflow", "run", job)
            except subprocess.TimeoutExpired:
                ok, out = False, "timed out"
            print(f"{now:%H:%M} IST: {job}", "started" if ok else f"not started, will retry: {out}")
            if ok:
                last[job] = slot(job, now)
        sys.stdout.flush()
        time.sleep(TICK)


if __name__ == "__main__":
    sys.exit(main())

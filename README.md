# master.charts — a free breakout screener for NSE stocks

A free screener that runs itself. It finds **bases** — volatility contraction patterns
(VCP), blue-sky bases at all-time highs, multi-year breakouts and IPO bases — in every stock
listed on the NSE, every trading day. It publishes a website with:

- **Home**: the day at a glance — market mood, industries up, breakouts, filings that matter; 8 index
  cards (Nifty 50, Sensex, Midcap 150, Smallcap 250, Microcap 250, Nifty 500, Nifty Bank, India VIX);
  breadth cards with 20-session bars; leaders and laggards by industry, sector and sector index (1D, 1W, 1M, 3M);
  today's breakouts grouped by screen, industry or market cap; and company filings by category.
- **Screens**:
  - Stage tiles: *Forming*, *Fresh breakout*, *Climbing*, *Played out*.
  - A "what changed" feed written in plain English.
  - Cards with a chart showing the bases, the pivot line and the marks for squats, failed pokes and shakeouts.
  - Filters, 10 ways to sort, list and "breakup" views.
  - Your own screens: edit any rule and save it in your browser.
- **Stock pages** with a large interactive chart (daily, weekly or monthly candles, zoom and pan buttons, full screen,
  RS line, announcement marks), notes kept in your browser, "walk the list" through a screen, and three tabs:
  *Base characteristics* (every live and forming base and the last year's breakouts side by side; pick the rows; tap
  a base to mark it on the chart), *Stock measures* (each measure with the stock's rank and the median in its industry
  and sector) and *Peers* (the industry ranked by RS).
- **Market**:
  - Breadth: % above moving averages, new highs and lows, confirmed uptrend, near all-time highs, breakouts and squats.
  - Industry rotation and the strength map.
  - All NSE indices, and a tool that compares the returns of several stocks or indices.
- **Backtest**: every preset screen since April 2016. You can change the entry, stop, moving-average exit,
  break-even stop, costs, position count and sizing, and the backtest re-runs in your browser
  in milliseconds.
- **Watchlist** (kept in your browser), dark mode, search, explanations of every number.

Everything is free and stays free:

- GitHub Actions runs the daily scan. It is free for public repositories.
- GitHub Pages hosts the website.
- The data comes from free sources: NSE's own daily price files (the official "bhavcopy"), NSE's public lists,
  niftyindices.com, and Yahoo Finance for long price histories and company details.

There are no API keys, no servers and nothing to pay. **New listings are picked up automatically.** Each run re-reads NSE's
equity list, downloads the full history of any new symbol and screens it like every other stock.
The *IPO base* screen exists for fresh listings.

---

## 1. Put it on GitHub (one time, ~10 minutes)

1. Create a free account at <https://github.com> if you don't have one.
2. Click **New repository**. Name it `master.charts`, make it **Public** (Actions minutes are
   free and unlimited for public repos), and don't add a README.
3. Upload this folder. The easiest way is GitHub Desktop (<https://desktop.github.com>):
   *File → Add local repository → choose this folder → Publish repository*.
   From a terminal, do this instead:

   ```powershell
   cd master.charts
   git init -b main
   git add .
   git commit -m "First version"
   git remote add origin https://github.com/YOUR-NAME/master.charts.git
   git push -u origin main
   ```

4. Let the workflow write to the repo: **Settings → Actions → General → Workflow permissions →
   Read and write permissions → Save**.
5. Turn on the website: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
6. Run it the first time: **Actions → Daily scan → Run workflow** (set *backtest* to `yes`).
   The first run downloads 14 years of prices and company details for ~3,200 stocks (main board + SME). It takes about
   30–40 minutes, once. Every later run takes about **3–4 minutes**: the day's prices for every stock come
   from NSE in a single small file, and the scan uses all of GitHub's CPU cores.
7. When it finishes, your site is at `https://YOUR-NAME.github.io/master.charts/`. The link is also shown on the
   run's *deploy* step.

After that, nothing else is needed. The workflow tries every weekday at **16:37 IST**, then again at
17:07, 17:53, 19:11, 20:47 and 23:23 IST: GitHub sometimes starts scheduled runs late or skips them when it
is busy, and a try finds nothing to do once the day is published. It does nothing on market
holidays, which it detects because neither NSE nor Yahoo has a bar for that day.

**If something goes wrong.** Before publishing, `python -m scanner.health` checks the new build:
prices no more than 6 days old, at least 1,000 stocks, 90%+ of them with a bar for the latest day,
no broken closes, no duplicate bars, no backtest without trades, and no sudden drop in the
stock count (more than 15% fewer than last time). If any check fails, nothing is published (the site
keeps the last good version) and the workflow opens a GitHub issue labelled `daily-run-failed`, which
GitHub emails to you. The next good run closes it. The limits are in `config.yaml` under `health:`.

### How the data stays up to date

| what | how often | source |
|---|---|---|
| Daily prices of every stock and index | every trading day | NSE's official bhavcopy + index file; Yahoo if NSE can't be reached or hasn't published yet (NSE's bar replaces it next run) |
| Weekend sessions (Diwali Muhurat, Budget day, special Saturday sessions) | as they happen | NSE's bhavcopy. Yahoo misses most of them; 20 since 2012 are listed in `scanner/data.py` and added to every history, scaled for later splits |
| New listings (IPOs, new SME/main-board stocks) | every run | NSE's equity list; full history from Yahoo, then screened like any other stock |
| Splits and bonuses | every run | spotted when NSE's previous close disagrees with ours; that stock's history is re-downloaded already adjusted. Splits Yahoo itself left unadjusted (a −80% day) are fixed from NSE's own move that day |
| BSE traded value and BSE prices | every trading day | BSE's daily file (free). Turnover = NSE + BSE, as BananaPatterns measures it; a stock's years on BSE before it listed on NSE are charted from BSE |
| Company announcements | every 15 minutes on weekdays, every 2 hours at weekends | NSE's public announcements, results and board-meeting RSS feeds (`.github/workflows/announcements.yml`, kept in `data/announcements.json`; the site shows the last 45 days, renewed with the evening update) |
| BSE-only stocks (not on NSE) | every trading day | BSE's daily file; a BSE-only stock is added once its 20-day median turnover reaches ₹1 cr (history from Yahoo's BSE quote) |
| Sector, industry, share count (market cap) | new stocks at once, others monthly | Yahoo |
| Index members, price bands | every run | NSE / niftyindices.com |
| Backtest files | monthly (or on demand) | rebuilt from the price cache |

### Why the site isn't committed to the repo

The daily price cache (~85 MB) and the website data (~100 MB of charts) change every day. Committing them
would grow the repository by gigabytes a year. Instead:

- The prices live in the free **Actions cache**, packed into one folder. The files that go in it are listed in
  `.github/cache-files.txt`, so adding one doesn't invalidate the cache. A run with the cache takes a few
  minutes. If the cache is ever cleared, the next run downloads everything again (about 30 minutes).
- The website is published straight to **Pages** from the workflow.

Only small files are committed under `data/`: the stock list, metadata, daily stage snapshots for the feed
and pre-2012 all-time highs.

---

## 2. Run it on your own computer

Install Python 3.11 or newer, then:

```powershell
pip install -r requirements.txt
python -m scanner.run --force          # download + scan + build the site into docs/
python -m http.server 8000 --directory docs
```

Open <http://localhost:8000>.

The first run downloads everything (about 30 minutes). After that, `python -m scanner.run` only fetches
the new days. On Windows the scan uses one CPU core (Linux and macOS use all of them).

Useful flags:

| command | what it does |
|---|---|
| `python -m scanner.run --offline` | rebuild from cached prices, no downloads |
| `python -m scanner.run --backtest yes` | rebuild the backtest files (otherwise once a month) |
| `python -m scanner.run --limit 200` | quick test on 200 stocks |
| `python -m scanner.run --asof 2026-12-10` | rebuild the site as it looked after an earlier day |
| `python -m scanner.run --workers 1` | scan in one process (default: all CPU cores on Linux/macOS) |
| `python -m scanner.debug SIGMAADV SETL KABRAEXTRU` | print every base, contraction, pivot and stage for a few stocks and save `debug/SYMBOL.png` |
| `python -m scanner.build_site` | re-render only the HTML/JS/CSS (after editing `templates/`) |
| `python -m pytest -q` | unit tests for the base detection |

---

## 3. How it decides

- **Base**: a base starts on a *peak close* (the last one, if two closes tie), which becomes the **pivot**
  (the lid). The base lasts until a close goes above the pivot and the next five sessions also close at or
  above it, which is the **breakout**.
  - A close above the pivot that falls back under it within those five sessions is a **failed poke**: the base
    carries on, its lid rises to that close, and the poke day starts a small base of its own.
  - A close above the base's highest intraday high counts as a breakout at once.
  - A base under 2 weeks old can't break out: a close above its lid that stays under its highest high (days
    that closed above the lid don't count) just raises the lid; a close above that high, or one that the next
    five closes hold, ends it and a new base starts there. From its 10th session on, any close above the lid ends it.
  - When the base around it breaks out, a young base inside it ends too.
  - The outermost base is the one that began at the all-time high: level 1, "blue sky".
  - Inner bases form on the right side of a bigger base with a *higher low* (level 2, 3…).
  - Lower peaks on the way down are not bases.
  - A base must be at least `bases.min_weeks` old (2 weeks = 10 sessions) to count.
- **Numbering**: B1, B2… count the breakouts of the last 12 months, by breakout day.
- **Measures**:
  - Tightening: range of the 2nd half of the base ÷ the 1st half.
  - Volume dry-up: the same ratio for volume.
  - Up/down volume, dryness depth, depth, contractions (zigzag), squats, shakeouts and failed pokes.
  - RS rating: 40/20/20/20-weighted 3/6/9/12-month return, ranked 1–99 against every NSE stock.
  - Trend template and the rest; see *How it works* on the site.
- **Stages**:
  - *Forming*: under the pivot.
  - *Fresh*: broke out in the last 5 sessions.
  - *Climbing*: still holding.
  - *Played out*: a close 8% under the pivot, or under the 50-day line after closing above it. You can change this on the site.
- **Charts**: drag to move back in time, scroll or pinch to zoom, double-click to jump to the latest bar;
  a crosshair shows each day's OHLC, change, volume and relative volume. Up to 5 years of daily bars per stock.
- **Backtest**: breakouts are judged with only the data known the day before. Stops, moving-average exits,
  break-even stops, profit targets, time limits, circuit-locked days, max positions, RS-first priority,
  risk sizing, a turnover cap and costs are all modelled. The page shows the equity curve against the
  Nifty 500, drawdowns, year by year, how trades ended, the spread of returns, streaks and hold times,
  and can run the same settings on every screen side by side. The full rules are on the Backtest page.

## 4. Tune it

Every threshold is in **`config.yaml`**:

- the liquidity floors;
- base rules;
- the rules of each screen. Add a new screen there and it also gets its own backtest and feed;
- the played-out rule;
- backtest options and defaults.

Commit the change and the next run uses it. Screens you build on the website are saved in your browser only.

## 5. Files

```
scanner/
  universe.py    NSE main-board + SME lists, price bands, index members, Yahoo metadata
  compare_bp.py  compare our bases with tables copied from BananaPatterns stock pages
  data.py        prices: NSE daily files, Yahoo histories, split detection/repair, weekend sessions, cache
  bse.py         BSE daily files: NSE+BSE turnover, pre-NSE history, BSE-only stocks
  indicators.py  moving averages, RS rating, trend template, liquidity, breadth inputs
  bases.py       base engine: pivots, nesting, measures, contractions, breakouts, played-out triggers
  scan.py        per-stock rows for the website
  stages.py      stages per screen
  changes.py     "what changed" feed + daily snapshots (60 days kept)
  market.py      breadth, rotation, indices
  announcements.py  company filings from NSE's public RSS feeds
  backtest.py    candidate trades + every exit option + portfolio simulator
  build_site.py  templates/ -> docs/
  health.py      checks a new build before it is published
  run.py         the daily pipeline
  debug.py       inspect a few stocks
templates/       index.html + assets (app.js, chart.js, backtest.js, style.css)
tests/           unit tests
data/            cache + small committed files
.github/workflows/daily.yml
```

## 6. How close it is to BananaPatterns

Checked in Dec 2026 against numbers copied from BananaPatterns' own pages (files in `tests/`):

| what | match |
|---|---|
| Their bases (last 12 months + forming) that we also find — all four sets, 736 bases | 92% (677) |
| …found **and starting on exactly the same day** (tuning / hold-out / set 3 / set 4) | 82.9% overall: 80% / 92% / 78% / 85% of all their bases |
| Bases we show that they don't (same 736) | 246 — the price of the shakeout allowance (0.9× the stock's average daily range, at most 6%) that reproduces their inner bases |
| Pivot price exactly the same, on matched bases | 98–99% |
| Base depth exactly the same | 96% |
| Tightening / dry-up / up-down volume to the hundredth | 89% / 86% / 88% |
| RS rating within 3 points (120 stocks) | 95% |
| Market cap within 5% | 98% |
| VCP stage counts (forming / fresh / climbing / played) | 77 / 22 / 59 / 355 vs their 77 / 20 / 52 / 367 |
| Their VCP lists — same stock in the same stage | forming 90%, fresh 75%, climbing 78%, played 68% (78% overall) |
| VCP backtest, default settings (median of 60 runs) | 884 trades, 30.2% won, −7.3% avg loss, +33.0% avg win (theirs 862, 30.0%, −7.2%, +35.2%) |
| …the same, in runs that also hold their +844% TANLA trade | +34.8% avg win vs their +35.2% |

**About the backtest multiple and average win.** With 10 positions the book is full ~90% of the time, so
one different trade early on changes every later one. Dropping a random 2% of our candidates moves the VCP
multiple anywhere from 5.5× to 23.7× (their 14.6× is inside) and the average win from +28.5% to +36.0%.
Their average win carries one +844% trade (TANLA, June 2020): with it their figure is +35.2%, without it
+32.1%; our runs that hold it give +34.8%, those that don't +33.0%. Which side of that one trade a run lands
on is down to whether a slot was free that day.

Re-run the checks any time:

```powershell
python -m scanner.compare_starts -v                           # base start days, all four stock sets
python -m scanner.compare_bp tests/bp_reference_tables.json   # bases, measures
python -m scanner.diagnose_bp tests/bp_reference_tables.json  # why each missed base is missed
python -m scanner.compare_lists                               # stage lists
python -m scanner.compare_bt -v                               # our backtest trades vs their full trade list
python -m scanner.diagnose_bt tests/bp_trades_2022.json       # their 2022 backtest trades in our engine
python -m scanner.bt_lab VCP from=2022-01-01 to=2022-12-31    # re-run the simulator on saved candidates
```

What is still different: about 1 base in 7. In the cases left, a close above the lid that holds for
two sessions is a breakout for one site and only a raised lid for the other, on price action that looks
the same; no rule built from daily prices (closes, highs, lows, volume, any confirmation window) separates
them better than the one used here (93% of their lid-or-breakout decisions). The rest come from their
price history: for some stocks it starts later than ours (no 2007 all-time high for BHEL, for example).
The rules are all in `config.yaml` under `bases:`.

## 7. Known limits

- Long price histories come from Yahoo Finance, which is free but sometimes differs a little from
  BananaPatterns' data, so a small inner base can appear in one and not the other. Daily prices come from
  NSE itself. Yahoo sometimes serves the newest day with blank prices; the scanner never lets a blank bar
  overwrite a good one and fills the gap from NSE.
- Delisted stocks are not in the data, so backtests are a little optimistic (survivorship bias).
- Filings are shown with NSE's own one-line description; there is no free source of written summaries.
- Phase 2 ideas: earnings table, NSE announcements, breakout-by-breakout backtest statistics per stock.

Educational use only — not investment advice.

## Credits

`data/investing_pages.json` (page names on Investing.com, by ISIN) comes from the stock list of
[investpy](https://github.com/alvarobartt/investpy), © Álvaro Bartolomé del Canto, MIT License, plus pages added by hand.

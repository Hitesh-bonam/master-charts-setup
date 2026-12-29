"""Daily run: download -> scan -> stages -> feed -> market -> backtest -> website data.

    python -m scanner.run                 # normal daily run (skips weekends / NSE holidays)
    python -m scanner.run --force         # run even on a holiday
    python -m scanner.run --offline       # no downloads; rebuild from the cached prices
    python -m scanner.run --backtest yes  # also rebuild the backtest files (default: monthly / when missing)
    python -m scanner.run --limit 200     # quick test on the first 200 symbols
"""
from __future__ import annotations

import argparse
import json
import os
import logging
import math
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from . import backtest as bt_mod
from . import changes as ch_mod
from . import data as data_mod
from . import market as mk_mod
from . import bse as bse_mod
from . import universe as uni_mod
from .bases import LABEL_ABBR, hv_marks
from .build_site import build_site
from .config import (ATH_FILE, DOCS, HISTORY_DIR, HOLIDAYS_FILE, INDEX_MEMBERS_FILE, INDICES, ROOT, load_config,
                     setup_logging)
from .indicators import Panel
from .scan import M_FIELDS, PO_KEYS, SM_FIELDS, StockMeasures, _r, analyze_symbol, build_row
from .stages import STAGES, all_stages, stock_stages

log = logging.getLogger("scanner")


def slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")


def safe_name(tk: str) -> str:
    return tk.replace("^", "IDX_").replace(".", "_").replace("&", "and")


def _json(path: Path, obj, pretty=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":") if not pretty else None, indent=1 if pretty else None,
                               ensure_ascii=False, allow_nan=False, default=_default), encoding="utf-8")


def _default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        f = float(o)
        return f if math.isfinite(f) else None
    if isinstance(o, (np.bool_,)):
        return bool(o)
    raise TypeError(type(o))


def _clean_nan(x):
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: _clean_nan(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_clean_nan(v) for v in x]
    return x


def chart_payload(res: dict, cfg: dict) -> dict:
    """Price bars + bases + marks for one stock's chart (last `site.chart_sessions` sessions)."""
    arr = res["arr"]
    n = len(arr["c"])
    keep = min(n, int(cfg["site"].get("chart_sessions", 520)))
    i0 = n - keep
    w0 = res["w0"]
    shift = w0 - i0                  # chart-window index = engine-window index + shift
    bases = []
    for b in res["chart"]:
        a, e = b["a"] + shift, b["b"] + shift
        if e < 0:
            continue
        bases.append({**b, "a": max(a, 0), "b": e, "clip": int(a < 0 or b.get("clip", 0))})
    marks = {k: [d + shift for d in v if d + shift >= 0] for k, v in res["marks"].items()}
    hv = {str(i - i0): lab for i, lab in hv_marks(arr["v"]).items() if i >= i0}
    cons = []
    for f in res["forming"][:1]:
        for (hi, lo), d in zip(f["m"].get("consIdx", []), f["m"].get("cons", [])):
            if hi >= i0:
                cons.append([hi - i0, lo - i0, d])
    rnd = lambda a: [round(float(x), 2) for x in a[i0:]]
    return {
        "g0": int(res["g0"] + i0),
        "o": rnd(arr["o"]), "h": rnd(arr["h"]), "l": rnd(arr["l"]), "c": rnd(arr["c"]),
        "v": [int(x) for x in arr["v"][i0:]],
        "bases": bases, "marks": marks, "hv": hv, "cons": cons,
    }


_CTX: dict = {}
RIGHTS = re.compile(r"-RE\d*$")


def _scan_one(sym):
    """Everything the run needs from one stock, as plain picklable data (runs in a worker process)."""
    c = _CTX
    p, cfg, u = c["p"], c["cfg"], c["u"]
    try:
        res = analyze_symbol(p, c["sm"], sym, cfg, pre_ath=c["ath"].get(sym), min_bars=1)
    except Exception as e:                       # one bad series must not stop the run
        log.warning("%s: analysis failed: %s", sym, e)
        return None
    if res is None:
        return None
    g0 = res["g0"]
    w = res["walk"]
    b_days = [g0 + b_ for (s_, p_, b_, lvl, over) in w.breakouts]
    s_days = [g0 + d_ for (d_, s_, p_, lvl, over, above) in w.crosses if not above]
    cands = []
    if c["do_bt"] and res["n"] >= 30:
        try:
            cands = bt_mod.candidates_for_stock(res, sym, cfg, c["bt_screens"], c["g_bt"])
        except Exception as e:
            log.warning("%s: backtest candidates failed: %s", sym, e)
    last = len(res["arr"]["c"]) - 1
    s_now = res["stock_at"](last)
    mc = s_now.get("mcap")
    thin = ((s_now.get("turn") or 0) < u.get("keep_min_turnover_cr", 0.25)
            or (mc is not None and mc < u.get("keep_min_mcap_cr", 100)))
    # a company listed within the last year has its page and chart from its first day, however little it trades.
    # No screen lists it for that: under 30 sessions it has no bases, and the screens keep their liquidity floors
    young = res["n"] < u.get("new_listing_sessions", 252)
    thin = thin and not young
    if (RIGHTS.search(sym)                                             # a rights entitlement is not a share
            or g0 + last < c["n_dates"] - 5                            # not traded in the last week
            or (s_now.get("price") or 0) < min(u["min_price"], 10)
            or (thin and not u.get("keep_thin_if_listed", True))):
        return b_days, s_days, cands, None, None
    m = c["meta"].get(sym) or {}
    bands = c["bands"]
    info = {
        "n": m.get("name") or c["names"].get(sym, sym),
        "sec": m.get("sector"), "ind": m.get("industry"),
        "nind": c["im"].get("nse_industry", {}).get(sym),
        "band": (bands.get(sym) or {}).get("band"), "ser": (bands.get(sym) or {}).get("series"),
        "ix": c["member_of"].get(sym, []),
        "lst": c["listed"].get(sym),
    }
    row = _clean_nan(build_row(sym, res, info))
    if thin and not any(stock_stages(row, scfg, cfg) for scfg in cfg["screens"].values()):
        return b_days, s_days, cands, None, None       # hardly traded now, and no screen found it in the last 12 months
    return b_days, s_days, cands, row, chart_payload(res, cfg)


def _scan_all(symbols, ctx, workers):
    """Yield _scan_one for every symbol, in order. Uses several CPU cores where the OS can fork
    (Linux / GitHub Actions); one process elsewhere."""
    import multiprocessing as mp

    _CTX.clear()
    _CTX.update(ctx)
    if workers == 0:
        workers = os.cpu_count() or 1
    if workers > 1 and "fork" in mp.get_all_start_methods():
        log.info("scanning with %d processes", workers)
        try:
            with mp.get_context("fork").Pool(workers) as pool:  # children share the panels copy-on-write
                out = pool.map(_scan_one, symbols, chunksize=16)
            yield from out
            return
        except Exception as e:                  # never lose a day's run to the speed-up
            log.warning("parallel scan failed (%s) — scanning in one process", e)
    for sym in symbols:
        yield _scan_one(sym)


def _bse_only_symbols(cfg) -> list[str]:
    """BSE-only stocks we keep (and tell the metadata lookup to use their BSE quote)."""
    if not cfg["data"].get("bse_only", True) or not bse_mod.ONLY_META.exists():
        return []
    syms = set(bse_mod.only_symbols().values())
    uni_mod.BSE_TICKERS.update({s_: bse_mod.yahoo_ticker(s_) for s_ in syms})
    return sorted(syms)


def _all_stocks(p, nse_syms: set, bse_only: set, bse_val, names: dict, meta: dict, shares, asof: str) -> dict:
    """{asof, rows: [[symbol, name, exchanges (1 NSE, 2 BSE, 3 both), close, 1-day %, turnover cr, mcap cr,
    sector, last trade day]]} for every stock that traded in the last 10 sessions."""
    close = p.close.iloc[-10:]
    turn = p.turnover_cr.iloc[-10:]
    bse_recent = (bse_val.iloc[-10:].fillna(0).sum() > 0) if bse_val is not None else None
    codes = {s_: c_ for c_, s_ in bse_mod.only_symbols().items()}
    rows = []
    for sym in close.columns:
        col = close[sym].dropna()
        if col.empty or RIGHTS.search(sym):
            continue
        on_nse = sym in nse_syms and sym not in bse_only
        on_bse = sym in bse_only or bool(bse_recent is not None and bse_recent.get(sym, False))
        if not (on_nse or on_bse):
            continue
        c = float(col.iloc[-1])
        full = p.close[sym].dropna()
        prev = float(full.iloc[-2]) if len(full) >= 2 else None
        sh = shares.get(sym) if shares is not None else None
        t_ = turn[sym].dropna()
        m = meta.get(sym) or {}
        rows.append([sym, names.get(sym) or sym, (1 if on_nse else 0) + (2 if on_bse else 0), round(c, 2),
                     round((c / prev - 1) * 100, 2) if prev else None,
                     round(float(t_.iloc[-1]), 2) if len(t_) else None,
                     round(float(sh) * c / 1e7, 1) if sh and sh == sh else None,
                     m.get("sector"), col.index[-1].strftime("%Y-%m-%d"), codes.get(sym)])
    log.info("all-stocks list: %d (NSE %d, BSE %d)", len(rows), sum(1 for r in rows if r[2] & 1), sum(1 for r in rows if r[2] & 2))
    return {"asof": asof, "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="run even on weekends / NSE holidays")
    ap.add_argument("--offline", action="store_true", help="use cached prices only")
    ap.add_argument("--full-download", action="store_true", help="re-download all price history")
    ap.add_argument("--backtest", choices=["auto", "yes", "no"], default="auto")
    ap.add_argument("--limit", type=int, default=0, help="only the first N symbols (testing)")
    ap.add_argument("--workers", type=int, default=0, help="processes for the scan (0 = all CPU cores; Linux/macOS only)")
    ap.add_argument("--snapshot-only", action="store_true", help="with --asof: only store that day's stages, nothing else")
    ap.add_argument("--asof", default=None, help="rebuild as of an earlier day YYYY-MM-DD (implies --offline)")
    args = ap.parse_args(argv)
    if args.asof:
        args.offline = True
    if args.snapshot_only:
        args.backtest = "no"

    setup_logging(logging.INFO)
    cfg = load_config()
    t_all = time.time()
    today = data_mod.now_ist().date()
    if not args.force and not args.offline:
        if data_mod.is_holiday(today, HOLIDAYS_FILE):
            log.info("%s is a weekend / listed NSE holiday — nothing to do (use --force to run anyway)", today)
            return 0
        nifty = data_mod.latest_index_day()
        if nifty is None or nifty < today:
            log.info("Nifty has no bar for %s (market holiday, or Yahoo has not published it yet; last %s) — "
                     "nothing to do. Use --force to rebuild anyway.", today, nifty)
            return 0
        if not data_mod.market_closed_for(today):
            log.info("the market has not closed yet (%s IST) — today's prices are taken after 16:00 IST; nothing to do",
                     data_mod.now_ist().strftime("%H:%M"))
            return 0
        prov = HISTORY_DIR / f"{today}.provisional"
        if (HISTORY_DIR / f"{today}.json").exists() and not prov.exists():
            log.info("%s is already published — nothing to do (use --force to rebuild)", today)
            return 0
        if prov.exists():
            log.info("%s was published from Yahoo's provisional prices — rebuilding with NSE's official file", today)

    # ------------------------------------------------------------------ universe & data
    t = time.time()
    if args.offline:
        df = data_mod.load_prices()
        if df is None:
            sys.exit("no cached prices — run without --offline first")
        eq = pd.read_csv(ROOT / "data" / "symbols.csv")
        symbols = eq["symbol"].astype(str).tolist()
    else:
        eq = uni_mod.fetch_equity_list(cfg)
        symbols = eq["symbol"].tolist()
        uni_mod.fetch_price_bands()
        uni_mod.fetch_index_members()
        df = data_mod.update_prices(symbols, cfg, full=args.full_download)
        n0 = len(df)
        df = data_mod.fill_listing_gaps(df, eq)
        if len(df) != n0:
            data_mod.save_prices(df)
        if cfg["data"].get("bse", True):
            try:
                bse_mod.update(eq, cfg["data"].get("bse_start", "2016-01-01"))
                bse_mod.carry_over(eq)
                bse_mod.fill_only_days(set(eq["isin"].dropna()))
                if cfg["data"].get("nse_delisted", True) and not data_mod.DELISTED_FILE.exists():
                    log.info("first run: history of stocks no longer on NSE (one-time)")
                    data_mod.build_delisted(set(eq["symbol"].astype(str)), set(eq["isin"].dropna()),
                                            cfg["data"].get("bse_start", "2016-01-01"))
                if cfg["data"].get("bse_only", True) and not bse_mod.ONLY_META.exists():
                    log.info("first run: finding BSE-only stocks (one-time scan of BSE's files)")
                    bse_mod.scan_only(set(eq["isin"].dropna()), set(eq["symbol"].astype(str)),
                                      cfg["data"].get("bse_start", "2016-01-01"))
            except Exception as e:                       # BSE is extra: never let it stop the run
                log.warning("BSE files skipped this run: %s", e)
        data_mod.fetch_ath_before_start(symbols, cfg)
        uni_mod.refresh_meta(symbols + _bse_only_symbols(cfg), cfg)
        uni_mod.fetch_nse_shares()
    if args.asof:
        df = df[df["date"] <= pd.Timestamp(args.asof)]
    log.info("data ready in %.0fs", time.time() - t)
    # rules changed since the last run: work out the previous day's stages again with the new rules, or the
    # "what changed" feed would report every difference between old and new rules as a move of the stock
    rules = ch_mod.rules_id(cfg)
    if not args.asof and not args.limit and (ch_mod.RULES_FILE.read_text().strip() if ch_mod.RULES_FILE.exists() else "") != rules:
        prev_day, _ = ch_mod.load_previous(f"{df.loc[df['symbol'] == '^NSEI', 'date'].max():%Y-%m-%d}")
        if prev_day:
            import subprocess
            log.info("the rules changed: rebuilding the lists of %s with the new ones", prev_day)
            r = subprocess.run([sys.executable, "-m", "scanner.run", "--asof", prev_day, "--snapshot-only"], cwd=ROOT)
            if r.returncode:
                log.warning("could not rebuild %s — today's feed may list moves that are only rule changes", prev_day)
        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        ch_mod.RULES_FILE.write_text(rules + "\n", encoding="utf-8")
    if args.limit:
        symbols = symbols[: args.limit]

    _bse_only_symbols(cfg)
    meta = uni_mod.load_meta()
    ath = json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}
    bands_file = ROOT / "data" / "price_bands.json"
    bands = json.loads(bands_file.read_text()) if bands_file.exists() else {}
    im = json.loads(INDEX_MEMBERS_FILE.read_text()) if INDEX_MEMBERS_FILE.exists() else {"members": {}, "nse_industry": {}}
    names = dict(zip(eq["symbol"].astype(str), eq.get("name", eq["symbol"]).astype(str)))
    listed = dict(zip(eq["symbol"].astype(str), eq.get("listed", pd.Series([None] * len(eq))).astype(str)))
    member_of: dict[str, list[str]] = {}
    for ix, syms in im.get("members", {}).items():
        for s in syms:
            member_of.setdefault(s, []).append(ix)

    # ------------------------------------------------------------------ panels
    t = time.time()
    sym_set = set(symbols)
    stocks = df[df["symbol"].isin(sym_set)]
    idx_df = df[df["symbol"].isin(set(INDICES))]
    stocks, bse_cache, nse_first = bse_mod.attach(stocks, df.loc[df["symbol"] == "^NSEI", "date"], cfg, args.asof)
    if cfg["data"].get("nse_delisted", True) and not args.limit:
        # companies that stopped trading on NSE stay in (BananaPatterns: "companies that later stopped
        # trading are included"): from the delisted file, plus any cached stock no longer on NSE's list
        gone = df[~df["symbol"].isin(sym_set) & ~df["symbol"].isin(set(INDICES))]
        if data_mod.DELISTED_FILE.exists():
            dl = data_mod.really_delisted(pd.read_parquet(data_mod.DELISTED_FILE))
            dl = dl[~dl["symbol"].isin(sym_set) & ~dl["symbol"].isin(set(gone["symbol"]))]
            gone = pd.concat([gone, dl], ignore_index=True)
        if args.asof:
            gone = gone[gone["date"] <= pd.Timestamp(args.asof)]
        cal_ = set(df.loc[df["symbol"] == "^NSEI", "date"])
        gone = gone[gone["date"].isin(cal_)]
        if len(gone):
            extra = sorted(set(gone["symbol"]))
            stocks = pd.concat([stocks, gone], ignore_index=True)
            symbols = symbols + extra
            sym_set |= set(extra)
            names.update({s_: names.get(s_) or s_ for s_ in extra})
            log.info("stocks no longer on NSE kept in: %d", len(extra))
    bse_only_syms: set = set()
    if cfg["data"].get("bse_only", True):
        only, only_names = bse_mod.only_bars()
        if len(only):
            cal = set(df.loc[df["symbol"] == "^NSEI", "date"])
            only = only[only["date"].isin(cal)]
            if args.asof:
                only = only[only["date"] <= pd.Timestamp(args.asof)]
            extra = sorted(set(only["symbol"]) - sym_set)
            if args.limit:
                extra = []
            only = only[only["symbol"].isin(set(extra))]
            stocks = pd.concat([stocks, only], ignore_index=True)
            symbols = symbols + extra
            sym_set |= set(extra)
            names.update({s_: only_names.get(s_) or s_ for s_ in extra})
            bse_only_syms = set(extra)
            log.info("BSE-only stocks added: %d", len(extra))
    ath = data_mod.ath_on_daily_scale(ath, stocks)
    if cfg["data"].get("one_scale", True):
        if not args.offline:
            from . import actions
            actions.update(sorted(df.loc[df["symbol"] == "^NSEI", "date"].unique()))
        stocks, rescaled = data_mod.true_scale(stocks)
        stocks = data_mod.official_special_sessions(stocks)      # after true_scale: it needs both sides on one scale
        stocks = data_mod.fill_missing_days(stocks)              # sessions Yahoo lost for many stocks (18 Mar 2025)
        ath = data_mod.scale_ath(ath, rescaled)
        from . import exchange
        stocks, rescaled = exchange.repair(stocks, eq["symbol"].astype(str), args.offline)      # every bar since 2024 against NSE's own
        ath = data_mod.scale_ath(ath, rescaled)
    prices = data_mod.panels(stocks)
    shares = uni_mod.share_counts(meta)
    bse_val = bse_mod.value_panel(bse_cache, prices["close"].index, prices["close"].columns) if bse_cache is not None else None
    p = Panel(prices, cfg, shares=shares, ath_before=ath, bse_value=bse_val, nse_first=nse_first)
    sm = StockMeasures(p)
    dates = p.dates
    asof = dates[-1].strftime("%Y-%m-%d")
    # every stock trading on NSE or BSE, for the NSE / BSE lists on the Screens page (never stops the build)
    try:
        if args.snapshot_only:
            raise LookupError("not needed for a snapshot")
        from . import exchange_lists as xl_mod
        only_map = json.loads(bse_mod.ONLY_META.read_text(encoding="utf-8")).get("symbols", {}) if bse_mod.ONLY_META.exists() else {}
        lists = None if args.offline else xl_mod.build(list(dates[-5:]), names, meta, shares, only_map)
        if lists is not None:
            xl_mod.same_move_as_pages(lists["rows"], p.close, asof)
            _json(DOCS / "data" / "all_stocks.json", {"asof": asof, "source": "exchange files", **lists})
        else:                                          # an exchange file unreachable: the stocks we hold prices for
            _json(DOCS / "data" / "all_stocks.json",
                  {**_all_stocks(p, set(eq["symbol"].astype(str)), bse_only_syms, bse_val, names, meta, shares, asof),
                   "source": "site prices"})
    except Exception as exc:
        log.warning("all-stocks list skipped: %s", exc)
    log.info("panels: %d stocks x %d sessions (to %s) in %.0fs", len(p.symbols), len(dates), asof, time.time() - t)

    # ------------------------------------------------------------------ backtest due?
    bt_dir = DOCS / "data" / "backtest"
    if args.backtest == "yes":
        do_bt = True
    elif args.backtest == "no":
        do_bt = False
    else:
        stamp = bt_dir / "summary.json"
        try:
            built = json.loads(stamp.read_text(encoding="utf-8")).get("_built", "")
        except Exception:
            built = ""
        do_bt = built[:7] != asof[:7]          # once a month (and whenever the files are missing)
    bt_screens = {k: v for k, v in cfg["screens"].items()}
    g_bt = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(cfg["backtest"]["start"]))))

    # ------------------------------------------------------------------ scan every stock
    t = time.time()
    u = cfg["universe"]
    rows, charts = [], {}
    bo_days, sq_days = Counter(), Counter()
    cands: list[dict] = []
    ctx = dict(p=p, sm=sm, cfg=cfg, ath=ath, do_bt=do_bt, bt_screens=bt_screens, g_bt=g_bt, u=u, meta=meta,
               names=names, im=im, bands=bands, member_of=member_of, listed=listed, n_dates=len(dates))
    for i, out in enumerate(_scan_all(p.symbols, ctx, int(args.workers)), 1):
        if out is None:
            continue
        b_days, s_days, c, row, chart = out
        bo_days.update(b_days)
        sq_days.update(s_days)
        cands += c
        if row is not None:
            rows.append(row)
            charts[row["s"]] = chart
        if i % 500 == 0:
            log.info("scanned %d/%d (%.0fs)", i, len(p.symbols), time.time() - t)
    log.info("scan: %d stocks on the site, %d backtest candidates, %.0fs", len(rows), len(cands), time.time() - t)

    # ------------------------------------------------------------------ stages & feed
    stages = all_stages(rows, cfg)
    for name, st in stages.items():
        log.info("%-22s " + "  ".join(f"{k} {len(st[k])}" for k in STAGES), name)
    if args.snapshot_only:
        ch_mod.save_snapshot(asof, ch_mod.snapshot(stages), keep_days=400)
        return 0
    prev_day, prev = ch_mod.load_previous(asof)
    events = ch_mod.events_for(stages, prev, {r["s"]: r for r in rows}, asof, cfg["screens"]) if prev_day else {k: [] for k in stages}
    snap = ch_mod.snapshot(stages)
    ch_mod.save_snapshot(asof, snap, keep_days=60)
    prov = HISTORY_DIR / f"{asof}.provisional"
    if asof in data_mod.PROVISIONAL_DAYS:
        prov.write_text("built from Yahoo's prices before NSE published its daily file; the next run rebuilds it\n",
                        encoding="utf-8")
    elif prov.exists():
        prov.unlink()
    out = DOCS / "data"
    out.mkdir(parents=True, exist_ok=True)
    feed = ch_mod.merge_feed(ROOT / "data" / "history" / "feed.json", events, asof)
    _json(out / "feed.json", feed)

    # ------------------------------------------------------------------ market pages
    t = time.time()
    sm_idx = {k: i for i, k in enumerate(SM_FIELDS)}
    idx_prices = data_mod.panels(idx_df) if len(idx_df) else {"close": pd.DataFrame()}
    ev = {"bo": {dates[g]: n for g, n in bo_days.items()}, "sq": {dates[g]: n for g, n in sq_days.items()}}
    if "^CRSLDX" in idx_prices["close"].columns:
        ev["n500"] = idx_prices["close"]["^CRSLDX"].reindex(dates).ffill().to_dict()
    breadth = mk_mod.breadth(p, cfg, cfg["backtest"]["start"], events=ev)
    indices = mk_mod.index_table(idx_prices, p) if len(idx_df) else []
    g_rets = mk_mod.member_returns(p)
    seasoned = [r for r in rows if r["sm"][sm_idx["listedSess"]] >= 30]      # a company's first weeks would skew its industry
    ind_groups = mk_mod.groups(seasoned, "ind", sm_idx, min_size=3, rets=g_rets)
    sec_groups = mk_mod.groups(seasoned, "sec", sm_idx, min_size=3, rets=g_rets)
    nind_groups = mk_mod.groups(seasoned, "nind", sm_idx, min_size=3, rets=g_rets)
    hist = mk_mod.group_history(p, {g["g"]: g["members"] for g in ind_groups + sec_groups}, start=str(dates[-260].date()))
    if bench_ok := ("^CRSLDX" in idx_prices["close"].columns):
        bench = idx_prices["close"]["^CRSLDX"].reindex(dates).ffill()
    else:
        bench = pd.Series(np.nan, index=dates)
    _json(out / "breadth.json", breadth)
    try:
        from . import timeframes as tf_mod
        liq = [r["s"] for r in rows if r["sm"][sm_idx["liquid"]]]
        _json(out / "tf_breakouts.json", {"asof": asof, **tf_mod.breakouts(p, liq, cfg, ath)})
    except Exception as e:
        log.warning("weekly / monthly breakouts skipped: %s", e)
    try:
        from . import announcements as ann_mod
        ann_mod.merge(ann_mod.fetch())
        _json(out / "announcements.json", ann_mod.site_payload())
    except Exception as e:
        log.warning("announcements skipped: %s", e)
    syms = [r["s"] for r in rows]
    try:                                       # results dates, F&O, surveillance, latest filings: for cards and filters
        from . import announcements as ann_mod, extras as ex_mod
        _json(out / "extras.json", ex_mod.build(syms, asof, data_mod.now_ist().date(), ann_mod.site_payload()["items"], ind_groups, offline=args.offline))
    except Exception as e:
        log.warning("extras skipped: %s", e)
    rets = {s: [_r(g_rets.get(k, {}).get(s)) for k in ("r1w", "r1m", "r3m")] for s in syms}
    _json(out / "market.json", {"asof": asof, "indices": indices, "industries": ind_groups, "sectors": sec_groups,
                                "nse_industries": nind_groups, "history": hist, "rets": rets})
    for tk in idx_prices["close"].columns:
        sub = idx_df[idx_df["symbol"] == tk].sort_values("date").tail(int(cfg["site"].get("chart_sessions", 520)))
        if len(sub) < 30:
            continue
        g_first = int(np.searchsorted(dates.values, sub["date"].values[0]))
        _json(out / "charts" / f"{safe_name(tk)}.json", {
            "dates": [d.strftime("%Y-%m-%d") for d in sub["date"]],
            "o": [_r(x) for x in sub["open"]], "h": [_r(x) for x in sub["high"]], "l": [_r(x) for x in sub["low"]],
            "c": [_r(x) for x in sub["close"]], "v": [int(x) if x == x else 0 for x in sub["volume"]],
            "bases": [], "marks": {}, "hv": {}, "cons": [], "g0": g_first})
    log.info("market pages in %.0fs", time.time() - t)

    # ------------------------------------------------------------------ stock data
    t = time.time()
    chart_dir = out / "charts"
    chart_dir.mkdir(parents=True, exist_ok=True)
    keep = {f"{s}.json" for s in charts} | {f"{safe_name(tk)}.json" for tk in INDICES}
    for f in chart_dir.glob("*.json"):
        if f.name not in keep:
            f.unlink()
    for sym, ch in charts.items():
        _json(chart_dir / f"{sym}.json", _clean_nan(ch))
    cal_n = int(cfg["site"].get("chart_sessions", 520)) + 10
    results = {
        "asof": asof, "generated": data_mod.now_ist().strftime("%Y-%m-%d %H:%M IST"),
        "cal0": len(dates) - cal_n, "cal": [d.strftime("%Y-%m-%d") for d in dates[-cal_n:]],
        "fields": {"m": M_FIELDS, "sm": SM_FIELDS, "po": PO_KEYS},
        "screens": {k: {**v, "slug": slug(k), "abbr": LABEL_ABBR.get(k)} for k, v in cfg["screens"].items()},
        "stages": cfg["stages"], "universe": cfg["universe"], "tags": cfg.get("tags", {}),
        "holidays": {str(d): n for d, n in (cfg["site"].get("holidays") or {}).items() if str(d) > asof},
        "round_shown": bool(cfg.get("screens_round_as_shown", False)),
        "ma_full_days": bool(cfg.get("ma_rules_need_full_days")),
        "indices": {k: v for k, v in INDICES.items()}, "index_lists": sorted(im.get("members", {}).keys()),
        "rows": rows,
    }
    _json(out / "results.json", results)
    log.info("site data written in %.0fs (%d charts)", time.time() - t, len(charts))

    # ------------------------------------------------------------------ backtest
    if do_bt and cands:
        t = time.time()
        try:                                     # keep the candidates for quick re-runs (python -m scanner.bt_lab)
            import pickle
            (ROOT / "debug").mkdir(exist_ok=True)
            with open(ROOT / "debug" / "bt_cands.pkl", "wb") as fh:
                pickle.dump({"cands": cands, "dates": dates}, fh)
        except Exception as e:
            log.warning("could not save backtest candidates: %s", e)
        bt_mod.write_files(cands, dates, bench, cfg, bt_dir, {k: slug(k) for k in bt_screens})
        log.info("backtest files in %.0fs", time.time() - t)

    build_site(cfg)
    log.info("all done in %.1f min", (time.time() - t_all) / 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())

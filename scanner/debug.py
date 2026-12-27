"""Inspect base detection for a few stocks.

    python -m scanner.debug SIGMAADV SETL KABRAEXTRU [--months 12] [--out debug]

Prints every open base, the recent breakouts, contractions, pivots and the stage on each preset
screen, and saves a chart PNG per stock (debug/SYMBOL.png) to compare with a real chart.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import data as data_mod
from .bases import hv_marks
from .config import ATH_FILE, ROOT, load_config, setup_logging
from .indicators import Panel
from .scan import StockMeasures, analyze_symbol, build_row
from .stages import earlier_best, played_offset, played_why, stock_stages, unpack
from .universe import load_meta, share_counts

log = logging.getLogger("scanner.debug")


def load_panel(cfg: dict, symbols_needed: list[str] | None = None) -> Panel:
    df = data_mod.load_prices()
    if df is None:
        sys.exit("No price cache yet — run `python -m scanner.run` first.")
    from . import bse as bse_mod
    stocks = df[~df["symbol"].str.startswith("^")]
    stocks, cache, nse_first = bse_mod.attach(stocks, df.loc[df["symbol"] == "^NSEI", "date"], cfg)
    ath = data_mod.ath_on_daily_scale(json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}, stocks)
    stocks, rescaled = data_mod.true_scale(stocks)
    stocks = data_mod.official_special_sessions(stocks)      # after true_scale: it needs both sides on one scale
    stocks = data_mod.fill_missing_days(stocks)
    meta = load_meta()
    shares = share_counts(meta)
    ath = data_mod.scale_ath(ath, rescaled)
    from . import exchange
    stocks, rescaled = exchange.repair(stocks, pd.read_csv(ATH_FILE.with_name("symbols.csv"))["symbol"].astype(str), offline=True)
    prices = data_mod.panels(stocks)
    ath = data_mod.scale_ath(ath, rescaled)
    bv = bse_mod.value_panel(cache, prices["close"].index, prices["close"].columns)
    return Panel(prices, cfg, shares=shares, ath_before=ath, bse_value=bv, nse_first=nse_first)


def fmt(x, nd=1, suffix=""):
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.{nd}f}{suffix}"
    return f"{x}{suffix}"


def describe(sym: str, p: Panel, sm: StockMeasures, cfg: dict, meta: dict, ath: dict) -> dict | None:
    res = analyze_symbol(p, sm, sym, cfg, pre_ath=ath.get(sym))
    if res is None:
        print(f"\n{sym}: not enough data")
        return None
    info = {"n": (meta.get(sym) or {}).get("name") or sym}
    row = build_row(sym, res, info)
    arr = res["arr"]
    last = len(arr["c"]) - 1
    s_now = res["stock_at"](last)
    eng = res["engine"]
    print("=" * 100)
    print(f"{sym} — {info['n']}   {arr['dates'][last].date()}  close ₹{arr['c'][last]:.2f}  "
          f"RS {fmt(s_now['rs'],0)} (Δ1m {fmt(s_now['rsMom'],0)})  vs50 {fmt(s_now['vs50'],1,'%')}  "
          f"vs200 {fmt(s_now['vs200'],1,'%')}  from52wH {fmt(s_now['fromHigh'],1,'%')}  "
          f"mcap ₹{fmt(s_now['mcap'],0)} cr  turnover ₹{fmt(s_now['turn'],2)} cr  liquid={s_now['liquid']}  TT={s_now['tt']}")
    if eng.pre:
        print(f"  pre-2012 all-time high: ₹{eng.pre[1]:.2f} on {eng.pre[2].date()}")
    print(f"  base count resets after: {arr['dates'][res['reset']].date() if res['reset'] >= 0 else 'never (above SMA200 throughout)'}")
    print("\n  OPEN BASES (outer first)")
    if not res["forming"]:
        print("    none — the stock is at / just made a new closing high with no qualifying base")
    for f in res["forming"]:
        m = f["m"]
        cons = " → ".join(f"{d:.1f}%" for d in m.get("cons", [])) or "—"
        print(f"    [{f['label']}]  start {f['start']}  pivot ₹{m['pivot']:.2f}  low ₹{m['low']:.2f}  "
              f"depth {m['baseDepth']:.1f}%  now vs pivot {m['ext']:+.1f}%  level {m['level']}  overhead {m['overhead']:.1f}%")
        print(f"        tightening(coil) {fmt(m['coil'],2)}  dry-up {fmt(m['dry'],2)}  up/down vol {fmt(m['ud'],2)} "
              f"(net {fmt(m['net'],2)})  dryness depth {fmt(m.get('dryDepth'),2)} ({m.get('quietAgo','—')} sessions ago)  "
              f"squats {m['squats']}  shakeouts {m['shakeouts']}")
        print(f"        contractions (zigzag {cfg['bases']['zigzag_pct']}%): {cons}   T-count {m['tcount']}  "
              f"each tighter: {'yes' if m['tdecr'] else 'no'}")
    print("\n  BREAKOUTS IN THE LAST 12 MONTHS")
    rule = cfg["stages"]["played_out"]
    any_bo = False
    for e in res["episodes"]:
        if e["since"] > 252:
            continue
        any_bo = True
        off = played_offset(e["po"], rule)
        if off is not None and off <= e["since"]:
            status = f"played out {arr['dates'][e['b'] + off].date()} ({played_why(e['po'], rule, off)})"
        else:
            status = "live" + (" — fresh" if e["since"] < cfg["stages"]["fresh_sessions"] else " — climbing")
        m = e["m"]
        print(f"    {e['bo']}  [{e['label']}]  base from {e['start']}  pivot ₹{e['pivot']:.2f}  "
              f"depth {m['baseDepth']:.1f}%  coil {fmt(m['coil'],2)}  dry {fmt(m['dry'],2)}  "
              f"lvl {m['level']}  vol {fmt(e.get('boVolX'),1)}×  peak +{e['peak']:.0f}%  now {e['ext']:+.1f}%  "
              f"{'FAILED POKE  ' if e.get('fpoke') else ''}{status}")
    if not any_bo:
        print("    none")
    print("\n  STAGE ON EACH SCREEN")
    for name, scfg in cfg["screens"].items():
        st = stock_stages(row, scfg, cfg)
        parts = []
        for stage, inf in st.items():
            if stage == "forming":
                parts.append(f"Forming {inf['base']['label']} (pivot ₹{inf['m']['pivot']:.2f}, {inf['m']['ext']:+.1f}%)")
            else:
                parts.append(f"{stage.title()} — broke out {inf['ep']['bo']} over ₹{inf['ep']['pivot']:.2f}")
        abbr = {"VCP": "VCP", "Blue sky": "Sky", "Multi-year breakouts": "MYB", "IPO base": "IPO"}.get(name)
        eb = earlier_best(row, abbr, rule) if abbr else None
        extra = f"   · earlier bases B{eb['num']} {eb['gain']:+d}%" if eb and eb.get("num") else ""
        print(f"    {name:22s} {' | '.join(parts) if parts else 'not on this screen'}{extra}")
    return res


def save_png(sym: str, res: dict, out_dir: Path, months: int = 9) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    arr = res["arr"]
    n = len(arr["c"])
    show = min(n, int(months * 21))
    i0 = n - show
    w0 = res["w0"]
    o, h, l, c, v = (arr[k][i0:] for k in ("o", "h", "l", "c", "v"))
    x = np.arange(show)
    fig, (ax, axv) = plt.subplots(2, 1, figsize=(15, 8), sharex=True,
                                  gridspec_kw={"height_ratios": [4, 1], "hspace": 0.02})
    up = c >= o
    col = np.where(up, "#1a8a4a", "#d2392f")
    ax.vlines(x, l, h, color=col, linewidth=0.8)
    ax.bar(x, np.abs(c - o) + 1e-9, bottom=np.minimum(o, c), color=col, width=0.6)
    for name, color in (("sma50", "#3b82c4"), ("sma200", "#b0b0b0")):
        ma = arr.get(name)
        if ma is not None:
            ax.plot(x, ma[i0:], color=color, linewidth=1, label=name.upper())
    for b in res["chart"]:
        a_g, b_g = b["a"] + w0, b["b"] + w0
        if b_g < i0:
            continue
        a_x, b_x = max(a_g, i0) - i0, b_g - i0
        lo, pv = b["lo"], b["p"]
        inner = b["lvl"] > 1
        ax.add_patch(Rectangle((a_x - 0.4, lo), b_x - a_x + 0.8, pv - lo, fill=True,
                               facecolor=("#1a8a4a" if not inner else "#888888"), alpha=0.06,
                               edgecolor=("#1a8a4a" if not inner else "#777777"), linestyle=":", linewidth=1))
        ax.text(a_x, pv * 1.004, b["lab"], fontsize=7, color="#156f3b" if not inner else "#555555", va="bottom")
    if res["forming"]:
        f = sorted(res["forming"], key=lambda f: f["m"]["level"])[0]
        pv = f["m"]["pivot"]
        ax.axhline(pv, color="#1a8a4a", linestyle="--", linewidth=1)
        ax.text(0, pv, f" pivot ₹{pv:.2f}", color="white", fontsize=8, va="center",
                bbox=dict(facecolor="#1a8a4a", edgecolor="none", pad=1.5))
        for (hi_i, lo_i), d in zip(f["m"].get("consIdx", []), f["m"].get("cons", [])):
            if hi_i >= i0:
                ax.plot([hi_i - i0, lo_i - i0], [arr["h"][hi_i], arr["l"][lo_i]], color="#d99200", linewidth=1)
                ax.text(lo_i - i0, arr["l"][lo_i] * 0.99, f"-{d:.0f}%", fontsize=7, color="#b07800", ha="center", va="top")
    for d in res["marks"].get("sq", []):
        g = d + w0
        if g >= i0:
            ax.scatter([g - i0], [arr["h"][g] * 1.01], s=30, facecolors="none", edgecolors="#d99200", linewidths=1.2)
    for d in res["marks"].get("fp", []):
        g = d + w0
        if g >= i0:
            ax.scatter([g - i0], [arr["h"][g] * 1.015], s=12, color="#d2392f")
    for d in res["marks"].get("so", []):
        g = d + w0
        if g >= i0:
            ax.scatter([g - i0], [arr["l"][g] * 0.99], s=10, color="#3b82c4")
    axv.bar(x, v, color=col, width=0.7, alpha=0.6)
    for i, lab in hv_marks(arr["v"]).items():
        if i >= i0:
            axv.text(i - i0, arr["v"][i], lab, fontsize=6, ha="center", va="bottom", color="#555")
    ticks = np.linspace(0, show - 1, 8).astype(int)
    axv.set_xticks(ticks)
    axv.set_xticklabels([arr["dates"][i0 + t].strftime("%d %b %y") for t in ticks], fontsize=8)
    ax.set_title(f"{sym} — daily, last {months} months (bases, pivot, contractions; ○ squat, ● failed poke)", fontsize=10)
    ax.grid(alpha=0.15)
    axv.grid(alpha=0.15)
    ax.legend(loc="upper left", fontsize=7)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{sym}.png"
    fig.savefig(path, dpi=110, bbox_inches="tight")
    plt.close(fig)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbols", nargs="+")
    ap.add_argument("--months", type=int, default=9)
    ap.add_argument("--out", default=str(ROOT / "debug"))
    args = ap.parse_args(argv)
    setup_logging(logging.WARNING)
    cfg = load_config()
    t = time.time()
    p = load_panel(cfg)
    sm = StockMeasures(p)
    meta = load_meta()
    ath = json.loads(ATH_FILE.read_text()) if ATH_FILE.exists() else {}
    print(f"(loaded {len(p.symbols)} stocks × {len(p.dates)} days in {time.time() - t:.0f}s; "
          f"last session {p.dates[-1].date()})")
    for sym in args.symbols:
        sym = sym.upper().replace(".NS", "")
        if sym not in sm.col:
            print(f"\n{sym}: not in the price cache")
            continue
        res = describe(sym, p, sm, cfg, meta, ath)
        if res:
            path = save_png(sym, res, Path(args.out), args.months)
            print(f"\n  chart saved: {path}")


if __name__ == "__main__":
    main()

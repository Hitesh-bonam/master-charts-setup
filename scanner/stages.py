"""Stages and tags.

Every stock a screen finds sits in one of four stages:
  * Forming        — an open base that passes the screen today, still under its pivot
  * Fresh breakout — closed above the pivot of a base that passed the screen (judged the day
                     before the breakout) within the last `stages.fresh_sessions` sessions
  * Climbing       — broke out earlier and has not played out
  * Played out     — the breakout fell back by the played-out rule (default: a close 8% under
                     the pivot, or a close under the 50-day SMA after closing above it once)

The site recomputes all of this in the browser for any custom screen / played-out rule; the
Python version here drives the "what changed" feed and the stored daily snapshots.
"""
from __future__ import annotations

from .bases import base_label, screen_pass
from .scan import M_FIELDS, PO_KEYS, SM_FIELDS

STAGES = ("forming", "fresh", "climbing", "played")


def unpack(arr: list, fields: list[str]) -> dict:
    return {k: arr[i] for i, k in enumerate(fields)}


def po_dict(po) -> dict:
    return dict(zip(PO_KEYS, po)) if isinstance(po, list) else (po or {})


def label_of(x: dict, wk: float) -> str:
    return base_label(x.get("types") or [], x.get("num"), wk)


def played_offset(po, rule: dict) -> int | None:
    """Sessions after the breakout at which the played-out rule first fired (None = not yet)."""
    po = po_dict(po)
    offs = []
    k = rule.get("below_pivot_pct")
    if k is not None and po.get(f"d{int(k)}"):
        offs.append(po[f"d{int(k)}"][0])
    ma = rule.get("below_ma")
    if ma is not None and po.get(f"m{int(ma)}"):
        offs.append(po[f"m{int(ma)}"][0])
    g = rule.get("gain_pct")
    if g is not None and po.get(f"g{int(g)}"):
        offs.append(po[f"g{int(g)}"][0])
    a = rule.get("atr_trail_mult")
    if a is not None and po.get(f"a{float(a)}"):
        offs.append(po[f"a{float(a)}"][0])
    return min(offs) if offs else None


def played_why(po, rule: dict, off: int) -> str:
    po = po_dict(po)
    k = rule.get("below_pivot_pct")
    if k is not None and po.get(f"d{int(k)}") and po[f"d{int(k)}"][0] == off:
        return f"closed {int(k)}% under its pivot"
    ma = rule.get("below_ma")
    if ma is not None and po.get(f"m{int(ma)}") and po[f"m{int(ma)}"][0] == off:
        return f"closed below its {int(ma)}-day line"
    g = rule.get("gain_pct")
    if g is not None and po.get(f"g{int(g)}") and po[f"g{int(g)}"][0] == off:
        return f"reached +{int(g)}% from its pivot"
    return "hit its ATR trailing stop"


def stock_stages(row: dict, scfg: dict, cfg: dict, rule: dict | None = None) -> dict:
    """Stage entries of one stock for one screen -> {stage: info dict}."""
    st = cfg["stages"]
    rule = rule or st["played_out"]
    fresh_n = int(st.get("fresh_sessions", 5))
    lookback = int(st.get("played_lookback_sessions", 63))
    sm_now = unpack(row["sm"], SM_FIELDS)
    out: dict = {}
    # ---- forming: outermost open base that passes
    best = None
    for f in row.get("f", []):
        m = unpack(f["m"], M_FIELDS)
        if screen_pass({**sm_now, **m}, scfg, cfg):
            if best is None or m["level"] < best[1]["level"]:
                best = (f, m)
    if best:
        f, m = best
        f.setdefault("label", label_of(f, m["baseWk"]))
        out["forming"] = {"base": f, "m": m}
    # ---- breakouts judged the day before, same-day pivots merged at the lowest
    by_day: dict[str, tuple] = {}
    for e in row.get("e", []):
        m = unpack(e["m"], M_FIELDS)
        sm = unpack(e["sm"], SM_FIELDS)
        if not screen_pass({**sm, **m}, scfg, cfg):
            continue
        cur = by_day.get(e["bo"])
        if cur is None or e["pivot"] < cur[0]["pivot"]:
            by_day[e["bo"]] = (e, m)
    if by_day and (st.get("played_any_episode") or st.get("live_any_episode")):
        # BananaPatterns lists every qualifying breakout of the window on its own: an older breakout that
        # played out shows under Played out even when a newer one is climbing (a stock can be in both lists).
        days = sorted(by_day, reverse=True)
        for i, d in enumerate(days):
            e, m = by_day[d]
            e.setdefault("label", label_of(e, m["baseWk"]))
            off = played_offset(e["po"], rule)
            if off is not None and off <= e["since"]:
                if "played" not in out and e["since"] - off <= lookback and (i == 0 or st.get("played_any_episode")):
                    out["played"] = {"ep": e, "m": m, "off": off, "why": played_why(e["po"], rule, off)}
            elif i == 0 or st.get("live_any_episode"):
                k = "fresh" if e["since"] < fresh_n else "climbing"
                if k not in out:
                    out[k] = {"ep": e, "m": m}
        return out
    if by_day:
        e, m = by_day[max(by_day)]                       # the latest qualifying breakout
        e.setdefault("label", label_of(e, m["baseWk"]))
        off = played_offset(e["po"], rule)
        if off is not None and off <= e["since"]:
            if e["since"] - off <= lookback:
                out["played"] = {"ep": e, "m": m, "off": off, "why": played_why(e["po"], rule, off)}
        elif e["since"] < fresh_n:
            out["fresh"] = {"ep": e, "m": m}
        else:
            out["climbing"] = {"ep": e, "m": m}
    return out


def earlier_best(row: dict, abbr: str | None, rule: dict, exclude_bo: str | None = None) -> dict | None:
    """Best earlier breakout of this kind: pivot -> played-out close (or today's close if still live)."""
    best = None
    for e in row.get("e", []):
        if abbr and abbr not in e.get("types", []):
            continue
        if exclude_bo and e["bo"] >= exclude_bo:
            continue
        off = played_offset(e["po"], rule)
        if off is not None and off <= e["since"]:
            exit_close = None
            for k, v in po_dict(e["po"]).items():
                if v and v[0] == off:
                    exit_close = v[1]
                    break
            gain = (exit_close / e["pivot"] - 1) * 100 if exit_close else None
        else:
            gain = e["ext"]
        if gain is None:
            continue
        if best is None or gain > best["gain"]:
            best = {"num": e["num"], "gain": round(gain), "bo": e["bo"]}
    return best


def all_stages(rows: list[dict], cfg: dict) -> dict:
    """{screen: {stage: [ (symbol, info) ]}} for every preset screen."""
    out = {}
    for name, scfg in cfg["screens"].items():
        res = {s: [] for s in STAGES}
        for row in rows:
            for stage, info in stock_stages(row, scfg, cfg).items():
                res[stage].append((row["s"], info))
        out[name] = res
    return out

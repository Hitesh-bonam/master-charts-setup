"""'What changed' feed: today's stages compared with the last stored snapshot, in plain English."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import HISTORY_DIR
from .scan import SM_FIELDS
from .stages import STAGES

log = logging.getLogger("scanner.changes")


def _rs(x):
    return f"₹{x:,.2f}" if x is not None else "—"


def snapshot(stages: dict) -> dict:
    """{screen: {sym: {stage: [pivot, label]}}} — what is stored per day."""
    out = {}
    for screen, by_stage in stages.items():
        d: dict = {}
        for stage in STAGES:
            for sym, info in by_stage[stage]:
                x = info["base"] if stage == "forming" else info["ep"]
                d.setdefault(sym, {})[stage] = [info["m"]["pivot"] if stage == "forming" else x["pivot"], x["label"]]
        out[screen] = d
    return out


def _was(before, stage):
    """stage info of a symbol in the previous snapshot (handles the older list format)."""
    if not before:
        return None
    if isinstance(before, list):
        return before[1:] if before[0] == stage else None
    return before.get(stage)


def load_previous(today: str) -> tuple[str | None, dict]:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in HISTORY_DIR.glob("20*.json") if p.stem < today)
    if not files:
        return None, {}
    p = files[-1]
    try:
        return p.stem, json.loads(p.read_text(encoding="utf-8"))["screens"]
    except Exception:
        return None, {}


RULES_FILE = HISTORY_DIR / "rules.txt"


def rules_id(cfg: dict) -> str:
    """Short id of everything that decides which stock sits in which stage."""
    import hashlib
    import inspect

    from . import bases, bse, data, exchange, scan, stages
    h = hashlib.sha256()
    keys = ("universe", "indicators", "bases", "screens", "stages", "ma_rules_need_full_days", "screens_round_as_shown")
    h.update(json.dumps({k: cfg.get(k) for k in keys}, sort_keys=True, default=str).encode())
    for p in (Path(bases.__file__), Path(stages.__file__), data.SCALE_FIXES):
        if p.exists():
            h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    for f in (data.true_scale, data.official_special_sessions, data.fill_missing_days, bse.nse_holes, bse.fill_holes, bse.bhavcopy, bse.fill_only_days, bse._adj_factors,
              data.ath_on_daily_scale, data.monthly_high, exchange.renamed, exchange.scales, exchange.match, scan.StockMeasures.at):      # the price repairs move stocks between lists too
        h.update(inspect.getsource(f).encode())
    return h.hexdigest()[:16]


def save_snapshot(today: str, snap: dict, keep_days: int = 60) -> None:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    (HISTORY_DIR / f"{today}.json").write_text(json.dumps({"date": today, "screens": snap}, separators=(",", ":")),
                                               encoding="utf-8")
    cutoff = (datetime.fromisoformat(today) - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    for p in HISTORY_DIR.glob("20*.json"):
        if p.stem < cutoff:
            p.unlink()


NAMES = {"vs50": "distance from the 50-day line", "vs200": "distance from the 200-day line", "rs": "RS rating",
         "coil": "tightening", "dry": "volume dry-up", "baseDepth": "base depth", "baseWk": "base length",
         "fromHigh": "distance under the 52-week high", "aboveLow": "distance above the 52-week low",
         "level": "level", "ext": "distance from the pivot", "tt": "trend template", "turn": "turnover",
         "mcap": "market cap", "tcount": "contraction count", "tdecr": "tightening contractions",
         "tlast": "last contraction", "vol1050": "10/50-day volume"}


def why_left(row: dict | None, scfg: dict | None) -> str:
    """The first rule the stock's outermost open base now fails, in words."""
    if not row or not scfg or not row.get("f"):
        return "its base broke down or the stock made a new high"
    from .stages import unpack
    from .scan import M_FIELDS
    sm = unpack(row["sm"], SM_FIELDS)
    if not sm.get("liquid"):
        return "it fell under the liquidity floor"
    m = unpack(row["f"][0]["m"], M_FIELDS)
    mm = {**sm, **m}
    for k, (lo, hi) in scfg["rules"].items():
        x = mm.get(k)
        if x is None:
            continue
        if lo is not None and x < lo:
            return f"{NAMES.get(k, k)} is {x:g}, under the screen's minimum of {lo:g}"
        if hi is not None and x > hi:
            return f"{NAMES.get(k, k)} is {x:g}, over the screen's maximum of {hi:g}"
    return "its base no longer fits the rules"


def events_for(stages: dict, prev: dict, rows_by_sym: dict, today: str, screens: dict | None = None) -> dict:
    """{screen: [event]} — event = {d, s, k, t} (k = kind, t = sentence)."""
    out = {}
    for screen, by_stage in stages.items():
        pv = prev.get(screen, {})
        ev = []
        now_syms = set()
        for stage in STAGES:
            for sym, info in by_stage[stage]:
                now_syms.add(sym)
                row = rows_by_sym.get(sym, {})
                before = pv.get(sym)
                close = row.get("c")
                if stage == "fresh":
                    e = info["ep"]
                    if e["bo"] != today:
                        continue
                    inner = "an inner base" if (info["m"].get("level") or 1) > 1 else "its base"
                    above = (close / e["pivot"] - 1) * 100 if close else 0
                    vol = f", on {e['vx']:.1f}× its 20-day median volume" if e.get("vx") else ""
                    ev.append({"k": "bo", "s": sym, "t": f"broke out of {inner} ({e['label']}). Closed {_rs(close)} — "
                                                            f"{above:.1f}% above the {_rs(e['pivot'])} lid{vol}."})
                elif stage == "forming":
                    m = info["m"]
                    lab = info["base"]["label"]
                    if _was(before, "forming") is None:
                        ev.append({"k": "join", "s": sym, "t": f"is forming a base: {lab}, "
                                                                f"{abs(m['ext']):.1f}% under its {_rs(m['pivot'])} pivot."})
                    fp = info["base"].get("fp")          # [day over the lid, that lid, day back under it], of this very base
                    if fp and fp[2] == today:
                        day = f"{int(fp[0][8:])} {'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[int(fp[0][5:7]) - 1]}"
                        ev.append({"k": "fpoke", "s": sym, "t": f"failed poke — closed above its {_rs(fp[1])} pivot on {day} "
                                                                 f"but back under it today; the base goes on with its lid at "
                                                                 f"{_rs(m['pivot'])}."})
                    sq = info["base"].get("sq") or []
                    if sq and sq[-1] == today:
                        ev.append({"k": "squat", "s": sym, "t": f"squatted — pushed above its {_rs(m['pivot'])} pivot "
                                                                 f"during the day but closed back under at {_rs(close)}."})
                elif stage == "climbing":
                    e = info["ep"]
                    if _was(before, "climbing") is None and pv:
                        gain = (close / e["pivot"] - 1) * 100 if close else 0
                        ev.append({"k": "climb", "s": sym, "t": f"started climbing — held its {e['label']} breakout "
                                                                 f"past the fresh window; {gain:+.1f}% from the "
                                                                 f"{_rs(e['pivot'])} pivot."})
                elif stage == "played":
                    if info["off"] is not None and info["off"] == info["ep"]["since"]:      # fired today
                        ev.append({"k": "played", "s": sym, "t": f"played out — {info['why']}."})
        forming_now = {sym for sym, _ in by_stage["forming"]}
        fresh_now = {sym for sym, _ in by_stage["fresh"]}
        for sym, before in pv.items():
            was = _was(before, "forming")
            if was and sym not in forming_now and sym not in fresh_now:
                why = why_left(rows_by_sym.get(sym), (screens or {}).get(screen))
                ev.append({"k": "left", "s": sym, "t": f"left the screen ({was[-1]}) — {why}."})
        order = {"bo": 0, "climb": 1, "squat": 2, "fpoke": 3, "played": 4, "join": 5, "left": 6}
        ev.sort(key=lambda x: (order.get(x["k"], 9), x["s"]))
        for x in ev:
            x["d"] = today
        out[screen] = ev
    return out


def merge_feed(path: Path, new: dict, today: str, keep_sessions: int = 10) -> dict:
    """Keep the last `keep_sessions` distinct days of events per screen."""
    old = {}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            old = {}
    out = {}
    for screen in set(old) | set(new):
        items = [x for x in old.get(screen, []) if x.get("d") != today] + new.get(screen, [])
        days = sorted({x["d"] for x in items}, reverse=True)[:keep_sessions]
        items = [x for x in items if x["d"] in set(days)]
        items.sort(key=lambda x: x["d"], reverse=True)
        out[screen] = items
    path.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return out

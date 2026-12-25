"""Bonus issues and face-value splits as NSE announces them, for the days Yahoo's history leaves unadjusted.

NSE's daily bundle (PRddmmyy.zip) holds a `bc` file: every corporate action with its ex-date and purpose, a few days
ahead ("BONUS 1:1", "FVSPLT FRM RS 10 TO RE 1", "DEMERGER"). data/corp_actions.json keeps the bonuses and splits:

    {"days": [files read], "f": {"SYMBOL|ex-date": factor for the prices before that day}}

data.true_scale() uses the factor. Without it the stock's opening price has to stand in for the ratio, which is right
for a demerger but wrong for a bonus: SHETHJI (1:1) opened 13% up on 14 Dec 2026 and its history was scaled by 0.566."""
from __future__ import annotations

import io
import json
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from .config import DATA

log = logging.getLogger("scanner.actions")
FILE = DATA / "corp_actions.json"
URL = "https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{dmy}.zip"
SERIES = {"EQ", "BE", "BZ", "SM", "ST", "SZ"}
NUM = r"(\d+(?:\.\d+)?)"
BONUS = re.compile(r"\bBON(?:US)?(?: ISSUE)?\s*" + NUM + r"\s*:\s*" + NUM)
SPLIT = re.compile(r"\bF\.?V\.?\s*S\w*\.?\s*(?:FRM|FROM)?\s*R[SE]\.?\s*" + NUM + r"\s*(?:/-)?\s*TO\s*(?:R[SE]\.?)?\s*" + NUM)


def factor(purpose: str) -> float | None:
    """What the prices before the ex-date are multiplied by; None for anything but a bonus or a split."""
    p, f = purpose.upper().replace("FRMRS", "FRM RS").replace("SPLTFRM", "SPLT FRM"), 1.0
    b, s = BONUS.search(p), SPLIT.search(p)
    if b and float(b[1]) + float(b[2]) > 0:
        f *= float(b[2]) / (float(b[1]) + float(b[2]))          # a:b = a new shares for every b held
    if s and float(s[1]) > 0:
        f *= float(s[2]) / float(s[1])
    return round(f, 8) if 0 < f < 1 else None


def parse(text: str) -> dict[str, float]:
    out = {}
    for line in text.splitlines()[1:]:
        q = [x.strip() for x in line.split(",")]
        if len(q) >= 10 and q[0] in SERIES and re.fullmatch(r"\d{4}-\d\d-\d\d", q[6]):
            f = factor(",".join(q[9:]))
            if f:
                out[f"{q[1]}|{q[6]}"] = f
    return out


def load() -> dict:
    try:
        st = json.loads(FILE.read_text(encoding="utf-8"))
        return {"days": list(st["days"]), "f": dict(st["f"])}
    except (OSError, ValueError, KeyError):
        return {"days": [], "f": {}}


def _get(day: str) -> str | None:
    try:
        r = requests.get(URL.format(dmy=pd.Timestamp(day).strftime("%d%m%y")), headers={"User-Agent": "Mozilla/5.0"}, timeout=40)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        return z.read(next(n for n in z.namelist() if n.lower().split("/")[-1].startswith("bc"))).decode("latin1")
    except Exception as exc:                                    # not published yet / unreachable: the next run tries again
        log.info("corporate actions of %s: %s", day, exc)
        return None


def update(sessions: list, back: int = 5) -> int:
    """Read the files of the newest sessions not read yet. Never stops the run."""
    st = load()
    todo = [d for d in (f"{pd.Timestamp(x):%Y-%m-%d}" for x in sessions[-back:]) if d not in st["days"]]
    if not todo:
        return 0
    with ThreadPoolExecutor(3) as ex:
        got = list(zip(todo, ex.map(_get, todo)))
    new = 0
    for day, text in got:
        if text is None:
            continue
        st["days"].append(day)
        for k, f in parse(text).items():
            new += k not in st["f"]
            st["f"][k] = f
    st["days"] = sorted(set(st["days"]))[-30:]
    FILE.write_text(json.dumps({"days": st["days"], "f": dict(sorted(st["f"].items()))}, indent=0), encoding="utf-8")
    log.info("corporate actions: %d files read, %d new bonuses / splits, %d known", sum(t is not None for _, t in got), new, len(st["f"]))
    return new

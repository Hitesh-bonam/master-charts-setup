"""Facts shown beside the chart and used by the filters on the Screens page: results dates, latest filing,
F&O list, exchange surveillance, and how strong each industry is.

Everything comes from NSE's public archive files (no login):
  * PRddmmyy.zip       the daily bhavcopy bundle; its `bm` file lists the board meetings companies called that
                       day (with the purpose), its `an` file the filings made that day
  * fo_mktlots.csv     every stock with futures & options
  * REG1_INDddmmyy.csv the daily surveillance indicator (GSM, ASM, ESM, insolvency, pledge)
None of it can stop the daily build: a file that can't be read leaves the last known list in place.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd

from .config import DATA
from .universe import HEADERS, NSE_SHARES_URL, http_get

log = logging.getLogger("scanner.extras")

RESULTS_FILE = DATA / "results_dates.json"      # {"read": [days], "m": {sym: [[meeting day, period end, day called]]}, "f": {sym: {period end: day filed}}}
INVESTING_FILE = DATA / "investing_pages.json"  # {first 9 characters of the ISIN (they survive a split): page name on Investing.com}
LISTS_FILE = DATA / "stock_flags.json"          # last good F&O and surveillance lists
FO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
SURV_URL = "https://nsearchives.nseindia.com/content/cm/REG1_IND{dmy}.csv"
BACK_DAYS = 125                                 # one full results season and the one before it
KEEP_DAYS = 230

MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
BM_LINE = re.compile(r"^.*?\s([A-Z0-9&\-]+) : (\d\d-[A-Za-z]{3}-\d{4}) : (.*)$")
AN_LINE = re.compile(r"\s([A-Z0-9&\-]+) : (.*)$")
FILED = re.compile(r"submitted to the exchange,?\s+(?:the\s+)?(?:\w+\s+){0,3}financial results?", re.I)
PERIOD = re.compile(r"ended\s+(?:on\s+)?(?:\d{1,2}(?:st|nd|rd|th)?[\s\-]+)?([A-Za-z]{3,9})[\s,\-]+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?(\d{4})", re.I)


# ------------------------------------------------------------------ results dates
def quarter_end(day: str) -> str:
    """The last quarter that had ended by `day`: what results published on that day are about."""
    d = date.fromisoformat(day)
    m = (d.month - 1) // 3 * 3
    return f"{d.year - 1}-12" if m == 0 else f"{d.year}-{m:02d}"


def period_of(text: str, day: str) -> str:
    """'... for the period ended September 30, 2026' -> '2026-09'; else the quarter before `day`."""
    m = PERIOD.search(text)
    if m:
        mon = MONTHS.get(m[1][:3].lower())
        if mon in (3, 6, 9, 12):
            p = f"{m[2]}-{mon:02d}"
            gap = (int(day[:4]) - int(m[2])) * 12 + int(day[5:7]) - mon
            if 0 <= gap <= 8:
                return p
    return quarter_end(day)


def read_day(bm: str, an: str, day: str) -> tuple[list, list]:
    """(meetings called for results, results filed) in one day's files."""
    meets, filed = [], []
    for ln in bm.splitlines():
        m = BM_LINE.match(ln.strip())
        if m and re.search(r"financial result", m[3], re.I):
            try:
                on = datetime.strptime(m[2].title(), "%d-%b-%Y").strftime("%Y-%m-%d")
            except ValueError:
                continue
            meets.append((m[1], on, period_of(m[3], on)))
    for ln in an.splitlines():
        m = AN_LINE.search(ln)
        if m and FILED.search(m[2]) and not re.search(r"clarification|voting", m[2][:60], re.I):
            filed.append((m[1], period_of(m[2], day)))
    return meets, filed


def _get_day(day: date):
    """(bm text, an text), None when the exchange has no file for that day, False when it couldn't be read."""
    import requests

    try:
        r = requests.get(NSE_SHARES_URL.format(dmy=day.strftime("%d%m%y")), headers=HEADERS, timeout=40)
        if r.status_code == 404:
            return None
        if not r.ok:
            return False
        z = zipfile.ZipFile(io.BytesIO(r.content))
        t = {n[:2].lower(): z.read(n).decode("utf-8", errors="replace") for n in z.namelist() if n[:2].lower() in ("bm", "an")}
        return t.get("bm", ""), t.get("an", "")
    except Exception as exc:
        log.debug("results dates %s: %s", day, exc)
        return False


def _load(path, empty):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return empty


def update_results(today: date) -> dict:
    """Read the days not read yet (all of the last ~4 months the first time, one file a day after that)."""
    st = _load(RESULTS_FILE, {"read": [], "m": {}, "f": {}})
    have = set(st["read"])
    todo = [d for d in (today - timedelta(days=i) for i in range(BACK_DAYS)) if d.weekday() < 5 and d.isoformat() not in have]
    todo.sort()
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(_get_day, todo))
    for d, res in zip(todo, got):
        day = d.isoformat()
        if res is False or (res is None and (today - d).days < 4):
            continue                                 # not out yet, or unreachable: try again next time
        have.add(day)
        if res is None:
            continue                                 # a holiday
        meets, filed = read_day(*res, day)
        for s, on, p in meets:
            row = [on, p, day]
            if row not in st["m"].setdefault(s, []):
                st["m"][s].append(row)
        for s, p in filed:
            f = st["f"].setdefault(s, {})
            f[p] = min(day, f.get(p, day))
    cut = (today - timedelta(days=KEEP_DAYS)).isoformat()
    st["read"] = sorted(x for x in have if x >= cut)
    st["m"] = {s: v for s, v in ((s, sorted(x for x in v if x[0] >= cut)) for s, v in sorted(st["m"].items())) if v}
    st["f"] = {s: v for s, v in ((s, {p: d for p, d in sorted(v.items()) if d >= cut}) for s, v in sorted(st["f"].items())) if v}
    if todo:
        RESULTS_FILE.write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")
    log.info("results dates: %d new days read, %d stocks", sum(r not in (None, False) for r in got), len(st["m"]))
    return st


def results_of(meets: list, filed: dict, today: str) -> dict | None:
    """{"l": last results day, "lp": its period, "n": next results day, "np": its period} — whichever are known."""
    by_p: dict[str, list] = {}
    for on, p, called in meets:
        by_p.setdefault(p, []).append((called, on))
    last = nxt = None
    for p in sorted(set(by_p) | set(filed)):
        days = [on for _, on in sorted(by_p.get(p, []))]             # the meeting called last is the one that counts
        f = filed.get(p)
        if f:
            held = [on for on in days if on <= f and (date.fromisoformat(f) - date.fromisoformat(on)).days <= 7]
            last = (max(held) if held else f, p)
        elif days and days[-1] < today:
            last = (days[-1], p)
        elif days and nxt is None:
            nxt = (days[-1], p)
    out = {}
    if last:
        out.update(l=last[0], lp=last[1])
    if nxt and (not last or nxt[1] > last[1]):
        out.update(n=nxt[0], np=nxt[1])
    return out or None


# ------------------------------------------------------------------ F&O and surveillance
def parse_fo(text: str) -> list[str]:
    """Stock symbols of fo_mktlots.csv (the index contracts above 'Individual Securities' are left out)."""
    out, on = [], False
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 2:
            continue
        if "individual securities" in row[0].lower():
            on = True
        elif on and row[1].strip():
            out.append(row[1].strip())
    return sorted(set(out))


def parse_surveillance(text: str) -> dict[str, list[str]]:
    """symbol -> its surveillance measures. In NSE's file 100 means "not under this measure"."""
    rows = csv.DictReader(io.StringIO(text))
    heads = {re.sub(r"\s+", " ", h or "").strip().lower(): h for h in rows.fieldnames or []}

    def col(*want):
        return next((h for k, h in heads.items() if all(w in k for w in want)), None)

    c = {"GSM": heads.get("gsm"), "ASM long-term": col("long term asm"), "ASM short-term": col("short term asm"),
         "ESM": heads.get("esm"), "Insolvency": col("insolvency"), "High pledge": heads.get("pledge")}
    if not c["GSM"] or not c["ASM long-term"]:
        return {}
    out: dict[str, list[str]] = {}
    for r in rows:
        s = (r.get("Symbol") or "").strip()
        flags = []
        for name, h in c.items():
            v = (r.get(h) or "").strip() if h else ""
            if not v or v == "100":
                continue
            flags.append(name if name in ("Insolvency", "High pledge") else f"{name} {v}")
        if s and flags:
            out[s] = flags
    return out


def update_lists(today: date) -> dict:
    st = _load(LISTS_FILE, {"fo": [], "sv": {}, "sv_day": None})
    old = json.dumps(st, sort_keys=True)
    fo = parse_fo(http_get(FO_URL) or "")
    if len(fo) >= 50:
        st["fo"] = fo
    for back in range(7):
        d = today - timedelta(days=back)
        if d.weekday() >= 5:
            continue
        text = http_get(SURV_URL.format(dmy=d.strftime("%d%m%y")), tries=1)
        if text and text.count("\n") > 1000:
            st["sv"], st["sv_day"] = parse_surveillance(text), d.isoformat()
            break
    if json.dumps(st, sort_keys=True) != old:
        LISTS_FILE.write_text(json.dumps(st, separators=(",", ":")), encoding="utf-8")
    log.info("F&O stocks %d, under surveillance %d (file of %s)", len(st["fo"]), len(st["sv"]), st["sv_day"])
    return st


# ------------------------------------------------------------------ latest filings
NEWS_CATS = ["Order wins", "New capacity", "Deals", "Fundraising & payouts", "Red flags & legal", "Management", "Shareholding & ratings"]


def latest_filings(items: list[dict], syms: set[str]) -> dict[str, list]:
    """symbol -> [[day, category, subject, link], ...]: its newest filing that matters in each category."""
    out: dict[str, dict] = {}
    for x in items:                                                   # newest first
        s = x.get("sym")
        if s in syms and x.get("matter") and x.get("cat") in NEWS_CATS and x.get("kind") == "ann":
            out.setdefault(s, {}).setdefault(x["cat"], [x["t"][:10], NEWS_CATS.index(x["cat"]), (x.get("subj") or x["cat"])[:80], x.get("url") or ""])
    return {s: sorted(v.values(), key=lambda a: a[0], reverse=True) for s, v in out.items()}


def company_ids(syms: list[str]) -> dict[str, dict]:
    """The codes other websites know a company by: {"isin": {symbol: ISIN}, "bse": {symbol: BSE code},
    "inv": {symbol: page name on Investing.com}}.

    Investing.com's candlestick chart needs its own page name (PANORAMA is PANM there), which can't be worked out: the known ones
    are kept in investing_pages.json (from the open-source investpy project, plus pages opened by hand). For the others the website
    opens its other chart page, whose address holds the NSE symbol or BSE code. BSE's stock pages open by BSE code."""
    try:
        nse = pd.read_csv(DATA / "symbols.csv", dtype=str)
        isin = {s: i.strip() for s, i in zip(nse["symbol"], nse["isin"]) if isinstance(i, str) and i.strip().startswith("IN")}
    except (OSError, KeyError, ValueError) as exc:
        log.warning("ISINs: %s", exc)
        isin = {}
    by_code = _load(DATA / "bse_codes.json", {})                                   # BSE code -> ISIN
    names = {**_load(DATA / "bse_code_symbols.json", {}), **_load(DATA / "bse_only.json", {}).get("symbols", {})}
    # BSE lists special deals of a company under codes of their own (Bajaj Auto: 532977, and 132977): shares start with 5.
    # Where a company has two such codes, the older (lower) one is its main line; the last in this order wins
    order = lambda d: sorted(sorted(d.items(), reverse=True), key=lambda kv: kv[0].startswith("5"))
    code_of_isin = {i: c for c, i in order(by_code)}
    code_of_sym = {s: c for c, s in order(names)}
    pages = _load(INVESTING_FILE, {})
    out: dict[str, dict] = {"isin": {}, "bse": {}, "inv": {}}
    for s in syms:
        code = code_of_isin.get(isin.get(s)) or code_of_sym.get(s)
        i = isin.get(s) or by_code.get(code)
        if i:
            out["isin"][s] = i
            if i[:9] in pages:
                out["inv"][s] = pages[i[:9]]
        if code:
            out["bse"][s] = code
    return out


def build(syms: list[str], asof: str, today: date, filings: list[dict], industries: list[dict], offline: bool = False) -> dict:
    """What data/extras.json holds."""
    have = set(syms)
    empty = {"read": [], "m": {}, "f": {}}
    try:
        st = _load(RESULTS_FILE, empty) if offline else update_results(today)
    except Exception as exc:
        log.warning("results dates: %s", exc)
        st = _load(RESULTS_FILE, empty)
    try:
        li = _load(LISTS_FILE, {"fo": [], "sv": {}}) if offline else update_lists(today)
    except Exception as exc:
        log.warning("F&O / surveillance lists: %s", exc)
        li = _load(LISTS_FILE, {"fo": [], "sv": {}})
    res = {s: r for s in syms if (r := results_of(st["m"].get(s, []), st["f"].get(s, {}), asof))}
    return {"asof": asof, **company_ids(syms), "res": res, "fo": [s for s in li["fo"] if s in have], "sv": {s: v for s, v in li["sv"].items() if s in have},
            "cats": NEWS_CATS, "an": latest_filings(filings, have),
            "ind": {g["g"]: [g.get("rs"), g.get("rsMom")] for g in industries}}

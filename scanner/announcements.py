"""Corporate announcements from NSE's public RSS feeds.

    python -m scanner.announcements          # read the feeds once and add new items to data/announcements.json

NSE publishes every company filing in a public RSS feed (no login, no cookies). The feed only holds the
latest few dozen items, so a small GitHub Action reads it every 15 minutes on weekdays and keeps what it
sees here; the daily build then shows the last two weeks on the site. Each filing gets a category from
its subject line, and routine paperwork (newspaper copies, trading-window notices ...) is marked as
not "mattering", the way the site's "Filings that matter" list leaves it out.
"""
from __future__ import annotations

import csv
import json
import logging
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from .config import DATA

log = logging.getLogger("scanner.announcements")

FEEDS = {
    "ann": "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
    "res": "https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml",
    "bm": "https://nsearchives.nseindia.com/content/RSS/Board_Meetings.xml",
}
STORE = DATA / "announcements.json"
KEEP_DAYS = 45
IST = timezone(timedelta(hours=5, minutes=30))

# category -> subject / text patterns (first match wins, checked in this order)
CATS = [
    ("Results", r"financial result|outcome of board meeting.*result|integrated filing.*financial|results? for the (quarter|year)"),
    ("Order wins", r"order|contract|letter of (award|acceptance|intent)|bagging|l1 bidder|lowest bidder|work order"),
    ("Red flags & legal", r"litigation|dispute|penalt|show cause|notice from|default|fraud|insolvenc|nclt|nclat|cirp|raid|search and seizure|resignation of (statutory )?auditor|disruption of operations|strike|lockout|winding|demand order|gst order|tax order|arbitration|sebi order|suspension"),
    ("New capacity", r"capacity|commission|commercial (operation|production)|capex|expansion|new plant|plant|facility|launch|opening of|new store|new branch"),
    ("Deals", r"acqui|merger|amalgamation|demerger|scheme of arrangement|joint venture|\bjv\b|mou|memorandum of understanding|collaboration|partnership|divest|sale or disposal|disposal|slump sale|subsidiar|strategic"),
    ("Fundraising & payouts", r"dividend|buy ?back|bonus|split|sub-division|rights issue|preferential|qip|qualified institution|fund ?rais|allotment|warrant|ncd|debenture|commercial paper|record date|issue of (equity|securities)|esop|esos"),
    ("Management", r"appointment|resignation|cessation|change in (director|management|kmp|key managerial)|director|chief (executive|financial)|\bceo\b|\bcfo\b|managing director|company secretary|compliance officer|key managerial|kmp|auditor"),
    ("Shareholding & ratings", r"credit rating|rating|shareholding|pledge|encumbrance|sast|substantial acquisition|insider|promoter|stake|regulation 31|reg\. 31|10\(5\)|29\(1\)|29\(2\)"),
    ("Board meetings", r"board meeting|outcome of board|meeting of the board"),
]
ROUTINE = re.compile(r"newspaper|trading window|74\s*\(5\)|investor (meet|presentation)|analyst|con\.? ?call|conference call|"
                     r"transcript|audio recording|loss of share|duplicate share|certificate|change of address|"
                     r"postal ballot|e-voting|book closure|annual report|agm|egm|general meeting|"
                     r"compliance report|reconciliation of share capital|statement of deviation|"
                     r"intimation of closure|regulation 39|reg 39|copy of|website|clarification sought", re.I)


def _norm(name: str) -> str:
    n = name.lower().replace("&", " and ")
    n = re.sub(r"\b(limited|ltd|the|pvt|private|company|co|corporation|corp|india|inc)\b\.?", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)


def name_map() -> dict[str, str]:
    """normalised company name -> NSE symbol (from NSE's equity list kept in data/symbols.csv)."""
    out = {}
    p = DATA / "symbols.csv"
    if p.exists():
        with open(p, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row.get("name") and row.get("symbol"):
                    out.setdefault(_norm(row["name"]), row["symbol"])
    return out


def categorise(subj: str, desc: str) -> str:
    text = f"{subj} {desc}".lower()
    if re.search(r"board meeting intimation|prior intimation|intimation of board meeting", subj.lower()):
        return "Board meetings"
    for cat, pat in CATS:
        if re.search(pat, text):
            return cat
    return "Others"


def _parse(xml: str, kind: str, names: dict) -> list[dict]:
    root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    out = []
    for it in root.iter("item"):
        co = re.sub(r"\s+", " ", (it.findtext("title") or "")).strip()
        desc = re.sub(r"\s+", " ", (it.findtext("description") or "")).strip()
        link = (it.findtext("link") or "").strip()
        when = (it.findtext("pubDate") or "").strip()
        try:
            t = datetime.strptime(when, "%d-%b-%Y %H:%M:%S").strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            continue
        subj = ""
        m = re.search(r"\|\s*SUBJECT:\s*(.*)$", desc)
        if m:
            subj, desc = m.group(1).strip(), desc[:m.start()].strip()
        if kind == "res":
            subj, desc = "Financial results", desc.replace("|", " · ")
        elif kind == "bm":
            subj = "Board meeting intimation"
        desc = re.sub(r"^" + re.escape(co) + r"\s+has informed the Exchange (about|regarding)\s*", "", desc, flags=re.I)
        desc = desc[:1].upper() + desc[1:] if desc else desc
        cat = "Results" if kind == "res" else categorise(subj, desc)
        meet = None
        mm = re.search(r"Meeting Date:\s*(\d{2}-[A-Za-z]{3}-\d{4})", desc) or re.search(r"held on\s*(\d{2}-[A-Za-z]{3}-\d{4})", desc)
        if mm:
            try:
                meet = datetime.strptime(mm.group(1), "%d-%b-%Y").strftime("%Y-%m-%d")
            except ValueError:
                pass
        out.append({
            "t": t, "co": co, "sym": names.get(_norm(co)), "subj": subj, "desc": desc[:600], "url": link,
            "cat": cat, "kind": kind, "matter": int(kind != "bm" and not ROUTINE.search(f"{subj} {desc}")),
            "meet": meet, "results": int(bool(re.search(r"financial result", desc, re.I))) if kind == "bm" else None,
        })
    return out


def fetch(names: dict | None = None) -> list[dict]:
    import requests

    names = names if names is not None else name_map()
    items = []
    for kind, url in FEEDS.items():
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"}, timeout=30)
            if r.ok:
                items += _parse(r.text, kind, names)
        except Exception as e:
            log.info("announcements feed %s: %s", kind, e)
    return items


def merge(new: list[dict], keep_days: int = KEEP_DAYS) -> list[dict]:
    try:
        old = json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        old = []
    key = lambda x: (x["kind"], x["co"], x["t"], x["subj"], x["url"])
    have = {key(x): x for x in old}
    for x in new:
        have.setdefault(key(x), x)
    cut = (datetime.now(IST) - timedelta(days=keep_days)).strftime("%Y-%m-%dT%H:%M")
    allx = sorted((x for x in have.values() if x["t"] >= cut), key=lambda x: x["t"], reverse=True)
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(allx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return allx


def plain_desc(desc: str) -> str:
    """NSE's own form leaves the word "undefined" where the kind of meeting was not chosen ("Proceedings of
    undefined held on December 28, 2026"): leave the word out."""
    return re.sub(r"\s+", " ", re.sub(r"\b(?:(?:of|the|for)\s+)*undefined\b", "", desc)).strip()


def site_payload(days: int = 45) -> dict:
    """What the website shows: the last `days` days of filings."""
    try:
        allx = json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        allx = []
    names = name_map()
    cut = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")
    rows = []
    for x in allx:
        if x["t"] < cut:
            continue
        if not x.get("sym"):
            x = {**x, "sym": names.get(_norm(x["co"]))}
        if "undefined" in (x.get("desc") or ""):
            x = {**x, "desc": plain_desc(x["desc"])}
        rows.append(x)
    return {"built": datetime.now(IST).strftime("%Y-%m-%d %H:%M"), "items": rows}


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    new = fetch()
    allx = merge(new)
    log.info("announcements: %d read, %d kept", len(new), len(allx))


if __name__ == "__main__":
    main(sys.argv[1:])

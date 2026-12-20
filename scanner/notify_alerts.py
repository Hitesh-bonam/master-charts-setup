"""Price alerts by Telegram, checked by a GitHub job even when the website is closed.

Reads every profile's price alerts from the private profiles repository (the same files the site syncs),
checks each waiting alert against every daily candle since the day it was set (no time limit), plus
today's delayed live prices, and sends one Telegram message per alert that triggers.

What was already sent is kept in profiles/_notified.json, a separate file: your own profile files are
only read, never written. Re-arming or moving an alert on the site makes it a new alert to watch.

Environment:
  MC_PROFILE_TOKEN    token for the profiles repository (the PROFILE_TOKEN secret)
  TELEGRAM_BOT_TOKEN  from @BotFather
  TELEGRAM_CHAT_ID    your chat id (see the setup steps)
  SITE_URL            optional, defaults to https://<owner>.github.io/<repo>/
  DRY_RUN=1           print the messages instead of sending them, and save nothing
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

COND = {  # same rules as the website (templates/assets/app.js, PA_COND)
    "touch": ("Candle touches the level", lambda b, L: b["l"] <= L <= b["h"], "c"),
    "touch_up": ("Touches or crosses above", lambda b, L: b["h"] >= L, "h"),
    "close_up": ("Closes above", lambda b, L: b["c"] >= L, "c"),
    "touch_down": ("Touches or falls below", lambda b, L: b["l"] <= L, "l"),
    "close_down": ("Closes below", lambda b, L: b["c"] <= L, "c"),
}


def what(b, L, live=False):
    if live:
        return "traded through it today" if b["h"] >= L >= b["l"] else ("is above it today" if b["c"] >= L else "is below it today")
    if b["o"] < L <= b["c"]:
        return "crossed above it and closed above"
    if b["o"] > L >= b["c"]:
        return "crossed below it and closed below"
    if b["c"] >= L:
        return "dipped to it and closed back above" if b["l"] <= L else "closed above it"
    return "touched it and closed back below" if b["h"] >= L else "closed below it"


def http(url, data=None, headers=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def get_json(url):
    _, body = http(url + ("&" if "?" in url else "?") + "t=" + str(int(time.time())))
    return json.loads(body)


class Repo:
    def __init__(self, repo, token):
        self.repo, self.token, self.shas = repo, token, {}

    def _h(self):
        return {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def get(self, path):
        try:
            _, body = http(f"https://api.github.com/repos/{self.repo}/contents/{path}?t={int(time.time())}", headers=self._h())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        j = json.loads(body)
        self.shas[path] = j["sha"]
        return json.loads(base64.b64decode(j["content"]).decode("utf-8"))

    def put(self, path, obj, msg):
        body = {"message": msg, "content": base64.b64encode(json.dumps(obj, ensure_ascii=False).encode("utf-8")).decode()}
        if path in self.shas:
            body["sha"] = self.shas[path]
        http(f"https://api.github.com/repos/{self.repo}/contents/{path}", data=json.dumps(body).encode(),
             headers={**self._h(), "Content-Type": "application/json"}, method="PUT")


def telegram(token, chat, text):
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    http(f"https://api.telegram.org/bot{token}/sendMessage", data=data)


def fmt(x):
    return f"₹{x:,.2f}".rstrip("0").rstrip(".") if x is not None else "—"


def main():
    dry = os.environ.get("DRY_RUN") == "1"
    token = os.environ.get("MC_PROFILE_TOKEN", "").strip()
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token:
        print("No MC_PROFILE_TOKEN: nothing to check."); return 0
    if not dry and not (tg_token and tg_chat):
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set: nothing sent."); return 0
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    repo = Repo(cfg["site"]["profile_repo"], token)
    gh = os.environ.get("GITHUB_REPOSITORY", "Hitesh-bonam/master-charts-setup")
    site = os.environ.get("SITE_URL") or f"https://{gh.split('/')[0].lower()}.github.io/{gh.split('/')[1]}/"

    R = get_json(site + "data/results.json")
    cal, cal0, asof = R["cal"], R["cal0"], R["asof"]
    try:
        live = get_json(f"https://raw.githubusercontent.com/{gh}/live/live.json")
    except Exception:
        live = None
    live_open = bool(live and live.get("open"))

    lst = repo.get("profiles/_list.json") or {}
    names = [p if isinstance(p, str) else p.get("name") for p in lst.get("profiles", [])]
    names = [n for n in names if n and n not in (lst.get("deleted") or [])]
    notified = repo.get("profiles/_notified.json") or {"name": "telegram notifications", "sent": {}}
    sent = notified.setdefault("sent", {})
    charts, out = {}, []

    for name in filter(None, names):
        if name in (lst.get("deleted") or []):
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "user"   # same as the site's sync.file()
        prof = repo.get(f"profiles/{slug}.json")
        if not prof:
            continue
        for k, raw in (prof.get("data") or {}).items():
            if not k.endswith("palerts"):
                continue
            try:
                alerts = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                continue
            for a in alerts or []:
                c = COND.get(a.get("cond"))
                if not c or a.get("hit") or a.get("lvl") is None:
                    continue                      # unknown rule, or the site already showed it triggered
                key = f'{a.get("id")}|{a.get("from")}|{a["lvl"]}|{a["cond"]}'
                if key in sent:
                    continue
                s, L, frm = a["s"], float(a["lvl"]), a.get("from") or ""
                hit = None
                if s not in charts:
                    try:
                        D = get_json(site + "data/charts/" + urllib.parse.quote(s) + ".json")
                        D["dates"] = D.get("dates") or [cal[D["g0"] - cal0 + i] if 0 <= D["g0"] - cal0 + i < len(cal) else None for i in range(len(D["c"]))]
                        charts[s] = D
                    except Exception:
                        charts[s] = None
                D = charts[s]
                if D:
                    for i, d in enumerate(D["dates"]):
                        if not d or d < frm or d > asof or D["c"][i] is None:
                            continue
                        b = {"d": d, "o": D["o"][i], "h": D["h"][i], "l": D["l"][i], "c": D["c"][i]}
                        if c[1](b, L):
                            hit = (b, what(b, L), f"on {d}")
                            break
                q = (live or {}).get("q", {}).get(s)
                if not hit and q and live.get("day", "") >= frm and live.get("day", "") > asof:
                    b = {"d": live["day"], "o": q[0], "h": q[1], "l": q[2], "c": q[3]}
                    if (not a["cond"].startswith("close") or not live_open) and c[1](b, L):
                        hit = (b, what(b, L, live_open), f"at {live['t'][11:]} IST, {live['day']}")
                if not hit:
                    continue
                b, w, when = hit
                text = (f"🔔 {s}: {c[0].lower()} {fmt(L)}\n{w} {when}\n"
                        f"Price {fmt(b[c[2]])} · day's range {fmt(b['l'])}–{fmt(b['h'])}"
                        + (f"\nNote: {a['msg']}" if a.get("msg") else "")
                        + (f"\nProfile: {name}" if len(names) > 1 else "")
                        + f"\n{site}#/stock/{urllib.parse.quote(s)}")
                out.append((key, text))

    print(f"{len(out)} alert(s) triggered")
    # the repository is public, so its Actions logs are too: never print your alerts there, only the count
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    for key, text in out:
        if dry:
            if not in_ci:
                print("---\n" + text)
            continue
        try:
            telegram(tg_token, tg_chat, text)
            sent[key] = time.strftime("%d %b %Y %H:%M", time.gmtime(time.time() + 19800)) + " IST"
        except Exception as e:
            print("Telegram send failed:", type(e).__name__, getattr(e, "code", ""))   # no URL: it holds the bot token
    if out and not dry:
        notified["updated"] = int(time.time() * 1000)
        repo.put("profiles/_notified.json", notified, "price alerts: telegram sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())

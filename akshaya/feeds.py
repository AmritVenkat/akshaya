"""Public feeds for the Morning Drop: hackathons from Devpost and Unstop, tech news from
Hacker News. All three are free JSON APIs with no key.

Standard library only, so the cloud watcher (GitHub Actions, watcher/morning_cloud.py)
can load this file on its own without installing anything. Nothing private goes out:
these are plain public GETs.
"""

from __future__ import annotations

import json
import math
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

UA = {"User-Agent": "Mozilla/5.0 (Akshaya morning drop)", "Accept": "application/json"}
HARDWARE = re.compile(r"\b(hardware|robotics?|iot|drones?|embedded|arduino|raspberry|"
                      r"electronics|pcb|circuit|makeathon)\b", re.I)
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _get(url: str, timeout: float = 15) -> object:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---- hackathons ---------------------------------------------------------------------

def devpost_end(dates: str) -> str | None:
    """'Dec 06 - 20, 2026' / 'Oct 17 - Dec 20, 2026' / 'Dec 19, 2026 - Jan 05, 2027'
    -> ISO date of the submission deadline."""
    m = re.search(r"(?:([A-Za-z]{3})[a-z]*\s+)?(\d{1,2}),\s*(\d{4})\s*$", dates.strip())
    if not m:
        return None
    mon = m.group(1)
    if not mon:  # 'Dec 06 - 20, 2026': month comes from the start
        s = re.match(r"\s*([A-Za-z]{3})", dates)
        mon = s.group(1) if s else None
    if not mon or mon[:3].lower() not in MONTHS:
        return None
    try:
        return date(int(m.group(3)), MONTHS[mon[:3].lower()], int(m.group(2))).isoformat()
    except ValueError:
        return None


def devpost(pages: int = 3) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        d = _get("https://devpost.com/api/hackathons?status[]=upcoming&status[]=open"
                 f"&order_by=deadline&page={page}")
        for h in d.get("hackathons", []):
            if h.get("invite_only"):
                continue
            prize = re.sub(r"<[^>]+>", "", str(h.get("prize_amount") or ""))
            loc = (h.get("displayed_location") or {}).get("location") or ""
            out.append({
                "name": str(h.get("title") or "").strip(),
                "url": h.get("url") or "",
                "deadline": devpost_end(str(h.get("submission_period_dates") or "")),
                "mode": "online" if loc.lower() == "online" else "offline",
                "location": loc,
                "prize": prize if re.search(r"[1-9]", prize) else "",
                "prize_usd": _num(prize),
                "theme": ", ".join(t.get("name", "") for t in h.get("themes") or [])[:160],
                "org": h.get("organization_name") or "",
                "registrations": int(h.get("registrations_count") or 0),
                "source": "devpost",
            })
    return out


def unstop(pages: int = 2) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        d = _get("https://unstop.com/api/public/opportunity/search-result?opportunity=hackathons"
                 f"&per_page=20&oppstatus=open&page={page}")
        for h in (d.get("data") or {}).get("data", []):
            reg = h.get("regnRequirements") or {}
            end = str(reg.get("end_regn_dt") or h.get("end_date") or "")[:10] or None
            cash = max([int(p.get("cash") or 0) for p in h.get("prizes") or []
                        if (p.get("currencyCode") or "INR") == "INR"] or [0])
            out.append({
                "name": str(h.get("title") or "").strip(),
                "url": "https://unstop.com/" + str(h.get("public_url") or "").lstrip("/"),
                "deadline": end,
                "mode": {"online": "online", "offline": "offline", "hybrid": "hybrid"}
                .get(str(h.get("region") or ""), None),
                "location": "",
                "prize": f"₹{cash:,} top prize" if cash else "",
                "prize_usd": cash / 85,
                "theme": ", ".join(f.get("name", "") for f in h.get("filters") or []
                                   if f.get("type") != "eligible")[:160],
                "org": (h.get("organisation") or {}).get("name") or "",
                "registrations": int(h.get("registerCount") or 0),
                "source": "unstop",
            })
    return out


def _num(s: str) -> float:
    m = re.sub(r"[^\d.]", "", s)
    try:
        return float(m) if m else 0.0
    except ValueError:
        return 0.0


def rank_hackathons(items: list[dict], today: date | None = None,
                    min_days: int = 3, max_days: int = 75) -> list[dict]:
    """Open, software-only, deadline in [min_days, max_days], best first.
    Score = how many people joined (reputation) + prize + online bonus."""
    today = today or date.today()
    seen, out = set(), []
    for h in items:
        if not h["name"] or not h["url"] or not h["deadline"]:
            continue
        if HARDWARE.search(h["name"] + " " + h["theme"]):
            continue
        try:
            left = (date.fromisoformat(h["deadline"]) - today).days
        except ValueError:
            continue
        if not min_days <= left <= max_days:
            continue
        key = re.sub(r"[^a-z0-9]", "", h["name"].lower())
        if key in seen:
            continue
        seen.add(key)
        score = (math.log10(1 + h["registrations"]) * 2 + math.log10(1 + min(h["prize_usd"], 50000))
                 + (1.5 if h["mode"] == "online" else 0.5 if h["mode"] == "hybrid" else 0))
        out.append({**h, "days_left": left, "score": round(score, 2)})
    out.sort(key=lambda h: -h["score"])
    return out


def hackathons(today: date | None = None, errors: list | None = None) -> list[dict]:
    raw = []
    for name, fn in (("devpost", devpost), ("unstop", unstop)):
        try:
            raw += fn()
        except Exception as e:  # one site down never stops the other
            if errors is not None:
                errors.append(f"{name}: {type(e).__name__}")
    return rank_hackathons(raw, today)


# ---- tech news ----------------------------------------------------------------------

def hacker_news(n: int = 8, hours: int = 30) -> list[dict]:
    ids = _get("https://hacker-news.firebaseio.com/v0/topstories.json")[:40]

    def item(i):
        try:
            return _get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json", 10)
        except Exception:
            return None

    with ThreadPoolExecutor(8) as ex:
        items = [x for x in ex.map(item, ids) if x]
    cutoff = (datetime.now() - timedelta(hours=hours)).timestamp()
    out = []
    for x in items:
        if x.get("type") != "story" or x.get("dead") or x.get("time", 0) < cutoff:
            continue
        url = x.get("url") or f"https://news.ycombinator.com/item?id={x['id']}"
        out.append({"title": str(x.get("title") or "").strip(), "url": url,
                    "points": int(x.get("score") or 0), "comments": int(x.get("descendants") or 0),
                    "discuss": f"https://news.ycombinator.com/item?id={x['id']}"})
    out.sort(key=lambda s: -s["points"])
    return out[:n]


# ---- plain text ---------------------------------------------------------------------

def hackathon_lines(hs: list[dict], n: int = 3) -> list[str]:
    out = []
    for h in hs[:n]:
        bits = [f"{h['days_left']}d left", h["mode"] or "", h["prize"] or "",
                f"{h['registrations']:,} joined" if h["registrations"] else ""]
        out.append(f"• {h['name']} ({h['source']}): " + ", ".join(b for b in bits if b)
                   + f"\n  {h['url']}")
    return out


def news_lines(ns: list[dict], n: int = 5) -> list[str]:
    return [f"• {s['title']} ({s['points']} pts)\n  {s['url']}" for s in ns[:n]]

"""Cloud Morning Drop: runs on GitHub Actions with the deadline watcher (every 30 minutes).

Between MORNING_HOUR:30 and MORNING_HOUR+3 local time it sends new hackathons (Devpost +
Unstop) and top tech news (Hacker News) to your phone, but only if neither the laptop nor
an earlier cloud run already sent today's drop. It checks that by reading today's
messages on your ntfy topic (tags "morning" / "morning-cloud").

Insights about your own data are never made here: they need your accounts, which stay on
the laptop. Standard library only.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _feeds():
    path = Path(__file__).resolve().parent.parent / "akshaya" / "feeds.py"
    spec = importlib.util.spec_from_file_location("akshaya_feeds", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_tz(s: str) -> timezone:
    s = (s or "+05:30").strip()
    sign = -1 if s.startswith("-") else 1
    h, _, m = s.lstrip("+-").partition(":")
    return timezone(sign * timedelta(hours=int(h or 0), minutes=int(m or 0)))


def in_window(local: datetime, hour: int) -> bool:
    start = local.replace(hour=hour, minute=30, second=0, microsecond=0)
    return start <= local < start + timedelta(hours=2, minutes=30)


def already_sent(server: str, topic: str, since: int) -> bool:
    for tag in ("morning", "morning-cloud"):
        q = urllib.parse.urlencode({"poll": "1", "since": str(since), "tags": tag})
        url = f"{server.rstrip('/')}/{urllib.parse.quote(topic)}/json?{q}"
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                for line in r.read().decode("utf-8").splitlines():
                    if line.strip() and json.loads(line).get("event") == "message":
                        return True
        except Exception:
            print("could not read today's messages; sending anyway")
            return False
    return False


def build_text(feeds, today) -> str:
    out = []
    try:
        hs = feeds.hackathons(today)
        if hs:
            out.append("🏆 Hackathons\n" + "\n".join(feeds.hackathon_lines(hs, 3)))
    except Exception as e:
        print(f"hackathons failed: {type(e).__name__}")
    try:
        ns = feeds.hacker_news(5)
        if ns:
            out.append("📰 Tech news\n" + "\n".join(feeds.news_lines(ns, 5)))
    except Exception as e:
        print(f"news failed: {type(e).__name__}")
    if out:
        out.append("(Sent from the cloud: your laptop was off. Insights come when it wakes.)")
    return "\n\n".join(out)


def send(server: str, topic: str, text: str) -> None:
    body = {"topic": topic, "title": "☀️ Morning drop", "message": text[:3500],
            "priority": 3, "tags": ["morning-cloud"]}
    req = urllib.request.Request(server.rstrip("/"), data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def main() -> int:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    server = os.environ.get("NTFY_SERVER", "").strip() or "https://ntfy.sh"
    if not topic:
        print("NTFY_TOPIC secret is not set; nothing to do.")
        return 0
    tz = parse_tz(os.environ.get("MORNING_TZ", "") or "+05:30")
    hour = int(os.environ.get("MORNING_HOUR", "") or 8)
    force = os.environ.get("MORNING_FORCE") == "1"
    local = datetime.now(timezone.utc).astimezone(tz)
    if not force and not in_window(local, hour):
        print("not morning-drop time")
        return 0
    midnight = int(local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    if not force and already_sent(server, topic, midnight):
        print("today's drop was already sent")
        return 0
    text = build_text(_feeds(), local.date())
    if not text:
        print("nothing to send")
        return 0
    send(server, topic, text)
    print("sent the cloud morning drop")
    return 0


if __name__ == "__main__":
    sys.exit(main())

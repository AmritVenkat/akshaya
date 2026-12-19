"""Cloud watcher: runs on GitHub Actions every 30 minutes, even while the laptop sleeps.

Reads watcher/deadlines.json (the daemon will keep it updated from Phase 5 on; you can
also edit it by hand) and pushes phone alerts through ntfy:
  * a deadline is about 24 hours away
  * a deadline is about 1 hour away
  * the laptop hasn't updated the file for about 12 hours (heartbeat)

GitHub Actions keeps no state between runs, so each alert fires when the run lands
inside a 30-minute window. Uses only the Python standard library.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

WINDOW = timedelta(minutes=30)
ALERTS = [
    (timedelta(hours=24), "Due in about 24 hours", "default"),
    (timedelta(hours=1), "Due in about 1 hour", "high"),
]
HEARTBEAT_AFTER = timedelta(hours=12)


def parse_time(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t


def due_alerts(data: dict, now: datetime) -> list[dict]:
    """Return the pushes to send now. Pure function, easy to test."""
    out = []
    for item in data.get("deadlines", []):
        try:
            due = parse_time(item["due"])
        except (KeyError, ValueError):
            continue
        left = due - now
        for lead, label, prio in ALERTS:
            if lead - WINDOW < left <= lead:
                out.append({
                    "title": f"⏰ {item.get('title', 'Deadline')}",
                    "message": f"{label} ({due.astimezone(timezone.utc):%d %b %H:%M} UTC)",
                    "priority": prio,
                    "click": item.get("url"),
                })
    updated = data.get("updated_at")
    if updated:
        silent = now - parse_time(updated)
        if HEARTBEAT_AFTER <= silent < HEARTBEAT_AFTER + WINDOW:
            out.append({
                "title": "Akshaya is offline",
                "message": "Your laptop hasn't checked in for 12 hours. Deadline alerts still run here.",
                "priority": "low",
                "click": None,
            })
    return out


def send(server: str, topic: str, alert: dict) -> None:
    # HTTP headers must be ASCII, so the title goes through ntfy's JSON API instead.
    body = {"topic": topic, "title": alert["title"], "message": alert["message"],
            "priority": {"low": 2, "default": 3, "high": 4}[alert["priority"]],
            "tags": ["robot"]}
    if alert.get("click"):
        body["click"] = alert["click"]
    req = urllib.request.Request(
        server.rstrip("/"), data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def main() -> int:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").strip() or "https://ntfy.sh"
    if not topic:
        print("NTFY_TOPIC secret is not set; nothing to do.")
        return 0
    path = Path(__file__).with_name("deadlines.json")
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if os.environ.get("WATCHER_TEST") == "1":
        send(server, topic, {"title": "Akshaya watcher works", "priority": "default",
                             "message": "Test push from GitHub Actions ✅", "click": None})
        print("sent test push")
        return 0
    alerts = due_alerts(data, datetime.now(timezone.utc))
    for a in alerts:
        send(server, topic, a)
    print(f"checked {len(data.get('deadlines', []))} deadlines, sent {len(alerts)} alerts")
    return 0


if __name__ == "__main__":
    sys.exit(main())

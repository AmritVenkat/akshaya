"""Yes/No from your phone through ntfy action buttons.

Each card push carries two buttons. Pressing one makes the ntfy app on your phone POST
"yes <card> <nonce>" to a reply topic (<your topic>-reply). The daemon polls that topic and
acts only when the per-card random nonce matches, so a guessed card number can't approve
anything. Anyone who knows your topic name can read your pushes: keep it long and random.
"""

from __future__ import annotations

import json
import re

import httpx

REPLY = re.compile(r"^\s*(yes|no)\s+(\d+)\s+([A-Za-z0-9_-]{6,})\s*$", re.I)


def reply_topic(topic: str) -> str:
    return f"{topic}-reply"


def push_card(server: str, topic: str, card: dict) -> None:
    p = card["payload"]
    lines = [p.get("why") or p.get("theme") or ""]
    if p.get("deadline"):
        lines.append(f"Deadline {p['deadline']}")
    if p.get("url"):
        lines.append(p["url"])
    reply_url = f"{server.rstrip('/')}/{reply_topic(topic)}"
    body = {
        "topic": topic,
        "title": f"📋 {card['title']}"[:120],
        "message": "\n".join(x for x in lines if x)[:500] or card["kind"],
        "tags": ["clipboard"],
        "actions": [
            {"action": "http", "label": "✅ Yes", "url": reply_url, "method": "POST",
             "body": f"yes {card['id']} {card['nonce']}", "clear": True},
            {"action": "http", "label": "❌ No", "url": reply_url, "method": "POST",
             "body": f"no {card['id']} {card['nonce']}", "clear": True},
        ],
    }
    if p.get("url"):
        body["click"] = p["url"]
    httpx.post(server.rstrip("/"), json=body, timeout=15).raise_for_status()


def poll_replies(server: str, topic: str, since: str) -> tuple[list[tuple[bool, int, str]], str]:
    """Fetch new replies. Returns ([(yes, card_id, nonce)], new_since)."""
    r = httpx.get(f"{server.rstrip('/')}/{reply_topic(topic)}/json",
                  params={"poll": "1", "since": since}, timeout=20)
    r.raise_for_status()
    out, last = [], since
    for line in r.text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("event") != "message":
            continue
        last = ev.get("id", last)
        m = REPLY.match(ev.get("message", ""))
        if m:
            out.append((m.group(1).lower() == "yes", int(m.group(2)), m.group(3)))
    return out, last

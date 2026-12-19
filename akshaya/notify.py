"""Phone alerts through ntfy (https://ntfy.sh). No account or key needed: only a topic name.

Anyone who knows the topic name can read and send to it, so use a long random one.
"""

from __future__ import annotations

import httpx


def send_ntfy(
    server: str,
    topic: str,
    message: str,
    *,
    title: str = "Akshaya",
    priority: str = "default",
    tags: str = "robot",
    click: str | None = None,
) -> None:
    if not topic:
        raise ValueError("No ntfy topic set. Add ntfy_topic under [notify] in ~/.akshaya/config.toml")
    # JSON API: the topic travels in the body, never in a URL that could end up in an error
    body: dict = {"topic": topic, "title": title, "message": message,
                  "priority": {"min": 1, "low": 2, "default": 3, "high": 4, "urgent": 5}
                  .get(priority, 3), "tags": [t for t in tags.split(",") if t]}
    if click:
        body["click"] = click
    r = httpx.post(server.rstrip("/"), json=body, timeout=15)
    r.raise_for_status()

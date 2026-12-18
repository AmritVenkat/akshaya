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
    title: str = "Buddy",
    priority: str = "default",
    tags: str = "robot",
    click: str | None = None,
) -> None:
    if not topic:
        raise ValueError("No ntfy topic set. Add ntfy_topic under [notify] in ~/.buddy/config.toml")
    headers = {"Title": title, "Priority": priority, "Tags": tags}
    if click:
        headers["Click"] = click
    r = httpx.post(
        f"{server.rstrip('/')}/{topic}",
        content=message.encode("utf-8"),
        headers=headers,
        timeout=15,
    )
    r.raise_for_status()

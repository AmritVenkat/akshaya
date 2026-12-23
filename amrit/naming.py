"""The bot's name and who built it. The name is fixed: Amrit, by Amrit.

It shows in chat, the window, the robot, phone pushes and the CLI. Every user-visible name
goes through bot_name(), so it stays one place to change.
"""

from __future__ import annotations

NAME = "Amrit"
DEFAULT = NAME
AUTHOR = "Amrit"
AUTHOR_URL = "https://github.com/AmritVenkat"
CREDIT = f"Built by {AUTHOR}"


def bot_name() -> str:
    return NAME

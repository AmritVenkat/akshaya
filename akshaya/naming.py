"""The bot's display name. You pick it in the Profile tab (profile.json "bot_name"); it
shows in chat, the window, the robot, phone pushes and the CLI. The command (`akshaya`),
the data folder (~/.akshaya) and the package keep their names, so installs never break.
"""

from __future__ import annotations

import json
import re

from akshaya import config

DEFAULT = "Akshaya"
MAX_LEN = 24
_OK = re.compile(r"^[^\W_][\w .'\-]*$", re.U)
_cache: tuple[float, str] = (-1.0, DEFAULT)


def clean(name) -> str:
    """Letters, digits, spaces, . ' - only; 1-24 characters. '' when not usable."""
    n = " ".join(str(name or "").split())[:MAX_LEN].strip()
    return n if n and _OK.match(n) else ""


def bot_name() -> str:
    global _cache
    p = config.home() / "profile.json"
    try:
        m = p.stat().st_mtime
    except OSError:
        return DEFAULT
    if m != _cache[0]:
        try:
            name = clean(json.loads(p.read_text(encoding="utf-8")).get("bot_name"))
        except (OSError, ValueError, AttributeError):
            name = ""
        _cache = (m, name or DEFAULT)
    return _cache[1]

"""Paths and settings.

Buddy keeps its runtime data (logs, database, config) in ~/.buddy so it never
mixes with the source code. Set BUDDY_HOME to use another folder (tests do).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = """\
# Buddy settings. Edit freely; restart the daemon after changes:
#   buddy daemon stop && buddy daemon start
# API keys never go in this file. They live in the OS keyring (buddy keys, Phase 2).

[models]
ollama_url = "http://127.0.0.1:11434"
local = "llama3.2:3b"

[logs]
# quiet = answers only, normal = tool calls, debug = full model input/output (secrets redacted)
verbosity = "normal"
retention_days = 90

[notify]
# Install the ntfy app on your phone and subscribe to a long random topic name.
ntfy_server = "https://ntfy.sh"
ntfy_topic = ""

[daemon]
# 0 = pick a free port automatically
port = 0
"""


def home() -> Path:
    return Path(os.environ.get("BUDDY_HOME", Path.home() / ".buddy"))


def logs_dir() -> Path:
    return home() / "logs"


def db_path() -> Path:
    return home() / "buddy.sqlite3"


def config_path() -> Path:
    return home() / "config.toml"


def state_path() -> Path:
    """Written by the running daemon: pid, port and a per-start auth token."""
    return home() / "daemon.json"


def daemon_log_path() -> Path:
    return home() / "daemon.out.log"


@dataclass
class Config:
    ollama_url: str = "http://127.0.0.1:11434"
    local_model: str = "llama3.2:3b"
    verbosity: str = "normal"
    retention_days: int = 90
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    port: int = 0
    raw: dict = field(default_factory=dict)


def ensure_home() -> Path:
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    logs_dir().mkdir(parents=True, exist_ok=True)
    if not config_path().exists():
        config_path().write_text(DEFAULT_CONFIG, encoding="utf-8")
    return h


def load() -> Config:
    ensure_home()
    with open(config_path(), "rb") as f:
        raw = tomllib.load(f)
    m = raw.get("models", {})
    lg = raw.get("logs", {})
    n = raw.get("notify", {})
    d = raw.get("daemon", {})
    return Config(
        ollama_url=m.get("ollama_url", Config.ollama_url),
        local_model=m.get("local", Config.local_model),
        verbosity=lg.get("verbosity", Config.verbosity),
        retention_days=int(lg.get("retention_days", Config.retention_days)),
        ntfy_server=n.get("ntfy_server", Config.ntfy_server),
        ntfy_topic=n.get("ntfy_topic", Config.ntfy_topic),
        port=int(d.get("port", Config.port)),
        raw=raw,
    )

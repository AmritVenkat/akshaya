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
groq = "llama-3.3-70b-versatile"
groq_fast = "llama-3.1-8b-instant"
gemini = "gemini-2.5-flash"

[router]
# Which models handle which task, tried in order. Ollama (local) is always the last resort.
# Routes: groq, groq-fast, gemini, ollama
chat = ["groq", "gemini", "ollama"]
quick = ["groq-fast", "ollama"]
long = ["gemini", "groq", "ollama"]
classify = ["ollama", "groq-fast"]
private = ["ollama"]
# Messages longer than this many characters switch chat to the "long" route.
long_context_chars = 30000

[budgets]
# Max tokens per provider per day (all keys together). 0 = no limit.
groq = 400000
gemini = 1000000

[privacy]
# true = everything stays on the local model. Toggle at runtime: buddy privacy on|off
mode = false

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
    groq_model: str = "llama-3.3-70b-versatile"
    groq_fast_model: str = "llama-3.1-8b-instant"
    gemini_model: str = "gemini-2.5-flash"
    routes: dict = field(default_factory=lambda: dict(DEFAULT_ROUTES))
    long_context_chars: int = 30000
    budgets: dict = field(default_factory=lambda: dict(DEFAULT_BUDGETS))
    privacy: bool = False
    raw: dict = field(default_factory=dict)


DEFAULT_ROUTES = {
    "chat": ["groq", "gemini", "ollama"],
    "quick": ["groq-fast", "ollama"],
    "long": ["gemini", "groq", "ollama"],
    "classify": ["ollama", "groq-fast"],
    "private": ["ollama"],
}
DEFAULT_BUDGETS = {"groq": 400000, "gemini": 1000000}


def ensure_home() -> Path:
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    logs_dir().mkdir(parents=True, exist_ok=True)
    if not config_path().exists():
        config_path().write_text(DEFAULT_CONFIG, encoding="utf-8")
    else:
        text = config_path().read_text(encoding="utf-8")
        if "[router]" not in text:  # upgrade a Phase 1 config in place
            start = DEFAULT_CONFIG.index("[router]")
            end = DEFAULT_CONFIG.index("[logs]")
            with open(config_path(), "a", encoding="utf-8") as f:
                f.write("\n# ---- added by Buddy v0.2 ----\n" + DEFAULT_CONFIG[start:end])
    return h


def load() -> Config:
    ensure_home()
    with open(config_path(), "rb") as f:
        raw = tomllib.load(f)
    m = raw.get("models", {})
    lg = raw.get("logs", {})
    n = raw.get("notify", {})
    d = raw.get("daemon", {})
    r = dict(raw.get("router", {}))
    long_chars = int(r.pop("long_context_chars", 30000))
    routes = dict(DEFAULT_ROUTES)
    routes.update({k: list(v) for k, v in r.items() if isinstance(v, list)})
    budgets = dict(DEFAULT_BUDGETS)
    budgets.update({k: int(v) for k, v in raw.get("budgets", {}).items()})
    return Config(
        groq_model=m.get("groq", Config.groq_model),
        groq_fast_model=m.get("groq_fast", Config.groq_fast_model),
        gemini_model=m.get("gemini", Config.gemini_model),
        routes=routes,
        long_context_chars=long_chars,
        budgets=budgets,
        privacy=bool(raw.get("privacy", {}).get("mode", False)),
        ollama_url=m.get("ollama_url", Config.ollama_url),
        local_model=m.get("local", Config.local_model),
        verbosity=lg.get("verbosity", Config.verbosity),
        retention_days=int(lg.get("retention_days", Config.retention_days)),
        ntfy_server=n.get("ntfy_server", Config.ntfy_server),
        ntfy_topic=n.get("ntfy_topic", Config.ntfy_topic),
        port=int(d.get("port", Config.port)),
        raw=raw,
    )

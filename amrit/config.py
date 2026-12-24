"""Paths and settings.

Amrit keeps its runtime data (logs, database, config) in ~/.amrit so it never
mixes with the source code. Set AMRIT_HOME to use another folder (tests do).
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG = """\
# Amrit settings. Edit freely; restart the daemon after changes:
#   amrit daemon stop && amrit daemon start
# API keys never go in this file. They live in the OS keyring (amrit keys, Phase 2).

[models]
ollama_url = "http://127.0.0.1:11434"
local = "llama3.2:3b"
# How long the local model stays in RAM after its last use ("0" = unload at once)
local_keep_alive = "2m"
groq = "openai/gpt-oss-120b"
groq_fast = "openai/gpt-oss-20b"
gemini = "gemini-flash-latest"

[router]
# Which models handle which task, tried in order. Ollama (local) is always the last resort.
# Routes: groq, groq-fast, gemini, ollama
chat = ["groq", "gemini", "ollama"]
quick = ["groq-fast", "groq", "gemini", "ollama"]
long = ["gemini", "groq", "ollama"]
classify = ["ollama", "groq-fast", "groq"]
private = ["ollama"]
# Messages longer than this many characters switch chat to the "long" route.
long_context_chars = 30000

[budgets]
# Max tokens per provider per day (all keys together). 0 = no limit.
groq = 400000
gemini = 1000000

[privacy]
# true = everything stays on the local model. Toggle at runtime: amrit privacy on|off
mode = false

[files]
# Folders Amrit may read. Secrets (.ssh, .env, keys, browser profiles) are always skipped.
roots = ["~/Projects", "~/dev", "~/Documents", "~/Downloads", "~/Desktop",
         "~/OneDrive/Documents", "~/OneDrive/Desktop"]
# Also treat git repos sitting directly in your home folder (like ~/Buddy) as projects.
home_repos = true
# Local Ollama model for search by meaning. Pull it once: ollama pull nomic-embed-text
embed_model = "nomic-embed-text"
# false = file contents only ever go to the local model
allow_cloud_snippets = false
# Re-scan projects and re-index changed files this often (hours, 0 = never)
reindex_hours = 6

[connectors]
# Gmail search used for "important mail" in the brief and chat
mail_query = "is:unread category:primary newer_than:3d"
# Reuse connector results for this many minutes (saves API calls)
cache_minutes = 10

[scout]
# Hackathon scout. {year}, {next_year} and {month} are filled in for you.
queries = ["hackathon registration open {month} {year}",
           "online hackathon for students {year} {next_year} deadline",
           "hackathon India {next_year} registration open",
           "devpost hackathon open {month} {year}"]
mail_query = "hackathon newer_than:14d"
region = "India"
min_score = 5
max_cards = 6

[schedule]
# Hour of day (0-23) for each job; -1 turns it off
scout_hour = 9
brief_hour = 8
checkin_hour = 21
# Yes/No buttons on phone pushes (needs [notify] ntfy_topic)
phone_approvals = true
# Keep the laptop awake while plugged in (the screen can still turn off)
keep_awake_plugged = true
# Hour range treated as night: the robot sleeps
night_start = 23
night_end = 7

[voice]
# Desktop robot: hold this key, speak, release. false turns push-to-talk off.
enabled = true
hotkey = "right_ctrl"
# Read answers out loud with the built-in Windows voice. rate is -10 (slow) to 10;
# voice_name is part of an installed voice's name, e.g. "Zira" (amrit voice voices)
speak = true
rate = 1
voice_name = ""
# Free the speech model's RAM after this many idle minutes (0 = right after each use)
unload_minutes = 10
# Old Qt robot only (amrit start --qt): ask Amrit / type into the focused app
ask_hotkey = "ctrl+alt+space"
dictate_hotkey = "ctrl+alt+d"
# faster-whisper model: tiny.en, base.en, small.en, medium.en (bigger = better, slower)
model = "base.en"
# cpu or cuda (Qt robot only; the desktop robot always uses the CPU)
device = "cpu"

[robot]
# A web shot across the screen when a task finishes (off = the shot stays on the robot)
lightning = true

[vault]
# Lock the encrypted vault after this many minutes without use
auto_lock_minutes = 10

[memory]
# Learn lasting facts about you (goals, skills, likes) from your chats, on the local model.
# See and remove them with: amrit memory
learn = true

[morning]
# One phone push every morning: new hackathons, tech news, insights about your day.
# If the laptop is off or asleep at that hour it is sent when it next wakes up, and the
# cloud watcher (GitHub Actions) sends hackathons + news at hour:30 if the laptop hasn't.
hour = 8
news_topics = ["AI", "LLMs", "Python", "developer tools", "open source", "startups India"]
news_count = 5
hackathon_count = 3
# Make Inbox cards (with phone Yes/No buttons) for the new hackathons in the drop
hackathon_cards = true

[tools]
# Chat may search the web (your Tavily/Brave keys) when a question needs fresh facts.
# Never in local-only mode, and never when your files are part of the question.
web_search = true

[leetcode]
# Your public LeetCode username (no login needed)
username = ""

[logs]
# quiet = answers only, normal = tool calls, debug = full model input/output (secrets redacted)
verbosity = "normal"
retention_days = 90

[notify]
# Install the ntfy app on your phone and subscribe to a long random topic name.
ntfy_server = "https://ntfy.sh"
ntfy_topic = ""

[agents]
# Coding agents (Claude Code) report to Amrit through hooks. Set up with: amrit hook setup
enabled = true
# Phone push when an agent needs you, or finishes while you are away (needs [notify] ntfy_topic)
push = true
# "Away" = no key press or mouse move for this many seconds
idle_seconds = 120

[telegram]
# Chat with Amrit from your phone through your own Telegram bot (amrit keys add telegram main,
# then amrit phone pair). Paused in local-only mode.
enabled = true

[recipes]
# After a chat that used several tools, offer to save the request as a recipe (a Yes/No card).
# amrit recipe list|add|run|rm works either way.
offer = true
# How many different tools a turn must use before it is offered
min_tools = 2

[jobs]
# Recurring jobs: run a recipe or a request on a schedule and send the answer to your phone
# (amrit job add "weekdays 08:00" --recipe <name>). false stops the schedule.
enabled = true
# A slot missed while the laptop was off or asleep still runs if it is at most this old
catch_up_hours = 2

[remote]
# The Android app's link, over Tailscale only (amrit phone app). Off in local-only mode.
enabled = true
port = 8765

[deck]
# Phone control deck: let a paired phone see this laptop's screen. Off by default.
# Change it with: amrit deck screen on|off (no restart needed)
screen_view = false

[skills]
# Learning tracker. A nudge at most once a day: in the Morning Drop, and at nudge_hour (0-23,
# -1 = never) when a streak of 2+ days would end tonight. Not in local-only or focus mode.
nudges = true
nudge_hour = 19

[daemon]
# 0 = pick a free port automatically
port = 0
"""


def home() -> Path:
    env = (os.environ.get("AMRIT_HOME") or os.environ.get("AKSHAYA_HOME")
           or os.environ.get("BUDDY_HOME"))
    if env:
        return Path(env)
    new = Path.home() / ".amrit"
    if not new.exists():   # first run after a rename: move the data folder across
        for old in (Path.home() / ".akshaya", Path.home() / ".buddy"):   # older names
            if old.is_dir():
                try:
                    old.rename(new)
                except OSError:
                    return old   # something still has it open; try again next start
                break
    return new


def logs_dir() -> Path:
    return home() / "logs"


def db_path() -> Path:
    db = home() / "amrit.sqlite3"
    if not db.exists():
        for legacy in (home() / "akshaya.sqlite3", home() / ("bud" "dy.sqlite3")):  # older names
            if legacy.exists():
                try:
                    legacy.rename(db)
                except OSError:
                    return legacy
                break
    return db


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
    groq_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-20b"
    gemini_model: str = "gemini-flash-latest"
    routes: dict = field(default_factory=lambda: dict(DEFAULT_ROUTES))
    long_context_chars: int = 30000
    budgets: dict = field(default_factory=lambda: dict(DEFAULT_BUDGETS))
    privacy: bool = False
    file_roots: list = field(default_factory=lambda: list(DEFAULT_ROOTS))
    home_repos: bool = True
    embed_model: str = "nomic-embed-text"
    allow_cloud_snippets: bool = False
    reindex_hours: float = 6
    mail_query: str = "is:unread category:primary newer_than:3d"
    cache_minutes: float = 10
    leetcode_username: str = ""
    scout_queries: list = field(default_factory=lambda: list(DEFAULT_SCOUT_QUERIES))
    scout_mail_query: str = "hackathon newer_than:14d"
    scout_region: str = "India"
    scout_min_score: float = 5
    scout_max_cards: int = 6
    scout_hour: int = 9
    brief_hour: int = 8
    checkin_hour: int = 21
    phone_approvals: bool = True
    keep_awake_plugged: bool = True
    night_start: int = 23
    night_end: int = 7
    ask_hotkey: str = "ctrl+alt+space"
    dictate_hotkey: str = "ctrl+alt+d"
    whisper_model: str = "base.en"
    whisper_device: str = "cpu"
    voice_enabled: bool = True
    voice_hotkey: str = "right_ctrl"
    voice_speak: bool = True
    voice_rate: int = 1
    voice_name: str = ""
    voice_unload_minutes: float = 10
    robot_lightning: bool = True
    vault_auto_lock: float = 10.0
    web_search: bool = True
    memory_learn: bool = True
    local_keep_alive: str = "2m"
    morning_hour: int = 8
    news_topics: list = field(default_factory=lambda: ["AI", "LLMs", "Python", "developer tools",
                                                       "open source", "startups India"])
    news_count: int = 5
    hackathon_count: int = 3
    hackathon_cards: bool = True
    agents_enabled: bool = True
    agents_push: bool = True
    agents_idle_seconds: float = 120
    telegram_enabled: bool = True
    recipes_offer: bool = True
    recipes_min_tools: int = 2
    jobs_enabled: bool = True
    jobs_catch_up_hours: float = 2
    remote_enabled: bool = True
    remote_port: int = 8765
    skills_nudges: bool = True
    skills_nudge_hour: int = 19
    raw: dict = field(default_factory=dict)


DEFAULT_ROUTES = {
    "chat": ["groq", "gemini", "ollama"],
    "quick": ["groq-fast", "groq", "gemini", "ollama"],
    "long": ["gemini", "groq", "ollama"],
    "classify": ["ollama", "groq-fast"],
    "private": ["ollama"],
}
DEFAULT_BUDGETS = {"groq": 400000, "gemini": 1000000}
DEFAULT_SCOUT_QUERIES = [
    "hackathon registration open {month} {year}",
    "online hackathon for students {year} {next_year} deadline",
    "hackathon India {next_year} registration open",
    "devpost hackathon open {month} {year}",
]
DEFAULT_ROOTS = ["~/Projects", "~/dev", "~/Documents", "~/Downloads", "~/Desktop",
                 "~/OneDrive/Documents", "~/OneDrive/Desktop"]


def ensure_home() -> Path:
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    logs_dir().mkdir(parents=True, exist_ok=True)
    if not config_path().exists():
        config_path().write_text(DEFAULT_CONFIG, encoding="utf-8")
    else:
        upgrade_config(config_path().read_text(encoding="utf-8"))
    return h


def _sections(text: str) -> dict[str, str]:
    """Split a TOML text into {header: section text (header included)}."""
    out: dict[str, str] = {}
    matches = list(re.finditer(r"^\[([a-z_]+)\]\s*$", text, re.M))
    for i, m in enumerate(matches):
        start = m.start()
        # include the comment lines directly above the header
        prev_end = matches[i - 1].end() if i else 0
        block_start = text.rfind("\n\n", prev_end, start)
        start = block_start + 2 if block_start != -1 else start
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        nxt = text.rfind("\n\n", start, end)
        out[m.group(1)] = text[start:nxt if nxt > m.end() and i + 1 < len(matches) else end]
    return out


def upgrade_config(text: str) -> None:
    """Append sections that a newer Amrit added and this config file lacks."""
    have = set(re.findall(r"^\[([a-z_]+)\]\s*$", text, re.M))
    missing = [body for name, body in _sections(DEFAULT_CONFIG).items() if name not in have]
    if missing:
        with open(config_path(), "a", encoding="utf-8") as f:
            f.write("\n# ---- added by a newer Amrit ----\n" + "\n\n".join(
                b.strip() + "\n" for b in missing))


def deck_screen_view() -> bool:
    """[deck] screen_view, read from the file each time so a change needs no restart.
    Anything unreadable means off."""
    try:
        with open(config_path(), "rb") as f:
            return tomllib.load(f).get("deck", {}).get("screen_view") is True
    except (OSError, ValueError, AttributeError):
        return False


def set_deck_screen_view(on: bool) -> None:
    """Rewrite only that one line. Raises ValueError if the file can't be changed safely."""
    ensure_home()   # appends [deck] to an older config
    path = config_path()
    text = path.read_bytes().decode("utf-8")
    head = re.search(r"^\[deck\][ \t]*(#.*)?\r?$", text, re.M)
    if not head:
        raise ValueError(f"no [deck] section in {path}")
    nxt = re.compile(r"^[ \t]*\[", re.M).search(text, head.end())
    end = nxt.start() if nxt else len(text)
    body = text[head.end():end]
    value = "true" if on else "false"
    body, n = re.subn(r"^([ \t]*screen_view[ \t]*=[ \t]*)\w+", rf"\g<1>{value}", body, flags=re.M)
    if not n:
        body = f"\nscreen_view = {value}" + body
    new = text[:head.end()] + body + text[end:]
    if tomllib.loads(new).get("deck", {}).get("screen_view") is not on:
        raise ValueError(f"could not change screen_view in {path}: edit [deck] by hand")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(new.encode("utf-8"))
    os.replace(tmp, path)


def load() -> Config:
    ensure_home()
    with open(config_path(), "rb") as f:
        raw = tomllib.load(f)
    m = raw.get("models", {})
    lg = raw.get("logs", {})
    n = raw.get("notify", {})
    d = raw.get("daemon", {})
    fs = raw.get("files", {})
    sc = raw.get("scout", {})
    sh = raw.get("schedule", {})
    vo = raw.get("voice", {})
    r = dict(raw.get("router", {}))
    long_chars = int(r.pop("long_context_chars", 30000))
    routes = dict(DEFAULT_ROUTES)
    routes.update({k: list(v) for k, v in r.items() if isinstance(v, list)})
    budgets = dict(DEFAULT_BUDGETS)
    budgets.update({k: int(v) for k, v in raw.get("budgets", {}).items()})
    sk = raw.get("skills", {})
    return Config(
        skills_nudges=bool(sk.get("nudges", True)),
        skills_nudge_hour=int(sk.get("nudge_hour", 19)),
        groq_model=m.get("groq", Config.groq_model),
        groq_fast_model=m.get("groq_fast", Config.groq_fast_model),
        gemini_model=m.get("gemini", Config.gemini_model),
        routes=routes,
        long_context_chars=long_chars,
        budgets=budgets,
        privacy=bool(raw.get("privacy", {}).get("mode", False)),
        file_roots=list(fs.get("roots", DEFAULT_ROOTS)),
        home_repos=bool(fs.get("home_repos", True)),
        embed_model=fs.get("embed_model", "nomic-embed-text"),
        allow_cloud_snippets=bool(fs.get("allow_cloud_snippets", False)),
        reindex_hours=float(fs.get("reindex_hours", 6)),
        mail_query=raw.get("connectors", {}).get("mail_query", Config.mail_query),
        cache_minutes=float(raw.get("connectors", {}).get("cache_minutes", 10)),
        leetcode_username=str(raw.get("leetcode", {}).get("username", "")).strip(),
        scout_queries=list(sc.get("queries", DEFAULT_SCOUT_QUERIES)),
        scout_mail_query=sc.get("mail_query", "hackathon newer_than:14d"),
        scout_region=sc.get("region", "India"),
        scout_min_score=float(sc.get("min_score", 5)),
        scout_max_cards=int(sc.get("max_cards", 6)),
        scout_hour=int(sh.get("scout_hour", 9)),
        brief_hour=int(sh.get("brief_hour", 8)),
        checkin_hour=int(sh.get("checkin_hour", 21)),
        phone_approvals=bool(sh.get("phone_approvals", True)),
        keep_awake_plugged=bool(sh.get("keep_awake_plugged", True)),
        night_start=int(sh.get("night_start", 23)),
        night_end=int(sh.get("night_end", 7)),
        ask_hotkey=vo.get("ask_hotkey", "ctrl+alt+space"),
        dictate_hotkey=vo.get("dictate_hotkey", "ctrl+alt+d"),
        whisper_model=vo.get("model", "base.en"),
        whisper_device=vo.get("device", "cpu"),
        voice_enabled=bool(vo.get("enabled", True)),
        voice_hotkey=str(vo.get("hotkey", "right_ctrl")),
        voice_speak=bool(vo.get("speak", True)),
        voice_rate=int(vo.get("rate", 1)),
        voice_name=str(vo.get("voice_name", "")),
        voice_unload_minutes=float(vo.get("unload_minutes", 10)),
        robot_lightning=bool(raw.get("robot", {}).get("lightning", True)),
        vault_auto_lock=float(raw.get("vault", {}).get("auto_lock_minutes", 10)),
        web_search=bool(raw.get("tools", {}).get("web_search", True)),
        memory_learn=bool(raw.get("memory", {}).get("learn", True)),
        local_keep_alive=str(m.get("local_keep_alive", "2m")),
        morning_hour=int(raw.get("morning", {}).get("hour", sh.get("brief_hour", 8))),
        news_topics=[str(x) for x in raw.get("morning", {}).get("news_topics", Config().news_topics)],
        news_count=int(raw.get("morning", {}).get("news_count", 5)),
        hackathon_count=int(raw.get("morning", {}).get("hackathon_count", 3)),
        hackathon_cards=bool(raw.get("morning", {}).get("hackathon_cards", True)),
        agents_enabled=bool(raw.get("agents", {}).get("enabled", True)),
        agents_push=bool(raw.get("agents", {}).get("push", True)),
        agents_idle_seconds=float(raw.get("agents", {}).get("idle_seconds", 120)),
        telegram_enabled=bool(raw.get("telegram", {}).get("enabled", True)),
        recipes_offer=bool(raw.get("recipes", {}).get("offer", True)),
        recipes_min_tools=int(raw.get("recipes", {}).get("min_tools", 2)),
        jobs_enabled=bool(raw.get("jobs", {}).get("enabled", True)),
        jobs_catch_up_hours=float(raw.get("jobs", {}).get("catch_up_hours", 2)),
        remote_enabled=bool(raw.get("remote", {}).get("enabled", True)),
        remote_port=int(raw.get("remote", {}).get("port", 8765)),
        ollama_url=m.get("ollama_url", Config.ollama_url),
        local_model=m.get("local", Config.local_model),
        verbosity=lg.get("verbosity", Config.verbosity),
        retention_days=int(lg.get("retention_days", Config.retention_days)),
        ntfy_server=n.get("ntfy_server", Config.ntfy_server),
        ntfy_topic=n.get("ntfy_topic", Config.ntfy_topic),
        port=int(d.get("port", Config.port)),
        raw=raw,
    )

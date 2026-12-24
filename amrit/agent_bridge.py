"""Bridge for coding agents (Claude Code today, Codex later).

`amrit hook` turns one hook JSON object from stdin into an `agent_hook` request to the daemon.
Only the event name, project folder name, a short message and a session prefix are sent: never
transcript contents or full paths. The hook must never break the agent, so it always exits 0,
prints nothing and gives up after about two seconds.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from amrit import client, config
from amrit.redact import redact

MAX_MESSAGE = 200
MAX_INPUT = 4 * 1024 * 1024
RATE_LIMIT_S = 30
HOOK_DEADLINE_S = 1.8
SOURCES = {"claude-code": "Claude Code", "codex": "Codex"}
# the Claude Code hooks Amrit asks for
HOOK_EVENTS = ("SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd")
# events whose message is never kept: a prompt must not reach the log or the session file
NO_MESSAGE = frozenset({"SessionStart", "UserPromptSubmit", "SessionEnd"})
SESSION_DROP_S = 12 * 3600
HOOKS_SEEN_S = 7 * 86400
MAX_SESSIONS_SHOWN = 6
MAX_SESSIONS_KEPT = 50
# Claude Code sends this Notification about a minute after a finished turn
_IDLE_NOTICE = re.compile(r"waiting for your input", re.I)

# The folder part of an absolute path (the file name is kept). Folders may contain spaces.
_DIRS = re.compile(
    r"(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\|~[\\/])(?:[^\\/\n\"'<>|:*?]{0,80}[^\\/\s\"'<>|:*?][\\/])*"
    r"|(?<![\w.:/\\-])/(?:[^/\s\"'<>|]+/)+")


def _text(value, limit: int) -> str:
    """One line, secrets and folder paths removed, then trimmed (in that order, so trimming
    can't cut a key so short that redaction misses it)."""
    if not isinstance(value, str):
        return ""
    return " ".join(_DIRS.sub("", redact(value[:4000])).split())[:limit]


def _basename(path) -> str:
    if not isinstance(path, str):
        return ""
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1]


def clean(params: dict) -> dict | None:
    """Validate and trim `agent_hook` params. None = not a usable event."""
    event = re.sub(r"[^A-Za-z0-9_]", "", str(params.get("event") or ""))[:40]
    if not event:
        return None
    source = re.sub(r"[^a-z0-9-]", "", str(params.get("source") or ""))[:30]
    return {"source": source or "agent", "event": event,
            "project": _text(_basename(params.get("project")), 60),
            "message": "" if event in NO_MESSAGE else _text(params.get("message"), MAX_MESSAGE),
            "session": re.sub(r"[^A-Za-z0-9_-]", "", str(params.get("session") or ""))[:8]}


def idle_seconds() -> float:
    """Seconds since the last key press or mouse move. 0 (not idle) if it can't be told."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        class LastInput(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LastInput(ctypes.sizeof(LastInput), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000   # survives the 49-day wrap
    except Exception:
        return 0.0


class PushGate:
    """Decides whether a hook event is worth a phone push."""

    def __init__(self):
        self._last: dict[str, float] = {}

    def allow(self, event: str, session: str, *, enabled: bool, local_only: bool,
              idle_s: float, min_idle_s: float, now: float) -> bool:
        if not enabled or local_only:
            return False
        if event != "Notification" and not (event == "Stop" and idle_s > min_idle_s):
            return False
        last = self._last.get(session)
        if last is not None and now - last < RATE_LIMIT_S:
            return False
        self._last = {s: t for s, t in self._last.items() if now - t < RATE_LIMIT_S}
        self._last[session] = now
        return True


# ---- what each Claude Code session is doing -----------------------------

_STATE_ORDER = {"needs_you": 0, "working": 1, "finished": 2, "idle": 3}


class SessionTracker:
    """Live state of the Claude Code sessions, built from hooks only. Kept in a small JSON file
    so a daemon restart keeps today's counts. Holds project folder names, states, times and the
    redacted Notification text: never prompts."""

    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = path or config.home() / "claude_sessions.json"
        self.clock = clock
        self.sessions: dict[str, dict] = {}
        self.day, self.turns, self.work_s, self.hook_seen = "", 0, 0.0, 0.0
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.day = str(data.get("day", ""))
            self.turns = int(data.get("turns", 0))
            self.work_s = float(data.get("work_s", 0))
            self.hook_seen = float(data.get("hook_seen", 0))
            for sid, s in dict(data.get("sessions", {})).items():
                if s.get("state") in _STATE_ORDER:
                    start = s.get("working_started")
                    self.sessions[str(sid)] = {
                        "project": str(s.get("project", "")), "state": s["state"],
                        "since": float(s["since"]), "seen": float(s["seen"]),
                        "message": str(s["message"]) if s.get("message") else None,
                        "working_started": None if start is None else float(start)}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass   # no file yet, or a broken one: start again

    def _save(self) -> None:
        data = {"day": self.day, "turns": self.turns, "work_s": self.work_s,
                "hook_seen": self.hook_seen, "sessions": self.sessions}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass   # counting must not break the hook

    def _roll(self) -> float:
        """Reset today's counters at local midnight, forget sessions quiet for 12 h."""
        now = self.clock()
        day = datetime.fromtimestamp(now).date().isoformat()
        if day != self.day:
            self.day, self.turns, self.work_s = day, 0, 0.0
        self.sessions = {k: s for k, s in self.sessions.items()
                         if now - s["seen"] <= SESSION_DROP_S}
        return now

    def apply(self, p: dict) -> None:
        """One cleaned `agent_hook` event (see clean())."""
        event = p["event"]
        if p["source"] != "claude-code" or event not in (*HOOK_EVENTS, "SubagentStop"):
            return
        now = self._roll()
        self.hook_seen = now
        sid = p["session"] or p["project"] or "?"
        if event == "SessionEnd":
            self.sessions.pop(sid, None)
            self._save()
            return
        new = sid not in self.sessions
        s = self.sessions.setdefault(sid, {
            "project": "", "state": "idle", "since": now, "seen": now,
            "message": None, "working_started": None})
        s["seen"] = now
        if p["project"]:
            s["project"] = p["project"]
        state, message = s["state"], s["message"]
        if event == "SessionStart":
            if state != "working":
                state, message, s["working_started"] = "idle", None, None
        elif event == "UserPromptSubmit":
            state, message, s["working_started"] = "working", None, now
        elif event == "Notification":
            if not (state in ("finished", "idle") and not new
                    and _IDLE_NOTICE.search(p["message"])):
                state, message = "needs_you", p["message"] or None
        elif event == "SubagentStop":
            if state != "needs_you":
                state = "working"
                s["working_started"] = s["working_started"] or now
        elif new or state != "finished":   # Stop; a repeated one is the same turn
            started = s["working_started"]
            if started is not None:
                midnight = datetime.fromtimestamp(now).replace(
                    hour=0, minute=0, second=0, microsecond=0).timestamp()
                self.work_s += max(0.0, now - max(started, midnight))
            self.turns += 1
            state, message, s["working_started"] = "finished", None, None
        if state != s["state"]:
            s["since"] = now
        s["state"], s["message"] = state, message
        while len(self.sessions) > MAX_SESSIONS_KEPT:
            del self.sessions[min(self.sessions, key=lambda k: self.sessions[k]["seen"])]
        self._save()

    def view(self) -> dict:
        """The "claude" field of deck_state (docs/PHONE_APP.md)."""
        now = self._roll()
        rows = sorted(self.sessions.values(),
                      key=lambda s: (_STATE_ORDER[s["state"]], -s["seen"]))
        return {
            "hooks": bool(self.hook_seen) and now - self.hook_seen <= HOOKS_SEEN_S,
            "sessions": [{"project": s["project"], "state": s["state"],
                          "since_min": max(0, int((now - s["since"]) // 60)),
                          "message": s["message"]} for s in rows[:MAX_SESSIONS_SHOWN]],
            "today": {"turns": self.turns, "work_min": int(self.work_s // 60)},
        }

    def summary(self) -> str:
        """Plain lines for chat: what each session is doing."""
        v = self.view()
        if not v["hooks"] and not v["sessions"]:
            return ("Claude Code isn't connected to me yet, so I can't tell. "
                    "Run `amrit hook install` on the laptop.")
        words = {"working": "working", "needs_you": "waiting for your OK",
                 "finished": "finished", "idle": "idle"}
        lines = []
        for s in v["sessions"]:
            line = (f"- {s['project'] or 'unknown folder'}: {words[s['state']]} "
                    f"({s['since_min']} min)")
            lines.append(line + (f': "{s["message"]}"' if s["message"] else ""))
        head = "Claude Code sessions:" if lines else "No Claude Code session is open right now."
        t = v["today"]
        return "\n".join([head, *lines, f"Today: {t['turns']} finished turns, "
                                        f"{t['work_min']} min of work."])


# ---- `amrit hook` ------------------------------------------------------

def _read_stdin() -> bytes:
    """Read fd 0 directly: a thread stuck in sys.stdin would crash interpreter shutdown."""
    buf = b""
    while len(buf) < MAX_INPUT:
        chunk = os.read(0, 65536)
        if not chunk:
            break
        buf += chunk
    return buf


async def _send(params: dict) -> None:
    await asyncio.wait_for(client.call("agent_hook", params), 1.0)


def _forward(source: str) -> None:
    try:
        data = json.loads(_read_stdin().decode("utf-8-sig", errors="replace"))
        # compacting the chat restarts the "session" mid-turn: not news
        if data.get("hook_event_name") == "SessionStart" and data.get("source") == "compact":
            return
        params = clean({"source": source, "event": data.get("hook_event_name"),
                        "project": data.get("cwd"), "message": data.get("message"),
                        "session": data.get("session_id")})
        if params:
            asyncio.run(_send(params))
    except BaseException:   # bad JSON, daemon down, anything: the agent must not notice
        pass


def run_hook(source: str = "claude-code") -> int:
    t = threading.Thread(target=_forward, args=(source,), daemon=True)
    t.start()
    t.join(HOOK_DEADLINE_S)
    return 0


# ---- `amrit hook setup` ------------------------------------------------

def hook_command() -> str:
    if os.name != "nt":
        return "amrit hook"
    # forward slashes: Claude Code runs hook commands in Git Bash on Windows
    return f'"{(config.home() / "bin" / "amrit.cmd").resolve().as_posix()}" hook'


def _entry() -> dict:
    return {"hooks": [{"type": "command", "command": hook_command()}]}


def settings_snippet() -> str:
    return json.dumps({"hooks": {e: [_entry()] for e in HOOK_EVENTS}}, indent=2)


# ---- `amrit hook install` ----------------------------------------------
# Writes ~/.claude/settings.json: only actions.execute calls install_hooks, after a Yes.

BACKUP_SUFFIX = ".amrit-backup"
_OURS = re.compile(r"""amrit(\.cmd|\.exe)?["']?\s+hook\s*$""", re.I)


def claude_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _read_settings(path: Path) -> tuple[dict, bytes | None]:
    """(settings, original bytes or None if there is no file). Raises ValueError for anything
    that could not be merged without losing something."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, None
    refuse = f"{path} %s, so I changed nothing. Fix it, or add the hooks by hand (amrit hook setup)."
    try:
        text = raw.decode("utf-8-sig")
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        raise ValueError(refuse % "is not valid JSON (comments are not allowed)") from None
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or any(
            not isinstance(hooks.get(e, []), list) for e in HOOK_EVENTS):
        raise ValueError(refuse % "has an unexpected shape")
    return data, raw


def _has_hook(entries: list) -> bool:
    for entry in entries:
        inner = entry.get("hooks") if isinstance(entry, dict) else None
        for h in inner if isinstance(inner, list) else []:
            command = h.get("command") if isinstance(h, dict) else None
            if isinstance(command, str) and (command == hook_command() or _OURS.search(command)):
                return True
    return False


def missing_hooks(path: Path | None = None) -> list[str]:
    """The events that have no Amrit hook yet. Raises ValueError (see _read_settings)."""
    data, _ = _read_settings(path or claude_settings_path())
    return [e for e in HOOK_EVENTS if not _has_hook(data.get("hooks", {}).get(e, []))]


def install_hooks(path: Path | None = None) -> list[str]:
    """Add Amrit's hook to each event that lacks it, keeping everything else. Backup first,
    atomic replace. Returns the events added ([] = nothing written)."""
    path = (path or claude_settings_path()).resolve()   # a symlinked file stays a link
    data, raw = _read_settings(path)
    hooks = data.get("hooks", {})
    add = [e for e in HOOK_EVENTS if not _has_hook(hooks.get(e, []))]
    if not add:
        return []
    for event in add:
        hooks[event] = [*hooks.get(event, []), _entry()]
    data["hooks"] = hooks
    out = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    json.loads(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.with_name(path.name + BACKUP_SUFFIX).write_bytes(raw)
    tmp = path.with_name(path.name + ".amrit-tmp")
    try:
        tmp.write_bytes(out.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return add

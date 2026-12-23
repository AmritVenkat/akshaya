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

from amrit import client, config
from amrit.redact import redact

MAX_MESSAGE = 200
MAX_INPUT = 4 * 1024 * 1024
RATE_LIMIT_S = 30
HOOK_DEADLINE_S = 1.8
SOURCES = {"claude-code": "Claude Code", "codex": "Codex"}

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
            "message": _text(params.get("message"), MAX_MESSAGE),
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


def settings_snippet() -> str:
    entry = [{"hooks": [{"type": "command", "command": hook_command()}]}]
    return json.dumps({"hooks": {"Stop": entry, "Notification": entry}}, indent=2)

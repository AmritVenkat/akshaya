"""How events look in the terminal (amrit watch, amrit log, inline in amrit chat)."""

from __future__ import annotations

import json

from rich.text import Text

ICONS = {
    "user_input": "▶",
    "plan": "🗺 ",
    "model_call": "🧠",
    "tool_call": "🔧",
    "tool_result": "✅",
    "approval_requested": "📋",
    "approval_answer": "👍",
    "file_read": "📄",
    "file_write": "✏️ ",
    "notify": "🔔",
    "error": "❌",
    "system": "⚙️ ",
    "agent_hook": "🤖",
}

SHORT = {
    "user_input": "input",
    "model_call": "model",
    "tool_call": "tool",
    "tool_result": "result",
    "approval_requested": "card",
    "approval_answer": "answer",
    "file_read": "read",
    "file_write": "write",
    "agent_hook": "agent",
}

COLORS = {
    "user_input": "bold cyan",
    "plan": "blue",
    "model_call": "magenta",
    "tool_call": "yellow",
    "tool_result": "green",
    "approval_requested": "bold yellow",
    "approval_answer": "bold green",
    "file_read": "white",
    "file_write": "bold white",
    "notify": "bright_blue",
    "error": "bold red",
    "system": "dim",
    "agent_hook": "bright_cyan",
}


def event_line(ev: dict, *, show_trigger: bool = True, debug: bool = False) -> Text:
    ts = ev.get("ts", "")
    clock = ts[11:19] if len(ts) >= 19 else ts
    etype = ev.get("type", "?")
    color = COLORS.get(etype, "white")
    if not ev.get("ok", True):
        color = "bold red"
    run = f"run#{ev['run_id']}" if ev.get("run_id") is not None else "     "
    t = Text()
    t.append(f"{clock} ", style="dim")
    t.append(f"{ICONS.get(etype, '•')} ")
    t.append(f"{run:<8} ", style="dim")
    t.append(f"{SHORT.get(etype, etype):<7} ", style=color)
    if show_trigger and etype == "user_input":
        t.append(f"trigger: {ev.get('trigger')}  ", style="dim")
    t.append(ev.get("summary", ""), style=color if etype in ("error",) else "")
    if debug and ev.get("data"):
        t.append("\n" + json.dumps(ev["data"], ensure_ascii=False, indent=2, default=str),
                 style="dim")
    return t

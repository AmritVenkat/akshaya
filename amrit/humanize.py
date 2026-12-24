"""Plain-English names for daemon events ("Searching the web: …"). No Qt here: the daemon
adds them to `watch` events for the Tauri window, and the Qt robot uses them too."""

from __future__ import annotations

import re

from amrit.agent_bridge import SOURCES


TOOLS = {
    "web.search": "Searching the web",
    "gmail.search": "Checking your Gmail",
    "files.search": "Searching your files",
    "projects.detail": "Looking at",
    "github": "Checking GitHub",
    "leetcode": "Checking LeetCode",
    "calendar": "Reading your calendar",
    "calendar.create": "Adding it to your calendar",
    "tasks": "Reading your tasks",
    "tasks.create": "Creating a Google Task",
    "note.write": "Writing the note",
    "recipes.save": "Saving the recipe",
    "claude.hooks": "Connecting Claude Code",
    "claude.sessions": "Checking on Claude Code",
    "mail": "Reading your mail",
    "skills.stats": "Checking your learning stats",
}


def humanize(ev: dict) -> str:
    """One short line a person understands, for an event from the daemon."""
    t, s = ev.get("type", ""), ev.get("summary", "") or ""
    if t == "agent_hook":
        d = ev.get("data") or {}
        who = SOURCES.get(d.get("source"), "Coding agent")
        where = f" in {d['project'][:40]}" if d.get("project") else ""
        if d.get("event") == "Stop":
            return f"{who} finished{where}"
        if d.get("event") == "Notification":
            return f"{who} needs your OK{where}"
        if d.get("event") == "UserPromptSubmit":
            return f"{who} started working{where}"
        return f"{who}: {s[:60]}"
    if t == "user_input":
        m = re.search(r'"(.+)"', s)
        if ev.get("trigger") == "job" and s.startswith('job "'):
            return f"Job: {s[5:-1][:48]}"
        if ev.get("trigger") == "recipe":
            return f"Running recipe: {(m.group(1) if m else s)[:44]}"
        if ev.get("trigger") in ("phone", "app"):
            return f"Phone: {(m.group(1) if m else s)[:48]}"
        return f"Reading: {m.group(1)[:48]}" if m else "Reading your message"
    if t == "plan":
        if s.startswith("scout"):
            return "Planning a hackathon search"
        if s.startswith("tool: "):
            tool = s[6:].split(" ", 1)[0]
            return {"web": "Going to search the web", "local": "Keeping this on your laptop",
                    "api": "Picking a cloud model"}.get(tool, "Choosing a tool")
        m = re.search(r"route: (\S+)", s)
        if m:
            name = {"groq": "Groq", "groq-fast": "Groq", "gemini": "Gemini",
                    "ollama": "the local model"}.get(m.group(1), m.group(1))
            return f"Thinking with {name}"
        return "Planning"
    if t == "tool_call":
        tool = (ev.get("data") or {}).get("tool") or (s.split()[0] if s else "")
        base = TOOLS.get(tool, TOOLS.get(tool.split(".")[0], "Working"))
        m = re.search(r'"(.+?)"', s)
        rest = s.split(None, 1)[1].strip() if len(s.split(None, 1)) > 1 else ""
        if tool == "projects.detail":
            return f"Looking at {rest[:40]}"
        return f"{base}: {m.group(1)[:44]}" if m else base
    if t == "tool_result":
        if ev.get("ok") is False and " failed: " in s:
            tool, why = s.split(" failed: ", 1)
            what = TOOLS.get(tool, TOOLS.get(tool.split(".")[0], tool))
            return f"{what} didn't work: {why.split('. Run:')[0][:48]}"
        return s[:60] if s else "Got results"
    if t == "model_call":
        return "Writing the answer"
    if t == "file_read":
        return "Reading " + s.replace("\\", "/").rsplit("/", 1)[-1][:40]
    if t == "file_write":
        if s.startswith("skills: "):
            return "Skills: " + s[8:][:48]
        return "Saving " + s.split(":")[-1].strip()[:40]
    if t == "approval_requested":
        return "Made a card for you to answer"
    if t == "approval_answer":
        return "Doing what you said yes to"
    if t == "notify":
        return "Sending to your phone"
    if t == "error":
        return "Problem: " + s[:56]
    return s[:60]

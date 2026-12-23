"""Coding agent bridge: hook CLI, daemon event, humanize lines, push decision."""

import json
import os
import subprocess
import sys
import time

from amrit import agent_bridge, client, config
from amrit.agent_bridge import PushGate, clean
from amrit.humanize import humanize
from tests.test_daemon import run_with_daemon

HOOK = {"hook_event_name": "Notification", "session_id": "abcdef1234567890",
        "cwd": "C:\\Users\\Some One\\Projects\\chat-app",
        "message": "Claude needs your permission to use Bash",
        "transcript_path": "C:\\Users\\Some One\\.claude\\t.jsonl"}


def test_clean_trims_redacts_and_drops_paths():
    p = clean({"source": "claude-code", "event": "Stop", "project": HOOK["cwd"],
               "session": HOOK["session_id"],
               "message": "read C:\\Users\\Some One\\Projects\\a.py and /home/me/b.py "
                          "key=gsk_" + "a" * 30 + " see https://x.dev/docs " + "z" * 300})
    assert p["project"] == "chat-app" and p["session"] == "abcdef12"
    assert p["message"].startswith("read a.py and b.py ")
    assert "gsk_" not in p["message"] and "https://x.dev/docs" in p["message"]
    assert len(p["message"]) == 200
    assert clean({"event": ""}) is None


def test_humanize_lines():
    def line(event, summary="", source="claude-code"):
        return humanize({"type": "agent_hook", "summary": summary,
                         "data": {"source": source, "event": event, "project": "chat-app"}})

    assert line("Stop") == "Claude Code finished in chat-app"
    assert line("Notification") == "Claude Code needs your OK in chat-app"
    assert line("SubagentStop", "tests passed") == "Claude Code: tests passed"
    assert line("Stop", source="codex") == "Codex finished in chat-app"


def test_push_decision():
    def ask(gate, event, idle=0.0, now=1000.0, session="s1", enabled=True, local_only=False):
        return gate.allow(event, session, enabled=enabled, local_only=local_only,
                          idle_s=idle, min_idle_s=120, now=now)

    assert ask(PushGate(), "Notification")
    assert not ask(PushGate(), "Stop", idle=10)
    assert ask(PushGate(), "Stop", idle=121)
    assert not ask(PushGate(), "PreToolUse", idle=999)
    assert not ask(PushGate(), "Notification", local_only=True)
    assert not ask(PushGate(), "Notification", enabled=False)
    g = PushGate()
    assert ask(g, "Notification", now=1000)
    assert not ask(g, "Notification", now=1029)
    assert ask(g, "Notification", now=1029, session="s2")
    assert ask(g, "Notification", now=1031)


def _with_topic():
    config.ensure_home()
    text = config.config_path().read_text(encoding="utf-8")
    config.config_path().write_text(text.replace('ntfy_topic = ""', 'ntfy_topic = "test-topic-xyz"')
                                    .replace("phone_approvals = true", "phone_approvals = false"),
                                    encoding="utf-8")


def test_daemon_records_event_and_pushes(monkeypatch):
    sent = []
    monkeypatch.setattr("amrit.notify.send_ntfy", lambda s, t, message, **kw: sent.append(message))
    monkeypatch.setattr(agent_bridge, "idle_seconds", lambda: 0.0)
    _with_topic()

    async def fn():
        params = {"source": "claude-code", "event": "Notification", "project": "chat-app",
                  "message": "needs permission", "session": "abcdef12"}
        assert (await client.call("agent_hook", params))["recorded"] is True
        await client.call("agent_hook", params)   # rate limited
        await client.call("agent_hook", {**params, "event": "Stop", "session": "other"})  # at PC
        await client.call("privacy", {"on": True})
        await client.call("agent_hook", {**params, "session": "third"})
        events = (await client.call("log", {"type": "agent_hook"}))["events"]
        assert len(events) == 4
        assert events[0]["summary"] == "needs permission"
        assert events[0]["data"] == {"source": "claude-code", "event": "Notification",
                                     "project": "chat-app", "session": "abcdef12"}
        assert (await client.call("agent_hook", {}))["type"] == "error"

    run_with_daemon(fn)
    assert sent == ["Claude Code needs your OK in chat-app"]


def test_config_gets_agents_section():
    config.ensure_home()
    text = config.config_path().read_text(encoding="utf-8")
    start, end = text.index("[agents]"), text.index("[daemon]")
    config.config_path().write_text(text[:start] + text[end:], encoding="utf-8")
    cfg = config.load()
    assert "[agents]" in config.config_path().read_text(encoding="utf-8")
    assert cfg.agents_enabled and cfg.agents_push and cfg.agents_idle_seconds == 120


def _run_cli(stdin: bytes):
    start = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "amrit", "hook"], input=stdin,
                       capture_output=True, timeout=20, env=dict(os.environ))
    return r, time.monotonic() - start


def test_hook_is_silent_with_bad_json():
    r, _ = _run_cli(b"not json {")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")


def test_hook_is_silent_with_daemon_down():
    config.ensure_home()
    config.state_path().write_text(json.dumps({"port": 9, "token": "x"}), encoding="utf-8")
    r, took = _run_cli(json.dumps(HOOK).encode())
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")
    assert took < 10   # the hook's own deadline is 1.8 s; the rest is interpreter start


def test_hook_sends_only_safe_fields(monkeypatch):
    got = []

    async def fake(params):
        got.append(params)

    monkeypatch.setattr(agent_bridge, "_send", fake)
    monkeypatch.setattr(agent_bridge, "_read_stdin", lambda: json.dumps(HOOK).encode())
    assert agent_bridge.run_hook() == 0
    assert got == [{"source": "claude-code", "event": "Notification", "project": "chat-app",
                    "message": HOOK["message"], "session": "abcdef12"}]


def test_settings_snippet():
    hooks = json.loads(agent_bridge.settings_snippet())["hooks"]
    for name in ("Stop", "Notification"):
        assert hooks[name][0]["hooks"][0]["type"] == "command"
        assert hooks[name][0]["hooks"][0]["command"].endswith(" hook")


def test_notify_held_in_local_only_mode(monkeypatch):
    """Local-only mode keeps every outbound call local: no ntfy push, no card push."""
    sent = []
    monkeypatch.setattr("amrit.notify.send_ntfy", lambda s, t, message, **kw: sent.append(message))
    monkeypatch.setattr("amrit.phone.push_card", lambda *a, **kw: sent.append("card"))
    _with_topic()

    async def fn():
        await client.call("privacy", {"on": True})
        params = {"source": "claude-code", "event": "Notification", "project": "p",
                  "message": "x", "session": "s1"}
        await client.call("agent_hook", params)
        await client.call("timer", {"action": "start", "minutes": 1, "label": "t"})
        await client.call("timer", {"action": "stop"})
        held = (await client.call("log", {"type": "notify"}))["events"]
        return held

    run_with_daemon(fn)
    assert sent == []

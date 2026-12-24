"""Side display v1.3: today's events, the Claude Code session tracker and the hook installer.
The home folder is always a temporary one: the real ~/.claude is never touched."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest

from amrit import agent_bridge, client, config
from amrit.agent import CLAUDE_STATUS, SELF_INTENT
from amrit.agent_bridge import HOOK_EVENTS, SessionTracker, clean
from tests.test_deck import run

SECRET_PROMPT = "please refactor the moonbeam module"


class Clock:
    def __init__(self, at="2026-12-24T10:00:00"):
        self.t = datetime.fromisoformat(at).timestamp()

    def __call__(self):
        return self.t

    def add(self, **kw):
        self.t += timedelta(**kw).total_seconds()


def hook(tracker, event, session="s1", project="chat-app", message=""):
    tracker.apply(clean({"source": "claude-code", "event": event, "session": session,
                         "project": project, "message": message}))


def states(tracker):
    return [(s["project"], s["state"], s["since_min"]) for s in tracker.view()["sessions"]]


def test_two_sessions_through_a_day():
    clock = Clock()
    t = SessionTracker(clock=clock)
    assert t.view() == {"hooks": False, "sessions": [], "today": {"turns": 0, "work_min": 0}}
    hook(t, "SessionStart", "a", "one")
    hook(t, "SessionStart", "b", "two")
    assert {s[1] for s in states(t)} == {"idle"}
    hook(t, "UserPromptSubmit", "a", "one")
    clock.add(minutes=5)
    hook(t, "UserPromptSubmit", "b", "two")
    hook(t, "SessionStart", "b", "two")       # a restart mid-turn does not end the turn
    clock.add(minutes=2)
    assert sorted(states(t)) == [("one", "working", 7), ("two", "working", 2)]
    hook(t, "Notification", "a", "one", "Claude needs your permission to use Bash")
    first = t.view()["sessions"][0]
    assert first == {"project": "one", "state": "needs_you", "since_min": 0,
                     "message": "Claude needs your permission to use Bash"}
    hook(t, "SubagentStop", "a", "one")       # progress elsewhere: still waiting for the OK
    assert states(t)[0][:2] == ("one", "needs_you")
    assert t.view()["today"]["turns"] == 0
    clock.add(minutes=3)
    hook(t, "Stop", "a", "one")
    hook(t, "Stop", "a", "one")               # the same turn
    assert t.view()["today"] == {"turns": 1, "work_min": 10}
    assert [s[:2] for s in states(t)] == [("two", "working"), ("one", "finished")]
    clock.add(minutes=1)
    hook(t, "Notification", "a", "one", "Claude is waiting for your input")
    assert states(t)[1] == ("one", "finished", 1)     # not red after every finished turn
    hook(t, "SessionEnd", "b", "two")
    assert [s[0] for s in states(t)] == ["one"]
    assert t.view()["hooks"] is True
    assert "one: finished" in t.summary()


def test_midnight_reset_and_twelve_hour_drop():
    clock = Clock("2026-12-24T23:50:00")
    t = SessionTracker(clock=clock)
    hook(t, "UserPromptSubmit", "a")
    hook(t, "Stop", "old", "old-app")
    assert t.view()["today"]["turns"] == 1
    clock.add(minutes=25)
    assert t.view()["today"] == {"turns": 0, "work_min": 0}
    hook(t, "Stop", "a")
    assert t.view()["today"] == {"turns": 1, "work_min": 15}   # only the part after midnight
    clock.add(hours=11, minutes=50)
    assert [s["project"] for s in t.view()["sessions"]] == ["chat-app"]
    clock.add(hours=1)
    assert t.view()["sessions"] == [] and t.view()["hooks"] is True
    clock.add(days=7)
    assert t.view()["hooks"] is False


def test_restart_keeps_today_and_at_most_six_are_shown():
    clock = Clock()
    t = SessionTracker(clock=clock)
    for i in range(8):
        hook(t, "UserPromptSubmit", f"s{i}", f"p{i}")
        clock.add(seconds=1)
    hook(t, "Stop", "s0", "p0")
    again = SessionTracker(clock=clock)
    assert again.view() == t.view()
    assert len(again.view()["sessions"]) == 6 and again.view()["today"]["turns"] == 1
    t.path.write_text("{broken", encoding="utf-8")
    assert SessionTracker(clock=clock).view()["sessions"] == []


def test_prompt_is_never_stored_or_logged(monkeypatch):
    got = []

    async def fake(params):
        got.append(params)

    data = {"hook_event_name": "UserPromptSubmit", "session_id": "abcdef12", "cwd": "/x/chat-app",
            "prompt": SECRET_PROMPT, "message": SECRET_PROMPT}
    with monkeypatch.context() as m:
        m.setattr(agent_bridge, "_send", fake)
        m.setattr(agent_bridge, "_read_stdin", lambda: json.dumps(data).encode())
        agent_bridge.run_hook()
    assert got[0]["message"] == "" and "prompt" not in got[0]

    async def fn(d):
        await client.call("agent_hook", {**got[0], "message": SECRET_PROMPT,
                                         "prompt": SECRET_PROMPT})
        events = (await client.call("log", {"type": "agent_hook"}))["events"]
        assert events[0]["summary"] == "Claude Code started working in chat-app"
        everything = json.dumps(d.log.query(limit=100))
        everything += d.claude.path.read_text(encoding="utf-8")
        everything += "".join(f.read_text(encoding="utf-8") for f in config.logs_dir().iterdir())
        assert "moonbeam" not in everything
        state = await client.call("deck_state")
        assert state["claude"]["sessions"][0]["state"] == "working"
        assert "Claude Code: hooks connected; 1 sessions, 0 turns today" in d.about_state()
        msgs = [x async for x in client.stream(
            "chat", {"messages": [{"role": "user", "content": "what is claude doing?"}]})]
        assert "chat-app: working" in msgs[-1]["text"]

    run(fn)


def test_claude_status_questions():
    for q in ("what is claude doing", "What's Claude Code working on?", "is claude code done",
              "is claude done yet?", "did claude finish", "does claude need me?", "claude status"):
        assert CLAUDE_STATUS.search(q), q
    for q in ("what is claude opus", "claude is done with me, write a poem", "is claude a model"):
        assert not CLAUDE_STATUS.search(q), q
    assert SELF_INTENT.search("how is my claude code session going")


def test_today_list(monkeypatch):
    here = datetime(2026, 12, 24, 12, 0).astimezone()

    def ev(title, start, end):
        return {"summary": title, "all_day": False,
                "start": (here + timedelta(minutes=start)).isoformat(),
                "end": (here + timedelta(minutes=end)).isoformat()}

    events = [{"summary": "Holiday", "start": "2026-12-24", "end": "2026-12-25", "all_day": True},
              {"summary": "Tomorrow all day", "start": "2026-12-25", "end": "2026-12-26",
               "all_day": True},
              ev("Gym", -180, -120), ev("Standup", -10, 20), ev("Review", 48, 78),
              ev("Next day", 24 * 60, 24 * 60 + 30)]
    monkeypatch.setattr("amrit.connectors.google.is_connected", lambda: True)

    async def fn(d):
        async def calendar(emit=None):
            return events

        d.hub.calendar_day = calendar
        d.deck.clock = lambda: here
        await client.call("deck_state")
        await asyncio.sleep(0.2)
        msg = await client.call("deck_state")
        row = lambda title, start, end, in_min=None, now=False, past=False: {
            "title": title, "start": start, "end": end, "in_min": in_min, "now": now, "past": past}
        assert msg["today"] == [
            row("Holiday", "all day", None),
            row("Gym", "09:00", "10:00", past=True),
            row("Standup", "11:50", "12:20", now=True),
            row("Review", "12:48", "13:18", in_min=48)]
        assert msg["next_event"] == {"title": "Review", "start": "12:48", "in_min": 48}
        events[:] = [ev("Done", -60, -30)] + [ev(f"e{i}", i, i + 1) for i in range(1, 11)]
        d.deck._calendar_at = None
        await client.call("deck_state")
        await asyncio.sleep(0.2)
        titles = [r["title"] for r in (await client.call("deck_state"))["today"]]
        assert titles == [f"e{i}" for i in range(1, 9)]

    run(fn)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv("USERPROFILE", str(user))
    monkeypatch.setenv("HOME", str(user))
    path = agent_bridge.claude_settings_path()
    assert path == user / ".claude" / "settings.json"
    return path


def test_snippet_has_the_five_events():
    hooks = json.loads(agent_bridge.settings_snippet())["hooks"]
    assert tuple(hooks) == HOOK_EVENTS and len(hooks) == 5


def test_install_needs_a_yes_and_keeps_what_is_there(settings):
    mine = {"model": "opus", "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "say done ✓"}]}],
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "check"}]}],
        "Notification": [{"hooks": [{"type": "command",
                                     "command": '"C:/old/.amrit/bin/amrit.cmd" hook'}]}]}}
    settings.parent.mkdir()
    original = json.dumps(mine).encode()
    settings.write_bytes(original)

    async def fn(d):
        res = await client.call("hook_install")
        assert res["type"] == "ok" and res["card"]
        plan = "\n".join(res["plan"])
        for event in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"):
            assert f"Add a {event} hook" in plan
        assert "Add a Notification hook" not in plan and "amrit-backup" in plan
        assert (await client.call("hook_install"))["card"] == res["card"]   # one card
        assert settings.read_bytes() == original                            # nothing before Yes
        done = await client.call("decide", {"id": res["card"], "yes": True})
        assert done["status"] == "done", done["result"]
        again = await client.call("hook_install")
        assert "already" in again["message"] and "card" not in again

    run(fn)
    new = json.loads(settings.read_text(encoding="utf-8"))
    assert new["model"] == "opus" and new["hooks"]["PreToolUse"] == mine["hooks"]["PreToolUse"]
    assert new["hooks"]["Stop"][0] == mine["hooks"]["Stop"][0] and len(new["hooks"]["Stop"]) == 2
    assert new["hooks"]["Notification"] == mine["hooks"]["Notification"]
    backup = settings.with_name("settings.json.amrit-backup")
    assert backup.read_bytes() == original
    after = settings.read_bytes()
    assert agent_bridge.install_hooks() == []       # idempotent: nothing written
    assert settings.read_bytes() == after and backup.read_bytes() == original


def test_install_creates_a_missing_file(settings):
    assert agent_bridge.install_hooks() == list(HOOK_EVENTS)
    assert set(json.loads(settings.read_text(encoding="utf-8"))["hooks"]) == set(HOOK_EVENTS)
    assert [f.name for f in settings.parent.iterdir()] == ["settings.json"]


@pytest.mark.parametrize("text", ['{\n  // mine\n  "model": "x"\n}', '{"model": ', "[]",
                                  '{"hooks": []}', '{"hooks": {"Stop": {}}}'])
def test_install_refuses_what_it_cannot_merge(settings, text):
    settings.parent.mkdir()
    settings.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="changed nothing"):
        agent_bridge.install_hooks()

    async def fn(d):
        res = await client.call("hook_install")
        assert res["type"] == "error" and "changed nothing" in res["message"]
        assert d.approvals.pending_count() == 0
        # a file broken after the card was made
        cid = d.approvals.add("claude_hooks", "hooks", {"events": ["Stop"], "command": "x"})
        assert (await client.call("decide", {"id": cid, "yes": True}))["status"] == "failed"

    run(fn)
    assert settings.read_text(encoding="utf-8") == text
    assert [f.name for f in settings.parent.iterdir()] == ["settings.json"]

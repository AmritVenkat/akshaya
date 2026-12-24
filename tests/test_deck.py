"""The phone's control deck. Windows is always faked: no key, lock, sleep or capture is real."""

import asyncio
import base64
import io
import json
import time
from datetime import datetime, timedelta

import pytest

from amrit import cli, client, config, deck, desktop_ctl
from amrit.deck import Win32
from amrit.remote import REMOTE_ALLOWED
from tests.test_remote import call, pair, run_link


class FakeWin:
    def __init__(self, size=(1920, 1080)):
        self.calls, self.size = [], size

    def press(self, vk):
        self.calls.append(("press", vk))

    def lock(self):
        self.calls.append("lock")

    def screen_off(self):
        self.calls.append("screen_off")

    def sleep(self):
        self.calls.append("sleep")

    def capture(self):
        w, h = self.size
        return w, h, bytes([10, 20, 200, 0]) * (w * h)


class Dll:
    """Records every function called on it; each returns 1."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def fn(*args):
            self.calls.append((name, args))
            return 1
        return fn


def run(fn, size=(1920, 1080)):
    async def inner(d):
        d.deck.win = FakeWin(size)
        return await fn(d)

    return run_link(inner)


def test_every_action_calls_the_right_thing(monkeypatch):
    launched = []
    monkeypatch.setattr(desktop_ctl, "launch", lambda **kw: launched.append(kw) or "exe")
    monkeypatch.setattr(deck, "SLEEP_DELAY_S", 0)
    want = {
        "play_pause": [("press", 0xB3)], "next_track": [("press", 0xB0)],
        "prev_track": [("press", 0xB1)], "vol_up": [("press", 0xAF)] * 2,
        "vol_down": [("press", 0xAE)] * 2, "mute": [("press", 0xAD)],
        "slide_next": [("press", 0x27)], "slide_prev": [("press", 0x25)],
        "slide_start": [("press", 0x74)], "slide_end": [("press", 0x1B)],
        "lock": ["lock"], "screen_off": ["screen_off"], "sleep": ["sleep"],
        "focus_25": [], "open_window": [],
    }
    assert set(want) == set(deck.ACTIONS)

    async def fn(d):
        for action, calls in want.items():
            d.deck.win.calls.clear()
            d.deck._recent.clear()
            msg = await client.call("deck", {"action": action, "confirm": True})
            assert msg == {"type": "deck", "ok": True, "action": action}
            await asyncio.sleep(0.05)
            assert d.deck.win.calls == calls, action
        assert launched == [{"panel": True}]
        t = d.timer_state()
        assert t["focus"] and t["label"] == "Focus" and t["minutes"] == 25 and t["by"] == "phone"
        logged = [e for e in d.log.query(limit=200) if e["summary"].startswith("phone app: deck ")]
        assert [e["data"]["action"] for e in logged] == list(want)
        assert all(e["trigger"] == "app" for e in logged)

    run(fn)


def test_unknown_action_sleep_confirm_and_rate_limit():
    async def fn(d):
        for bad in ("shutdown", "cmd", "", "PLAY_PAUSE"):
            assert (await client.call("deck", {"action": bad}))["type"] == "error"
        for params in ({}, {"confirm": "true"}, {"confirm": 1}):
            msg = await client.call("deck", {"action": "sleep", **params})
            assert msg["type"] == "error" and "confirm" in msg["message"]
        assert d.deck.win.calls == []
        for _ in range(deck.RATE_MAX):
            assert (await client.call("deck", {"action": "mute"}))["type"] == "deck"
        msg = await client.call("deck", {"action": "mute"})
        assert msg["type"] == "error" and "too many" in msg["message"]
        assert len(d.deck.win.calls) == deck.RATE_MAX
        d.deck._recent = type(d.deck._recent)(t - deck.RATE_WINDOW_S for t in d.deck._recent)
        assert (await client.call("deck", {"action": "mute"}))["type"] == "deck"

    run(fn)


def test_deck_state_shape_and_calendar_is_asked_once(monkeypatch):
    start = datetime.now().astimezone() + timedelta(minutes=48, seconds=30)
    asked = []

    async def calendar(emit=None):
        asked.append(1)
        return [{"summary": "All day", "start": "2000-01-01", "all_day": True},
                {"summary": "Past", "start": "2000-01-01T10:00:00+00:00", "all_day": False},
                {"summary": "Standup", "start": start.isoformat(), "all_day": False}]

    monkeypatch.setattr("amrit.connectors.google.is_connected", lambda: True)

    async def fn(d):
        d.hub.calendar_day = calendar
        d.log.emit("system", "focus started: Study (25m)")
        d.log.emit("system", "phone app: robot_state", trigger="app")
        await client.call("deck_state")
        await asyncio.sleep(0.2)
        msg = await client.call("deck_state")
        assert set(msg) == {"type", "time", "date", "cpu", "ram", "battery", "timer", "pending",
                            "next_event", "today", "claude", "privacy", "screen_view", "screen_until",
                            "activity"}
        assert msg["type"] == "deck_state" and isinstance(msg["cpu"], int)
        assert set(msg["ram"]) == {"used_gb", "total_gb", "pct"}
        assert msg["next_event"] == {"title": "Standup", "start": f"{start:%H:%M}", "in_min": 48}
        assert msg["activity"] == "focus started: Study (25m)"
        assert msg["timer"] is None and msg["screen_view"] is False and msg["privacy"] is False
        assert asked == [1]
        d.router.set_privacy(True)
        assert (await client.call("deck_state"))["next_event"] is None
        assert asked == [1]

    run(fn)


def test_deck_state_without_google(monkeypatch):
    monkeypatch.setattr("amrit.connectors.google.is_connected", lambda: False)

    async def fn(d):
        async def calendar(*a, **k):
            raise AssertionError("no call without Google")

        d.hub.calendar_day = calendar
        await client.call("deck_state")
        await asyncio.sleep(0.2)
        assert (await client.call("deck_state"))["next_event"] is None

    run(fn)


def test_screen_off_by_default_then_on_and_clamped():
    async def fn(d):
        msg = await client.call("deck_screen")
        assert msg == {"type": "error", "message": "screen view is off: run amrit deck screen on"}
        config.set_deck_screen_view(True)   # no restart
        assert "screen view on" in d.about_state()
        from PIL import Image

        for asked, got in ((960, 960), (10, 320), (99999, 1280), ("junk", 960)):
            d.deck._frame_at.clear()
            msg = await client.call("deck_screen", {"max_width": asked})
            assert (msg["type"], msg["w"], msg["h"]) == ("deck_screen", got, round(got * 9 / 16))
            img = Image.open(io.BytesIO(base64.b64decode(msg["jpeg_b64"])))
            assert img.format == "JPEG" and img.size == (msg["w"], msg["h"])
            r, g, b = img.getpixel((5, 5))
            assert r > 150 and b < 60        # BGRX was read the right way round
        d.deck._frame_at.clear()
        d.vault.status = lambda: {"unlocked": True}      # an open vault file must not be streamed
        msg = await client.call("deck_screen")
        assert msg["type"] == "error" and "vault" in msg["message"]
        d.vault.status = lambda: {"unlocked": False}
        d.router.set_privacy(True)
        assert (await client.call("deck_screen"))["type"] == "error"

    run(fn)


def test_frames_are_capped_at_two_a_second_per_device():
    async def fn(d):
        config.set_deck_screen_view(True)
        started = time.monotonic()
        for _ in range(3):
            assert (await client.call("deck_screen", {"max_width": 320}))["type"] == "deck_screen"
        assert time.monotonic() - started >= 0.95
        d.deck._frame_at["local"] = time.monotonic() + 5     # a queue of requests is refused
        assert (await client.call("deck_screen"))["type"] == "error"

    run(fn, size=(640, 360))


def test_deck_over_the_phone_link():
    assert {"deck", "deck_state", "deck_screen"} <= REMOTE_ALLOWED

    async def fn(d):
        config.set_deck_screen_view(True)
        token = await pair(d)
        status, lines = await call(d, token, "deck", {"action": "slide_next"})
        assert status == 200 and lines == [{"type": "deck", "ok": True, "action": "slide_next"}]
        status, lines = await call(d, token, "deck", {"action": "sleep", "confirm": "yes"})
        assert lines[0]["type"] == "error"
        assert d.deck.win.calls == [("press", 0x27)]
        for _ in range(3):
            status, lines = await call(d, token, "deck_state")
            assert status == 200 and lines[0]["type"] == "deck_state"
        for _ in range(2):
            status, lines = await call(d, token, "deck_screen",
                                       {"max_width": 320, "device": "other"})
            assert status == 200 and lines[0]["w"] == 320
        assert list(d.deck._frame_at) == ["d1"]      # the phone can't choose its device id
        summaries = [e["summary"] for e in d.log.query(limit=200)]
        assert summaries.count("phone app: deck_state") == 1
        assert summaries.count("phone app: deck_screen") == 1
        assert "phone app: deck slide_next" in summaries and "phone app: deck" not in summaries
        frame = lines[0]["jpeg_b64"]
        assert frame[:60] not in json.dumps(d.log.query(limit=200))

    run(fn, size=(640, 360))


def test_screen_setting_in_config_and_cli(capsys):
    config.ensure_home()
    path = config.config_path()
    assert not config.deck_screen_view()
    before = path.read_bytes()
    assert cli.main(["deck", "screen", "on"]) == 0
    assert config.deck_screen_view() and config.load().raw["deck"]["screen_view"] is True
    assert cli.main(["deck", "screen", "off"]) == 0
    assert not config.deck_screen_view() and path.read_bytes() == before
    assert cli.main(["deck", "screen"]) == 0 and "off" in capsys.readouterr().out
    # an older config without the section, or with the line removed
    path.write_text("[deck]\n# mine\n\n[daemon]\nport = 0\n", encoding="utf-8")
    config.set_deck_screen_view(True)
    assert config.deck_screen_view() and "# mine" in path.read_text(encoding="utf-8")
    path.write_text("[daemon]\nport = 0\n", encoding="utf-8")
    config.set_deck_screen_view(True)
    assert config.deck_screen_view()
    path.write_text("not = [toml", encoding="utf-8")
    assert not config.deck_screen_view()


def test_win32_sends_the_right_calls():
    user, power = Dll(), Dll()
    win = Win32(user32=user, powrprof=power)
    win.press(0x27)
    assert [c for c in user.calls if c[0] == "keybd_event"] == [
        ("keybd_event", (0x27, 1, 1, 0)), ("keybd_event", (0x27, 1, 3, 0))]
    user.calls.clear()
    win.press(0x74)   # F5 is not an extended key
    assert [c[1][2] for c in user.calls if c[0] == "keybd_event"] == [0, 2]
    user.calls.clear()
    win.lock()
    win.screen_off()
    win.sleep()
    assert user.calls == [("LockWorkStation", ()), ("PostMessageW", (0xFFFF, 0x0112, 0xF170, 2))]
    assert power.calls == [("SetSuspendState", (0, 0, 0))]


def test_desktop_launch_with_panel(monkeypatch, tmp_path):
    seen = []
    exe = tmp_path / "amrit-desktop.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv("AMRIT_DESKTOP", str(exe))
    monkeypatch.setattr(desktop_ctl.subprocess, "Popen", lambda args, **kw: seen.append(args[1:]))
    assert desktop_ctl.launch(panel=True) == exe
    assert seen == [["--panel"]]


def test_phone_turns_screen_view_on_for_30_minutes():
    async def fn(d):
        now = [1_000_000.0]
        d.deck.wall = lambda: now[0]
        assert (await client.call("deck_screen"))["type"] == "error"          # off by default
        r = await client.call("deck_screen_set", {"on": True})
        assert r["on"] is True and r["until"] == 1_000_000 + 1800 and r["laptop_setting"] is False
        d.deck._frame_at.clear()
        assert (await client.call("deck_screen", {"max_width": 320}))["type"] == "deck_screen"
        now[0] += 1801                                                          # expired
        d.deck._frame_at.clear()
        assert (await client.call("deck_screen"))["type"] == "error"
        config.set_deck_screen_view(True)                                       # laptop "on"
        r = await client.call("deck_screen_set", {"on": False})                 # phone "off" wins
        assert r["on"] is False and config.deck_screen_view() is False
        d.router.set_privacy(True)
        assert (await client.call("deck_screen_set", {"on": True}))["type"] == "error"
        logged = (await client.call("log", {"type": "system"}))["events"]
        assert any("phone screen view on" in e["summary"] for e in logged)

    run(fn)


def test_screen_set_is_on_the_phone_link_with_only_on_param():
    from amrit.remote import REMOTE_ALLOWED, remote_params
    assert "deck_screen_set" in REMOTE_ALLOWED
    assert remote_params("deck_screen_set", {"on": True, "minutes": 999}) == {"on": True}
    assert remote_params("deck_screen_set", {"on": "yes"}) == {"on": False}

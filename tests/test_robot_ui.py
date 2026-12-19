"""Robot UI pieces that run without a daemon or a screen."""

import asyncio
import gc

import pytest

pytest.importorskip("PySide6")

from akshaya.robot.chip import humanize  # noqa: E402


def test_humanize_reads_like_plain_english():
    assert humanize({"type": "user_input", "summary": 'chat "what is left in Helm?"'}) \
        == "Reading: what is left in Helm?"
    assert humanize({"type": "plan", "summary": "task=chat route: groq → gemini"}) \
        == "Thinking with Groq"
    assert humanize({"type": "tool_call", "summary": 'web.search "hackathons india"',
                     "data": {"tool": "web.search"}}).startswith("Searching the web")
    assert humanize({"type": "tool_call", "summary": "projects.detail Helm",
                     "data": {"tool": "projects.detail"}}) == "Looking at Helm"
    assert humanize({"type": "model_call", "summary": "groq ok"}) == "Writing the answer"
    # an empty summary must not lose the tool name
    assert humanize({"type": "tool_call", "summary": "", "data": {"tool": "web.search"}}) \
        == "Searching the web"


def test_link_keeps_pending_tasks_alive():
    """Tasks hold only weak refs in asyncio; a GC mid-read used to drop a daemon reply."""
    from akshaya.robot.app import DaemonLink

    link = DaemonLink()
    link.loop = asyncio.new_event_loop()
    link._tasks = set()
    done = []
    gate = link.loop.create_future()

    async def wait_for_reply():
        await gate          # stands in for the socket read
        done.append(True)

    try:
        link._spawn(wait_for_reply())
        link.loop.run_until_complete(asyncio.sleep(0))   # let start() run
        assert len(link._tasks) == 1
        gc.collect()
        gate.set_result(None)
        link.loop.run_until_complete(asyncio.sleep(0.01))
        assert done and not link._tasks
    finally:
        link.loop.close()


def test_humanize_failed_step_says_what_broke():
    ev = {"type": "tool_result", "ok": False,
          "summary": "calendar.upcoming failed: Google isn't connected. Run: akshaya google login"}
    assert humanize(ev) == "Reading your calendar didn't work: Google isn't connected"


def test_strike_and_shield_animate_then_settle():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication, QImage, QPainter

    from akshaya.robot.face import FaceState

    QGuiApplication.instance() or QGuiApplication([])
    f = FaceState()
    f.blink_at = f.glance_at = f.spark_at = 1e9
    f.strike()
    f.shield()
    assert f.step(1 / 30) is True            # the strike and shield are drawn
    img = QImage(140, 140, QImage.Format_ARGB32)
    p = QPainter(img)
    f.paint(p, 140, 140)
    p.end()
    for _ in range(120):
        moving = f.step(1 / 30)
    assert moving is False                   # and then he goes quiet again

    calm = FaceState(reduced_motion=True)
    calm.strike()
    assert calm.strike_t < 0                 # reduced motion: no bolt, only an eye flare
    assert calm.flare_t == calm.t

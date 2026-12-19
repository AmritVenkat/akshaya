import asyncio
import json
import os
import time

import pytest

from akshaya import config
from akshaya.keys import KeyStore
from akshaya.voice import cleanup
from tests.fakes import DictBackend, FakeLocal


def test_cleanup_removes_fillers_and_repeats():
    assert cleanup("um so uh remind me to to call mom") == "So remind me to call mom."
    assert cleanup("  uh  ") == ""
    assert cleanup("what's on my calendar?") == "What's on my calendar?"


def _daemon():
    from akshaya.daemon import Daemon

    config.ensure_home()
    return Daemon(config.load(), clients={"ollama": FakeLocal()},
                  keys=KeyStore(config.db_path(), DictBackend()))


def test_timer_focus_mutes_and_logs_session():
    d = _daemon()

    async def go():
        d.cfg.ntfy_topic = "t"
        st = d.start_timer(0.02, "essay", focus=True)  # 1.2 s
        assert st["label"] == "essay" and d.focus_on
        await d._notify("hello")  # muted during focus
        await asyncio.sleep(1.5)
        assert d.timer is None and not d.focus_on
        with pytest.raises(ValueError):
            d.start_timer(0, "x", True)

    asyncio.run(go())
    assert d.focus_today_minutes() > 0
    ev = [e["summary"] for e in d.log.query(limit=20)]
    assert any("muted during focus" in s for s in ev)
    assert any("focus done: essay" in s for s in ev)
    d.log.close()


def test_capture_task_and_note():
    d = _daemon()
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(d._m_capture({"text": "task: buy milk"}, send, None))
    asyncio.run(d._m_capture({"text": "idea: robot that waters plants"}, send, None))
    assert "card #" in out[0]["message"] and "note" in out[1]["message"]
    assert d.approvals.list()[0]["title"] == "buy milk"
    asyncio.run(d._m_robot_state({}, send, None))
    assert out[-1]["pending"] == 1 and out[-1]["focus"] is False
    d.log.close()


def test_robot_moods_render_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QGuiApplication, QImage, QPainter

    from akshaya.robot.face import MOODS, FaceState

    app = QGuiApplication.instance() or QGuiApplication([])
    for mood in MOODS:
        f = FaceState(reduced_motion=(mood == "happy"))
        f.set_mood(mood)
        for _ in range(30):
            f.step(1 / 30)
        img = QImage(130, 165, QImage.Format_ARGB32)
        p = QPainter(img)
        f.paint(p, 130, 165)
        p.end()
    # springs settle: an idle robot stops asking for 30 fps
    f = FaceState()
    f.blink_at = f.glance_at = f.spark_at = 1e9
    for _ in range(200):
        moving = f.step(1 / 30)
    assert moving is False


def test_doctor_never_raises_and_reports_daemon_down():
    from akshaya import doctor

    config.ensure_home()
    rows = doctor.checks()
    areas = {r[1]: r for r in rows}
    assert areas["daemon"][0] == doctor.BAD and "akshaya daemon start" in areas["daemon"][3]
    assert "config" in areas and "storage" in areas


def test_access_lists_labels_never_secrets(monkeypatch):
    from akshaya.connectors import google as gg

    monkeypatch.setattr(gg, "is_connected", lambda: False)   # no real keyring in tests
    d = _daemon()
    d.keys.add("groq", "main", "gsk_" + "x" * 40)
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(d._m_access({}, send, None))
    a = out[0]["access"]
    assert a["models"]["groq"] == [{"label": "main", "available": True}]
    assert "gsk_" not in json.dumps(out)
    assert a["google"]["scopes"] and a["privacy"] is False

"""The floating robot window: always on top, draggable, click for the menu.

It is only a UI: every action goes to the daemon, so closing the robot cancels nothing.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QCursor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout,
                               QInputDialog, QLabel, QLineEdit, QMenu, QSpinBox,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from buddy import client, config
from buddy.robot.face import FaceState, reduced_motion_enabled

W, H = 130, 165
TRANSIENT = {"thinking": 60.0, "working": 30.0, "happy": 2.5, "worried": 4.0}


# ---- daemon link (asyncio in a worker thread) ---------------------------------

class DaemonLink(QThread):
    event = Signal(dict)
    state = Signal(dict)
    online = Signal(bool)
    deliver = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.loop: asyncio.AbstractEventLoop | None = None

    def run(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        # asyncio keeps only weak refs to tasks: hold them or they get garbage-collected
        self._tasks = {self.loop.create_task(self._watch()), self.loop.create_task(self._poll())}
        self.loop.run_forever()

    async def _watch(self) -> None:
        while True:
            try:
                async for m in client.stream("watch", {"backlog": 0}):
                    if m.get("type") == "event":
                        self.event.emit(m["event"])
            except Exception:
                pass
            await asyncio.sleep(3)

    async def _poll(self) -> None:
        was = None
        while True:
            try:
                st = await client.call("robot_state")
                ok = st.get("type") == "robot"
                if ok:
                    self.state.emit(st)
            except Exception:
                ok = False
            if ok != was:
                self.online.emit(ok)
                was = ok
            await asyncio.sleep(3 if ok else 6)

    def call(self, method: str, params: dict | None = None, cb=None) -> None:
        async def go():
            try:
                res = await client.call(method, params or {})
            except Exception as e:
                res = {"type": "error", "message": str(e)}
            if cb:
                self.deliver.emit(cb, res)

        if self.loop:
            asyncio.run_coroutine_threadsafe(go(), self.loop)

    def chat(self, text: str, on_chunk, on_done) -> None:
        async def go():
            buf = []
            try:
                async for m in client.stream("chat", {"messages": [{"role": "user", "content": text}],
                                                      "trigger": "voice"}):
                    if m["type"] == "chunk":
                        buf.append(m["text"])
                        self.deliver.emit(on_chunk, "".join(buf))
                    elif m["type"] in ("done", "error"):
                        self.deliver.emit(on_done, m)
                        return
            except Exception as e:
                self.deliver.emit(on_done, {"type": "error", "message": str(e)})

        if self.loop:
            asyncio.run_coroutine_threadsafe(go(), self.loop)


# ---- speech bubble ------------------------------------------------------------

class Bubble(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setStyleSheet("color:#E2E8F0; font: 10pt 'Segoe UI';")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 16)
        lay.addWidget(self.label)
        self.setFixedWidth(280)
        self._hide = QTimer(self, singleShot=True, timeout=self.hide)

    def say(self, text: str, anchor: QPoint, seconds: float | None = None) -> None:
        self.label.setText(text[:900])
        self.adjustSize()
        x = max(0, anchor.x() - self.width() + 40)
        y = max(0, anchor.y() - self.height() + 6)
        self.move(x, y)
        self.show()
        self._hide.start(int(1000 * (seconds or min(20, 4 + len(text) / 18))))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -9)
        p.setPen(QColor(51, 65, 85))
        p.setBrush(QColor(15, 23, 42, 240))
        p.drawRoundedRect(r, 14, 14)
        p.drawPolygon([QPoint(int(r.right()) - 46, int(r.bottom())),
                       QPoint(int(r.right()) - 30, int(r.bottom())),
                       QPoint(int(r.right()) - 34, int(r.bottom()) + 8)])

    def mousePressEvent(self, e):
        self.hide()


# ---- timer dialog ---------------------------------------------------------------

class TimerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Buddy · Timer / Focus")
        self.minutes = QSpinBox(minimum=1, maximum=600, value=25, suffix=" min")
        self.what = QLineEdit(placeholderText="What are you working on?")
        self.focus = QCheckBox("Focus mode (mute Buddy's notifications)", checked=True)
        form = QFormLayout(self)
        form.addRow("Duration", self.minutes)
        form.addRow("Working on", self.what)
        form.addRow(self.focus)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


# ---- helpers ----------------------------------------------------------------------

def open_terminal(args: str) -> None:
    """Open a new terminal running `buddy <args>`."""
    shim = config.home() / "bin" / "buddy.cmd"
    exe = str(shim) if shim.exists() else f'"{sys.executable}" -m buddy'
    cmd = f"& '{exe}' {args}" if shim.exists() else f"{exe} {args}"
    if shutil.which("wt"):
        subprocess.Popen(["wt", "-w", "0", "nt", "--title", f"Buddy {args}", "powershell",
                          "-NoExit", "-Command", cmd])
    else:
        subprocess.Popen(["powershell", "-NoExit", "-Command", cmd],
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def _pos_file():
    return config.home() / "robot.json"


# ---- the robot ----------------------------------------------------------------------

class Robot(QWidget):
    def __init__(self, with_voice: bool = True):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(W, H)
        self.setToolTip("Buddy · click for menu, drag to move")
        self.face = FaceState(reduced_motion=reduced_motion_enabled())
        self.bubble = Bubble()
        self.state: dict = {}
        self.online = False
        self.voice_state = "idle"
        self.transient: tuple[str, float] | None = None
        self._drag: QPoint | None = None
        self._moved = False
        self._last = time.perf_counter()

        self.link = DaemonLink()
        self.link.event.connect(self.on_event)
        self.link.state.connect(self.on_state)
        self.link.online.connect(self.on_online)
        # bound method on a GUI-thread QObject: callbacks that touch widgets run on that thread
        self.link.deliver.connect(self._deliver, Qt.QueuedConnection)
        self.link.start()

        self.tick = QTimer(self, timeout=self.on_tick)
        self.tick.start(33)
        self.tray = self._make_tray()
        self._restore_pos()

        self.voice = None
        if with_voice:
            self._start_voice()

    def _deliver(self, cb, res) -> None:
        cb(res)

    def shutdown(self) -> None:
        """Stop the voice hooks and the asyncio thread before Qt tears down."""
        if self.voice:
            try:
                self.voice.stop()
            except Exception:
                pass
        if self.link.loop:
            self.link.loop.call_soon_threadsafe(self.link.loop.stop)
        self.link.wait(2000)

    # ---- placement -----------------------------------------------------------

    def _restore_pos(self) -> None:
        geo = QApplication.primaryScreen().availableGeometry()
        x, y = geo.right() - W - 24, geo.bottom() - H - 24
        try:
            d = json.loads(_pos_file().read_text(encoding="utf-8"))
            if any(s.availableGeometry().contains(QPoint(d["x"] + 10, d["y"] + 10))
                   for s in QApplication.screens()):
                x, y = d["x"], d["y"]
        except (OSError, ValueError, KeyError):
            pass
        self.move(x, y)

    def _save_pos(self) -> None:
        try:
            _pos_file().write_text(json.dumps({"x": self.x(), "y": self.y()}), encoding="utf-8")
        except OSError:
            pass

    # ---- mood ----------------------------------------------------------------

    def mood(self) -> str:
        now = time.time()
        if self.voice_state == "listening":
            return "listening"
        if self.voice_state in ("transcribing", "loading"):
            return "thinking"
        if self.transient and now < self.transient[1]:
            return self.transient[0]
        if not self.online:
            return "asleep"
        if self.state.get("night") or self.state.get("focus"):
            return "asleep"
        if self.state.get("worried"):
            return "worried"
        if self.state.get("pending"):
            return "needs_you"
        return "idle"

    def flash(self, mood: str, seconds: float | None = None) -> None:
        self.transient = (mood, time.time() + (seconds or TRANSIENT.get(mood, 3)))

    def on_event(self, ev: dict) -> None:
        t, d = ev.get("type"), ev.get("data") or {}
        if t in ("user_input", "plan"):
            self.flash("thinking")
        elif t == "tool_call":
            self.flash("working")
        elif t in ("model_call", "tool_result") and self.transient and \
                self.transient[0] in ("thinking", "working"):
            self.transient = None
        if t == "approval_requested":
            self.state["pending"] = self.state.get("pending", 0) + 1
        if t == "error" or ev.get("ok") is False and t != "tool_result":
            self.flash("worried")
        if t == "approval_answer" or (t == "file_write" and ev.get("trigger") != "system"):
            self.flash("happy")
        if t == "system" and "timer_done" in d:
            if d["timer_done"]:
                self.flash("happy", 4)
                self.say(f"⏰ Time's up: {d.get('label', 'timer')}. Nice work!", 10)
                self.tray.showMessage("Buddy timer", f"Time's up: {d.get('label', '')}",
                                      QSystemTrayIcon.Information, 8000)
            self.state["timer"] = None

    def on_state(self, st: dict) -> None:
        self.state = st

    def on_online(self, ok: bool) -> None:
        self.online = ok
        self.face.offline = not ok
        self.setToolTip("Buddy · click for menu" if ok else
                        "Buddy's daemon isn't running · click → Start daemon")

    def on_tick(self) -> None:
        now = time.perf_counter()
        dt, self._last = now - self._last, now
        timer = self.state.get("timer")
        if timer:
            rem = max(0, timer["ends"] - time.time())
            self.face.timer_text = f"{int(rem // 60):02d}:{int(rem % 60):02d}"
        else:
            self.face.timer_text = ""
        self.face.badge = int(self.state.get("pending") or 0)
        self.face.privacy = bool(self.state.get("privacy"))
        self.face.set_mood(self.mood())
        moving = self.face.step(dt)
        self.update()
        # 30 fps while moving, 12 fps at rest (breathing), 6 fps asleep
        want = 33 if moving else (160 if self.face.mood == "asleep" else 80)
        if self.tick.interval() != want:
            self.tick.setInterval(want)

    def paintEvent(self, e):
        p = QPainter(self)
        self.face.paint(p, W, H)

    def say(self, text: str, seconds: float | None = None) -> None:
        self.bubble.say(text, self.mapToGlobal(QPoint(W // 2, 8)), seconds)

    # ---- mouse ---------------------------------------------------------------

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved = False
        elif e.button() == Qt.RightButton:
            self.menu().popup(QCursor.pos())

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            pos = e.globalPosition().toPoint() - self._drag
            if (pos - self.pos()).manhattanLength() > 3:
                self._moved = True
            self.move(pos)
            if self.bubble.isVisible():
                self.bubble.hide()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            if self._moved:
                self._save_pos()
            else:
                self.menu().popup(QCursor.pos())
            self._drag = None

    # ---- menu ----------------------------------------------------------------

    def menu(self) -> QMenu:
        m = QMenu(self)
        m.setStyleSheet("QMenu{background:#0F172A;color:#E2E8F0;border:1px solid #334155;"
                        "padding:4px;font:10pt 'Segoe UI'} QMenu::item{padding:6px 18px;"
                        "border-radius:6px} QMenu::item:selected{background:#1E293B}"
                        "QMenu::separator{height:1px;background:#334155;margin:4px 8px}")
        if not self.online:
            m.addAction("▶  Start Buddy's daemon", self.start_daemon)
            m.addSeparator()
        m.addAction("💬  Chat", lambda: open_terminal("chat"))
        hk = config.load().ask_hotkey
        m.addAction(f"🎙  Voice (hold {hk})", lambda: self.say(
            f"Hold {hk} and speak, release to send. {config.load().dictate_hotkey} types what "
            "you say into any app.", 8) if self.voice else self.say(
            "Voice is off. Install it: pip install -e \".[voice]\"", 8))
        timer = self.state.get("timer")
        if timer:
            m.addAction(f"⏹  Stop timer ({timer['label']})",
                        lambda: self.link.call("timer", {"action": "stop"}))
        else:
            m.addAction("⏱  Timer / Focus…", self.timer_dialog)
        pending = self.state.get("pending") or 0
        m.addAction(f"📬  Inbox ({pending})" if pending else "📬  Inbox", lambda: open_terminal("inbox"))
        m.addAction("☀️  Brief", lambda: open_terminal("brief"))
        m.addAction("✏️  Quick capture…", self.capture)
        m.addSeparator()
        priv = bool(self.state.get("privacy"))
        m.addAction("🔓  Privacy mode off" if priv else "🔒  Privacy mode on",
                    lambda: self.link.call("privacy", {"on": not priv}))
        m.addAction("📜  Live log", lambda: open_terminal("watch"))
        m.addAction("🙈  Hide for 1 hour", self.snooze)
        m.addAction("✖  Quit robot", QApplication.quit)
        return m

    def timer_dialog(self) -> None:
        d = TimerDialog(self)
        if d.exec():
            self.link.call("timer", {"action": "start", "minutes": d.minutes.value(),
                                     "label": d.what.text(), "focus": d.focus.isChecked(),
                                     "by": "robot"},
                           lambda r: self.say(f"⏱ {d.minutes.value()} min: "
                                              f"{d.what.text() or 'focus'}. You've got this.", 4)
                           if r.get("type") == "timer" else self.say(r.get("message", "error")))

    def capture(self) -> None:
        text, ok = QInputDialog.getText(self, "Buddy · Quick capture",
                                        "One line. Start with 'task:' to make a task card.")
        if ok and text.strip():
            self.link.call("capture", {"text": text},
                           lambda r: self.say(r.get("message", "Saved."), 4))

    def snooze(self) -> None:
        self.hide()
        self.bubble.hide()
        QTimer.singleShot(3600 * 1000, self.show)

    def start_daemon(self) -> None:
        exe = config.home() / "bin" / "buddy.cmd"
        args = [str(exe), "daemon", "start"] if exe.exists() else \
            [sys.executable, "-m", "buddy", "daemon", "start"]
        subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.say("Starting Buddy…", 3)

    # ---- tray ----------------------------------------------------------------

    def _make_tray(self) -> QSystemTrayIcon:
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        FaceState().paint(p, 64, 64)
        p.end()
        tray = QSystemTrayIcon(QIcon(pm), self)
        tray.setToolTip("Buddy")
        tray.activated.connect(lambda r: (self.show(), self.raise_()))
        menu = QMenu()
        menu.addAction("Show robot", lambda: (self.show(), self.raise_()))
        menu.addAction("Quit robot", QApplication.quit)
        tray.setContextMenu(menu)
        tray.show()
        self._tray_menu = menu
        return tray

    # ---- voice -----------------------------------------------------------------

    def _start_voice(self) -> None:
        try:
            from buddy.voice import Voice
        except ImportError:
            return
        cfg = config.load()
        relay = _Relay()
        relay.state.connect(self._voice_state)
        relay.ask.connect(self._voice_ask)
        self._relay = relay
        try:
            self.voice = Voice(cfg.whisper_model, cfg.whisper_device, cfg.ask_hotkey,
                               cfg.dictate_hotkey, relay.state.emit, relay.ask.emit)
            self.voice.start()
        except Exception as e:
            self.voice = None
            self.say(f"Voice couldn't start: {e}", 8)

    def _voice_state(self, s: str) -> None:
        if s.startswith("error:"):
            self.voice_state = "idle"
            self.flash("worried")
            self.say("🎙 " + s[6:], 8)
            return
        if s == "loading":
            self.say("🎙 Loading the speech model (first time downloads ~150 MB)…", 6)
        self.voice_state = s

    def _voice_ask(self, text: str) -> None:
        self.say(f"🎙 “{text}”", 4)
        self.flash("thinking")

        def chunk(t):
            self.say(t, 30)

        def done(m):
            if m.get("type") == "error":
                self.say("✖ " + m.get("message", "error"), 8)
                self.flash("worried")
            else:
                self.say(m.get("text", ""), None)
                self.flash("happy")

        self.link.chat(text, chunk, done)


class _Relay(QObject):
    """Moves voice-thread callbacks onto the Qt thread."""
    state = Signal(str)
    ask = Signal(str)


def main(with_voice: bool = True) -> int:
    if os.name == "nt":
        try:  # crisp on high-DPI screens and its own taskbar identity
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("buddy.robot")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Segoe UI", 9))
    r = Robot(with_voice=with_voice)
    app.aboutToQuit.connect(r.shutdown)
    r.show()
    r.say("Hi! I'm Buddy. Click me for the menu, drag me anywhere.", 6)
    return app.exec()

"""The floating robot window: always on top, draggable, click for the menu.

It is only a UI: every action goes to the daemon, so closing the robot cancels nothing.
"""

from __future__ import annotations

import asyncio
import collections
import json
import os
import subprocess
import sys
import random
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QInputDialog, QLabel, QMenu, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from akshaya.naming import bot_name
from akshaya import client, config
from akshaya.robot.chip import MenuItem, StatusChip, humanize
from akshaya.robot.radial import RadialMenu
from akshaya.robot.face import FaceState, draw_web, reduced_motion_enabled, web_splat

W, H = 140, 140
TRANSIENT = {"happy": 2.5, "worried": 4.0}
STREAMING = {"chunk", "event", "heartbeat"}  # messages that are followed by more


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
                async for m in client.stream("watch", {"backlog": 40}):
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

    def _spawn(self, coro) -> None:
        """Run coro on the link's loop and keep a strong ref until it ends.

        asyncio holds tasks only weakly: a request waiting on its socket was being
        garbage-collected mid-read (any big allocation, such as importing the Google
        libraries, could trigger it), so its reply never arrived.
        """
        if not self.loop:
            coro.close()
            return

        def start():
            task = self.loop.create_task(coro)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        self.loop.call_soon_threadsafe(start)

    def call(self, method: str, params: dict | None = None, cb=None) -> None:
        async def go():
            try:
                res = await client.call(method, params or {})
            except Exception as e:
                res = {"type": "error", "message": str(e)}
            if cb:
                self.deliver.emit(cb, res)

        self._spawn(go())

    def request(self, method: str, params: dict, on_msg) -> None:
        """Every message of a (possibly streaming) daemon call, delivered on the GUI thread."""
        async def go():
            gen = client.stream(method, params)
            try:
                async for m in gen:
                    self.deliver.emit(on_msg, m)
                    if m.get("type") not in STREAMING:
                        break
            except Exception as e:
                self.deliver.emit(on_msg, {"type": "error", "message": str(e)})
            finally:
                await gen.aclose()

        self._spawn(go())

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

        self._spawn(go())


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
        self.label.setStyleSheet("color:#E6EAF7; font: 10pt 'Segoe UI Variable Text';")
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
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.setBrush(QColor(20, 25, 45, 245))
        p.drawRoundedRect(r, 16, 16)
        p.setPen(Qt.NoPen)
        p.drawPolygon([QPoint(int(r.right()) - 46, int(r.bottom()) - 1),
                       QPoint(int(r.right()) - 30, int(r.bottom()) - 1),
                       QPoint(int(r.right()) - 36, int(r.bottom()) + 7)])

    def mousePressEvent(self, e):
        self.hide()


# ---- a web shot across the screen -------------------------------------------------

class StrikeOverlay(QWidget):
    """A click-through, full-screen layer: when a task finishes Akshaya shoots a line of web
    from its raised leg up to the top of the screen, where it sticks with a splat, then the
    line slackens and fades. Lives ~0.9 s. No flashing at all."""

    LIFE = 0.9

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._timer = QTimer(self, interval=16, timeout=self._tick)
        self.start = 0.0
        self.target = QPoint()
        self.seed = 0

    def fire(self, target: QPoint) -> None:
        scr = QApplication.screenAt(target) or QApplication.primaryScreen()
        g = scr.geometry()
        self.setGeometry(g)
        self.target = target - g.topLeft()
        self.seed = random.randint(0, 1 << 30)
        self.start = time.perf_counter()
        self.show()
        self._timer.start()

    def _tick(self) -> None:
        if time.perf_counter() - self.start > self.LIFE:
            self._timer.stop()
            self.hide()
            return
        self.update()

    def paintEvent(self, e):
        since = time.perf_counter() - self.start
        rnd = random.Random(self.seed)
        start = QPointF(self.target)
        # aim up and toward the middle of the screen (the robot usually sits in a corner)
        toward = -1 if start.x() > self.width() / 2 else 1
        end = QPointF(start.x() + toward * rnd.uniform(0.12, 0.3) * self.width(),
                      rnd.uniform(0.04, 0.12) * self.height())
        grow = min(1.0, since / 0.16)            # the shot flies out fast (ease-out)
        grow = 1 - (1 - grow) ** 3
        fade = 1.0 if since < 0.55 else max(0.0, 1 - (since - 0.55) / (self.LIFE - 0.55))
        slack = 0.0 if since < 0.4 else min(1.0, (since - 0.4) / 0.4)
        tip = QPointF(start.x() + (end.x() - start.x()) * grow, start.y() + (end.y() - start.y()) * grow)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        draw_web(p, start, tip, fade, sag=40 * slack, width=2.4)
        if grow >= 1.0:
            web_splat(p, end, 26 + 6 * min(1.0, (since - 0.16) / 0.1), fade, self.seed)


# ---- helpers ----------------------------------------------------------------------

def _pos_file():
    return config.home() / "robot.json"


# ---- the robot ----------------------------------------------------------------------

class Robot(QWidget):
    def __init__(self, with_voice: bool = True):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(W, H)
        self.setToolTip(f"{bot_name()} · click for menu, drag to move")
        reduced = reduced_motion_enabled()
        self.face = FaceState(reduced_motion=reduced)
        self.bubble = Bubble()
        self.chip = StatusChip()
        self.chip.reduced = reduced
        self.chip.clicked.connect(lambda: self.open_panel("activity"))
        self.chip.finished.connect(self._strike)
        self.overlay: StrikeOverlay | None = None
        self.lightning = config.load().robot_lightning
        self.events: collections.deque = collections.deque(maxlen=300)
        self.panel = None
        self._seen: set = set()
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

    # ---- app window -------------------------------------------------------------

    def open_panel(self, tab: str = "activity") -> None:
        if self.panel is None:
            try:
                from akshaya.robot.panel import Panel
            except ImportError as e:
                self.say(f"The app window needs Qt WebEngine: {e}", 8)
                return
            self.panel = Panel(self.link, lambda: list(self.events), self.tray.icon())
            QTimer.singleShot(400, lambda: self.panel.push_state(self._panel_state()))
            QTimer.singleShot(300, lambda: self.panel.show_tab(tab))
        else:
            self.panel.push_state(self._panel_state())
        self.panel.show_tab(tab)

    def _panel_state(self) -> dict:
        return {**self.state, "offline": not self.online}

    def _strike(self) -> None:
        """A run of work ended: Akshaya shoots web (and across the screen, if allowed)."""
        self.face.strike()
        if self.face.reduced_motion or not self.lightning or not self.isVisible():
            return
        if self.overlay is None:
            self.overlay = StrikeOverlay()
        # start at the raised front leg: face coordinates are 120x128, scaled and centred
        s = min(W / 120.0, H / 128.0)
        head = self.face._hammer_head(60.0, 64.0)
        x = (W - 120 * s) / 2 + head.x() * s
        y = (H - 128 * s) / 2 + (head.y() - 30) * s   # where the leg is once raised
        self.overlay.fire(self.mapToGlobal(QPoint(int(x), int(y))))

    def enterEvent(self, e):
        self.face.hover = True
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.face.hover = False
        super().leaveEvent(e)

    def moveEvent(self, e):
        self.chip.place(self.frameGeometry())
        super().moveEvent(e)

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
        if self.chip.isVisible() and self.chip.state == "busy":
            return "working" if self._last_type in ("tool_call", "tool_result", "file_read",
                                                    "file_write") else "thinking"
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

    _last_type = ""

    def on_event(self, ev: dict) -> None:
        key = (ev.get("ts"), ev.get("type"), ev.get("summary"))
        if key in self._seen:      # the watch backlog repeats after a reconnect
            return
        self._seen.add(key)
        if len(self._seen) > 2000:
            self._seen.clear()
        ev["human"] = humanize(ev)
        self.events.append(ev)
        if self.panel is not None:
            self.panel.push_event(ev)
        t, d = ev.get("type"), ev.get("data") or {}
        fresh = ev.get("ts", "") >= time.strftime("%Y-%m-%dT%H:%M:%S",
                                                   time.localtime(time.time() - 10))
        if not fresh:              # backlog: show in the window, don't animate the robot
            return
        self.chip.place(self.frameGeometry())
        self.chip.on_event(ev)
        self._last_type = t
        if t == "approval_requested" or (t == "approval_answer"
                                          and (ev.get("summary") or "").startswith("NO")):
            self.face.shield()   # guarding: asked before acting, or a No was kept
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
                self.tray.showMessage(f"{bot_name()} timer", f"Time's up: {d.get('label', '')}",
                                      QSystemTrayIcon.Information, 8000)
            self.state["timer"] = None

    def on_state(self, st: dict) -> None:
        self.state = st
        if self.panel is not None and self.panel.isVisible():
            self.panel.push_state(self._panel_state())

    def on_online(self, ok: bool) -> None:
        self.online = ok
        self.face.offline = not ok
        if self.panel is not None:
            self.panel.push_state(self._panel_state())
        self.setToolTip(f"{bot_name()} · click for menu" if ok else
                        f"{bot_name()} isn't running · click → Start {bot_name()}")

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
            self.show_menu()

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
                self.show_menu()
            self._drag = None

    # ---- menu ----------------------------------------------------------------

    def show_menu(self) -> None:
        pending = int(self.state.get("pending") or 0)
        timer = self.state.get("timer")
        priv = bool(self.state.get("privacy"))
        cfg = config.load()
        if not self.online:
            status = "Daemon not running"
        elif self.chip.isVisible() and self.chip.state == "busy":
            status = self.chip.text
        elif timer:
            status = f"Focus: {timer['label']} · {self.face.timer_text} left"
        elif pending:
            status = f"{pending} waiting for your yes or no"
        else:
            status = "Ready" + (" · local only" if priv else "")
        main = [
            MenuItem("\uE945", f"Open {bot_name()}", lambda: self.open_panel("core")),
            MenuItem("\uE8BD", "Chat", lambda: self.open_panel("chat")),
            MenuItem("\uE715", "Inbox", lambda: self.open_panel("inbox"),
                     hint=str(pending) if pending else ""),
            MenuItem("\uE787", "Forecast", lambda: self.open_panel("today")),
            MenuItem("\uE77B", "Profile", lambda: self.open_panel("profile")),
            MenuItem("\uE8B7", "Vault", lambda: self.open_panel("vault")),
            MenuItem("\uE81C", "Activity", lambda: self.open_panel("activity")),
            MenuItem("\uE8D7", "Access", lambda: self.open_panel("access")),
            MenuItem("\uED1A", "Hide for an hour", self.snooze),
            MenuItem("\uE7E8", "Quit robot", QApplication.quit),
        ]
        quick = ([MenuItem("\uE768", f"Start {bot_name()}", self.start_daemon, accent=True)]
                 if not self.online else [])
        quick += [
            (MenuItem("\uE71A", "Stop focus", lambda: self.link.call("timer", {"action": "stop"}),
                      hint=self.face.timer_text) if timer else
             MenuItem("\uE916", "Focus 25 min", lambda: self._focus(25), hint="mutes alerts")),
            MenuItem("\uE720", f"Talk to {bot_name()}", self._voice_help,
                     hint="hold " + cfg.ask_hotkey.replace("ctrl", "Ctrl").replace("alt", "Alt")
                     .replace("space", "Space")),
            MenuItem("\uE70F", "Quick note", self.capture),
            MenuItem("\uE785" if priv else "\uE72E",
                     "Use cloud again" if priv else "Local only",
                     lambda: self.link.call("privacy", {"on": not priv}),
                     hint="AI stays on this laptop" if not priv else "", accent=priv),
        ]
        self._menu = RadialMenu(status, main, quick, self.face.reduced_motion)
        self._menu.popup_at(self.frameGeometry().center())

    def _focus(self, minutes: int) -> None:
        self.link.call("timer", {"action": "start", "minutes": minutes, "label": "Focus",
                                 "focus": True, "by": "robot"},
                       lambda r: self.say(f"Focus for {minutes} min. Alerts are muted.", 4)
                       if r.get("type") == "timer" else self.say(r.get("message", "error")))

    def _voice_help(self) -> None:
        cfg = config.load()
        if self.voice:
            self.say(f"Hold {cfg.ask_hotkey} and talk, let go to send. Hold "
                     f"{cfg.dictate_hotkey} to type what you say into any app.", 8)
        else:
            self.say('Voice is off. Install it: pip install -e ".[voice]"', 8)

    def capture(self) -> None:
        text, ok = QInputDialog.getText(self, f"{bot_name()} · Quick capture",
                                        "One line. Start with 'task:' to make a task card.")
        if ok and text.strip():
            self.link.call("capture", {"text": text},
                           lambda r: self.say(r.get("message", "Saved."), 4))

    def snooze(self) -> None:
        self.hide()
        self.bubble.hide()
        self.chip.hide()
        QTimer.singleShot(3600 * 1000, self.show)

    def start_daemon(self) -> None:
        exe = config.home() / "bin" / "akshaya.cmd"
        args = [str(exe), "daemon", "start"] if exe.exists() else \
            [sys.executable, "-m", "akshaya", "daemon", "start"]
        subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.say(f"Starting {bot_name()}…", 3)

    # ---- tray ----------------------------------------------------------------

    def _make_tray(self) -> QSystemTrayIcon:
        pm = QPixmap(64, 64)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        FaceState().paint(p, 64, 64)
        p.end()
        tray = QSystemTrayIcon(QIcon(pm), self)
        tray.setToolTip(f"{bot_name()}")
        tray.activated.connect(lambda r: (self.show(), self.raise_()))
        menu = QMenu()
        menu.addAction("Show robot", lambda: (self.show(), self.raise_()))
        menu.addAction(f"Open {bot_name()}", lambda: self.open_panel("activity"))
        menu.addAction("Quit robot", QApplication.quit)
        tray.setContextMenu(menu)
        tray.show()
        self._tray_menu = menu
        return tray

    # ---- voice -----------------------------------------------------------------

    def _start_voice(self) -> None:
        try:
            from akshaya.voice import Voice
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

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("akshaya.robot")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Segoe UI Variable Text", 9))
    app.setStyleSheet("QInputDialog, QMessageBox{background:#12172A;color:#E6EAF7}"
                      "QLineEdit{background:#1A2139;color:#E6EAF7;border:1px solid #2C3556;"
                      "border-radius:8px;padding:6px 8px}"
                      "QPushButton{background:#222A46;color:#E6EAF7;border:0;border-radius:8px;"
                      "padding:6px 14px} QLabel{color:#E6EAF7}")
    r = Robot(with_voice=with_voice)
    app.aboutToQuit.connect(r.shutdown)
    r.show()
    r.say("🕸 Web's ready. Click me for the menu, drag me anywhere.", 5)
    QTimer.singleShot(700, r._strike)   # the opening: a web shot
    return app.exec()

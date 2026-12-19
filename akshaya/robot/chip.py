"""The live status chip beside the robot ("Searching the web · hackathon India · 6s"), the
menu item type the radial menu draws, and the plain-English names for event steps."""

from __future__ import annotations

import re
import time

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QWidget

INK = QColor(12, 18, 40, 244)
LINE = QColor(255, 255, 255, 22)
TEXT = QColor("#E6EAF7")
MUTED = QColor("#8E98B8")
# spider palette: crimson, silk, violet, gold (names kept so callers need no change)
MINT, SKY, VIOLET = QColor("#FF5A78"), QColor("#F4F6FF"), QColor("#B38CFF")
AMBER, CORAL = QColor("#FFC94D"), QColor("#FF8A7A")
ICON_FONT = "Segoe Fluent Icons"
UI_FONT = "Segoe UI Variable Text"

# ---- plain-English step names --------------------------------------------------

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
    "mail": "Reading your mail",
}


def humanize(ev: dict) -> str:
    """One short line a person understands, for an event from the daemon."""
    t, s = ev.get("type", ""), ev.get("summary", "") or ""
    if t == "user_input":
        m = re.search(r'"(.+)"', s)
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


WORK_TYPES = {"user_input", "plan", "tool_call", "tool_result", "file_read", "file_write",
              "approval_answer", "model_call"}


# ---- status chip -------------------------------------------------------------------

class StatusChip(QWidget):
    """Shows what Akshaya is doing right now, with a spinner and a seconds counter.
    Click it to open the Activity view."""

    clicked = Signal()
    finished = Signal()     # a run of work just ended (not on errors)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.PointingHandCursor)
        self.text, self.state = "", "busy"   # busy | done | error
        self.started = 0.0
        self.last_event = 0.0
        self.steps = 0
        self.last_type = ""
        self.anchor: QPoint | None = None
        self.side = "left"
        self.font_ = QFont(UI_FONT, 9)
        self.font_.setWeight(QFont.Medium)
        self.small = QFont(UI_FONT, 8)
        self.setFixedHeight(46)
        sh = QGraphicsDropShadowEffect(self, blurRadius=22, offset=QPointF(0, 6),
                                       color=QColor(0, 0, 0, 120))
        self.setGraphicsEffect(sh)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEasingCurve(QEasingCurve.OutQuint)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setEasingCurve(QEasingCurve.OutQuint)
        self._tick = QTimer(self, interval=33, timeout=self._on_tick)
        self._hide_at = 0.0
        self.reduced = False

    # ---- feed ----------------------------------------------------------

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        if t not in WORK_TYPES and t != "error":
            return
        now = time.time()
        if self.state != "busy" or not self.isVisible():
            self.started, self.steps = now, 0
        self.state = "error" if t == "error" else "busy"
        self.steps += 1
        self.last_event = now
        self.last_type = t
        self.text = humanize(ev)
        self._hide_at = 0.0
        if not self.isVisible():
            self._appear()
        self._fit()
        self.update()

    def _on_tick(self) -> None:
        now = time.time()
        quiet = now - self.last_event
        # the answer is written or a Yes was carried out: done soon; otherwise wait for quiet
        settle = 1.2 if self.last_type in ("model_call", "approval_answer") else 4.0
        if self.state == "busy" and quiet > settle:
            self.state, self.text = "done", "Done"
            self._hide_at = now + 2.5
            self._fit()
            self.finished.emit()
        if self.state == "error" and not self._hide_at:
            self._hide_at = now + 6.0
        if self._hide_at and now >= self._hide_at:
            self._disappear()
        self.update()

    # ---- placement and motion -------------------------------------------

    def place(self, robot_geo) -> None:
        """Sit beside the robot, on whichever side has room."""
        scr = QApplication.screenAt(robot_geo.center()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        self.side = "left" if robot_geo.left() - g.left() > self.width() + 12 else "right"
        y = robot_geo.top() + 30
        x = (robot_geo.left() - self.width() + 6 if self.side == "left"
             else robot_geo.right() - 6)
        self.anchor = QPoint(x, y)
        if self._slide.state() != QPropertyAnimation.Running:
            self.move(self.anchor)

    def _fit(self) -> None:
        fm = QFontMetrics(self.font_)
        w = 46 + min(fm.horizontalAdvance(self.text), 300) + 46
        if w != self.width():
            old_right = self.geometry().right()
            self.setFixedWidth(w)
            if self.side == "left" and self.anchor is not None:
                self.anchor = QPoint(old_right - w + 1, self.anchor.y())
                self.move(self.anchor)

    def _appear(self) -> None:
        self._fit()
        if self.anchor is None:
            return
        self.setWindowOpacity(0.0)
        self.show()
        self._tick.start()
        off = 0 if self.reduced else (10 if self.side == "left" else -10)
        self._slide.stop()
        self._slide.setDuration(220)
        self._slide.setStartValue(self.anchor + QPoint(off, 0))
        self._slide.setEndValue(self.anchor)
        self._fade.stop()
        self._fade.setDuration(180)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._slide.start()
        self._fade.start()

    def _disappear(self) -> None:
        self._hide_at = 0.0
        self._fade.stop()
        self._fade.setDuration(200)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._after_fade)
        self._fade.start()

    def _after_fade(self) -> None:
        self._fade.finished.disconnect(self._after_fade)
        if self.windowOpacity() < 0.05:
            self.hide()
            self._tick.stop()

    # ---- drawing ---------------------------------------------------------

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(4, 6, -4, -6)
        p.setPen(QPen(LINE, 1))
        p.setBrush(INK)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        c = QPointF(r.left() + 19, r.center().y())
        if self.state == "busy":
            # spinner: an aurora arc going round, linear
            ang = 0 if self.reduced else (time.time() * 360) % 360
            p.setPen(QPen(QColor(255, 255, 255, 30), 2.2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, 7, 7)
            pen = QPen(MINT, 2.2, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(c.x() - 7, c.y() - 7, 14, 14), int(-ang * 16), int(100 * 16))
        else:
            col = MINT if self.state == "done" else CORAL
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(col.red(), col.green(), col.blue(), 40))
            p.drawEllipse(c, 9, 9)
            f = QFont(ICON_FONT, 9)
            p.setFont(f)
            p.setPen(col)
            p.drawText(QRectF(c.x() - 9, c.y() - 9, 18, 18), Qt.AlignCenter,
                       "\uE73E" if self.state == "done" else "\uE7BA")
        p.setFont(self.font_)
        p.setPen(TEXT)
        fm = QFontMetrics(self.font_)
        text_r = QRectF(r.left() + 36, r.top(), r.width() - 36 - 44, r.height())
        p.drawText(text_r, Qt.AlignVCenter | Qt.AlignLeft,
                   fm.elidedText(self.text, Qt.ElideRight, int(text_r.width())))
        secs = int((self.last_event if self.state != "busy" else time.time()) - self.started)
        p.setFont(self.small)
        p.setPen(MUTED)
        p.drawText(QRectF(r.right() - 44, r.top(), 34, r.height()),
                   Qt.AlignVCenter | Qt.AlignRight, f"{secs}s")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()


# ---- popover menu --------------------------------------------------------------------

class MenuItem:
    def __init__(self, icon: str, label: str, action, hint: str = "", accent: bool = False):
        self.icon, self.label, self.action, self.hint, self.accent = icon, label, action, hint, accent

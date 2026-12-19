"""The live status chip beside the robot ("Searching the web · hackathon India · 6s"), the
modern popover menu, and the plain-English names for event steps both use."""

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
# storm palette: lightning cyan, volt blue, gold (names kept so callers need no change)
MINT, SKY, VIOLET = QColor("#7FE7FF"), QColor("#9DB4FF"), QColor("#B49CFF")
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
    """Shows what Buddy is doing right now, with a spinner and a seconds counter.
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


class Popover(QWidget):
    """A dark rounded menu that fades and slides in from the robot. Arrow keys, Enter and
    Esc work; clicking outside closes it."""

    ROW, PAD, SEP = 36, 8, 9

    def __init__(self, title: str, subtitle: str, sections: list[list[MenuItem]],
                 reduced: bool = False):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.title, self.subtitle = title, subtitle
        self.sections = [s for s in sections if s]
        self.items = [i for s in self.sections for i in s]
        self.hover = -1
        self.reduced = reduced
        self.f_title = QFont("Segoe UI Variable Display", 11)
        self.f_title.setWeight(QFont.DemiBold)
        self.f_sub = QFont(UI_FONT, 8)
        self.f_item = QFont(UI_FONT, 10)
        self.f_icon = QFont(ICON_FONT, 11)
        self.f_hint = QFont(UI_FONT, 8)
        self.header = 58
        h = (self.PAD * 2 + self.header + len(self.items) * self.ROW
             + (len(self.sections) - 1) * self.SEP + 24)
        self.setFixedSize(272, h)
        self._rows: list[tuple[QRectF, int]] = []
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._slide = QPropertyAnimation(self, b"pos", self)
        for a in (self._anim, self._slide):
            a.setEasingCurve(QEasingCurve.OutQuint)
            a.setDuration(160)

    def popup_near(self, robot_geo) -> None:
        scr = QApplication.screenAt(robot_geo.center()) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        x = robot_geo.center().x() - self.width() + 40
        x = max(g.left() + 8, min(x, g.right() - self.width() - 8))
        above = robot_geo.top() - self.height() + 18
        y = above if above > g.top() + 8 else robot_geo.bottom() - 18
        dy = 0 if self.reduced else (8 if y == above else -8)
        self.setWindowOpacity(0.0)
        self.move(x, y + dy)
        self.show()
        self.activateWindow()
        self.setFocus()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._slide.setStartValue(QPoint(x, y + dy))
        self._slide.setEndValue(QPoint(x, y))
        self._anim.start()
        self._slide.start()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(10, 10, -10, -14)
        # soft shadow, drawn by hand (cheaper and cleaner than an effect on a popup)
        for i in range(8):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 10))
            p.drawRoundedRect(outer.adjusted(-i, -i + 4, i, i + 4), 16 + i, 16 + i)
        p.setPen(QPen(LINE, 1))
        p.setBrush(INK)
        p.drawRoundedRect(outer, 16, 16)

        x0, y = outer.left() + self.PAD, outer.top() + self.PAD
        # header
        p.setFont(self.f_title)
        p.setPen(TEXT)
        p.drawText(QRectF(x0 + 8, y + 6, outer.width() - 32, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   self.title)
        p.setFont(self.f_sub)
        p.setPen(MUTED)
        fm = QFontMetrics(self.f_sub)
        p.drawText(QRectF(x0 + 8, y + 28, outer.width() - 32, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self.subtitle, Qt.ElideRight, int(outer.width() - 32)))
        y += self.header
        p.setPen(QPen(LINE, 1))
        p.drawLine(QPointF(outer.left() + 1, y - 6), QPointF(outer.right() - 1, y - 6))

        self._rows = []
        idx = 0
        for si, sec in enumerate(self.sections):
            if si:
                p.setPen(QPen(LINE, 1))
                p.drawLine(QPointF(x0 + 8, y + self.SEP / 2), QPointF(outer.right() - 16,
                                                                     y + self.SEP / 2))
                y += self.SEP
            for it in sec:
                row = QRectF(x0, y, outer.width() - self.PAD * 2, self.ROW - 2)
                self._rows.append((row, idx))
                if idx == self.hover:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(255, 255, 255, 16))
                    p.drawRoundedRect(row, 9, 9)
                p.setFont(self.f_icon)
                p.setPen(MINT if it.accent else QColor("#AEB7D6"))
                p.drawText(QRectF(row.left() + 6, row.top(), 26, row.height()), Qt.AlignCenter,
                           it.icon)
                p.setFont(self.f_item)
                p.setPen(TEXT)
                p.drawText(QRectF(row.left() + 38, row.top(), row.width() - 100, row.height()),
                           Qt.AlignVCenter | Qt.AlignLeft, it.label)
                if it.hint:
                    p.setFont(self.f_hint)
                    hm = QFontMetrics(self.f_hint)
                    hw = hm.horizontalAdvance(it.hint) + 14
                    hr = QRectF(row.right() - hw - 6, row.center().y() - 10, hw, 20)
                    if it.hint.isdigit():
                        p.setPen(Qt.NoPen)
                        p.setBrush(AMBER)
                        p.drawRoundedRect(hr, 10, 10)
                        p.setPen(QColor(30, 20, 5))
                    else:
                        p.setPen(MUTED)
                    p.drawText(hr, Qt.AlignCenter, it.hint)
                y += self.ROW
                idx += 1

    def _at(self, pos) -> int:
        for r, i in self._rows:
            if r.contains(QPointF(pos)):
                return i
        return -1

    def mouseMoveEvent(self, e):
        h = self._at(e.position())
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self.hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._at(e.position())
        if i >= 0:
            self._run(i)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.close()
        elif k in (Qt.Key_Down, Qt.Key_Tab):
            self.hover = (self.hover + 1) % len(self.items)
            self.update()
        elif k in (Qt.Key_Up, Qt.Key_Backtab):
            self.hover = (self.hover - 1) % len(self.items)
            self.update()
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.hover >= 0:
            self._run(self.hover)

    def _run(self, i: int) -> None:
        action = self.items[i].action
        self.close()
        QTimer.singleShot(0, action)


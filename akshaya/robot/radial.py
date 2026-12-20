"""The robot's menu: a HUD ring of buttons that fans out around Akshaya (no dropdown list).

Main actions sit on an outer arc, quick toggles on a short inner arc, both facing the
middle of the screen so they never fall off an edge. A slowly turning web and
tick marks sit behind them. Buttons fly out from Akshaya one after another (30 ms apart,
a short overshoot), the hovered one grows and its name shows in the readout above the
ring. Arrow keys / Tab move, Enter runs, Esc or a click outside closes. With Windows
animations off, it appears at once and nothing turns.
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from akshaya.naming import bot_name
from akshaya.robot.chip import ICON_FONT, MenuItem

CYAN = QColor("#FF4D6A")   # crimson (name kept)
ICE = QColor("#F4F6FF")
GOLD = QColor("#FFC94D")
INK = QColor(3, 8, 14, 235)
HUD = "Bahnschrift"

SIZE = 580
R_OUT, R_IN, BTN = 166, 100, 20


def _back(x: float) -> float:
    """Ease-out with a small overshoot (bounce ~0.15), for buttons flying out."""
    c = 1.4
    x -= 1
    return 1 + (c + 1) * x ** 3 + c * x ** 2


class RadialMenu(QWidget):
    def __init__(self, status: str, main: list[MenuItem], quick: list[MenuItem],
                 reduced: bool = False):
        super().__init__(None, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFixedSize(SIZE, SIZE)
        self.status = status
        self.items = main + quick
        self.n_main = len(main)
        self.reduced = reduced
        self.hover = -1
        self.pos_: list[QPointF] = []
        self.t0 = time.perf_counter()
        self.closing_at = 0.0
        self.f_icon = QFont(ICON_FONT, 12)
        self.f_label = QFont(HUD, 11)
        self.f_label.setWeight(QFont.DemiBold)
        self.f_label.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
        self.f_status = QFont(HUD, 9)
        self.f_status.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        self.f_badge = QFont(HUD, 8)
        self.f_badge.setWeight(QFont.Bold)
        self._tick = QTimer(self, interval=16, timeout=self.update)
        self.facing = -math.pi / 2

    # ---- placement ---------------------------------------------------------

    def popup_at(self, robot_center: QPoint) -> None:
        scr = QApplication.screenAt(robot_center) or QApplication.primaryScreen()
        g = scr.availableGeometry()
        # face the middle of the screen (robots usually live in a corner)
        dx, dy = g.center().x() - robot_center.x(), g.center().y() - robot_center.y()
        self.facing = math.atan2(dy, dx) if (dx or dy) else -math.pi / 2
        c = QPointF(SIZE / 2, SIZE / 2)
        n_in = len(self.items) - self.n_main
        self.pos_ = (self._arc(c, R_OUT, self.n_main, math.radians(max(150, (self.n_main - 1) * 17)))
                     + self._arc(c, R_IN, n_in, math.radians(max(96, (n_in - 1) * 30))))
        self.move(robot_center.x() - SIZE // 2, robot_center.y() - SIZE // 2)
        self.t0 = time.perf_counter()
        self.show()
        self.activateWindow()
        self.setFocus()
        if not self.reduced:
            self._tick.start()

    def _arc(self, c: QPointF, r: float, n: int, span: float) -> list[QPointF]:
        if n <= 0:
            return []
        if n == 1:
            angles = [self.facing]
        else:
            angles = [self.facing - span / 2 + span * i / (n - 1) for i in range(n)]
        return [QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a)) for a in angles]

    # ---- drawing -------------------------------------------------------------

    def _progress(self, i: int) -> float:
        if self.reduced:
            return 1.0
        el = time.perf_counter() - self.t0 - 0.03 * i
        return max(0.0, min(1.0, el / 0.26))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        now = time.perf_counter() - self.t0
        c = QPointF(SIZE / 2, SIZE / 2)
        fade = 1.0
        if self.closing_at:
            fade = max(0.0, 1 - (time.perf_counter() - self.closing_at) / 0.12)
        p.setOpacity(fade)
        spin = 0.0 if self.reduced else now * 14.0
        ring = 1.0 if self.reduced else min(1.0, now / 0.3)

        # soft dark disc so the ring reads on any wallpaper
        disc = QPainterPath()
        disc.addEllipse(c, R_OUT + 34, R_OUT + 34)
        disc.addEllipse(c, 64, 64)            # leave Akshaya himself uncovered
        disc.setFillRule(Qt.OddEvenFill)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, int(110 * ring)))
        p.drawPath(disc)

        # rings: arcs that draw in, tick marks, runes, all turning slowly
        p.save()
        p.translate(c)
        p.rotate(spin)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 77, 106, 70), 1))
        p.drawArc(QRectF(-R_OUT - 30, -R_OUT - 30, 2 * (R_OUT + 30), 2 * (R_OUT + 30)),
                  0, int(360 * 16 * ring))
        p.setPen(QPen(QColor(255, 77, 106, 110), 1))
        for k in range(0, 120, 2):
            a = math.radians(k * 3)
            r0, r1 = R_OUT + 30, R_OUT + (36 if k % 10 == 0 else 33)
            p.drawLine(QPointF(r0 * math.cos(a), r0 * math.sin(a)),
                       QPointF(r1 * math.cos(a), r1 * math.sin(a)))
        p.setPen(QPen(QColor(255, 201, 77, 150), 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(-R_OUT - 22, -R_OUT - 22, 2 * (R_OUT + 22), 2 * (R_OUT + 22)),
                  int(30 * 16), int(50 * 16 * ring))
        p.setPen(QPen(QColor(255, 77, 106, 190), 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(-R_OUT - 22, -R_OUT - 22, 2 * (R_OUT + 22), 2 * (R_OUT + 22)),
                  int(210 * 16), int(80 * 16 * ring))
        p.restore()

        # a web spun round Akshaya: spokes out to the buttons and a spiral between them
        p.save()
        p.translate(c)
        p.rotate(-spin * 0.4)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(244, 246, 255, int(70 * ring)), 0.8))
        n = 16
        spokes = [(math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n)) for k in range(n)]
        for x, y in spokes:
            p.drawLine(QPointF(66 * x, 66 * y), QPointF((R_OUT + 30) * x * ring, (R_OUT + 30) * y * ring))
        for k, r in enumerate((78, 96, 118, 140, 164, 188)):
            r *= ring
            poly = [QPointF(r * x * (0.95 if j % 2 else 1), r * y * (0.95 if j % 2 else 1))
                    for j, (x, y) in enumerate(spokes)]
            p.drawPolyline(QPolygonF(poly + poly[:1]))
        p.restore()

        # links from Akshaya to each button
        for i, pt in enumerate(self.pos_):
            t = _back(self._progress(i))
            q = QPointF(c.x() + (pt.x() - c.x()) * t, c.y() + (pt.y() - c.y()) * t)
            col = QColor(255, 77, 106, 90 if i == self.hover else 28)
            p.setPen(QPen(col, 1, Qt.DashLine if i != self.hover else Qt.SolidLine))
            d = math.hypot(q.x() - c.x(), q.y() - c.y()) or 1
            p.drawLine(QPointF(c.x() + (q.x() - c.x()) / d * 62, c.y() + (q.y() - c.y()) / d * 62),
                       QPointF(c.x() + (q.x() - c.x()) / d * (d - BTN), c.y() + (q.y() - c.y()) / d * (d - BTN)))

        # buttons
        for i, (it, pt) in enumerate(zip(self.items, self.pos_)):
            pr = self._progress(i)
            if pr <= 0:
                continue
            t = _back(pr)
            q = QPointF(c.x() + (pt.x() - c.x()) * t, c.y() + (pt.y() - c.y()) * t)
            hov = i == self.hover
            r = BTN * (1.14 if hov else 1.0) * (0.6 + 0.4 * min(1.0, pr * 1.4))
            accent = GOLD if it.accent else CYAN
            p.setOpacity(fade * min(1.0, pr * 2))
            if hov:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 55))
                p.drawEllipse(q, r + 7, r + 7)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 60) if hov else INK)
            p.setPen(QPen(accent if hov else QColor(accent.red(), accent.green(), accent.blue(), 120),
                          1.6 if hov else 1.1))
            p.drawEllipse(q, r, r)
            p.setFont(self.f_icon)
            p.setPen(ICE if hov else accent)
            p.drawText(QRectF(q.x() - r, q.y() - r, 2 * r, 2 * r), Qt.AlignCenter, it.icon)
            if it.hint and it.hint.isdigit():
                b = QPointF(q.x() + r * 0.72, q.y() - r * 0.72)
                p.setPen(QPen(QColor(3, 8, 14), 1.5))
                p.setBrush(GOLD)
                p.drawEllipse(b, 8, 8)
                p.setFont(self.f_badge)
                p.setPen(QColor(40, 26, 0))
                p.drawText(QRectF(b.x() - 8, b.y() - 8, 16, 16), Qt.AlignCenter, it.hint[:2])
        p.setOpacity(fade)

        # readout: the hovered button's name (and hint), or Akshaya's status
        if self.hover >= 0:
            it = self.items[self.hover]
            text = it.label.upper()
            sub = it.hint if it.hint and not it.hint.isdigit() else ""
            colr = GOLD if it.accent else ICE
        else:
            text, sub, colr = bot_name().upper(), self.status, ICE
        a = self.facing
        anchor = QPointF(c.x() + (R_OUT + 72) * math.cos(a), c.y() + (R_OUT + 72) * math.sin(a))
        anchor.setX(max(110, min(SIZE - 110, anchor.x())))
        anchor.setY(max(30, min(SIZE - 40, anchor.y())))
        fm = QFontMetrics(self.f_label)
        w = max(fm.horizontalAdvance(text), QFontMetrics(self.f_status).horizontalAdvance(sub)) + 28
        w = min(w, 220)
        box = QRectF(anchor.x() - w / 2, anchor.y() - 20, w, 40 if sub else 26)
        path = QPainterPath()
        path.addRoundedRect(box, 4, 4)
        p.setPen(QPen(QColor(255, 77, 106, 120), 1))
        p.setBrush(INK)
        p.drawPath(path)
        p.setFont(self.f_label)
        p.setPen(colr)
        p.drawText(QRectF(box.left(), box.top() + 4, box.width(), 18), Qt.AlignCenter, text)
        if sub:
            p.setFont(self.f_status)
            p.setPen(QColor(127, 149, 168))
            p.drawText(QRectF(box.left() + 8, box.top() + 21, box.width() - 16, 16), Qt.AlignCenter,
                       QFontMetrics(self.f_status).elidedText(sub, Qt.ElideRight, int(box.width() - 16)))

        if self.reduced or (now > 0.03 * len(self.items) + 0.3 and not self.closing_at
                            and self._tick.interval() == 16):
            # entrance finished: keep turning the rings, but at a calmer frame rate
            self._tick.setInterval(33)
        if self.closing_at and fade <= 0:
            self._tick.stop()
            super().close()

    # ---- input ---------------------------------------------------------------

    def _at(self, pos) -> int:
        for i, pt in enumerate(self.pos_):
            if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= BTN + 6:
                return i
        return -1

    def mouseMoveEvent(self, e):
        h = self._at(e.position())
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h >= 0 else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):
        if self._at(e.position()) < 0:
            self.dismiss()

    def mouseReleaseEvent(self, e):
        i = self._at(e.position())
        if i >= 0:
            self._run(i)

    def keyPressEvent(self, e):
        k = e.key()
        n = len(self.items)
        if k == Qt.Key_Escape:
            self.dismiss()
        elif k in (Qt.Key_Right, Qt.Key_Down, Qt.Key_Tab):
            self.hover = (self.hover + 1) % n
            self.update()
        elif k in (Qt.Key_Left, Qt.Key_Up, Qt.Key_Backtab):
            self.hover = (self.hover - 1) % n
            self.update()
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.hover >= 0:
            self._run(self.hover)

    def dismiss(self) -> None:
        if self.reduced:
            super().close()
            return
        if not self.closing_at:
            self.closing_at = time.perf_counter()
            self._tick.setInterval(16)
            self._tick.start()

    def _run(self, i: int) -> None:
        action = self.items[i].action
        super().close()
        QTimer.singleShot(0, action)

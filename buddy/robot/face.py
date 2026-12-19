"""Buddy's look and motion, drawn with QPainter (vector, sharp at any size, no image files).

A glass "pebble" with glowing pill eyes. Mood shows in the eyes and the colour of the glow.
While Buddy works, an aurora ring orbits the pebble: the one loud thing, so you can tell at
a glance that it is busy.

Motion rules (Emil Kowalski's animation philosophy, adapted to a desktop mascot):
  * a mood change is a state change: every part springs toward its new target, so a mood
    can change mid-transition without jumping (springs keep velocity, keyframes restart)
  * one-shot reactions (happy hop, needs-you nudge) are springs with low bounce
  * constant motion (orbit ring, scanning eyes) is linear
  * idle stays quiet: 1.5px breathing, blinks every 3-7s, a glance every 9-16s
  * reduced motion (Windows "Show animations" off): no hop, orbit, scan, breathing or
    glances; busy shows as a static ring, moods read through eyes and colour
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)

MOODS = ("idle", "listening", "thinking", "working", "needs_you", "happy", "worried", "asleep")

MINT, SKY, VIOLET = "#7CF5D0", "#6AA8FF", "#B49CFF"
GLOW = {
    "idle": MINT, "listening": SKY, "thinking": VIOLET, "working": SKY,
    "needs_you": "#FFB65C", "happy": "#8BF59A", "worried": "#FF8A7A", "asleep": "#5B6683",
}

# target pose per mood: eye openness, eye width, look x, look y, tilt (deg, worried)
POSE = {
    "idle":      (1.00, 1.00,  0.0,  0.0,  0.0),
    "listening": (1.15, 1.05,  0.0, -0.2,  0.0),
    "thinking":  (0.55, 1.10, -0.5, -0.6,  0.0),
    "working":   (0.60, 1.10,  0.0,  0.3,  0.0),
    "needs_you": (1.05, 1.00,  0.0,  0.0,  0.0),
    "happy":     (1.00, 1.00,  0.0,  0.0,  0.0),
    "worried":   (0.85, 0.95,  0.0,  0.3, 14.0),
    "asleep":    (0.00, 1.00,  0.0,  0.4,  0.0),
}
BUSY = ("thinking", "working")


class Spring:
    """Damped spring toward a target. stiffness 170 / damping 26 ≈ bounce 0.1."""

    def __init__(self, value: float, stiffness: float = 170.0, damping: float = 26.0):
        self.value = self.target = value
        self.vel = 0.0
        self.k, self.c = stiffness, damping

    def step(self, dt: float) -> None:
        a = self.k * (self.target - self.value) - self.c * self.vel
        self.vel += a * dt
        self.value += self.vel * dt

    @property
    def settled(self) -> bool:
        return abs(self.target - self.value) < 0.002 and abs(self.vel) < 0.01


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(*(int(x + (y - x) * t) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


@dataclass
class FaceState:
    mood: str = "idle"
    badge: int = 0
    timer_text: str = ""
    privacy: bool = False
    reduced_motion: bool = False
    offline: bool = False
    t: float = 0.0
    springs: dict = field(default_factory=dict)
    blink: float = 0.0            # 0 open .. 1 closed
    blink_at: float = 2.5
    glance_at: float = 9.0
    glance: tuple = (0.0, 0.0)
    glance_until: float = 0.0
    nudge_at: float = 0.0

    def __post_init__(self):
        e, w, lx, ly, tilt = POSE["idle"]
        self.springs = {
            "eye": Spring(e), "eye_w": Spring(w), "look_x": Spring(lx, 120, 22),
            "look_y": Spring(ly, 120, 22), "tilt": Spring(tilt), "bob": Spring(0.0, 260, 16),
            "busy": Spring(0.0, 90, 19),   # orbit ring presence, eases in and out
            "squash": Spring(0.0, 300, 18),
        }
        self.glow = QColor(GLOW["idle"])

    # ---- control -------------------------------------------------------

    def set_mood(self, mood: str) -> None:
        if mood == self.mood:
            return
        self.mood = mood
        if mood == "happy" and not self.reduced_motion:
            self.springs["bob"].vel = -300.0   # hop
            self.springs["squash"].vel = 6.0
        if mood == "needs_you":
            self.nudge_at = self.t + 0.2

    # ---- simulation ----------------------------------------------------

    def step(self, dt: float) -> bool:
        """Advance time. Returns True while something is visibly moving."""
        dt = min(dt, 0.05)
        self.t += dt
        e, w, lx, ly, tilt = POSE[self.mood]
        rm = self.reduced_motion
        sp = self.springs

        if self.mood in ("idle", "needs_you") and not rm:
            if self.t >= self.glance_at:
                self.glance = (random.choice((-0.8, 0.8, -0.5, 0.6)), random.uniform(-0.3, 0.3))
                self.glance_until = self.t + random.uniform(0.9, 1.6)
                self.glance_at = self.t + random.uniform(9, 16)
            if self.t < self.glance_until:
                lx, ly = self.glance
        if self.mood in BUSY and not rm:
            lx = 0.75 * math.sin(self.t * 2.4)   # eyes scan while it grinds
        if self.mood != "asleep":
            if self.t >= self.blink_at:
                self.blink_at = self.t + random.uniform(3, 7)
                self._blink_start = self.t
            bt = self.t - getattr(self, "_blink_start", -9)
            self.blink = (bt / 0.07 if bt < 0.07 else max(0.0, 1 - (bt - 0.07) / 0.12)
                          if bt < 0.19 else 0.0)

        # needs you: a small nudge every few seconds, so a waiting card gets noticed
        if self.mood == "needs_you" and not rm and self.t >= self.nudge_at:
            sp["bob"].vel = -150.0
            self.nudge_at = self.t + 6.0

        sp["eye"].target, sp["eye_w"].target, sp["tilt"].target = e, w, tilt
        sp["look_x"].target, sp["look_y"].target = lx, ly
        sp["busy"].target = 1.0 if (self.mood in BUSY and not self.offline) else 0.0
        sp["bob"].target = sp["squash"].target = 0.0
        for s in sp.values():
            s.step(dt)

        target = QColor(GLOW["asleep" if self.offline else self.mood])
        self.glow = _mix(self.glow, target, min(1.0, dt * 8))

        return (not all(s.settled for s in sp.values()) or self.blink > 0
                or self.mood in BUSY or self.mood == "listening"
                or self.t < self.glance_until + 0.5)

    # ---- drawing -------------------------------------------------------

    def paint(self, p: QPainter, w: float, h: float) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        sp = self.springs
        s = min(w / 120.0, h / 128.0)
        p.save()
        p.translate((w - 120 * s) / 2, (h - 128 * s) / 2)
        p.scale(s, s)
        rm = self.reduced_motion

        breathe = 0.0 if rm else (1.0 if self.mood == "asleep" else 1.5) * math.sin(
            self.t * 2 * math.pi / (6 if self.mood == "asleep" else 4))
        bob = sp["bob"].value * 0.1
        cx, cy = 60.0, 60.0 + bob + breathe

        # floor shadow: shrinks as Buddy lifts
        k = max(0.5, 1 - max(0.0, -bob) / 26)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, int(70 * k)))
        p.drawEllipse(QPointF(60, 112), 30 * k, 4.5 * k)

        glow = QColor(self.glow)
        rg = QRadialGradient(QPointF(cx, cy), 58)
        g0, g1 = QColor(glow), QColor(glow)
        g0.setAlpha(70 if self.mood != "asleep" else 25)
        g1.setAlpha(0)
        rg.setColorAt(0.0, g0)
        rg.setColorAt(1.0, g1)
        p.setBrush(QBrush(rg))
        p.drawEllipse(QPointF(cx, cy), 58, 54)

        busy = max(0.0, min(1.0, sp["busy"].value))
        if busy > 0.01:
            self._orbit(p, cx, cy, busy, back=True)

        # body: glass pebble, slight squash on landing
        sq = sp["squash"].value * 0.03
        bw, bh = 84 * (1 + sq), 76 * (1 - sq)
        body = QRectF(cx - bw / 2, cy - bh / 2, bw, bh)
        dim = 0.6 if self.offline else 1.0
        g = QLinearGradient(0, body.top(), 0, body.bottom())
        g.setColorAt(0, QColor(int(52 * dim), int(64 * dim), int(108 * dim)))
        g.setColorAt(1, QColor(int(22 * dim), int(28 * dim), int(52 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.2))
        p.drawRoundedRect(body, 32, 32)
        sheen = QLinearGradient(0, body.top(), 0, body.top() + 26)
        sheen.setColorAt(0, QColor(255, 255, 255, 38))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sheen))
        p.drawRoundedRect(body.adjusted(5, 3, -5, -bh / 2), 26, 22)

        visor = QRectF(cx - 31, cy - 17, 62, 34)
        p.setBrush(QColor(8, 12, 26, 235))
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        p.drawRoundedRect(visor, 17, 17)
        self._eyes(p, cx, cy)

        if busy > 0.01:
            self._orbit(p, cx, cy, busy, back=False)

        if self.privacy:  # amber dot = local-only mode
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#FFB65C"))
            p.drawEllipse(QPointF(cx, cy + 28), 3, 3)
        if self.mood == "asleep":
            self._zzz(p, cx, cy)
        p.restore()

        p.save()
        p.translate((w - 120 * s) / 2, (h - 128 * s) / 2)
        p.scale(s, s)
        if self.badge:
            self._badge(p, self.badge)
        if self.timer_text:
            self._pill(p, self.timer_text)
        p.restore()

    def _orbit(self, p, cx, cy, busy, back: bool):
        """Aurora ring: a tilted ellipse with a bright arc sweeping round it. The back half
        is drawn behind the body and the front half over it, so it reads as orbiting."""
        rx, ry = 56.0, 17.0
        ang = 35.0 if self.reduced_motion else (self.t * 300) % 360
        p.save()
        p.translate(cx, cy + 6)
        p.rotate(-12)
        clip = QPainterPath()
        clip.addRect(QRectF(-80, -40, 160, 40) if back else QRectF(-80, 0, 160, 40))
        p.setClipPath(clip)
        p.setPen(QPen(QColor(255, 255, 255, int(26 * busy)), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), rx, ry)
        cg = QConicalGradient(QPointF(0, 0), ang)
        for stop, col, a in ((0.0, MINT, 1.0), (0.10, SKY, 0.8), (0.22, VIOLET, 0.45),
                             (0.34, VIOLET, 0.0)):
            c = QColor(col)
            c.setAlpha(int(255 * busy * a))
            cg.setColorAt(1.0 - stop if stop else 0.0, c)
        cg.setColorAt(0.999, QColor(MINT))
        cg.setColorAt(0.5, QColor(0, 0, 0, 0))
        p.setPen(QPen(QBrush(cg), 3.2, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QPointF(0, 0), rx, ry)
        a = math.radians(ang)
        px, py = rx * math.cos(a), -ry * math.sin(a)
        if (py < 0) == back:   # the spark at the head of the arc
            halo, spark = QColor(MINT), QColor(MINT)
            halo.setAlpha(int(80 * busy))
            spark.setAlpha(int(255 * busy))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(px, py), 6, 6)
            p.setBrush(spark)
            p.drawEllipse(QPointF(px, py), 2.6, 2.6)
        p.restore()

    def _eyes(self, p, cx, cy):
        sp = self.springs
        open_ = max(0.0, sp["eye"].value * (1 - self.blink))
        ew = 9.0 * sp["eye_w"].value
        lx, ly = sp["look_x"].value * 7, sp["look_y"].value * 3.5
        col = QColor(110, 120, 150) if self.offline else QColor(self.glow)
        tilt = sp["tilt"].value
        for side, ex in ((-1, cx - 13), (1, cx + 13)):
            p.save()
            p.translate(ex + lx, cy + ly)
            p.rotate(-side * tilt)   # worried: inner ends lift
            if self.mood == "happy":
                p.setPen(QPen(col, 3.4, Qt.SolidLine, Qt.RoundCap))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(QPointF(-6, 3))
                path.quadTo(QPointF(0, -6), QPointF(6, 3))
                p.drawPath(path)
            elif open_ < 0.12:
                p.setPen(QPen(col, 2.6, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(-5, 1), QPointF(5, 1))
            else:
                hgt = 17 * open_
                halo = QColor(col)
                halo.setAlpha(70)
                p.setPen(Qt.NoPen)
                p.setBrush(halo)
                p.drawRoundedRect(QRectF(-ew / 2 - 2.5, -hgt / 2 - 2.5, ew + 5, hgt + 5),
                                  (ew + 5) / 2, min((ew + 5) / 2, (hgt + 5) / 2))
                p.setBrush(col)
                p.drawRoundedRect(QRectF(-ew / 2, -hgt / 2, ew, hgt), ew / 2,
                                  min(ew / 2, hgt / 2))
            p.restore()

    def _zzz(self, p, cx, cy):
        for i in range(3):
            phase = (self.t * (0 if self.reduced_motion else 0.3) + i / 3) % 1.0
            f = QFont("Segoe UI Variable Display", int(7 + 4 * phase))
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(150, 160, 190, int(230 * (1 - phase))))
            p.drawText(QPointF(cx + 30 + 10 * phase, cy - 30 - 22 * phase), "z")

    def _badge(self, p, n):
        txt = str(n) if n < 100 else "99"
        f = QFont("Segoe UI Variable Text", 8)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        wdt = 18 if len(txt) == 1 else 24
        r = QRectF(96 - wdt / 2, 15, wdt, 18)
        p.setPen(QPen(QColor(18, 23, 42), 2))
        p.setBrush(QColor("#FFB65C"))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor(30, 20, 5))
        p.drawText(r, Qt.AlignCenter, txt)

    def _pill(self, p, text):
        f = QFont("Segoe UI Variable Text", 8)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        r = QRectF(33, 106, 54, 18)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.setBrush(QColor(18, 23, 42, 240))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor(MINT))
        p.drawText(r, Qt.AlignCenter, text)


def reduced_motion_enabled() -> bool:
    """Windows 'Show animations in Windows' off -> reduced motion."""
    try:
        import ctypes

        val = ctypes.c_bool(True)
        SPI_GETCLIENTAREAANIMATION = 0x1042
        ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0,
                                                   ctypes.byref(val), 0)
        return not val.value
    except Exception:
        return False

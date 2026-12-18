"""Buddy's look and motion, drawn with QPainter (vector, sharp at any size, no image files).

Motion rules (Emil Kowalski's animation philosophy, adapted to a desktop mascot):
  * a mood change is a state change: every part springs toward its new target, so a mood
    can change mid-transition without jumping (springs keep velocity, keyframes restart)
  * one-shot reactions (happy bounce, wave) are springs with low bounce (~0.15)
  * constant motion (thinking gear) is linear; blinks are fast (~70ms close, 120ms open)
  * idle stays quiet: breathing is 1.5px, blinks every 3-7s, a glance every 9-16s
  * reduced motion (Windows "Show animations" off): no bounce, wave, tapping, breathing or
    glances; moods still read through eyes, mouth and colour
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen

MOODS = ("idle", "listening", "thinking", "working", "needs_you", "happy", "worried", "asleep")

# antenna ball colour per mood
GLOW = {
    "idle": "#5EEAD4", "listening": "#38BDF8", "thinking": "#FBBF24", "working": "#60A5FA",
    "needs_you": "#C084FC", "happy": "#4ADE80", "worried": "#FB923C", "asleep": "#64748B",
}

# target pose per mood
POSE = {
    #             eye  smile  look_x look_y ant_len ant_ang brow
    "idle":      (1.00, 0.30,  0.0,   0.0,   1.00,   0.0,  0.0),
    "listening": (1.15, 0.15,  0.0,  -0.3,   1.35,   0.0,  0.2),
    "thinking":  (0.45, 0.00, -0.6,  -0.7,   1.05,  -8.0,  0.3),
    "working":   (0.80, 0.10,  0.2,   0.8,   1.00,   4.0,  0.0),
    "needs_you": (1.05, 0.45,  0.0,   0.0,   1.10,   0.0,  0.2),
    "happy":     (1.00, 1.00,  0.0,   0.0,   1.15,   0.0,  0.0),
    "worried":   (0.90, -0.55, 0.0,   0.2,   0.95,   6.0, -1.0),
    "asleep":    (0.00, 0.10,  0.0,   0.3,   0.80,  18.0,  0.0),
}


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
    wave_until: float = 0.0
    next_wave: float = 0.0

    def __post_init__(self):
        e, s, lx, ly, al, aa, br = POSE["idle"]
        self.springs = {
            "eye": Spring(e), "smile": Spring(s), "look_x": Spring(lx, 120, 22),
            "look_y": Spring(ly, 120, 22), "ant_len": Spring(al, 220, 14),  # perky antenna
            "ant_ang": Spring(aa, 140, 18), "brow": Spring(br),
            "bob": Spring(0.0, 260, 16), "wave": Spring(0.0, 200, 18), "tap": Spring(0.0, 400, 30),
        }
        self.glow = QColor(GLOW["idle"])

    # ---- control -------------------------------------------------------

    def set_mood(self, mood: str) -> None:
        if mood == self.mood:
            return
        prev, self.mood = self.mood, mood
        if mood == "happy" and not self.reduced_motion:
            self.springs["bob"].vel = -260.0  # hop: the spring brings it home with a little settle
        if mood == "needs_you":
            self.wave_until = self.t + 1.6
            self.next_wave = self.t + 9.0
        if mood == "asleep" and prev != "asleep":
            self.blink = 0.0

    # ---- simulation ----------------------------------------------------

    def step(self, dt: float) -> bool:
        """Advance time. Returns True while something is visibly moving."""
        dt = min(dt, 0.05)
        self.t += dt
        e, s, lx, ly, al, aa, br = POSE[self.mood]
        rm = self.reduced_motion
        sp = self.springs

        # idle life: glances and blinks
        if self.mood in ("idle", "needs_you") and not rm:
            if self.t >= self.glance_at:
                self.glance = (random.choice((-0.7, 0.7, -0.4, 0.5)), random.uniform(-0.3, 0.3))
                self.glance_until = self.t + random.uniform(0.9, 1.6)
                self.glance_at = self.t + random.uniform(9, 16)
            if self.t < self.glance_until:
                lx, ly = self.glance
        if self.mood != "asleep":
            if self.t >= self.blink_at:
                self.blink_at = self.t + random.uniform(3, 7)
                self._blink_start = self.t
            bt = self.t - getattr(self, "_blink_start", -9)
            self.blink = (bt / 0.07 if bt < 0.07 else max(0.0, 1 - (bt - 0.07) / 0.12)
                          if bt < 0.19 else 0.0)

        sp["eye"].target, sp["smile"].target, sp["brow"].target = e, s, br
        sp["look_x"].target, sp["look_y"].target = lx, ly
        sp["ant_len"].target, sp["ant_ang"].target = al, aa
        if self.mood == "listening" and not rm:
            sp["ant_ang"].target = 5 * math.sin(self.t * 9)  # little antenna wiggle

        # waving: a burst on entering needs_you, then every ~9s
        if self.mood == "needs_you" and not rm:
            if self.t >= self.next_wave:
                self.wave_until = self.t + 1.6
                self.next_wave = self.t + 9.0
            sp["wave"].target = (0.5 + 0.5 * math.sin(self.t * 14)) if self.t < self.wave_until else 0
        else:
            sp["wave"].target = 0.0
        sp["tap"].target = (0.5 + 0.5 * math.sin(self.t * 22)) if (self.mood == "working"
                                                                     and not rm) else 0.0
        sp["bob"].target = 0.0
        for s_ in sp.values():
            s_.step(dt)

        target = QColor(GLOW["asleep" if self.offline else self.mood])
        self.glow = QColor(*(int(a + (b - a) * min(1, dt * 8)) for a, b in
                             zip(self.glow.getRgb()[:3], target.getRgb()[:3])))

        moving = (not all(s_.settled for s_ in sp.values()) or self.blink > 0
                  or self.mood in ("thinking", "working", "listening")
                  or self.t < self.wave_until or self.t < self.glance_until + 0.5)
        return moving

    # ---- drawing -------------------------------------------------------

    def paint(self, p: QPainter, w: float, h: float) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        sp = self.springs
        s = min(w / 120.0, h / 150.0)
        p.save()
        p.translate((w - 120 * s) / 2, (h - 150 * s) / 2)
        p.scale(s, s)

        rm = self.reduced_motion
        breathe = 0.0 if (rm or self.mood == "asleep") else 1.5 * math.sin(self.t * 2 * math.pi / 4)
        if self.mood == "asleep" and not rm:
            breathe = 1.0 * math.sin(self.t * 2 * math.pi / 6)
        y0 = sp["bob"].value * 0.12 + breathe  # bob spring is in px*8 for stability

        # shadow: shrinks as Buddy hops
        lift = max(0.0, -sp["bob"].value * 0.12)
        sh = max(0.55, 1 - lift / 30)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, int(55 * sh)))
        p.drawEllipse(QPointF(60, 141), 30 * sh, 5 * sh)

        p.translate(0, y0)
        dim = 0.55 if self.offline else 1.0

        # antenna
        al, aa = sp["ant_len"].value, sp["ant_ang"].value
        p.save()
        p.translate(60, 38)
        p.rotate(aa)
        p.setPen(QPen(QColor(148, 163, 184), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(0, 0), QPointF(0, -16 * al))
        glow = QColor(self.glow)
        halo = QColor(glow)
        halo.setAlpha(70 if self.mood != "asleep" else 25)
        p.setPen(Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(0, -16 * al - 2), 9, 9)
        p.setBrush(glow)
        p.drawEllipse(QPointF(0, -16 * al - 2), 5, 5)
        p.restore()

        # arms (behind body)
        wave, tap = sp["wave"].value, sp["tap"].value
        self._arm(p, 18, 92, 200 - 25 * tap, QColor(51, 65, 85))
        self._arm(p, 102, 92, -20 - 110 * wave, QColor(51, 65, 85), right=True)

        # body
        body = QRectF(16, 36, 88, 98)
        g = QLinearGradient(0, 36, 0, 134)
        g.setColorAt(0, QColor(int(71 * dim), int(85 * dim), int(105 * dim)))
        g.setColorAt(1, QColor(int(30 * dim), int(41 * dim), int(59 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(15, 23, 42), 2))
        p.drawRoundedRect(body, 30, 30)

        # face screen
        screen = QRectF(25, 48, 70, 52)
        p.setBrush(QColor(8, 15, 30))
        p.setPen(QPen(QColor(100, 116, 139, 120), 1.5))
        p.drawRoundedRect(screen, 18, 18)

        self._eyes(p)
        self._mouth(p)

        # chest light: privacy shows a lock dot
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#F59E0B") if self.privacy else QColor(51, 65, 85))
        p.drawEllipse(QPointF(60, 116), 4, 4)

        if self.mood == "thinking":
            self._gear(p, 96, 34, self.t * (0 if rm else 140))
        if self.mood == "worried":
            self._sweat(p)
        if self.mood == "asleep":
            self._zzz(p)
        p.restore()

        # overlays that don't bob
        p.save()
        p.translate((w - 120 * s) / 2, (h - 150 * s) / 2)
        p.scale(s, s)
        if self.badge:
            self._badge(p, self.badge)
        if self.timer_text:
            self._pill(p, self.timer_text)
        p.restore()

    def _arm(self, p, x, y, angle, color, right=False):
        p.save()
        p.translate(x, y)
        p.rotate(angle)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(-4, -4, 26, 9), 4.5, 4.5)
        p.setBrush(QColor(148, 163, 184))
        p.drawEllipse(QPointF(24, 0.5), 5.5, 5.5)
        p.restore()

    def _eyes(self, p):
        sp = self.springs
        open_ = max(0.0, sp["eye"].value * (1 - self.blink))
        lx, ly = sp["look_x"].value * 6, sp["look_y"].value * 4
        glow = QColor("#5EEAD4") if not self.offline else QColor(100, 116, 139)
        if self.privacy and not self.offline:
            glow = QColor("#FCD34D")
        for cx in (46, 74):
            x, y = cx + lx, 70 + ly
            if self.mood == "happy":
                pen = QPen(glow, 4, Qt.SolidLine, Qt.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(QPointF(x - 7, y + 3))
                path.quadTo(QPointF(x, y - 7), QPointF(x + 7, y + 3))
                p.drawPath(path)
                continue
            if open_ < 0.12:
                p.setPen(QPen(glow, 3, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x - 7, y + 1), QPointF(x + 7, y + 1))
                continue
            hgt = 16 * open_
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawRoundedRect(QRectF(x - 6.5, y - hgt / 2, 13, hgt), 6, min(6, hgt / 2))
            p.setBrush(QColor(255, 255, 255, 200))
            p.drawEllipse(QPointF(x + 2.5, y - hgt / 4), 2, 2)
        brow = sp["brow"].value
        if abs(brow) > 0.08:
            p.setPen(QPen(QColor(148, 163, 184), 2.5, Qt.SolidLine, Qt.RoundCap))
            if brow < 0:  # worried: inner ends lift
                tilt = 4 * brow
                p.drawLine(QPointF(39 + lx, 58 - tilt), QPointF(52 + lx, 58 + tilt))
                p.drawLine(QPointF(68 + lx, 58 + tilt), QPointF(81 + lx, 58 - tilt))
            else:  # attentive / curious: brows lift flat, the left one a bit more
                up = 8 * brow
                p.drawLine(QPointF(40 + lx, 58 - up * 1.3), QPointF(52 + lx, 58 - up * 1.3))
                p.drawLine(QPointF(68 + lx, 58 - up), QPointF(80 + lx, 58 - up))

    def _mouth(self, p):
        smile = self.springs["smile"].value
        glow = QColor("#5EEAD4") if not self.offline else QColor(100, 116, 139)
        p.setPen(QPen(glow, 2.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(53, 88))
        path.quadTo(QPointF(60, 88 + 8 * smile), QPointF(67, 88))
        p.drawPath(path)
        if self.mood == "happy":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(244, 114, 182, 110))
            p.drawEllipse(QPointF(36, 84), 5, 3)
            p.drawEllipse(QPointF(84, 84), 5, 3)

    def _gear(self, p, x, y, deg):
        p.save()
        p.translate(x, y)
        p.rotate(deg)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FBBF24"))
        for i in range(8):
            p.save()
            p.rotate(i * 45)
            p.drawRect(QRectF(-2, -11, 4, 5))
            p.restore()
        p.drawEllipse(QPointF(0, 0), 8, 8)
        p.setBrush(QColor(8, 15, 30))
        p.drawEllipse(QPointF(0, 0), 3, 3)
        p.restore()

    def _sweat(self, p):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#7DD3FC"))
        path = QPainterPath(QPointF(92, 52))
        path.cubicTo(QPointF(88, 60), QPointF(88, 64), QPointF(92, 64))
        path.cubicTo(QPointF(96, 64), QPointF(96, 60), QPointF(92, 52))
        p.drawPath(path)

    def _zzz(self, p):
        p.setPen(QColor(148, 163, 184))
        for i in range(3):
            phase = (self.t * (0 if self.reduced_motion else 0.35) + i / 3) % 1.0
            f = QFont("Segoe UI", int(7 + 4 * phase))
            f.setBold(True)
            p.setFont(f)
            c = QColor(148, 163, 184, int(255 * (1 - phase)))
            p.setPen(c)
            p.drawText(QPointF(86 + 10 * phase, 40 - 26 * phase), "z")

    def _badge(self, p, n):
        p.setPen(QPen(QColor(15, 23, 42), 2))
        p.setBrush(QColor("#EF4444"))
        p.drawEllipse(QPointF(100, 44), 11, 11)
        p.setPen(QColor("white"))
        f = QFont("Segoe UI", 8)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(89, 33, 22, 22), Qt.AlignCenter, str(n) if n < 100 else "99")

    def _pill(self, p, text):
        f = QFont("Segoe UI", 8)
        f.setBold(True)
        p.setFont(f)
        r = QRectF(34, 128, 52, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(15, 23, 42, 230))
        p.drawRoundedRect(r, 8, 8)
        p.setPen(QColor("#FBBF24"))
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

"""Akshaya's look and motion, drawn with QPainter (vector, sharp at any size, no image files).

A masked web-slinger hanging upside down from its silk thread: boots pressed together round
the thread, knees out, one hand gripping the line, the other hanging free. Crimson suit with
graphite side panels and fine web lines, a webbed mask with two big lens eyes, and its own
hex-web emblem on the chest. An original hero; the lens rims and every edge light follow the
mood colour.

What each state looks like:
  * idle       sways gently on the thread, blinks, glances, a glint in the lenses
  * listening  lenses widen and brighten
  * thinking   free hand goes to the mask, silk strands quiver in round it
  * working    legs pump, a ring of silk spins round it
  * needs you  gold lenses, gold badge, waves at you every few seconds
  * happy      legs kick out, waves, a bounce on the silk
  * worried    tilted coral lenses
  * asleep     curled up, arm hanging limp, lenses shut, zzz
  * strike()   a task finished: the free hand flicks up and shoots a line of web
  * shield()   guarding (asked before acting, or blocked something): a gold hex pulses out
  * hover      a little ball of web orbits while the pointer is on it

Motion rules (Emil Kowalski's animation philosophy, adapted to a desktop mascot):
  * state changes are springs, so a mood can change mid-transition without jumping
  * constant motion (storm ring, cape) is linear; crackle re-rolls ~16 times a second
  * idle stays quiet: sparks every few seconds, no constant flashing
  * reduced motion (Windows "Show animations" off): no flutter, sparks, particles, bolts or
    orb; moods read through eye colour and shape, busy shows as a still ring
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPolygonF, QRadialGradient)

MOODS = ("idle", "listening", "thinking", "working", "needs_you", "happy", "worried", "asleep")

CYAN, BOLT, VOLT, GOLD, GOLD_DEEP = "#7FE7FF", "#FFFFFF", "#B38CFF", "#FFC94D", "#C8922A"
CRIMSON, SILK = "#FF3D5E", "#F4F6FF"
# kept for callers that imported the old palette names
MINT, SKY, VIOLET = CYAN, "#6AA8FF", VOLT
GLOW = {
    "idle": "#FF4D6A", "listening": "#FF9BAE", "thinking": VOLT, "working": "#FF4D6A",
    "needs_you": GOLD, "happy": "#FFFFFF", "worried": "#FF9A3D", "asleep": "#5B6683",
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
# free arm per mood: elbow x, elbow y, hand x, hand y (in the 120x128 box, upside-down figure)
ARM = {
    "idle":      (86, 90, 92, 106),
    "listening": (86, 88, 94, 102),
    "thinking":  (84, 96, 76, 100),
    "working":   (88, 86, 100, 94),
    "needs_you": (90, 84, 102, 72),
    "happy":     (90, 82, 102, 70),
    "worried":   (84, 94, 80, 108),
    "asleep":    (76, 98, 78, 116),
}
STRIKE_S, SHIELD_S = 0.9, 1.4      # how long a strike / shield pulse is drawn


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


def _alpha(col, a: float) -> QColor:
    c = QColor(col)
    c.setAlpha(max(0, min(255, int(255 * a))))
    return c


def bolt_path(a: QPointF, b: QPointF, seed: int, segs: int = 7, jitter: float = 6.0,
              branch: bool = False) -> list[list[QPointF]]:
    """A jagged lightning path from a to b (midpoint displacement: each split nudges the
    middle sideways, by less each level, the way real bolts look), plus an optional fork.
    The same seed gives the same bolt."""
    rnd = random.Random(seed)
    pts = [a, b]
    off = jitter
    while len(pts) - 1 < segs:
        out = [pts[0]]
        for p0, p1 in zip(pts, pts[1:]):
            dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
            ln = math.hypot(dx, dy) or 1.0
            d = rnd.gauss(0, off * 0.6)
            out += [QPointF((p0.x() + p1.x()) / 2 - dy / ln * d,
                            (p0.y() + p1.y()) / 2 + dx / ln * d), p1]
        pts = out
        off *= 0.55
    paths = [pts]
    if branch and len(pts) > 4:
        for _ in range(1 + (len(pts) > 12)):
            k = rnd.randint(1, len(pts) // 2)
            s = pts[k]
            dx, dy = b.x() - a.x(), b.y() - a.y()
            side = rnd.choice((-1, 1))
            end = QPointF(s.x() + dx * 0.22 + side * abs(dy) * 0.18,
                          s.y() + dy * 0.22 + side * abs(dx) * 0.05)
            paths.append(bolt_path(s, end, seed + 7 + k, max(3, segs // 3), jitter * 0.5)[0])
    return paths


def draw_bolt(p: QPainter, paths, alpha: float, core: float = 1.6, glow_col=CYAN) -> None:
    if alpha <= 0.01:
        return
    for i, pts in enumerate(paths):
        w = 1.0 if i == 0 else 0.55
        poly = QPolygonF(pts)
        p.setBrush(Qt.NoBrush)
        for width, a in ((9.0, 0.10), (4.0, 0.30)):      # soft glow, then a tighter one
            p.setPen(QPen(_alpha(glow_col, a * alpha), core * width * w, Qt.SolidLine,
                          Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline(poly)
        p.setPen(QPen(_alpha(BOLT, alpha), core * w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(poly)


def draw_web(p: QPainter, a: QPointF, b: QPointF, alpha: float, sag: float = 0.0,
             width: float = 1.4) -> None:
    """A strand of web from a to b: a soft glow under a bright silk line, two thin side
    threads twisted round it."""
    if alpha <= 0:
        return
    mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2 + sag)
    path = QPainterPath(a)
    path.quadTo(mid, b)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(_alpha(CRIMSON, 0.25 * alpha), width * 4, Qt.SolidLine, Qt.RoundCap))
    p.drawPath(path)
    p.setPen(QPen(_alpha(SILK, alpha), width, Qt.SolidLine, Qt.RoundCap))
    p.drawPath(path)
    dx, dy = b.x() - a.x(), b.y() - a.y()
    n = math.hypot(dx, dy) or 1.0
    ox, oy = -dy / n * width * 1.2, dx / n * width * 1.2
    for sgn in (-1, 1):
        side = QPainterPath(a)
        side.quadTo(QPointF(mid.x() + sgn * ox, mid.y() + sgn * oy), b)
        p.setPen(QPen(_alpha(SILK, 0.45 * alpha), width * 0.4))
        p.drawPath(side)


def web_splat(p: QPainter, c: QPointF, r: float, alpha: float, seed: int) -> None:
    """Where a web shot sticks: a small star of strands with a ring of silk round it."""
    if alpha <= 0:
        return
    rnd = random.Random(seed)
    pts = []
    for k in range(9):
        ang = 2 * math.pi * k / 9 + rnd.uniform(-0.15, 0.15)
        rr = r * rnd.uniform(0.75, 1.15)
        pts.append(QPointF(c.x() + rr * math.cos(ang), c.y() + rr * math.sin(ang)))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(_alpha(SILK, alpha), 0.9, Qt.SolidLine, Qt.RoundCap))
    for q in pts:
        p.drawLine(c, q)
    for f in (0.45, 0.8):
        ring = QPolygonF([QPointF(c.x() + (q.x() - c.x()) * f, c.y() + (q.y() - c.y()) * f)
                          for q in pts + pts[:1]])
        p.drawPolyline(ring)


@dataclass
class FaceState:
    mood: str = "idle"
    badge: int = 0
    timer_text: str = ""
    privacy: bool = False
    reduced_motion: bool = False
    offline: bool = False
    hover: bool = False
    t: float = 0.0
    springs: dict = field(default_factory=dict)
    blink: float = 0.0            # 0 open .. 1 closed
    blink_at: float = 2.5
    glance_at: float = 9.0
    glance: tuple = (0.0, 0.0)
    glance_until: float = 0.0
    nudge_at: float = 0.0
    spark_at: float = 3.0
    spark_until: float = -9.0
    spark_seed: int = 0
    strike_t: float = -9.0
    shield_t: float = -9.0
    flare_t: float = -9.0

    def __post_init__(self):
        e, w, lx, ly, tilt = POSE["idle"]
        self.springs = {
            "eye": Spring(e), "eye_w": Spring(w), "look_x": Spring(lx, 120, 22),
            "look_y": Spring(ly, 120, 22), "tilt": Spring(tilt), "bob": Spring(0.0, 260, 16),
            "busy": Spring(0.0, 90, 19),     # storm ring presence, eases in and out
            "squash": Spring(0.0, 300, 18),
            "wing": Spring(0.0, 220, 14),    # 0 folded .. 1 flared
            "guard": Spring(0.0, 200, 22),   # shield: eyes narrow
            "orb": Spring(0.0, 140, 20),     # hover orb presence
            "hraise": Spring(0.0, 160, 15),  # hammer lifted to the sky (strike)
            "hflip": Spring(0.0, 90, 13),    # hammer flip angle in degrees (happy)
            "hrest": Spring(0.0, 120, 20),   # curled up asleep
            # the free hand and its elbow (springs, so poses blend)
            "hx": Spring(92.0, 140, 20), "hy": Spring(106.0, 140, 20),
            "ex": Spring(86.0, 140, 20), "ey": Spring(90.0, 140, 20),
            "wave": Spring(0.0, 120, 18),    # 0 still .. 1 waving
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
            self.springs["wing"].vel = 9.0
            self.springs["hflip"].target += 360.0   # the hammer does a flip
        if mood == "needs_you":
            self.nudge_at = self.t + 0.2

    def strike(self) -> None:
        """A task just finished: lightning hits the helmet."""
        self.flare_t = self.t
        if self.reduced_motion:
            return
        self.strike_t = self.t
        self.springs["wing"].vel = 12.0
        self.springs["squash"].vel = -5.0
        self.springs["hraise"].vel = 16.0         # he lifts the hammer to catch it

    def shield(self) -> None:
        """Akshaya is guarding: asked before acting, or refused something."""
        self.shield_t = self.t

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

        # idle crackle: a tiny spark off the eyes every few seconds
        if (self.mood in ("idle", "listening", "needs_you") and not rm and not self.offline
                and self.t >= self.spark_at):
            self.spark_until = self.t + 0.22
            self.spark_seed = random.randint(0, 1 << 30)
            self.spark_at = self.t + random.uniform(2.5, 5.5)

        if self.mood == "needs_you" and not rm and self.t >= self.nudge_at:
            sp["bob"].vel = -150.0
            self.nudge_at = self.t + 6.0

        guarding = self.t - self.shield_t < SHIELD_S
        sp["eye"].target = e * (0.55 if guarding and self.mood != "asleep" else 1.0)
        sp["eye_w"].target, sp["tilt"].target = w * (1.15 if guarding else 1.0), tilt
        sp["look_x"].target, sp["look_y"].target = lx, ly
        sp["busy"].target = 1.0 if (self.mood in BUSY and not self.offline) else 0.0
        sp["wing"].target = 0.8 if self.mood == "happy" else 0.0
        sp["guard"].target = 1.0 if guarding else 0.0
        sp["orb"].target = 1.0 if (self.hover and not rm and not self.offline) else 0.0
        sp["bob"].target = sp["squash"].target = 0.0
        sp["hraise"].target = 0.0
        sp["hrest"].target = 1.0 if (self.mood == "asleep" or self.offline) else 0.0
        arm = ARM["asleep" if self.offline else self.mood]
        sp["ex"].target, sp["ey"].target, sp["hx"].target, sp["hy"].target = arm
        waving = (self.mood == "happy" or (self.mood == "needs_you" and
                                           (self.t - self.nudge_at) % 6.0 > 4.4)) and not rm
        sp["wave"].target = 1.0 if waving and not self.offline else 0.0
        for s in sp.values():
            s.step(dt)

        target = QColor(GLOW["asleep" if self.offline else self.mood])
        self.glow = _mix(self.glow, target, min(1.0, dt * 8))

        return (not all(s.settled for s in sp.values()) or self.blink > 0
                or self.mood in BUSY or self.mood == "listening"
                or self.t < self.glance_until + 0.5 or self.t < self.spark_until
                or self.t - self.strike_t < STRIKE_S or guarding
                or self.t - self.flare_t < 0.6 or sp["orb"].value > 0.01
                or sp["wave"].value > 0.02)

    # ---- drawing -------------------------------------------------------

    def paint(self, p: QPainter, w: float, h: float) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        sp = self.springs
        s = min(w / 120.0, h / 128.0)
        p.save()
        p.translate((w - 120 * s) / 2, (h - 128 * s) / 2)
        p.scale(s, s)
        rm = self.reduced_motion
        flick = int(self.t / 0.06)       # crackle re-rolls ~16x a second at any frame rate

        breathe = 0.0 if rm else (1.0 if self.mood == "asleep" else 1.5) * math.sin(
            self.t * 2 * math.pi / (6 if self.mood == "asleep" else 4))
        bob = sp["bob"].value * 0.1
        cx, cy = 60.0, 64.0 + bob + breathe
        since_strike = self.t - self.strike_t

        # strike flash: a burst of light behind him
        if 0 <= since_strike < 0.5:
            fa = 1 - since_strike / 0.5
            rg = QRadialGradient(QPointF(cx, cy - 10), 70)
            rg.setColorAt(0.0, _alpha(BOLT, 0.55 * fa))
            rg.setColorAt(0.5, _alpha(CYAN, 0.18 * fa))
            rg.setColorAt(1.0, _alpha(CYAN, 0))
            p.setBrush(QBrush(rg))
            p.drawEllipse(QPointF(cx, cy - 10), 70, 66)

        glow = QColor(self.glow)
        rg = QRadialGradient(QPointF(cx, cy), 56)
        rg.setColorAt(0.0, _alpha(glow, 0.24 if self.mood != "asleep" else 0.08))
        rg.setColorAt(1.0, _alpha(glow, 0))
        p.setBrush(QBrush(rg))
        p.drawEllipse(QPointF(cx, cy), 56, 52)

        busy = max(0.0, min(1.0, sp["busy"].value))
        orb = max(0.0, min(1.0, sp["orb"].value))
        rest = max(0.0, min(1.0, sp["hrest"].value))

        self._web_back(p, cx, cy, busy)
        if busy > 0.01:
            self._storm_ring(p, cx, cy, busy, flick, back=True)
        if orb > 0.01:
            self._orb(p, cx, cy, orb, back=True)

        self._hero(p, bob + breathe, rest)

        if busy > 0.01:
            self._storm_ring(p, cx, cy, busy, flick, back=False)
            if self.mood == "thinking" and not rm:
                self._charge(p, cx, cy, busy, flick)
        if orb > 0.01:
            self._orb(p, cx, cy, orb, back=False)

        if 0 <= since_strike < STRIKE_S:
            self._strike(p, cx, cy, since_strike, flick)
        if self.t - self.shield_t < SHIELD_S:
            self._shield(p, cx, cy, (self.t - self.shield_t) / SHIELD_S)

        if self.privacy:  # gold dot = local-only mode
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(GOLD))
            p.drawEllipse(QPointF(16, 118), 2.6, 2.6)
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

    # ---- the spider ------------------------------------------------------------

    def _trim(self, a: float = 1.0) -> QColor:
        """Edge light colour: follows the mood glow, dim when offline."""
        return QColor(70, 80, 100, int(120 * a)) if self.offline else _alpha(self.glow, a)

    def _web_back(self, p, cx, cy, busy):
        """An orb web behind Akshaya: spokes and a spiral of silk. Turns slowly while busy."""
        rm = self.reduced_motion
        turn = 0.0 if rm else self.t * 12 * busy
        a = 0.10 if self.offline else 0.16 + 0.10 * busy
        p.save()
        p.translate(cx, cy - 4)
        p.rotate(turn)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_alpha(SILK, a), 0.7))
        n, R = 12, 56
        spokes = [(math.cos(2 * math.pi * k / n), math.sin(2 * math.pi * k / n)) for k in range(n)]
        for x, y in spokes:
            p.drawLine(QPointF(0, 0), QPointF(R * x, R * y))
        for ring in range(1, 6):
            r = R * ring / 5.6
            poly = QPolygonF([QPointF(r * x * (0.94 if k % 2 else 1), r * y * (0.94 if k % 2 else 1))
                              for k, (x, y) in enumerate(spokes + spokes[:1])])
            p.drawPolyline(poly)
        p.restore()

    def _sway(self) -> float:
        """Pendulum angle on the thread (degrees). Linear-time sine: constant, gentle motion."""
        if self.reduced_motion:
            return 0.0
        if self.mood == "working":
            return 1.6 * math.sin(self.t * 3.2)
        if self.mood == "asleep" or self.offline:
            return 1.2 * math.sin(self.t * 0.8)
        return 3.0 * math.sin(self.t * 1.25) + 2.5 * self.springs["orb"].value * math.sin(self.t * 2.6)

    def _free_hand(self) -> tuple[QPointF, QPointF]:
        """Elbow and hand of the free arm, with wave and the strike flick blended in."""
        sp = self.springs
        e = QPointF(sp["ex"].value, sp["ey"].value)
        h = QPointF(sp["hx"].value, sp["hy"].value)
        w = max(0.0, min(1.0, sp["wave"].value))
        if w > 0.01:
            ang = math.radians(-75 + 28 * math.sin(self.t * 9))
            wh = QPointF(e.x() + 15 * math.cos(ang), e.y() + 15 * math.sin(ang))
            h = QPointF(h.x() + (wh.x() - h.x()) * w, h.y() + (wh.y() - h.y()) * w)
        r = max(0.0, min(1.0, sp["hraise"].value))
        if r > 0.01:   # flick up and out to shoot web
            e = QPointF(e.x() + (90 - e.x()) * r, e.y() + (74 - e.y()) * r)
            h = QPointF(h.x() + (106 - h.x()) * r, h.y() + (56 - h.y()) * r)
        return e, h

    def _hammer_head(self, cx, cy) -> QPointF:
        """Where a web shot leaves: the free hand (name kept for app.py's overlay)."""
        return QPointF(self._free_hand()[1])

    def _suit(self):
        dim = 0.55 if self.offline else 1.0
        red = QColor(int(216 * dim), int(34 * dim), int(54 * dim))
        red_hi = QColor(int(255 * dim), int(96 * dim), int(110 * dim))
        dark = QColor(int(50 * dim), int(54 * dim), int(70 * dim))
        line = QColor(int(96 * dim), int(10 * dim), int(24 * dim), 190)
        return red, red_hi, dark, line

    @staticmethod
    def _limb(p, pts, width, col, outline=QColor(14, 8, 16)):
        poly = QPolygonF(pts)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(outline, width + 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(poly)
        p.setPen(QPen(col, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(poly)

    def _hero(self, p, oy, rest):
        """The whole figure, hung from the top of the box and swaying round that point."""
        sp = self.springs
        rm = self.reduced_motion
        red, red_hi, dark, line = self._suit()
        spread = max(-0.2, sp["wing"].value)                  # happy / strike: legs kick out
        sq = sp["squash"].value * 0.03
        kick = 0.0 if rm or self.mood != "working" or self.offline else math.sin(self.t * 7)
        grip = QPointF(60, 46 + oy)

        p.save()
        p.translate(60, -4)
        p.rotate(self._sway())
        p.translate(-60, 4)

        # the silk thread: from the top, between the boots, into the gripping hand
        p.setPen(QPen(_alpha(SILK, 0.35), 3.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(60, -6), grip)
        p.setPen(QPen(_alpha(SILK, 0.95 if not self.offline else 0.5), 1.1))
        p.drawLine(QPointF(60, -6), grip)
        tail = QPainterPath(grip)
        tail.quadTo(QPointF(61.5, grip.y() + 4), QPointF(60.5, grip.y() + 7))
        p.setBrush(Qt.NoBrush)
        p.drawPath(tail)

        p.translate(0, oy)
        p.translate(60, 64)
        p.scale(1 + sq, 1 - sq)
        p.translate(-60, -64)

        # legs: boots up round the thread, knees out wide, thighs back to the hips
        for side in (-1, 1):
            k = kick * side
            toe = QPointF(60 + side * 3.5, 8 + 4 * rest)
            ankle = QPointF(60 + side * 7.5, 22 + 4 * rest)
            knee = QPointF(60 + side * (32 + 6 * spread - 12 * rest), 44 - 6 * spread + 6 * rest + 3 * k)
            hip = QPointF(60 + side * 8, 60)
            self._limb(p, [hip, knee], 8.6, dark)                         # thigh
            self._limb(p, [knee, ankle], 7.6, red)                        # shin
            # the boot, pointed up along the thread
            boot = QPainterPath(ankle)
            boot.lineTo(QPointF(ankle.x() + side * 3.5, ankle.y() + 1))
            boot.quadTo(QPointF(toe.x() + side * 3, toe.y() + 2), toe)
            boot.quadTo(QPointF(toe.x() - side * 3, toe.y() + 5), QPointF(ankle.x() - side * 4, ankle.y() - 1))
            boot.closeSubpath()
            p.setPen(QPen(QColor(14, 8, 16), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(red)
            p.drawPath(boot)
            # knee pad seam and a web line down the shin
            p.setPen(QPen(line, 0.7))
            mid = QPointF((knee.x() + ankle.x()) / 2, (knee.y() + ankle.y()) / 2)
            p.drawLine(QPointF(knee.x() * 0.8 + ankle.x() * 0.2, knee.y() * 0.8 + ankle.y() * 0.2), mid)
            p.setPen(QPen(QColor(14, 8, 16), 1.2))
            p.drawLine(QPointF(knee.x() - side * 0.5, knee.y() - 4.5), QPointF(knee.x() + side * 2.5, knee.y() + 3.5))

        # gripping arm: shoulder, elbow out, hand on the thread
        sh_l, sh_r = QPointF(46, 80), QPointF(74, 80)
        el_l = QPointF(38 + 4 * rest, 62)
        self._limb(p, [sh_l, el_l, grip], 6.4, red)
        p.setPen(QPen(QColor(14, 8, 16), 1.3))
        p.setBrush(red_hi)
        p.drawEllipse(grip, 3.6, 3.4)                                       # fist on the line

        # torso: waist at the top (it is upside down), shoulders below
        torso = QPainterPath(QPointF(50, 58))
        torso.lineTo(QPointF(70, 58))
        torso.quadTo(QPointF(76, 68), QPointF(77, 80))
        torso.quadTo(QPointF(60, 88), QPointF(43, 80))
        torso.quadTo(QPointF(44, 68), QPointF(50, 58))
        g = QLinearGradient(QPointF(46, 60), QPointF(76, 84))
        g.setColorAt(0, red_hi)
        g.setColorAt(0.5, red)
        g.setColorAt(1, QColor(int(red.red() * 0.6), int(red.green() * 0.6), int(red.blue() * 0.6)))
        p.setPen(QPen(QColor(14, 8, 16), 1.6))
        p.setBrush(QBrush(g))
        p.drawPath(torso)
        p.save()
        p.setClipPath(torso)
        p.setPen(Qt.NoPen)
        p.setBrush(dark)                                                   # graphite side panels
        for side in (-1, 1):
            p.drawPolygon(QPolygonF([QPointF(60 + side * 8.5, 56), QPointF(60 + side * 22, 56),
                                     QPointF(60 + side * 22, 90), QPointF(60 + side * 17.5, 90),
                                     QPointF(60 + side * 14, 72)]))
        p.setPen(QPen(line, 0.6))                                          # web lines
        p.setBrush(Qt.NoBrush)
        hub = QPointF(60, 74)
        for k in range(-3, 4):
            p.drawLine(hub, QPointF(60 + k * 6, 56))
        for r in (6, 11):
            p.drawEllipse(hub, r * 1.1, r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(20, 12, 20))                                     # waist band
        p.drawRect(QRectF(40, 56, 40, 4))
        p.restore()
        # chest emblem: a silver hex with three strands (its own mark)
        em = QPointF(60, 75)
        hexa = QPolygonF([QPointF(em.x() + 4.2 * math.cos(math.radians(60 * i + 30)),
                                  em.y() + 4.2 * math.sin(math.radians(60 * i + 30))) for i in range(6)])
        p.setPen(QPen(QColor(16, 10, 18), 2.4))
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(hexa)
        p.setPen(QPen(_alpha(SILK, 0.95) if not self.offline else QColor(150, 150, 160), 1.1))
        p.drawPolygon(hexa)
        for i in (0, 2, 4):
            ang = math.radians(60 * i + 30)
            p.drawLine(em, QPointF(em.x() + 4.2 * math.cos(ang), em.y() + 4.2 * math.sin(ang)))

        # free arm
        el, hand = self._free_hand()
        self._limb(p, [sh_r, el, hand], 6.4, red)
        p.setPen(QPen(QColor(14, 8, 16), 1.2))
        p.setBrush(red_hi)
        p.drawEllipse(hand, 3.4, 3.4)
        # fingers spread when open (waving, hanging, shooting)
        dx, dy = hand.x() - el.x(), hand.y() - el.y()
        ln = math.hypot(dx, dy) or 1
        ux, uy = dx / ln, dy / ln
        p.setPen(QPen(QColor(14, 8, 16), 2.4, Qt.SolidLine, Qt.RoundCap))
        tips = []
        for k in (-0.7, -0.25, 0.2, 0.65):
            c, s = math.cos(k), math.sin(k)
            vx, vy = ux * c - uy * s, ux * s + uy * c
            tips.append((QPointF(hand.x() + vx * 2.5, hand.y() + vy * 2.5),
                         QPointF(hand.x() + vx * 6, hand.y() + vy * 6)))
        for a_, b_ in tips:
            p.drawLine(a_, b_)
        p.setPen(QPen(red_hi, 1.2, Qt.SolidLine, Qt.RoundCap))
        for a_, b_ in tips:
            p.drawLine(a_, b_)

        self._head(p, QPointF(60, 98))
        p.restore()

    def _head(self, p, c):
        """Webbed mask, upside down: drawn upright, then turned 180 degrees."""
        red, red_hi, dark, line = self._suit()
        p.save()
        p.translate(c)
        p.rotate(180 + 0.4 * self._sway())
        mask = QPainterPath()
        mask.moveTo(0, -17)
        mask.cubicTo(QPointF(13, -17), QPointF(17, -6), QPointF(15, 3))
        mask.cubicTo(QPointF(13, 12), QPointF(6, 17), QPointF(0, 17))
        mask.cubicTo(QPointF(-6, 17), QPointF(-13, 12), QPointF(-15, 3))
        mask.cubicTo(QPointF(-17, -6), QPointF(-13, -17), QPointF(0, -17))
        g = QRadialGradient(QPointF(-5, -8), 26)
        g.setColorAt(0, red_hi)
        g.setColorAt(0.55, red)
        g.setColorAt(1, QColor(int(red.red() * 0.55), int(red.green() * 0.55), int(red.blue() * 0.55)))
        p.setPen(QPen(QColor(14, 8, 16), 1.8))
        p.setBrush(QBrush(g))
        p.drawPath(mask)
        p.save()
        p.setClipPath(mask)
        p.setPen(QPen(line, 0.6))
        p.setBrush(Qt.NoBrush)
        hub = QPointF(0, 3)
        for k in range(12):
            ang = 2 * math.pi * k / 12
            p.drawLine(hub, QPointF(hub.x() + 24 * math.cos(ang), hub.y() + 24 * math.sin(ang)))
        for r in (5, 10, 15):
            p.drawEllipse(hub, r, r * 1.05)
        p.restore()
        # a soft shine on the crown
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 26 if not self.offline else 10))
        p.drawEllipse(QRectF(-10, -15, 12, 7))
        self._eyes(p, 0, -2.5, 0)
        p.restore()

    def _eyes(self, p, cx, cy, flick):
        """Two big mask lenses: thick black frame, white centre fading to the mood colour."""
        sp = self.springs
        open_ = max(0.0, sp["eye"].value * (1 - self.blink))
        ew = 10.5 * sp["eye_w"].value
        lx, ly = -sp["look_x"].value * 1.6, sp["look_y"].value * 1.2   # face is upside down
        flare = self.t - self.flare_t < 0.6
        col = (QColor(110, 120, 150) if self.offline
               else QColor(BOLT) if flare else QColor(self.glow))
        tilt = sp["tilt"].value
        guard = sp["guard"].value
        glint = self.t < self.spark_until
        for side in (-1, 1):
            p.save()
            p.translate(cx + side * 6.8, cy)
            p.rotate(side * (-22 + tilt * 0.8 + 10 * guard))
            if self.mood == "happy":
                p.setPen(QPen(QColor(14, 8, 16), 4.2, Qt.SolidLine, Qt.RoundCap))
                path = QPainterPath(QPointF(-5, 2))
                path.quadTo(QPointF(0, -4.5), QPointF(5, 2))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                p.setPen(QPen(QColor("#FFFFFF"), 2.0, Qt.SolidLine, Qt.RoundCap))
                p.drawPath(path)
            elif open_ < 0.12:
                p.setPen(QPen(QColor(14, 8, 16), 3.2, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(-5, 0.5), QPointF(5, 0.5))
                p.setPen(QPen(_alpha(col, 0.8), 1.2, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(-4.5, 0.5), QPointF(4.5, 0.5))
            else:
                h = 8.4 * open_
                lens = QRectF(-ew / 2, -h / 2, ew, h)
                p.setPen(QPen(QColor(10, 6, 12), 2.2))
                p.setBrush(QColor(10, 6, 12))
                p.drawEllipse(lens.adjusted(-1, -1, 1, 1))
                g = QRadialGradient(QPointF(lx, ly), ew * 0.62)
                g.setColorAt(0, QColor("#FFFFFF"))
                g.setColorAt(0.5, _mix(QColor("#FFFFFF"), col, 0.35))
                g.setColorAt(1, col)
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(g))
                p.drawEllipse(lens)
            if glint and side > 0:
                k = 1 - abs((self.spark_until - self.t) / 0.22 * 2 - 1)
                p.setPen(QPen(_alpha("#FFFFFF", k), 1.0, Qt.SolidLine, Qt.RoundCap))
                c = QPointF(ew / 2 - 1, -4)
                p.drawLine(QPointF(c.x() - 3.5 * k, c.y()), QPointF(c.x() + 3.5 * k, c.y()))
                p.drawLine(QPointF(c.x(), c.y() - 3.5 * k), QPointF(c.x(), c.y() + 3.5 * k))
            p.restore()

    def _storm_ring(self, p, cx, cy, busy, flick, back: bool):
        """Busy: a ring of silk being spun round him (back half behind, front half over).
        Working: fast, with a bead of light racing along it. Thinking: slower, violet."""
        rx, ry = 56.0, 16.0
        working = self.mood == "working"
        speed = 380 if working else 200
        ang = 35.0 if self.reduced_motion else (self.t * speed) % 360
        head = QColor(self.glow)
        p.save()
        p.translate(cx, cy + 10)
        p.rotate(-10)
        clip = QPainterPath()
        clip.addRect(QRectF(-80, -40, 160, 40) if back else QRectF(-80, 0, 160, 40))
        p.setClipPath(clip)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_alpha(SILK, 0.35 * busy), 1.0, Qt.DashLine))
        p.drawEllipse(QPointF(0, 0), rx, ry)
        cg = QConicalGradient(QPointF(0, 0), ang)
        cg.setColorAt(0.0, _alpha(SILK, busy))
        cg.setColorAt(0.999, _alpha(SILK, busy))
        cg.setColorAt(0.85, _alpha(head, 0.8 * busy))
        cg.setColorAt(0.6, _alpha(head, 0))
        cg.setColorAt(0.5, QColor(0, 0, 0, 0))
        p.setPen(QPen(QBrush(cg), 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QPointF(0, 0), rx, ry)
        if not self.reduced_motion:
            a = math.radians(ang)
            hp = QPointF(rx * math.cos(a), -ry * math.sin(a))
            p.setPen(QPen(_alpha(SILK, 0.6 * busy), 0.8))
            p.drawLine(QPointF(0, -ry - 4), hp)        # the line he is spinning out
            p.setPen(Qt.NoPen)
            p.setBrush(_alpha(head, 0.35 * busy))
            p.drawEllipse(hp, 6, 6)
            p.setBrush(_alpha(SILK, busy))
            p.drawEllipse(hp, 2.4, 2.4)
        p.restore()

    def _charge(self, p, cx, cy, busy, flick):
        """Thinking: silk strands are drawn in from all round and quiver."""
        n = 10
        for i in range(n):
            f = (self.t * 0.7 + i / n) % 1.0
            ang = i * (2 * math.pi / n) + self.t * 0.3
            r0, r1 = 62 * (1 - f) + 30, 62 * (1 - f) + 18
            a = busy * min(1.0, f * 2) * (1 - f) * 2.0
            path = QPainterPath(QPointF(cx + r0 * math.cos(ang), cy + r0 * math.sin(ang) * 0.85))
            mid_r = (r0 + r1) / 2
            wob = 2.5 * math.sin(self.t * 20 + i)
            path.quadTo(QPointF(cx + mid_r * math.cos(ang) + wob, cy + mid_r * math.sin(ang) * 0.85 - wob),
                        QPointF(cx + r1 * math.cos(ang), cy + r1 * math.sin(ang) * 0.85))
            p.setPen(QPen(_alpha(SILK if i % 2 else self.glow, a), 1.0, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

    def _orb(self, p, cx, cy, orb, back: bool):
        """Hover: a little ball of web orbits him."""
        rx, ry = 48.0, 11.0
        for i in range(5):
            a = self.t * 6.0 - i * 0.18
            x, y = rx * math.cos(a), ry * math.sin(a)
            if (y < 0) != back:
                continue
            pt = QPointF(cx + x, cy + 24 + y)
            fade = (1 - i / 5) * orb
            p.setPen(Qt.NoPen)
            if i == 0:
                p.setBrush(_alpha(self.glow, 0.3 * orb))
                p.drawEllipse(pt, 8, 8)
                p.setPen(QPen(_alpha(SILK, orb), 0.8))
                p.setBrush(Qt.NoBrush)
                for k in range(4):
                    ang = math.pi * k / 4 + self.t * 3
                    p.drawLine(QPointF(pt.x() - 4 * math.cos(ang), pt.y() - 4 * math.sin(ang)),
                               QPointF(pt.x() + 4 * math.cos(ang), pt.y() + 4 * math.sin(ang)))
                p.drawEllipse(pt, 2.6, 2.6)
            else:
                p.setBrush(_alpha(SILK, 0.4 * fade))
                p.drawEllipse(pt, 1.8 - i * 0.25, 1.8 - i * 0.25)

    def _strike(self, p, cx, cy, since, flick):
        """A task finished: he shoots a line of web up and out; it sticks with a splat."""
        start = self._hammer_head(cx, cy)
        end = QPointF(cx + 58, -14)
        grow = min(1.0, since / 0.14)
        fade = 1.0 if since < 0.5 else max(0.0, 1 - (since - 0.5) / (STRIKE_S - 0.5))
        tip = QPointF(start.x() + (end.x() - start.x()) * grow, start.y() + (end.y() - start.y()) * grow)
        draw_web(p, start, tip, fade, sag=3.0 * (1 - grow), width=1.8)
        if grow >= 1.0:
            web_splat(p, end, 9, fade, int(self.strike_t * 1000))

    def _shield(self, p, cx, cy, f):
        """A gold hex shield that pulses out from him and fades."""
        if self.reduced_motion:
            r, a = 54.0, 0.6 * (1 - f)
        else:
            e = 1 - (1 - f) ** 3                       # ease-out
            r, a = 44 + 16 * e, (1 - f) ** 1.5
        hexagon = QPolygonF([QPointF(cx + r * math.cos(math.radians(60 * i + 30)),
                                     cy + r * 0.92 * math.sin(math.radians(60 * i + 30)))
                             for i in range(6)])
        p.setBrush(_alpha(GOLD, 0.08 * a))
        p.setPen(QPen(_alpha(GOLD, 0.9 * a), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolygon(hexagon)
        inner = QPolygonF([QPointF(cx + (pt.x() - cx) * 0.82, cy + (pt.y() - cy) * 0.82)
                           for pt in hexagon])
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_alpha("#FFE9A8", 0.45 * a), 1.0))
        p.drawPolygon(inner)

    def _zzz(self, p, cx, cy):
        for i in range(3):
            phase = (self.t * (0 if self.reduced_motion else 0.3) + i / 3) % 1.0
            f = QFont("Segoe UI Variable Display", int(7 + 4 * phase))
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(150, 160, 190, int(230 * (1 - phase))))
            p.drawText(QPointF(cx + 32 + 10 * phase, cy - 32 - 22 * phase), "z")

    def _badge(self, p, n):
        txt = str(n) if n < 100 else "99"
        f = QFont("Segoe UI Variable Text", 8)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        wdt = 18 if len(txt) == 1 else 24
        r = QRectF(98 - wdt / 2, 18, wdt, 18)
        p.setPen(QPen(QColor(12, 18, 40), 2))
        p.setBrush(QColor(GOLD))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor(40, 26, 0))
        p.drawText(r, Qt.AlignCenter, txt)

    def _pill(self, p, text):
        f = QFont("Segoe UI Variable Text", 8)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        r = QRectF(2, 108, 42, 18)
        p.setPen(QPen(_alpha(CYAN, 0.25), 1))
        p.setBrush(QColor(12, 18, 40, 240))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QColor(CYAN))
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

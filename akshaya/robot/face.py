"""Akshaya's look and motion, drawn with QPainter (vector, sharp at any size, no image files).

A storm android: a faceted gunmetal helmet with a crest gem and swept chrome blade fins, a
black glass chevron visor with slanted light-slit eyes, an armoured chest with a glowing
core, hover jets instead of legs, and a turning halo of light behind. Every edge light
follows the mood colour. An original design: it borrows the feel of a Norse storm god,
not any film's character.

What each state looks like:
  * idle       eyes crackle with a tiny spark now and then; halo turns; fins breathe
  * listening  eyes brighten and widen
  * thinking   thunder charge: energy streaks pull in, arcs crackle round a storm ring
  * working    the storm ring spins fast with lightning running along it
  * needs you  gold eyes, gold badge, a nudge every few seconds
  * happy      fins flare, chevron eyes, a hop
  * worried    tilted coral eyes
  * asleep     eyes shut, zzz
  * strike()   a task finished: a bolt hits the hammer and crest gem, flash, fins flare
  * shield()   Akshaya is guarding (asked before acting, or blocked something): a gold hex
               shield pulses out and the eyes narrow
  * hover      an energy orb spins round Akshaya while the pointer is on him
  * the hammer a rune-marked war hammer (Norse myth, not any film's design) floats at his
               side: it sways at rest, twirls while he works, crackles while he thinks,
               flips when he is happy, lies down when he sleeps, and on strike() he lifts
               it and the bolt lands on the hammer before arcing into his helmet gem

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
            "hrest": Spring(0.0, 120, 20),   # hammer laid down (asleep)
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
        for s in sp.values():
            s.step(dt)

        target = QColor(GLOW["asleep" if self.offline else self.mood])
        self.glow = _mix(self.glow, target, min(1.0, dt * 8))

        return (not all(s.settled for s in sp.values()) or self.blink > 0
                or self.mood in BUSY or self.mood == "listening"
                or self.t < self.glance_until + 0.5 or self.t < self.spark_until
                or self.t - self.strike_t < STRIKE_S or guarding
                or self.t - self.flare_t < 0.6 or sp["orb"].value > 0.01)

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

        # floor shadow: shrinks as Akshaya lifts
        k = max(0.5, 1 - max(0.0, -bob) / 26)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, int(70 * k)))
        p.drawEllipse(QPointF(60, 116), 30 * k, 4.5 * k)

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
        if rest > 0.01 or orb > 0.01:
            self._thread(p, cx, cy, max(rest, orb * 0.7))
        if busy > 0.01:
            self._storm_ring(p, cx, cy, busy, flick, back=True)
        if orb > 0.01:
            self._orb(p, cx, cy, orb, back=True)

        self._legs(p, cx, cy, busy, rest)
        self._body(p, cx, cy, flick)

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
            p.drawEllipse(QPointF(cx, cy + 34), 2.6, 2.6)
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

    def _thread(self, p, cx, cy, a):
        """A silk line from the top: he hangs from it while asleep and dangles on hover."""
        p.setPen(QPen(_alpha(SILK, 0.75 * a), 1.0))
        p.drawLine(QPointF(cx, -4), QPointF(cx, cy - 26))

    def _legs(self, p, cx, cy, busy, rest):
        """Eight jointed legs. Idle: a slow sway. Working: they tap in turn. Happy or
        struck: the front pair lifts. Asleep: tucked in. Guarding: front legs up."""
        rm = self.reduced_motion
        sp = self.springs
        lift = max(0.0, sp["wing"].value)            # happy / strike flare
        guard = sp["guard"].value
        raise_ = max(0.0, sp["hraise"].value)       # the shooting arm (front right)
        dim = 0.55 if self.offline else 1.0
        shell = QColor(int(58 * dim), int(62 * dim), int(80 * dim))
        joint = QColor(int(200 * dim), int(40 * dim), int(62 * dim))
        for side in (-1, 1):
            for i in range(4):
                hip = QPointF(cx + side * (12 + i * 1.5), cy - 6 + i * 6)
                sway = 0.0 if rm else 2.2 * math.sin(self.t * 1.6 + i * 0.8 + side)
                tap = 0.0
                if self.mood == "working" and not rm and not self.offline:
                    tap = 5 * max(0.0, math.sin(self.t * 14 + i * 1.6 + (side > 0) * 3.1))
                up = 0.0
                if i == 0:
                    up = 14 * lift + 16 * guard + (22 * raise_ if side > 0 else 0)
                elif i == 1:
                    up = 6 * lift
                tuck = rest
                # (knee x, knee y, foot x, foot y) relative to the centre, right side
                kx, ky, fx, fy = ((33, -31, 50, -12), (39, -20, 55, 16),
                                  (37, -8, 51, 36), (30, 4, 40, 47))[i]
                kx, fx = kx - 10 * tuck, fx - 24 * tuck
                ky, fy = ky + 10 * tuck, fy - (20 if i < 2 else 8) * tuck
                knee = QPointF(cx + side * kx, cy + ky - up * 0.6 + sway * 0.4)
                foot = QPointF(cx + side * fx, cy + fy - up - tap + sway)
                for wdt, col in ((5.2, QColor(6, 6, 12)), (3.4, shell)):
                    p.setPen(QPen(col, wdt, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.drawPolyline(QPolygonF([hip, knee, foot]))
                # a crimson band on the shin
                mid = QPointF(knee.x() + (foot.x() - knee.x()) * 0.35, knee.y() + (foot.y() - knee.y()) * 0.35)
                p.setPen(QPen(joint, 3.4, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(knee, mid)
                p.setPen(Qt.NoPen)
                p.setBrush(joint)
                p.drawEllipse(knee, 1.9, 1.9)
                p.setBrush(self._trim(0.9))
                p.drawEllipse(foot, 1.3, 1.3)

    def _body(self, p, cx, cy, flick):
        sp = self.springs
        sq = sp["squash"].value * 0.03
        dim = 0.55 if self.offline else 1.0
        charge = sp["busy"].value
        flare = max(0.0, 1 - (self.t - self.flare_t) / 0.6) if self.t - self.flare_t < 0.6 else 0

        # abdomen: crimson shell with a silver web etched on it
        ab = QPointF(cx, cy + 20)
        abr = QRectF(ab.x() - 21 * (1 + sq), ab.y() - 18 * (1 - sq), 42 * (1 + sq), 36 * (1 - sq))
        g = QRadialGradient(QPointF(ab.x() - 7, ab.y() - 8), 30)
        g.setColorAt(0, QColor(int(255 * dim), int(92 * dim), int(112 * dim)))
        g.setColorAt(0.55, QColor(int(196 * dim), int(26 * dim), int(52 * dim)))
        g.setColorAt(1, QColor(int(70 * dim), int(8 * dim), int(22 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(20, 4, 10), 1))
        p.drawEllipse(abr)
        p.save()
        clip = QPainterPath()
        clip.addEllipse(abr)
        p.setClipPath(clip)
        p.setPen(QPen(QColor(255, 255, 255, 60 if not self.offline else 25), 0.7))
        p.setBrush(Qt.NoBrush)
        hub = QPointF(ab.x(), ab.y() - 2)
        for k in range(8):
            ang = math.pi * k / 4
            p.drawLine(hub, QPointF(hub.x() + 30 * math.cos(ang), hub.y() + 30 * math.sin(ang)))
        for r in (5, 10, 15):
            p.drawEllipse(hub, r, r * 0.9)
        p.restore()
        # spinneret glow at the back: pulses while it spins web
        beat = 0.0 if self.reduced_motion else 0.5 + 0.5 * math.sin(self.t * (2 + 8 * charge))
        if not self.offline:
            sg = QRadialGradient(QPointF(ab.x(), ab.y() + 15), 8)
            sg.setColorAt(0, _alpha(self.glow, 0.35 + 0.4 * beat * max(charge, 0.3)))
            sg.setColorAt(1, _alpha(self.glow, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(sg))
            p.drawEllipse(QPointF(ab.x(), ab.y() + 15), 8, 8)

        # head (cephalothorax): dark armour with a crimson rim
        hd = QPointF(cx, cy - 6)
        hr = QRectF(hd.x() - 25 * (1 + sq), hd.y() - 19 * (1 - sq), 50 * (1 + sq), 38 * (1 - sq))
        g = QLinearGradient(hr.topLeft(), hr.bottomRight())
        g.setColorAt(0, QColor(int(78 * dim), int(82 * dim), int(100 * dim)))
        g.setColorAt(0.5, QColor(int(30 * dim), int(32 * dim), int(44 * dim)))
        g.setColorAt(1, QColor(int(10 * dim), int(10 * dim), int(16 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(self._trim(0.85), 1.3))
        p.drawRoundedRect(hr, 19, 17)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 22))
        p.drawEllipse(QRectF(hr.left() + 6, hr.top() + 3, hr.width() * 0.5, 9))
        # a crimson crest line down the head
        p.setPen(QPen(QColor(int(210 * dim), int(40 * dim), int(64 * dim)), 1.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(cx, hr.top() + 2), QPointF(cx, hr.top() + 9))

        # four small pip eyes above the big ones (spiders have eight eyes)
        pip = QColor(110, 120, 150) if self.offline else (QColor(BOLT) if flare > 0.3 else self.glow)
        for x, y, r in ((-14, -18, 1.6), (-6, -21, 1.9), (6, -21, 1.9), (14, -18, 1.6)):
            p.setBrush(_alpha(pip, 0.9))
            p.drawEllipse(QPointF(cx + x, cy + y), r, r)
        # fangs (chelicerae)
        p.setBrush(QColor(int(200 * dim), int(36 * dim), int(60 * dim)))
        for side in (-1, 1):
            fang = QPolygonF([QPointF(cx + side * 3, cy + 10), QPointF(cx + side * 8, cy + 10),
                              QPointF(cx + side * 5, cy + 16)])
            p.drawPolygon(fang)

        self._eyes(p, cx, cy - 6, flick)

    def _eyes(self, p, cx, cy, flick):
        """Two big lens eyes with a ring and a pupil of light; a glint twinkles at rest."""
        sp = self.springs
        open_ = max(0.0, sp["eye"].value * (1 - self.blink))
        ew = 10.5 * sp["eye_w"].value
        lx, ly = sp["look_x"].value * 3.5, sp["look_y"].value * 2.5
        flare = self.t - self.flare_t < 0.6
        col = (QColor(110, 120, 150) if self.offline
               else QColor(BOLT) if flare else QColor(self.glow))
        tilt = sp["tilt"].value
        guard = sp["guard"].value
        glint = self.t < self.spark_until
        for side, ex in ((-1, cx - 10.5), (1, cx + 10.5)):
            p.save()
            p.translate(ex, cy)
            p.rotate(-side * (tilt + 10 * guard))
            if self.mood == "happy":
                p.setPen(QPen(col, 2.8, Qt.SolidLine, Qt.RoundCap))
                p.setBrush(Qt.NoBrush)
                path = QPainterPath(QPointF(-5, 2.5))
                path.quadTo(QPointF(0, -4.5), QPointF(5, 2.5))
                p.drawPath(path)
            elif open_ < 0.12:
                p.setPen(QPen(col, 2.2, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(-5, 1), QPointF(5, 1))
            else:
                h = 12 * open_
                lens = QRectF(-ew / 2, -h / 2, ew, h)
                p.setPen(QPen(QColor(6, 6, 10), 1.4))
                p.setBrush(QColor(4, 6, 12))
                p.drawEllipse(lens.adjusted(-1.5, -1.5, 1.5, 1.5))
                g = QRadialGradient(QPointF(lx, ly), ew * 0.6)
                g.setColorAt(0, QColor(BOLT) if not self.offline else col)
                g.setColorAt(0.35, col)
                g.setColorAt(1, _alpha(col, 0.15))
                p.setPen(Qt.NoPen)
                p.setBrush(QBrush(g))
                p.drawEllipse(lens)
                p.setBrush(_alpha("#FFFFFF", 0.85))
                p.drawEllipse(QPointF(-ew * 0.2 + lx * 0.3, -h * 0.22), 1.4, 1.4 * open_)
            if glint and side > 0:
                k = 1 - abs((self.spark_until - self.t) / 0.22 * 2 - 1)
                p.setPen(QPen(_alpha("#FFFFFF", k), 1.0, Qt.SolidLine, Qt.RoundCap))
                c = QPointF(ew / 2 - 1, -5)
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

    def _hammer_head(self, cx, cy) -> QPointF:
        """Where the web leaves him: the tip of the raised front-right leg (the name is kept
        for app.py, which aims the screen-wide shot here)."""
        raise_ = max(0.0, self.springs["hraise"].value)
        return QPointF(cx + 38 - 6 * raise_, cy - 22 - 30 * raise_)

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
        r = QRectF(33, 108, 54, 18)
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

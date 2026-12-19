"""Buddy's look and motion, drawn with QPainter (vector, sharp at any size, no image files).

The storm guardian: a rounded navy robot with a gold helmet band and swept wings, a cape,
and lightning-blue eyes. An original design; it borrows the feel of a storm, not any
existing character.

What each state looks like:
  * idle       eyes crackle with a tiny spark now and then; cape drifts; wings breathe
  * listening  eyes brighten and widen
  * thinking   thunder charge: energy streaks pull in, arcs crackle round a storm ring
  * working    the storm ring spins fast with lightning running along it
  * needs you  gold eyes, gold badge, a nudge every few seconds
  * happy      wings flare, a hop
  * worried    tilted coral eyes
  * asleep     eyes shut, zzz
  * strike()   a task finished: a bolt hits the helmet gem, flash, wings flare
  * shield()   Buddy is guarding (asked before acting, or blocked something): a gold hex
               shield pulses out and the eyes narrow
  * hover      an energy orb spins round Buddy while the pointer is on him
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

CYAN, BOLT, VOLT, GOLD, GOLD_DEEP = "#7FE7FF", "#EAF9FF", "#9DB4FF", "#FFC94D", "#C8922A"
# kept for callers that imported the old palette names
MINT, SKY, VIOLET = CYAN, "#6AA8FF", VOLT
GLOW = {
    "idle": CYAN, "listening": "#B4F3FF", "thinking": VOLT, "working": CYAN,
    "needs_you": GOLD, "happy": BOLT, "worried": "#FF8A7A", "asleep": "#5B6683",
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
        """Buddy is guarding: asked before acting, or refused something."""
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

        # floor shadow: shrinks as Buddy lifts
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
        if busy > 0.01:
            self._storm_ring(p, cx, cy, busy, flick, back=True)
        if orb > 0.01:
            self._orb(p, cx, cy, orb, back=True)

        self._cape(p, cx, cy, busy, since_strike)
        self._body(p, cx, cy, flick)
        self._wings(p, cx, cy)
        self._hammer(p, cx, cy, busy, flick, since_strike)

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
            p.drawEllipse(QPointF(cx, cy + 27), 2.6, 2.6)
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

    # ---- parts ---------------------------------------------------------

    def _cape(self, p, cx, cy, busy, since_strike):
        """Behind the body. The hem waves (linear); harder in the wind of work or a strike."""
        rm = self.reduced_motion
        amp = 1.6 + 2.6 * busy + (3.0 * max(0.0, 1 - since_strike / 0.8)
                                  if 0 <= since_strike < 0.8 else 0.0)
        top, bottom = cy - 18, cy + 44
        path = QPainterPath(QPointF(cx - 26, top))
        path.cubicTo(QPointF(cx - 40, top + 22), QPointF(cx - 44, bottom - 12),
                     QPointF(cx - 42, bottom))
        n = 8
        for i in range(1, n + 1):
            x = cx - 42 + 84 * i / n
            wave = 0.0 if rm else amp * math.sin(self.t * (3.2 + 2 * busy) + i * 0.9)
            path.lineTo(QPointF(x, bottom + wave + (2 if i % 2 else 0)))
        path.cubicTo(QPointF(cx + 44, bottom - 12), QPointF(cx + 40, top + 22),
                     QPointF(cx + 26, top))
        path.closeSubpath()
        g = QLinearGradient(0, top, 0, bottom)
        dim = 0.6 if self.offline else 1.0
        g.setColorAt(0, QColor(int(42 * dim), int(36 * dim), int(96 * dim)))
        g.setColorAt(1, QColor(int(20 * dim), int(18 * dim), int(54 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(_alpha(VOLT, 0.25), 1))
        p.drawPath(path)

    def _body(self, p, cx, cy, flick):
        sp = self.springs
        sq = sp["squash"].value * 0.03
        bw, bh = 78 * (1 + sq), 72 * (1 - sq)
        body = QRectF(cx - bw / 2, cy - bh / 2, bw, bh)
        dim = 0.6 if self.offline else 1.0
        g = QLinearGradient(0, body.top(), 0, body.bottom())
        g.setColorAt(0, QColor(int(49 * dim), int(67 * dim), int(125 * dim)))
        g.setColorAt(1, QColor(int(13 * dim), int(20 * dim), int(48 * dim)))
        p.setBrush(QBrush(g))
        p.setPen(QPen(_alpha(CYAN, 0.22 if not self.offline else 0.08), 1.2))
        p.drawRoundedRect(body, 30, 30)

        # helmet: a gold band across the crown, clipped to the body
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(body, 30, 30)
        p.setClipPath(clip)
        band = QPainterPath(QPointF(body.left(), body.top() + 15))
        band.quadTo(QPointF(cx, body.top() + 4), QPointF(body.right(), body.top() + 15))
        band.lineTo(QPointF(body.right(), body.top() + 21))
        band.quadTo(QPointF(cx, body.top() + 10), QPointF(body.left(), body.top() + 21))
        band.closeSubpath()
        gg = QLinearGradient(0, body.top() + 4, 0, body.top() + 21)
        gg.setColorAt(0, QColor(GOLD) if not self.offline else QColor(120, 105, 70))
        gg.setColorAt(1, QColor(GOLD_DEEP) if not self.offline else QColor(80, 70, 50))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(gg))
        p.drawPath(band)
        sheen = QLinearGradient(0, body.top(), 0, body.top() + 24)
        sheen.setColorAt(0, QColor(255, 255, 255, 34))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(sheen))
        p.drawRect(QRectF(body.left(), body.top(), bw, 24))
        p.restore()

        # gem in the band: pulses with charge, flares on a strike
        charge = sp["busy"].value
        flare = max(0.0, 1 - (self.t - self.flare_t) / 0.6) if self.t - self.flare_t < 0.6 else 0
        gem_c = QPointF(cx, body.top() + 11.5)
        pulse = 0.0 if self.reduced_motion else 0.25 * math.sin(self.t * 6) * charge
        gr = 3.2 + 1.2 * charge + pulse + 2 * flare
        if not self.offline:
            halo = QRadialGradient(gem_c, gr * 3)
            halo.setColorAt(0, _alpha(BOLT, 0.5 + 0.4 * flare))
            halo.setColorAt(1, _alpha(CYAN, 0))
            p.setBrush(QBrush(halo))
            p.drawEllipse(gem_c, gr * 3, gr * 3)
        diamond = QPolygonF([QPointF(gem_c.x(), gem_c.y() - gr), QPointF(gem_c.x() + gr * 0.8, gem_c.y()),
                             QPointF(gem_c.x(), gem_c.y() + gr), QPointF(gem_c.x() - gr * 0.8, gem_c.y())])
        p.setBrush(QColor(BOLT) if flare > 0.3 else QColor(CYAN if not self.offline else "#5B6683"))
        p.setPen(QPen(QColor(GOLD_DEEP), 0.8))
        p.drawPolygon(diamond)

        visor = QRectF(cx - 29, cy - 12, 58, 30)
        p.setBrush(QColor(6, 10, 24, 240))
        p.setPen(QPen(_alpha(CYAN, 0.12), 1))
        p.drawRoundedRect(visor, 15, 15)
        self._eyes(p, cx, cy + 3, flick)

    def _wings(self, p, cx, cy):
        """Swept wings on the helmet: three feathers each. Flare when happy or struck."""
        flare = self.springs["wing"].value
        idle = 0.0 if self.reduced_motion else 2.5 * math.sin(self.t * 1.7)
        dim = self.offline
        for side in (-1, 1):
            p.save()
            p.translate(cx + side * 36, cy - 24)
            p.scale(side, 1)
            p.rotate(-(12 + 28 * flare + idle))
            for i, (ln, wd) in enumerate(((23, 7.5), (18, 6.5), (13, 5.0))):
                path = QPainterPath(QPointF(0, i * 3.2))
                path.cubicTo(QPointF(ln * 0.4, i * 3.2 - wd), QPointF(ln * 0.85, i * 3.2 - wd * 0.9),
                             QPointF(ln, i * 3.2 - wd * 0.3 - 2))
                path.cubicTo(QPointF(ln * 0.7, i * 3.2 + 1.2), QPointF(ln * 0.3, i * 3.2 + 2),
                             QPointF(0, i * 3.2 + 2.4))
                g = QLinearGradient(0, 0, ln, 0)
                g.setColorAt(0, QColor(GOLD_DEEP) if not dim else QColor(80, 70, 50))
                g.setColorAt(1, QColor("#FFE9A8") if not dim else QColor(120, 110, 90))
                p.setBrush(QBrush(g))
                p.setPen(QPen(_alpha("#3A2A08", 0.5), 0.6))
                p.drawPath(path)
            p.restore()

    def _eyes(self, p, cx, cy, flick):
        sp = self.springs
        open_ = max(0.0, sp["eye"].value * (1 - self.blink))
        ew = 9.0 * sp["eye_w"].value
        lx, ly = sp["look_x"].value * 7, sp["look_y"].value * 3.5
        flare = self.t - self.flare_t < 0.6
        col = (QColor(110, 120, 150) if self.offline
               else QColor(BOLT) if flare else QColor(self.glow))
        tilt = sp["tilt"].value
        guard = sp["guard"].value
        sparking = self.t < self.spark_until
        for side, ex in ((-1, cx - 13), (1, cx + 13)):
            p.save()
            p.translate(ex + lx, cy + ly)
            p.rotate(-side * (tilt + 12 * guard))   # worried / guarding: angled brows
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
                p.setPen(Qt.NoPen)
                p.setBrush(_alpha(col, 0.3))
                p.drawRoundedRect(QRectF(-ew / 2 - 2.5, -hgt / 2 - 2.5, ew + 5, hgt + 5),
                                  (ew + 5) / 2, min((ew + 5) / 2, (hgt + 5) / 2))
                p.setBrush(col)
                p.drawRoundedRect(QRectF(-ew / 2, -hgt / 2, ew, hgt), ew / 2,
                                  min(ew / 2, hgt / 2))
                p.setBrush(_alpha("#FFFFFF", 0.7))   # catch light
                p.drawEllipse(QPointF(-ew * 0.15, -hgt * 0.22), 1.3, 1.3)
            if sparking:
                start = QPointF(side * (ew / 2 + 1), -3)
                end = QPointF(side * (ew / 2 + 9), -9 + (flick % 3) * 3)
                draw_bolt(p, bolt_path(start, end, self.spark_seed + flick + side, 3, 2.5),
                           1 - (self.spark_until - self.t) / 0.22 * 0.3, 0.9, col)
            p.restore()

    def _storm_ring(self, p, cx, cy, busy, flick, back: bool):
        """A tilted ring round Buddy. Back half behind the body, front half over it, so it
        orbits. Working: fast with lightning racing along it. Thinking: slower, violet."""
        rx, ry = 57.0, 17.0
        working = self.mood == "working"
        speed = 420 if working else 220
        ang = 35.0 if self.reduced_motion else (self.t * speed) % 360
        head = CYAN if working else VOLT
        p.save()
        p.translate(cx, cy + 8)
        p.rotate(-12)
        clip = QPainterPath()
        clip.addRect(QRectF(-80, -40, 160, 40) if back else QRectF(-80, 0, 160, 40))
        p.setClipPath(clip)
        p.setPen(QPen(_alpha(head, 0.18 * busy), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(0, 0), rx, ry)
        cg = QConicalGradient(QPointF(0, 0), ang)
        cg.setColorAt(0.0, _alpha(BOLT, busy))
        cg.setColorAt(0.999, _alpha(BOLT, busy))
        cg.setColorAt(0.9, _alpha(head, 0.85 * busy))
        cg.setColorAt(0.75, _alpha(head, 0.35 * busy))
        cg.setColorAt(0.6, _alpha(head, 0))
        cg.setColorAt(0.5, QColor(0, 0, 0, 0))
        p.setPen(QPen(QBrush(cg), 3.0, Qt.SolidLine, Qt.RoundCap))
        p.drawEllipse(QPointF(0, 0), rx, ry)

        if not self.reduced_motion:
            # lightning racing along the ring behind the head
            rnd = random.Random(flick)
            pts = []
            for i in range(10):
                a = math.radians(ang + i * 9)
                j = rnd.uniform(-3.2, 3.2) * busy
                pts.append(QPointF((rx + j) * math.cos(a), -(ry + j * 0.5) * math.sin(a)))
            draw_bolt(p, [pts], 0.8 * busy, 1.0, head)
            a = math.radians(ang)
            hp = QPointF(rx * math.cos(a), -ry * math.sin(a))
            p.setPen(Qt.NoPen)
            p.setBrush(_alpha(head, 0.35 * busy))
            p.drawEllipse(hp, 7, 7)
            p.setBrush(_alpha(BOLT, busy))
            p.drawEllipse(hp, 2.8, 2.8)
        p.restore()

    def _charge(self, p, cx, cy, busy, flick):
        """Thunder charge while thinking: streaks pulled into the body, arcs crackling."""
        n = 12
        for i in range(n):
            f = (self.t * 0.8 + i / n) % 1.0           # 0 far .. 1 arrived
            ang = i * (2 * math.pi / n) + self.t * 0.4
            r0, r1 = 62 * (1 - f) + 26, 62 * (1 - f) + 18
            a = _alpha(VOLT if i % 2 else CYAN, busy * min(1.0, f * 2) * (1 - f) * 2.2)
            p.setPen(QPen(a, 1.4, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(cx + r0 * math.cos(ang), cy + r0 * math.sin(ang) * 0.85),
                       QPointF(cx + r1 * math.cos(ang), cy + r1 * math.sin(ang) * 0.85))
        rnd = random.Random(flick * 31)
        for _ in range(2):
            if rnd.random() < 0.55:
                ang = rnd.uniform(0, 2 * math.pi)
                outer = QPointF(cx + 54 * math.cos(ang), cy + 8 + 16 * math.sin(ang))
                inner = QPointF(cx + 34 * math.cos(ang), cy + 30 * math.sin(ang))
                draw_bolt(p, bolt_path(outer, inner, rnd.randint(0, 1 << 20), 4, 4), 0.85 * busy,
                           1.0, VOLT)

    def _orb(self, p, cx, cy, orb, back: bool):
        """Hover: an energy orb spinning round him on a low orbit, with a short trail."""
        rx, ry = 50.0, 12.0
        for i in range(6):
            a = self.t * 7.0 - i * 0.16
            x, y = rx * math.cos(a), ry * math.sin(a)
            if (y < 0) != back:
                continue
            pt = QPointF(cx + x, cy + 22 + y)
            fade = (1 - i / 6) * orb
            p.setPen(Qt.NoPen)
            if i == 0:
                halo = QRadialGradient(pt, 10)
                halo.setColorAt(0, _alpha(BOLT, 0.9 * orb))
                halo.setColorAt(0.4, _alpha(CYAN, 0.5 * orb))
                halo.setColorAt(1, _alpha(CYAN, 0))
                p.setBrush(QBrush(halo))
                p.drawEllipse(pt, 10, 10)
                p.setBrush(_alpha(GOLD, orb))
                p.drawEllipse(pt, 3.2, 3.2)
            else:
                p.setBrush(_alpha(CYAN, 0.45 * fade))
                p.drawEllipse(pt, 3.0 - i * 0.35, 3.0 - i * 0.35)

    def _strike(self, p, cx, cy, since, flick):
        """A bolt from the sky onto the helmet gem: on, gap, on again, fade (real lightning
        flickers like that)."""
        if since < 0.07:
            a = 1.0
        elif since < 0.12:
            a = 0.15
        elif since < 0.35:
            a = 1.0 - (since - 0.12) / 0.23 * 0.3
        else:
            a = max(0.0, 0.7 * (1 - (since - 0.35) / (STRIKE_S - 0.35)))
        head = self._hammer_head(cx, cy)
        top = QPointF(head.x() + 10, -14)
        gem = QPointF(cx, cy - 36 + 11.5)
        seed = int(self.strike_t * 1000) + (flick % 2 if since < 0.35 else 0)
        draw_bolt(p, bolt_path(top, head, seed, 7, 8, branch=True), a, 2.0, CYAN)
        if since > 0.05:   # the hammer passes the charge on to his helmet gem
            draw_bolt(p, bolt_path(head, gem, seed + 3, 4, 4), a * 0.8, 1.2, CYAN)
        # sparks thrown off where it lands
        if since < 0.5:
            rnd = random.Random(int(self.strike_t * 1000))
            for _ in range(7):
                ang = rnd.uniform(math.pi * 0.9, math.pi * 2.1)
                d = 6 + 26 * (since / 0.5)
                pt = QPointF(gem.x() + d * math.cos(ang), gem.y() + d * math.sin(ang) * 0.7
                             + 14 * (since / 0.5) ** 2)
                p.setPen(Qt.NoPen)
                p.setBrush(_alpha(BOLT if rnd.random() < 0.5 else GOLD, 1 - since / 0.5))
                p.drawEllipse(pt, 1.4, 1.4)

    # ---- the hammer ------------------------------------------------------

    def _hammer_pose(self, cx, cy):
        """Grip position and angle (degrees, 0 = head up)."""
        sp = self.springs
        rm = self.reduced_motion
        raise_ = max(0.0, sp["hraise"].value)
        rest = max(0.0, min(1.0, sp["hrest"].value))
        sway = 0.0 if rm else 7.0 * math.sin(self.t * 1.3)
        float_ = 0.0 if rm else 1.6 * math.sin(self.t * 2.1 + 1.0)
        ang = sway * (1 - rest) - 18 * raise_ + 82 * rest + sp["hflip"].value
        if self.mood == "working" and not rm and not self.offline:
            ang += (self.t * 540.0) % 360.0 * min(1.0, sp["busy"].value * 1.5)   # twirl
        x = cx + 46 - 6 * rest
        y = cy + 18 - 20 * raise_ + float_ * (1 - rest) + 14 * rest
        return x, y, ang

    def _hammer_head(self, cx, cy) -> QPointF:
        x, y, ang = self._hammer_pose(cx, cy)
        a = math.radians(ang)
        return QPointF(x + 16 * math.sin(a), y - 16 * math.cos(a))

    def _hammer(self, p, cx, cy, busy, flick, since_strike):
        x, y, ang = self._hammer_pose(cx, cy)
        dim = self.offline
        charged = max(busy, 1.0 if 0 <= since_strike < 0.9 else 0.0,
                      1.0 if self.t - self.flare_t < 0.6 else 0.0)
        p.save()
        p.translate(x, y)
        p.rotate(ang)
        # shadow-side caps, then the steel head
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(52, 60, 72) if not dim else QColor(40, 44, 52))
        p.drawRoundedRect(QRectF(-13.5, -21, 3, 10), 1, 1)
        p.drawRoundedRect(QRectF(10.5, -21, 3, 10), 1, 1)
        g = QLinearGradient(0, -23, 0, -9)
        g.setColorAt(0, QColor("#F1F5FA") if not dim else QColor(120, 126, 136))
        g.setColorAt(0.5, QColor("#A8B4C3") if not dim else QColor(90, 96, 106))
        g.setColorAt(1, QColor("#4A5464") if not dim else QColor(50, 54, 62))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(28, 34, 42), 0.8))
        p.drawRoundedRect(QRectF(-11, -23, 22, 14), 2.5, 2.5)
        # runes along the head, glowing with charge
        rune = _alpha(BOLT if charged > 0.5 else CYAN, 0.35 + 0.65 * charged) if not dim \
            else QColor(80, 90, 100)
        p.setPen(QPen(rune, 0.9, Qt.SolidLine, Qt.RoundCap))
        for i, (a0, a1, b0, b1) in enumerate(((-7, -19, -7, -13), (-4, -19, -2, -13),
                                              (1, -19, 1, -13), (1, -19, 4, -16),
                                              (6, -19, 6, -13), (6, -16, 8, -13))):
            p.drawLine(QPointF(a0, a1), QPointF(b0, b1))
        # collar, wrapped handle, pommel
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(GOLD) if not dim else QColor(110, 96, 64))
        p.drawRoundedRect(QRectF(-3.2, -9.5, 6.4, 2.6), 0.8, 0.8)
        p.setBrush(QColor(84, 54, 32) if not dim else QColor(60, 48, 40))
        p.drawRoundedRect(QRectF(-1.9, -7, 3.8, 19), 1, 1)
        p.setPen(QPen(QColor(44, 26, 14), 0.7))
        for k in range(5):
            yy = -5.5 + k * 3.6
            p.drawLine(QPointF(-1.9, yy + 1.4), QPointF(1.9, yy))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(GOLD) if not dim else QColor(110, 96, 64))
        p.drawRoundedRect(QRectF(-2.8, 12, 5.6, 3), 1, 1)
        p.restore()

        if self.mood == "thinking" and not self.reduced_motion and busy > 0.2:
            head = self._hammer_head(cx, cy)
            rnd = random.Random(flick * 7)
            for _ in range(2):
                ang2 = rnd.uniform(0, 2 * math.pi)
                end = QPointF(head.x() + 9 * math.cos(ang2), head.y() + 9 * math.sin(ang2))
                draw_bolt(p, bolt_path(head, end, rnd.randint(0, 1 << 20), 3, 2.5), 0.8 * busy,
                          0.8, VOLT)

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

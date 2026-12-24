// Amrit's mascot, the upside-down web-slinger. Drawing code copied from the desktop canvas
// port (git 6c69b17:amrit/robot/ui/robot.js); only the wrapper at the end is new.
"use strict";
(() => {
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---- palette and poses (same values as face.py) --------------------------------------

const CYAN = "#7FE7FF", BOLT = "#FFFFFF", VOLT = "#B38CFF", GOLD = "#FFC94D";
const CRIMSON = "#FF3D5E", SILK = "#F4F6FF", INKC = [14, 8, 16];
const GLOW = {
  idle: "#FF4D6A", listening: "#FF9BAE", thinking: VOLT, working: "#FF4D6A",
  needs_you: GOLD, happy: "#FFFFFF", worried: "#FF9A3D", asleep: "#5B6683",
};
const POSE = {
  idle: [1.00, 1.00, 0.0, 0.0, 0.0], listening: [1.15, 1.05, 0.0, -0.2, 0.0],
  thinking: [0.55, 1.10, -0.5, -0.6, 0.0], working: [0.60, 1.10, 0.0, 0.3, 0.0],
  needs_you: [1.05, 1.00, 0.0, 0.0, 0.0], happy: [1.00, 1.00, 0.0, 0.0, 0.0],
  worried: [0.85, 0.95, 0.0, 0.3, 14.0], asleep: [0.00, 1.00, 0.0, 0.4, 0.0],
};
const BUSY = new Set(["thinking", "working"]);
const ARM = {
  idle: [86, 90, 92, 106], listening: [86, 88, 94, 102], thinking: [84, 96, 76, 100],
  working: [88, 86, 100, 94], needs_you: [90, 84, 102, 72], happy: [90, 82, 102, 70],
  worried: [84, 94, 80, 108], asleep: [76, 98, 78, 116],
};
const STRIKE_S = 0.9, SHIELD_S = 1.4;
const TAU = Math.PI * 2, rad = (d) => d * Math.PI / 180;
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const rnd = (a, b) => a + Math.random() * (b - a);
const pick = (xs) => xs[Math.floor(Math.random() * xs.length)];

function hex(h) {
  h = h.replace("#", "");
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}
function rgba(c, a = 1) {
  const [r, g, b] = Array.isArray(c) ? c : hex(c);
  return `rgba(${r | 0},${g | 0},${b | 0},${clamp(a)})`;
}
const mix = (a, b, t) => a.map((x, i) => x + (b[i] - x) * t);
function seeded(seed) {           // mulberry32: the same seed gives the same splat
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---- drawing helpers -----------------------------------------------------------------

function pen(c, col, w, cap = "round") {
  c.strokeStyle = col; c.lineWidth = w; c.lineCap = cap; c.lineJoin = "round";
}
function ell(c, x, y, rx, ry) { c.beginPath(); c.ellipse(x, y, Math.max(0, rx), Math.max(0, ry), 0, 0, TAU); }
function line(c, a, b) { c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(b[0], b[1]); c.stroke(); }
function poly(c, pts, close = false) {
  c.beginPath();
  pts.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
  if (close) c.closePath();
}

function drawWeb(c, a, b, alpha, sag = 0, width = 1.4) {
  if (alpha <= 0) return;
  const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + sag];
  const path = (mx, my) => { c.beginPath(); c.moveTo(a[0], a[1]); c.quadraticCurveTo(mx, my, b[0], b[1]); };
  pen(c, rgba(CRIMSON, 0.25 * alpha), width * 4); path(mid[0], mid[1]); c.stroke();
  pen(c, rgba(SILK, alpha), width); path(mid[0], mid[1]); c.stroke();
  const dx = b[0] - a[0], dy = b[1] - a[1], n = Math.hypot(dx, dy) || 1;
  const ox = -dy / n * width * 1.2, oy = dx / n * width * 1.2;
  pen(c, rgba(SILK, 0.45 * alpha), width * 0.4);
  for (const s of [-1, 1]) { path(mid[0] + s * ox, mid[1] + s * oy); c.stroke(); }
}

function webSplat(c, ctr, r, alpha, seed) {
  if (alpha <= 0) return;
  const R = seeded(seed), pts = [];
  for (let k = 0; k < 9; k++) {
    const ang = TAU * k / 9 + (R() * 0.3 - 0.15), rr = r * (0.75 + R() * 0.4);
    pts.push([ctr[0] + rr * Math.cos(ang), ctr[1] + rr * Math.sin(ang)]);
  }
  pen(c, rgba(SILK, alpha), 0.9);
  for (const q of pts) line(c, ctr, q);
  for (const f of [0.45, 0.8]) {
    poly(c, pts.map((q) => [ctr[0] + (q[0] - ctr[0]) * f, ctr[1] + (q[1] - ctr[1]) * f]), true);
    c.stroke();
  }
}

// ---- the face ------------------------------------------------------------------------

class Spring {
  constructor(v, k = 170, d = 26) { this.value = this.target = v; this.vel = 0; this.k = k; this.d = d; }
  step(dt) { const a = this.k * (this.target - this.value) - this.d * this.vel; this.vel += a * dt; this.value += this.vel * dt; }
  get settled() { return Math.abs(this.target - this.value) < 0.002 && Math.abs(this.vel) < 0.01; }
}

class Face {
  constructor() {
    Object.assign(this, {
      mood: "idle", badge: 0, timerText: "", privacy: false, offline: false, hover: false,
      t: 0, blink: 0, blinkAt: 2.5, blinkStart: -9, glanceAt: 9, glance: [0, 0], glanceUntil: 0,
      nudgeAt: 0, sparkAt: 3, sparkUntil: -9, strikeT: -9, shieldT: -9, flareT: -9,
    });
    const [e, w, lx, ly, tilt] = POSE.idle;
    this.sp = {
      eye: new Spring(e), eye_w: new Spring(w), look_x: new Spring(lx, 120, 22),
      look_y: new Spring(ly, 120, 22), tilt: new Spring(tilt), bob: new Spring(0, 260, 16),
      busy: new Spring(0, 90, 19), squash: new Spring(0, 300, 18), wing: new Spring(0, 220, 14),
      guard: new Spring(0, 200, 22), orb: new Spring(0, 140, 20), hraise: new Spring(0, 160, 15),
      hflip: new Spring(0, 90, 13), hrest: new Spring(0, 120, 20),
      hx: new Spring(92, 140, 20), hy: new Spring(106, 140, 20),
      ex: new Spring(86, 140, 20), ey: new Spring(90, 140, 20), wave: new Spring(0, 120, 18),
    };
    this.glow = hex(GLOW.idle);
  }

  setMood(m) {
    if (m === this.mood) return;
    this.mood = m;
    if (m === "happy" && !reduced) {
      this.sp.bob.vel = -300; this.sp.squash.vel = 6; this.sp.wing.vel = 9; this.sp.hflip.target += 360;
    }
    if (m === "needs_you") this.nudgeAt = this.t + 0.2;
  }

  strike() {
    this.flareT = this.t;
    if (reduced) return;
    this.strikeT = this.t;
    this.sp.wing.vel = 12; this.sp.squash.vel = -5; this.sp.hraise.vel = 16;
  }

  shield() { this.shieldT = this.t; }

  step(dt) {
    dt = Math.min(dt, 0.05);
    this.t += dt;
    let [e, w, lx, ly, tilt] = POSE[this.mood];
    const sp = this.sp, t = this.t;
    if ((this.mood === "idle" || this.mood === "needs_you") && !reduced) {
      if (t >= this.glanceAt) {
        this.glance = [pick([-0.8, 0.8, -0.5, 0.6]), rnd(-0.3, 0.3)];
        this.glanceUntil = t + rnd(0.9, 1.6);
        this.glanceAt = t + rnd(9, 16);
      }
      if (t < this.glanceUntil) [lx, ly] = this.glance;
    }
    if (BUSY.has(this.mood) && !reduced) lx = 0.75 * Math.sin(t * 2.4);
    if (this.mood !== "asleep") {
      if (t >= this.blinkAt) { this.blinkAt = t + rnd(3, 7); this.blinkStart = t; }
      const bt = t - this.blinkStart;
      this.blink = bt < 0.07 ? bt / 0.07 : bt < 0.19 ? Math.max(0, 1 - (bt - 0.07) / 0.12) : 0;
    }
    if (["idle", "listening", "needs_you"].includes(this.mood) && !reduced && !this.offline && t >= this.sparkAt) {
      this.sparkUntil = t + 0.22;
      this.sparkAt = t + rnd(2.5, 5.5);
    }
    if (this.mood === "needs_you" && !reduced && t >= this.nudgeAt) { sp.bob.vel = -150; this.nudgeAt = t + 6; }

    const guarding = t - this.shieldT < SHIELD_S;
    sp.eye.target = e * (guarding && this.mood !== "asleep" ? 0.55 : 1);
    sp.eye_w.target = w * (guarding ? 1.15 : 1);
    sp.tilt.target = tilt;
    sp.look_x.target = lx; sp.look_y.target = ly;
    sp.busy.target = BUSY.has(this.mood) && !this.offline ? 1 : 0;
    sp.wing.target = this.mood === "happy" ? 0.8 : 0;
    sp.guard.target = guarding ? 1 : 0;
    sp.orb.target = this.hover && !reduced && !this.offline ? 1 : 0;
    sp.bob.target = sp.squash.target = sp.hraise.target = 0;
    sp.hrest.target = this.mood === "asleep" || this.offline ? 1 : 0;
    const arm = ARM[this.offline ? "asleep" : this.mood];
    [sp.ex.target, sp.ey.target, sp.hx.target, sp.hy.target] = arm;
    const waving = (this.mood === "happy" || (this.mood === "needs_you" && (((t - this.nudgeAt) % 6) + 6) % 6 > 4.4)) && !reduced;
    sp.wave.target = waving && !this.offline ? 1 : 0;
    const springs = Object.values(sp);
    for (const s of springs) s.step(dt);
    this.glow = mix(this.glow, hex(GLOW[this.offline ? "asleep" : this.mood]), Math.min(1, dt * 8));

    return (!springs.every((s) => s.settled) || this.blink > 0 || BUSY.has(this.mood)
      || this.mood === "listening" || t < this.glanceUntil + 0.5 || t < this.sparkUntil
      || t - this.strikeT < STRIKE_S || guarding || t - this.flareT < 0.6
      || sp.orb.value > 0.01 || sp.wave.value > 0.02);
  }

  paint(c, w, h) {
    const sp = this.sp, s = Math.min(w / 120, h / 128);
    c.save();
    c.translate((w - 120 * s) / 2, (h - 128 * s) / 2);
    c.scale(s, s);
    const breathe = reduced ? 0 : (this.mood === "asleep" ? 1 : 1.5)
      * Math.sin(this.t * TAU / (this.mood === "asleep" ? 6 : 4));
    const bob = sp.bob.value * 0.1;
    const cx = 60, cy = 64 + bob + breathe, since = this.t - this.strikeT;

    if (since >= 0 && since < 0.5) {                     // strike flash behind it
      const fa = 1 - since / 0.5, g = c.createRadialGradient(cx, cy - 10, 0, cx, cy - 10, 70);
      g.addColorStop(0, rgba(BOLT, 0.55 * fa)); g.addColorStop(0.5, rgba(CYAN, 0.18 * fa)); g.addColorStop(1, rgba(CYAN, 0));
      c.fillStyle = g; ell(c, cx, cy - 10, 70, 66); c.fill();
    }
    const g = c.createRadialGradient(cx, cy, 0, cx, cy, 56);
    g.addColorStop(0, rgba(this.glow, this.mood !== "asleep" ? 0.24 : 0.08)); g.addColorStop(1, rgba(this.glow, 0));
    c.fillStyle = g; ell(c, cx, cy, 56, 52); c.fill();

    const busy = clamp(sp.busy.value), orb = clamp(sp.orb.value), rest = clamp(sp.hrest.value);
    this.webBack(c, cx, cy, busy);
    if (busy > 0.01) this.storm(c, cx, cy, busy, true);
    if (orb > 0.01) this.orb(c, cx, cy, orb, true);
    this.hero(c, bob + breathe, rest);
    if (busy > 0.01) {
      this.storm(c, cx, cy, busy, false);
      if (this.mood === "thinking" && !reduced) this.charge(c, cx, cy, busy);
    }
    if (orb > 0.01) this.orb(c, cx, cy, orb, false);
    if (since >= 0 && since < STRIKE_S) this.strikeShot(c, since);
    if (this.t - this.shieldT < SHIELD_S) this.shieldHex(c, cx, cy, (this.t - this.shieldT) / SHIELD_S);
    if (this.privacy) { c.fillStyle = GOLD; ell(c, 16, 118, 2.6, 2.6); c.fill(); }   // local-only mode
    if (this.mood === "asleep") this.zzz(c, cx, cy);
    if (this.badge) this.badgeDot(c, this.badge);
    if (this.timerText) this.pill(c, this.timerText);
    c.restore();
  }

  trimSuit() {
    const d = this.offline ? 0.55 : 1;
    return {
      red: [216 * d, 34 * d, 54 * d], hi: [255 * d, 96 * d, 110 * d], dark: [50 * d, 54 * d, 70 * d],
      line: rgba([96 * d, 10 * d, 24 * d], 190 / 255),
    };
  }

  webBack(c, cx, cy, busy) {
    const turn = reduced ? 0 : this.t * 12 * busy, a = this.offline ? 0.10 : 0.16 + 0.10 * busy;
    c.save(); c.translate(cx, cy - 4); c.rotate(rad(turn));
    pen(c, rgba(SILK, a), 0.7, "butt");
    const n = 12, R = 56, spokes = [];
    for (let k = 0; k < n; k++) spokes.push([Math.cos(TAU * k / n), Math.sin(TAU * k / n)]);
    for (const [x, y] of spokes) line(c, [0, 0], [R * x, R * y]);
    for (let ring = 1; ring < 6; ring++) {
      const r = R * ring / 5.6;
      poly(c, spokes.concat([spokes[0]]).map(([x, y], k) => [r * x * (k % 2 ? 0.94 : 1), r * y * (k % 2 ? 0.94 : 1)]));
      c.stroke();
    }
    c.restore();
  }

  sway() {
    if (reduced) return 0;
    if (this.mood === "working") return 1.6 * Math.sin(this.t * 3.2);
    if (this.mood === "asleep" || this.offline) return 1.2 * Math.sin(this.t * 0.8);
    return 3 * Math.sin(this.t * 1.25) + 2.5 * this.sp.orb.value * Math.sin(this.t * 2.6);
  }

  freeHand() {
    const sp = this.sp;
    let e = [sp.ex.value, sp.ey.value], h = [sp.hx.value, sp.hy.value];
    const w = clamp(sp.wave.value);
    if (w > 0.01) {
      const ang = rad(-75 + 28 * Math.sin(this.t * 9));
      const wh = [e[0] + 15 * Math.cos(ang), e[1] + 15 * Math.sin(ang)];
      h = [h[0] + (wh[0] - h[0]) * w, h[1] + (wh[1] - h[1]) * w];
    }
    const r = clamp(sp.hraise.value);
    if (r > 0.01) {                                   // flick up and out to shoot web
      e = [e[0] + (90 - e[0]) * r, e[1] + (74 - e[1]) * r];
      h = [h[0] + (106 - h[0]) * r, h[1] + (56 - h[1]) * r];
    }
    return [e, h];
  }

  limb(c, pts, width, col) {
    poly(c, pts);
    pen(c, rgba(INKC), width + 2.4); c.stroke();
    pen(c, rgba(col), width); c.stroke();
  }

  hero(c, oy, rest) {
    const sp = this.sp, { red, hi, dark, line: seam } = this.trimSuit();
    const spread = Math.max(-0.2, sp.wing.value), sq = sp.squash.value * 0.03;
    const kick = reduced || this.mood !== "working" || this.offline ? 0 : Math.sin(this.t * 7);
    const grip = [60, 46 + oy];
    c.save();
    c.translate(60, -4); c.rotate(rad(this.sway())); c.translate(-60, 4);

    // the silk thread: from the top, between the boots, into the gripping hand
    pen(c, rgba(SILK, 0.35), 3); line(c, [60, -6], grip);
    pen(c, rgba(SILK, this.offline ? 0.5 : 0.95), 1.1, "butt"); line(c, [60, -6], grip);
    c.beginPath(); c.moveTo(grip[0], grip[1]); c.quadraticCurveTo(61.5, grip[1] + 4, 60.5, grip[1] + 7); c.stroke();

    c.translate(0, oy);
    c.translate(60, 64); c.scale(1 + sq, 1 - sq); c.translate(-60, -64);

    for (const side of [-1, 1]) {                    // legs: boots up round the thread, knees out
      const k = kick * side;
      const toe = [60 + side * 3.5, 8 + 4 * rest], ankle = [60 + side * 7.5, 22 + 4 * rest];
      const knee = [60 + side * (32 + 6 * spread - 12 * rest), 44 - 6 * spread + 6 * rest + 3 * k];
      const hip = [60 + side * 8, 60];
      this.limb(c, [hip, knee], 8.6, dark);
      this.limb(c, [knee, ankle], 7.6, red);
      c.beginPath();
      c.moveTo(ankle[0], ankle[1]);
      c.lineTo(ankle[0] + side * 3.5, ankle[1] + 1);
      c.quadraticCurveTo(toe[0] + side * 3, toe[1] + 2, toe[0], toe[1]);
      c.quadraticCurveTo(toe[0] - side * 3, toe[1] + 5, ankle[0] - side * 4, ankle[1] - 1);
      c.closePath();
      c.fillStyle = rgba(red); c.fill();
      pen(c, rgba(INKC), 1.4); c.stroke();
      pen(c, seam, 0.7, "butt");
      line(c, [knee[0] * 0.8 + ankle[0] * 0.2, knee[1] * 0.8 + ankle[1] * 0.2], [(knee[0] + ankle[0]) / 2, (knee[1] + ankle[1]) / 2]);
      pen(c, rgba(INKC), 1.2, "butt");
      line(c, [knee[0] - side * 0.5, knee[1] - 4.5], [knee[0] + side * 2.5, knee[1] + 3.5]);
    }

    const shL = [46, 80], shR = [74, 80], elL = [38 + 4 * rest, 62];   // gripping arm
    this.limb(c, [shL, elL, grip], 6.4, red);
    c.fillStyle = rgba(hi); ell(c, grip[0], grip[1], 3.6, 3.4); c.fill();
    pen(c, rgba(INKC), 1.3); c.stroke();

    // torso: waist at the top (upside down), shoulders below
    const torso = () => {
      c.beginPath(); c.moveTo(50, 58); c.lineTo(70, 58);
      c.quadraticCurveTo(76, 68, 77, 80); c.quadraticCurveTo(60, 88, 43, 80); c.quadraticCurveTo(44, 68, 50, 58);
      c.closePath();
    };
    const tg = c.createLinearGradient(46, 60, 76, 84);
    tg.addColorStop(0, rgba(hi)); tg.addColorStop(0.5, rgba(red)); tg.addColorStop(1, rgba(red.map((x) => x * 0.6)));
    torso(); c.fillStyle = tg; c.fill(); pen(c, rgba(INKC), 1.6); c.stroke();
    c.save(); torso(); c.clip();
    c.fillStyle = rgba(dark);
    for (const side of [-1, 1]) {
      poly(c, [[60 + side * 8.5, 56], [60 + side * 22, 56], [60 + side * 22, 90], [60 + side * 17.5, 90], [60 + side * 14, 72]], true);
      c.fill();
    }
    pen(c, seam, 0.6, "butt");
    for (let k = -3; k <= 3; k++) line(c, [60, 74], [60 + k * 6, 56]);
    for (const r of [6, 11]) { ell(c, 60, 74, r * 1.1, r); c.stroke(); }
    c.fillStyle = "rgb(20,12,20)"; c.fillRect(40, 56, 40, 4);
    c.restore();
    const hexa = [];                                  // chest emblem: silver hex, three strands
    for (let i = 0; i < 6; i++) hexa.push([60 + 4.2 * Math.cos(rad(60 * i + 30)), 75 + 4.2 * Math.sin(rad(60 * i + 30))]);
    poly(c, hexa, true); pen(c, "rgb(16,10,18)", 2.4); c.stroke();
    pen(c, this.offline ? "rgb(150,150,160)" : rgba(SILK, 0.95), 1.1, "butt"); c.stroke();
    for (const i of [0, 2, 4]) line(c, [60, 75], hexa[i]);

    const [el, hand] = this.freeHand();               // free arm, fingers spread
    this.limb(c, [shR, el, hand], 6.4, red);
    c.fillStyle = rgba(hi); ell(c, hand[0], hand[1], 3.4, 3.4); c.fill();
    pen(c, rgba(INKC), 1.2); c.stroke();
    const dx = hand[0] - el[0], dy = hand[1] - el[1], ln = Math.hypot(dx, dy) || 1, ux = dx / ln, uy = dy / ln;
    const tips = [-0.7, -0.25, 0.2, 0.65].map((k) => {
      const co = Math.cos(k), si = Math.sin(k), vx = ux * co - uy * si, vy = ux * si + uy * co;
      return [[hand[0] + vx * 2.5, hand[1] + vy * 2.5], [hand[0] + vx * 6, hand[1] + vy * 6]];
    });
    pen(c, rgba(INKC), 2.4); for (const [a, b] of tips) line(c, a, b);
    pen(c, rgba(hi), 1.2); for (const [a, b] of tips) line(c, a, b);

    this.head(c, [60, 98]);
    c.restore();
  }

  head(c, ctr) {
    const { red, hi, line: seam } = this.trimSuit();
    c.save(); c.translate(ctr[0], ctr[1]); c.rotate(rad(180 + 0.4 * this.sway()));
    const mask = () => {
      c.beginPath(); c.moveTo(0, -17);
      c.bezierCurveTo(13, -17, 17, -6, 15, 3); c.bezierCurveTo(13, 12, 6, 17, 0, 17);
      c.bezierCurveTo(-6, 17, -13, 12, -15, 3); c.bezierCurveTo(-17, -6, -13, -17, 0, -17);
      c.closePath();
    };
    const g = c.createRadialGradient(-5, -8, 0, -5, -8, 26);
    g.addColorStop(0, rgba(hi)); g.addColorStop(0.55, rgba(red)); g.addColorStop(1, rgba(red.map((x) => x * 0.55)));
    mask(); c.fillStyle = g; c.fill(); pen(c, rgba(INKC), 1.8); c.stroke();
    c.save(); mask(); c.clip();
    pen(c, seam, 0.6, "butt");
    for (let k = 0; k < 12; k++) line(c, [0, 3], [24 * Math.cos(TAU * k / 12), 3 + 24 * Math.sin(TAU * k / 12)]);
    for (const r of [5, 10, 15]) { ell(c, 0, 3, r, r * 1.05); c.stroke(); }
    c.restore();
    c.fillStyle = `rgba(255,255,255,${this.offline ? 10 / 255 : 26 / 255})`;
    ell(c, -4, -11.5, 6, 3.5); c.fill();
    this.eyes(c, 0, -2.5);
    c.restore();
  }

  eyes(c, cx, cy) {
    const sp = this.sp, open = Math.max(0, sp.eye.value * (1 - this.blink)), ew = 10.5 * sp.eye_w.value;
    const lx = -sp.look_x.value * 1.6, ly = sp.look_y.value * 1.2;      // face is upside down
    const flare = this.t - this.flareT < 0.6;
    const col = this.offline ? [110, 120, 150] : flare ? hex(BOLT) : this.glow;
    const tilt = sp.tilt.value, guard = sp.guard.value, glint = this.t < this.sparkUntil;
    for (const side of [-1, 1]) {
      c.save();
      c.translate(cx + side * 6.8, cy);
      c.rotate(rad(side * (-22 + tilt * 0.8 + 10 * guard)));
      if (this.mood === "happy") {
        const arc = () => { c.beginPath(); c.moveTo(-5, 2); c.quadraticCurveTo(0, -4.5, 5, 2); };
        arc(); pen(c, rgba(INKC), 4.2); c.stroke();
        arc(); pen(c, "#FFFFFF", 2); c.stroke();
      } else if (open < 0.12) {
        pen(c, rgba(INKC), 3.2); line(c, [-5, 0.5], [5, 0.5]);
        pen(c, rgba(col, 0.8), 1.2); line(c, [-4.5, 0.5], [4.5, 0.5]);
      } else {
        const h = 8.4 * open;
        ell(c, 0, 0, ew / 2 + 1, h / 2 + 1); c.fillStyle = "rgb(10,6,12)"; c.fill();
        pen(c, "rgb(10,6,12)", 2.2); c.stroke();
        const lg = c.createRadialGradient(lx, ly, 0, lx, ly, ew * 0.62);
        lg.addColorStop(0, "#FFFFFF"); lg.addColorStop(0.5, rgba(mix([255, 255, 255], col, 0.35))); lg.addColorStop(1, rgba(col));
        ell(c, 0, 0, ew / 2, h / 2); c.fillStyle = lg; c.fill();
      }
      if (glint && side > 0) {
        const k = 1 - Math.abs((this.sparkUntil - this.t) / 0.22 * 2 - 1), gx = ew / 2 - 1, gy = -4;
        pen(c, rgba("#FFFFFF", k), 1);
        line(c, [gx - 3.5 * k, gy], [gx + 3.5 * k, gy]);
        line(c, [gx, gy - 3.5 * k], [gx, gy + 3.5 * k]);
      }
      c.restore();
    }
  }

  storm(c, cx, cy, busy, back) {
    // busy: a ring of silk spun round it (back half behind the figure, front half over)
    const rx = 56, ry = 16, speed = this.mood === "working" ? 380 : 200;
    const ang = reduced ? 35 : (this.t * speed) % 360, head = this.glow;
    c.save(); c.translate(cx, cy + 10); c.rotate(rad(-10));
    c.beginPath(); back ? c.rect(-80, -40, 160, 40) : c.rect(-80, 0, 160, 40); c.clip();
    pen(c, rgba(SILK, 0.35 * busy), 1, "butt"); c.setLineDash([4, 2]); ell(c, 0, 0, rx, ry); c.stroke(); c.setLineDash([]);
    c.save(); c.scale(1, -1);                        // Qt's conical gradient runs counter-clockwise
    const cg = c.createConicGradient(rad(ang), 0, 0);
    cg.addColorStop(0, rgba(SILK, busy)); cg.addColorStop(0.5, "rgba(0,0,0,0)");
    cg.addColorStop(0.6, rgba(head, 0)); cg.addColorStop(0.85, rgba(head, 0.8 * busy)); cg.addColorStop(1, rgba(SILK, busy));
    c.strokeStyle = cg; c.lineWidth = 2.2; c.lineCap = "round"; ell(c, 0, 0, rx, ry); c.stroke();
    c.restore();
    if (!reduced) {
      const a = rad(ang), hp = [rx * Math.cos(a), -ry * Math.sin(a)];
      pen(c, rgba(SILK, 0.6 * busy), 0.8, "butt"); line(c, [0, -ry - 4], hp);
      c.fillStyle = rgba(head, 0.35 * busy); ell(c, hp[0], hp[1], 6, 6); c.fill();
      c.fillStyle = rgba(SILK, busy); ell(c, hp[0], hp[1], 2.4, 2.4); c.fill();
    }
    c.restore();
  }

  charge(c, cx, cy, busy) {                          // thinking: strands drawn in, quivering
    const n = 10;
    for (let i = 0; i < n; i++) {
      const f = (this.t * 0.7 + i / n) % 1, ang = i * (TAU / n) + this.t * 0.3;
      const r0 = 62 * (1 - f) + 30, r1 = 62 * (1 - f) + 18, a = busy * Math.min(1, f * 2) * (1 - f) * 2;
      const mr = (r0 + r1) / 2, wob = 2.5 * Math.sin(this.t * 20 + i);
      c.beginPath();
      c.moveTo(cx + r0 * Math.cos(ang), cy + r0 * Math.sin(ang) * 0.85);
      c.quadraticCurveTo(cx + mr * Math.cos(ang) + wob, cy + mr * Math.sin(ang) * 0.85 - wob,
        cx + r1 * Math.cos(ang), cy + r1 * Math.sin(ang) * 0.85);
      pen(c, rgba(i % 2 ? SILK : this.glow, a), 1); c.stroke();
    }
  }

  orb(c, cx, cy, orb, back) {                        // hover: a ball of web orbits it
    const rx = 48, ry = 11;
    for (let i = 0; i < 5; i++) {
      const a = this.t * 6 - i * 0.18, x = rx * Math.cos(a), y = ry * Math.sin(a);
      if ((y < 0) !== back) continue;
      const px = cx + x, py = cy + 24 + y;
      if (i === 0) {
        c.fillStyle = rgba(this.glow, 0.3 * orb); ell(c, px, py, 8, 8); c.fill();
        pen(c, rgba(SILK, orb), 0.8, "butt");
        for (let k = 0; k < 4; k++) {
          const g = Math.PI * k / 4 + this.t * 3;
          line(c, [px - 4 * Math.cos(g), py - 4 * Math.sin(g)], [px + 4 * Math.cos(g), py + 4 * Math.sin(g)]);
        }
        ell(c, px, py, 2.6, 2.6); c.stroke();
      } else {
        c.fillStyle = rgba(SILK, 0.4 * (1 - i / 5) * orb); ell(c, px, py, 1.8 - i * 0.25, 1.8 - i * 0.25); c.fill();
      }
    }
  }

  strikeShot(c, since) {                             // a task finished: shoots a line of web
    const start = this.freeHand()[1], end = [60 + 58, -14];
    const grow = Math.min(1, since / 0.14);
    const fade = since < 0.5 ? 1 : Math.max(0, 1 - (since - 0.5) / (STRIKE_S - 0.5));
    const tip = [start[0] + (end[0] - start[0]) * grow, start[1] + (end[1] - start[1]) * grow];
    drawWeb(c, start, tip, fade, 3 * (1 - grow), 1.8);
    if (grow >= 1) webSplat(c, end, 9, fade, Math.floor(this.strikeT * 1000));
  }

  shieldHex(c, cx, cy, f) {                          // guarding: a gold hex pulses out
    let r, a;
    if (reduced) { r = 54; a = 0.6 * (1 - f); } else { const e = 1 - (1 - f) ** 3; r = 44 + 16 * e; a = (1 - f) ** 1.5; }
    const hexa = [];
    for (let i = 0; i < 6; i++) hexa.push([cx + r * Math.cos(rad(60 * i + 30)), cy + r * 0.92 * Math.sin(rad(60 * i + 30))]);
    poly(c, hexa, true); c.fillStyle = rgba(GOLD, 0.08 * a); c.fill();
    pen(c, rgba(GOLD, 0.9 * a), 2); c.stroke();
    poly(c, hexa.map(([x, y]) => [cx + (x - cx) * 0.82, cy + (y - cy) * 0.82]), true);
    pen(c, rgba("#FFE9A8", 0.45 * a), 1, "butt"); c.stroke();
  }

  zzz(c, cx, cy) {
    for (let i = 0; i < 3; i++) {
      const ph = (this.t * (reduced ? 0 : 0.3) + i / 3) % 1;
      c.font = `600 ${((7 + 4 * ph) | 0) * 1.333}px "Segoe UI Variable Display", "Segoe UI"`;
      c.fillStyle = `rgba(150,160,190,${0.9 * (1 - ph)})`;
      c.fillText("z", cx + 32 + 10 * ph, cy - 32 - 22 * ph);
    }
  }

  badgeDot(c, n) {
    const txt = n < 100 ? String(n) : "99", wd = txt.length === 1 ? 18 : 24;
    c.beginPath(); c.roundRect(98 - wd / 2, 18, wd, 18, 9);
    c.fillStyle = GOLD; c.fill(); pen(c, "rgb(12,18,40)", 2); c.stroke();
    c.font = '600 10.7px "Segoe UI Variable Text", "Segoe UI"';
    c.fillStyle = "rgb(40,26,0)"; c.textAlign = "center"; c.textBaseline = "middle";
    c.fillText(txt, 98, 27.5);
    c.textAlign = "start"; c.textBaseline = "alphabetic";
  }

  pill(c, text) {
    c.beginPath(); c.roundRect(2, 108, 42, 18, 9);
    c.fillStyle = "rgba(12,18,40,.94)"; c.fill(); pen(c, rgba(CYAN, 0.25), 1); c.stroke();
    c.font = '600 10.7px "Segoe UI Variable Text", "Segoe UI"';
    c.fillStyle = CYAN; c.textAlign = "center"; c.textBaseline = "middle";
    c.fillText(text, 23, 117.5);
    c.textAlign = "start"; c.textBaseline = "alphabetic";
  }
}

// Draws on a canvas while visible: 30 fps moving, 12 fps at rest, 6 fps asleep. With reduced
// motion the springs jump to their pose and it repaints only when something changes.
window.AmritRobot = (canvas) => {
  const face = new Face(), ctx = canvas.getContext("2d");
  let timer = 0, last = 0, running = false;
  function draw() {
    const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    face.paint(ctx, w, h);
  }
  function tick() {
    if (!running) return;
    const now = performance.now() / 1000, moving = face.step(Math.min(now - last, 0.05));
    last = now;
    draw();
    timer = setTimeout(tick, face.mood === "asleep" ? 166 : moving ? 33 : 83);
  }
  function still() {
    for (let i = 0; i < 120; i++) face.step(0.05);
    face.blink = 0;
    draw();
  }
  return {
    set(mood, opts = {}) {
      face.setMood(mood);
      Object.assign(face, opts);
      if (running && reduced) still();
    },
    strike() { face.strike(); if (running && reduced) still(); },
    shield() { face.shield(); if (running && reduced) still(); },
    start() {
      if (running) return;
      running = true;
      if (reduced) { still(); return; }
      last = performance.now() / 1000;
      tick();
    },
    stop() { running = false; clearTimeout(timer); },
  };
};
})();

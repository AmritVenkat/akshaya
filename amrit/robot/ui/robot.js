// Amrit's floating robot for the Tauri app: the face.py drawing ported to canvas, plus the
// live status chip, the ring menu and drag. It reaches the daemon only through the app's
// allow-listed `request` command; window moves go through the app's robot_* commands.
// Motion follows face.py: springs for state changes, linear for constant motion, quiet idle,
// and reduced motion (Windows "Show animations" off) drops movement but keeps the moods.
"use strict";

const T = window.__TAURI__;
const invoke = T.core.invoke;
const wv = T.webviewWindow.getCurrentWebviewWindow();
const BOT = "Amrit";
const ROBOT = 140;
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

// ---- daemon link -----------------------------------------------------------------------

const STREAMING = new Set(["chunk", "event", "heartbeat"]);
const waiting = new Map();
let rid = 0;
function call(method, params = {}) {
  return new Promise((res) => {
    const id = "robot" + ++rid;
    waiting.set(id, res);
    invoke("request", { rid: id, method, params: JSON.stringify(params) }).catch((e) => {
      waiting.delete(id);
      res({ type: "error", message: String(e) });
    });
  });
}

// ---- the robot -------------------------------------------------------------------------

const face = new Face();
const cv = document.getElementById("robot"), ctx = cv.getContext("2d");
const chipEl = document.getElementById("chip"), chipText = document.getElementById("chipText");
const chipSecs = document.getElementById("chipSecs"), spin = document.getElementById("spin");
const noteEl = document.getElementById("note"), menuCv = document.getElementById("menu");
const TRANSIENT = { happy: 2.5, worried: 4.0 };
const WORK_TYPES = new Set(["user_input", "plan", "tool_call", "tool_result", "file_read", "file_write",
  "approval_answer", "model_call"]);
let st = {}, online = false, transient = null, lastType = "", lastState = 0;
let mode = "compact";              // compact | chip | menu

function sizeCanvas(el, w, h) {
  const d = devicePixelRatio || 1;
  el.width = Math.round(w * d); el.height = Math.round(h * d);
  el.style.width = w + "px"; el.style.height = h + "px";
  return d;
}
let dpr = sizeCanvas(cv, ROBOT, ROBOT);

function mood() {
  const now = Date.now() / 1000;
  if (transient && now < transient[1]) return transient[0];
  if (chip.visible && chip.state === "busy")
    return ["tool_call", "tool_result", "file_read", "file_write"].includes(lastType) ? "working" : "thinking";
  if (!online || st.night || st.focus) return "asleep";
  if (st.worried) return "worried";
  if (st.pending) return "needs_you";
  return "idle";
}
function flash(m, secs) { transient = [m, Date.now() / 1000 + (secs || TRANSIENT[m] || 3)]; }

// ---- window frame: the window grows round the robot for the chip and the menu ------------

let frameBusy = Promise.resolve();
function frame(next, l = 0, t = 0, r = 0, b = 0, anchor = "a-center") {
  frameBusy = frameBusy.then(async () => {
    if (anchor) { document.body.classList.remove("a-center", "a-left", "a-right"); document.body.classList.add(anchor); }
    mode = next;
    try { await invoke("robot_frame", { l, t, r, b }); } catch (_) { /* window closing */ }
  });
  return frameBusy;
}
async function room() {
  try { return await invoke("robot_room"); } catch (_) { return { left: 999, right: 0, top: 0, bottom: 0 }; }
}

// ---- status chip: what Amrit is doing right now ----------------------------------------

const measure = document.createElement("canvas").getContext("2d");
measure.font = '500 12px "Segoe UI Variable Text", "Segoe UI"';
const chip = {
  visible: false, state: "busy", text: "", started: 0, lastEvent: 0, steps: 0, lastType: "",
  hideAt: 0, side: "left", width: 0, sayUntil: 0, input: false,

  async show(text, state) {
    this.text = text; this.state = state;
    chipText.textContent = text;
    chipEl.classList.toggle("input", this.input);
    const w = this.input ? 340 : 22 + 8 + Math.min(measure.measureText(text).width, 300) + 8 + 34 + 22;
    if (!this.visible || Math.abs(w - this.width) > 1) {
      if (mode === "menu") return;
      if (!this.visible) {
        const rm = await room();
        this.side = rm.left > w + 12 ? "left" : "right";
      }
      this.width = w;
      chipEl.style.width = w + "px";
      const anchor = this.side === "left" ? "a-right" : "a-left";
      await frame("chip", this.side === "left" ? w - 6 : 0, 0, this.side === "left" ? 0 : w - 6, 0, anchor);
    }
    if (!this.visible) {
      this.visible = true;
      chipEl.hidden = false;
      requestAnimationFrame(() => chipEl.classList.add("show"));
    }
  },

  async hide() {
    if (!this.visible) return;
    this.visible = false; this.hideAt = 0; this.input = false;
    chipEl.classList.remove("show");
    noteEl.hidden = true; chipText.hidden = false; chipSecs.hidden = false; spin.hidden = false;
    await new Promise((r) => setTimeout(r, 200));
    if (this.visible) return;
    chipEl.hidden = true;
    if (mode === "chip") await frame("compact", 0, 0, 0, 0, null);
  },

  onEvent(ev) {
    const t = ev.type;
    if (!WORK_TYPES.has(t) && t !== "error") return;
    const now = Date.now() / 1000;
    if (this.state !== "busy" || !this.visible) { this.started = now; this.steps = 0; }
    this.steps += 1; this.lastEvent = now; this.lastType = t; this.hideAt = 0; this.sayUntil = 0;
    this.show(ev.human || t, t === "error" ? "error" : "busy");
  },

  say(text, secs = 4) {
    if (this.input) return;
    this.sayUntil = Date.now() / 1000 + secs;
    this.hideAt = this.sayUntil;
    this.show(text, "say");
  },

  tick() {
    if (!this.visible) return;
    const now = Date.now() / 1000, quiet = now - this.lastEvent;
    const settle = ["model_call", "approval_answer"].includes(this.lastType) ? 1.2 : 4.0;
    if (this.state === "busy" && quiet > settle) {
      this.hideAt = now + 2.5;
      this.show("Done", "done");
      strike();
    }
    if (this.state === "error" && !this.hideAt) this.hideAt = now + 6;
    if (this.hideAt && now >= this.hideAt && !this.input) this.hide();
    chipSecs.textContent = this.state === "busy" ? `${Math.max(0, Math.round(now - this.started))}s` : "";
    drawSpinner(this.state);
  },
};

function drawSpinner(state) {
  const d = 2, c = spin.getContext("2d");
  if (spin.width !== 22 * d) { spin.width = spin.height = 22 * d; spin.style.width = spin.style.height = "22px"; }
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, 22, 22);
  if (state === "busy") {
    const a = reduced ? 0 : (Date.now() / 1000 * TAU) % TAU;
    pen(c, "rgba(255,255,255,.12)", 2); ell(c, 11, 11, 7, 7); c.stroke();
    pen(c, "#FF5A78", 2); c.beginPath(); c.arc(11, 11, 7, a, a + 1.9); c.stroke();
  } else if (state === "done") {
    pen(c, "#7FE7FF", 2); poly(c, [[6.5, 11.5], [9.8, 14.5], [15.5, 7.5]]); c.stroke();
  } else if (state === "error") {
    pen(c, "#FF8A7A", 2); line(c, [11, 6], [11, 12.5]); c.fillStyle = "#FF8A7A"; ell(c, 11, 15.8, 1.2, 1.2); c.fill();
  } else {
    c.fillStyle = "#FF5A78"; ell(c, 11, 11, 3, 3); c.fill();
  }
}

chipEl.addEventListener("click", () => { if (!chip.input) openTab("activity"); });

// quick note: one line typed into the chip
async function quickNote() {
  chip.input = true; chip.hideAt = 0;
  chipText.hidden = true; chipSecs.hidden = true; spin.hidden = true; noteEl.hidden = false;
  noteEl.value = "";
  await chip.show("", "say");
  try { await wv.setFocus(); } catch (_) { /* ok */ }
  noteEl.focus();
}
noteEl.addEventListener("keydown", async (e) => {
  if (e.key === "Escape") { chip.input = false; chip.hide(); }
  if (e.key !== "Enter") return;
  const text = noteEl.value.trim();
  chip.input = false;
  noteEl.hidden = true; chipText.hidden = false; spin.hidden = false; chipSecs.hidden = false;
  if (!text) { chip.hide(); return; }
  const r = await call("capture", { text });
  chip.say(r.message || "Saved.", 4);
});
noteEl.addEventListener("blur", () => { if (chip.input) { chip.input = false; chip.hide(); } });

// ---- strike, events, state ---------------------------------------------------------------

function strike() { face.strike(); }

function fresh(ev) {
  const ts = Date.parse(ev.ts || "");
  return !Number.isNaN(ts) && Date.now() - ts < 10000;
}

function onEvent(ev) {
  if (!fresh(ev)) return;                // backlog: the window shows it, the robot doesn't act
  const t = ev.type, d = ev.data || {};
  chip.onEvent(ev);
  lastType = t;
  if (t === "approval_requested" || (t === "approval_answer" && (ev.summary || "").startsWith("NO"))) face.shield();
  if (t === "approval_requested") st.pending = (st.pending || 0) + 1;
  if (t === "error" || (ev.ok === false && t !== "tool_result")) flash("worried");
  if (t === "approval_answer" || (t === "file_write" && ev.trigger !== "system")) flash("happy");
  if (t === "system" && "timer_done" in d) {
    if (d.timer_done) { flash("happy", 4); chip.say(`Time's up: ${d.label || "timer"}. Nice work!`, 10); }
    st.timer = null;
  }
}

function setOnline(ok) {
  online = ok;
  face.offline = !ok;
  cv.title = ok ? `${BOT} · click for menu, drag to move` : `${BOT} isn't running · click to start it`;
}

// ---- ring menu (port of radial.py) -------------------------------------------------------

const SIZE = 580, R_OUT = 166, R_IN = 100, BTN = 20, HALF = (SIZE - ROBOT) / 2;
const menu = { open: false, items: [], nMain: 0, pos: [], hover: -1, t0: 0, closing: 0, facing: -Math.PI / 2, status: "" };
const back = (x) => { const c1 = 1.4; x -= 1; return 1 + (c1 + 1) * x ** 3 + c1 * x ** 2; };   // ease-out-back

function item(icon, label, action, hint = "", accent = false) { return { icon, label, action, hint, accent }; }

function menuItems() {
  const pending = st.pending | 0, timer = st.timer, priv = !!st.privacy;
  const timerText = face.timerText;
  menu.status = !online ? "Not running" : chip.visible && chip.state === "busy" ? chip.text
    : timer ? `Focus: ${timer.label} · ${timerText} left` : pending ? `${pending} waiting for your yes or no`
      : "Ready" + (priv ? " · local only" : "");
  const main = [
    item("\uE945", `Open ${BOT}`, () => openTab("core")),
    item("\uE8BD", "Chat", () => openTab("chat")),
    item("\uE715", "Inbox", () => openTab("inbox"), pending ? String(pending) : ""),
    item("\uE787", "Forecast", () => openTab("today")),
    item("\uE77B", "Profile", () => openTab("profile")),
    item("\uE8B7", "Vault", () => openTab("vault")),
    item("\uE81C", "Activity", () => openTab("activity")),
    item("\uE8D7", "Access", () => openTab("access")),
    item("\uED1A", "Hide for an hour", () => invoke("robot_hide", { minutes: 60 })),
    item("\uE7E8", "Close robot", () => invoke("robot_close"), "tray icon brings it back"),
  ];
  const quick = online ? [] : [item("\uE768", `Start ${BOT}`, startDaemon, "", true)];
  quick.push(
    timer ? item("\uE71A", "Stop focus", () => call("timer", { action: "stop" }), timerText)
      : item("\uE916", "Focus 25 min", focus25, "mutes alerts"),
    item("\uE720", `Talk to ${BOT}`, () => chip.say("Voice isn't in the new app yet. Use: amrit start --qt", 8)),
    item("\uE70F", "Quick note", quickNote),
    item(priv ? "\uE785" : "\uE72E", priv ? "Use cloud again" : "Local only",
      () => call("privacy", { on: !priv }).then(refreshState), priv ? "" : "AI stays on this laptop", priv),
  );
  menu.nMain = main.length;
  return main.concat(quick);
}

function arc(c, r, n, span) {
  if (n <= 0) return [];
  const angles = n === 1 ? [menu.facing] : [...Array(n).keys()].map((i) => menu.facing - span / 2 + span * i / (n - 1));
  return angles.map((a) => [c + r * Math.cos(a), c + r * Math.sin(a)]);
}

async function openMenu() {
  if (menu.open) return;
  if (chip.visible) { chip.input = false; await chip.hide(); }
  const rm = await room();
  const dx = (rm.right - rm.left) / 2, dy = (rm.bottom - rm.top) / 2;
  menu.facing = dx || dy ? Math.atan2(dy, dx) : -Math.PI / 2;       // face the middle of the screen
  menu.items = menuItems();
  const nIn = menu.items.length - menu.nMain, c = SIZE / 2;
  menu.pos = arc(c, R_OUT, menu.nMain, rad(Math.max(150, (menu.nMain - 1) * 17)))
    .concat(arc(c, R_IN, nIn, rad(Math.max(96, (nIn - 1) * 30))));
  menu.hover = -1; menu.closing = 0; menu.open = true;
  await frame("menu", HALF, HALF, HALF, HALF, "a-center");
  sizeCanvas(menuCv, SIZE, SIZE);
  menuCv.hidden = false;
  menu.t0 = performance.now() / 1000;
  try { await wv.setFocus(); } catch (_) { /* ok */ }
  kick();
}

async function closeMenu(run) {
  if (!menu.open) return;
  if (!run && !reduced && !menu.closing) { menu.closing = performance.now() / 1000; kick(); return; }
  menu.open = false; menu.closing = 0;
  menuCv.hidden = true;
  await frame("compact", 0, 0, 0, 0, null);
  if (run) setTimeout(run, 0);
}

function progress(i, now) {
  if (reduced) return 1;
  return clamp((now - menu.t0 - 0.03 * i) / 0.26);
}

function paintMenu(now) {
  const d = devicePixelRatio || 1, c = menuCv.getContext("2d"), C = SIZE / 2;
  c.setTransform(d, 0, 0, d, 0, 0);
  c.clearRect(0, 0, SIZE, SIZE);
  let fade = 1;
  if (menu.closing) {
    fade = 1 - (now - menu.closing) / 0.16;
    if (fade <= 0) { closeMenu(); return; }
  }
  c.globalAlpha = fade;
  const el = now - menu.t0, ring = reduced ? 1 : clamp(el / 0.3), spinA = reduced ? 0 : el * 14;
  // backdrop: a dark disc with a turning tick ring and faint web spokes
  const g = c.createRadialGradient(C, C, 0, C, C, R_OUT + 34);
  g.addColorStop(0, "rgba(6,8,18,.0)"); g.addColorStop(0.3, "rgba(6,8,18,.72)"); g.addColorStop(1, "rgba(6,8,18,.86)");
  c.fillStyle = g; ell(c, C, C, (R_OUT + 34) * ring, (R_OUT + 34) * ring); c.fill();
  pen(c, "rgba(255,77,106,.35)", 1, "butt");
  c.beginPath(); c.arc(C, C, R_OUT + 30, 0, TAU * ring); c.stroke();
  c.save(); c.translate(C, C); c.rotate(rad(spinA));
  pen(c, "rgba(244,246,255,.18)", 1, "butt");
  for (let k = 0; k < 60; k++) {
    const a = TAU * k / 60, r0 = R_OUT + 30, r1 = R_OUT + (k % 10 === 0 ? 36 : 33);
    line(c, [r0 * Math.cos(a), r0 * Math.sin(a)], [r1 * Math.cos(a), r1 * Math.sin(a)]);
  }
  pen(c, "rgba(255,77,106,.5)", 2, "butt");
  c.beginPath(); c.arc(0, 0, R_OUT + 22, 0, rad(70)); c.stroke();
  c.beginPath(); c.arc(0, 0, R_OUT + 22, rad(180), rad(250)); c.stroke();
  c.restore();
  pen(c, "rgba(244,246,255,.06)", 1, "butt");
  for (let k = 0; k < 16; k++) {
    const a = TAU * k / 16;
    line(c, [C + 66 * Math.cos(a), C + 66 * Math.sin(a)], [C + (R_OUT + 30) * Math.cos(a) * ring, C + (R_OUT + 30) * Math.sin(a) * ring]);
  }
  // links from Amrit to each button
  menu.pos.forEach(([x, y], i) => {
    const t = back(progress(i, now)), qx = C + (x - C) * t, qy = C + (y - C) * t;
    const dd = Math.hypot(qx - C, qy - C) || 1;
    pen(c, i === menu.hover ? "rgba(255,77,106,.35)" : "rgba(255,77,106,.11)", 1, "butt");
    if (i !== menu.hover) c.setLineDash([4, 2]);
    line(c, [C + (qx - C) / dd * 62, C + (qy - C) / dd * 62], [C + (qx - C) / dd * (dd - BTN), C + (qy - C) / dd * (dd - BTN)]);
    c.setLineDash([]);
  });
  // buttons
  menu.items.forEach((it, i) => {
    const pr = progress(i, now);
    if (pr <= 0) return;
    const t = back(pr), [x, y] = menu.pos[i], qx = C + (x - C) * t, qy = C + (y - C) * t;
    const hov = i === menu.hover, r = BTN * (hov ? 1.14 : 1) * (0.6 + 0.4 * Math.min(1, pr * 1.4));
    const acc = it.accent ? hex(GOLD) : hex(CYAN);
    c.globalAlpha = fade * Math.min(1, pr * 2);
    if (hov) { c.fillStyle = rgba(acc, 55 / 255); ell(c, qx, qy, r + 7, r + 7); c.fill(); }
    ell(c, qx, qy, r, r);
    c.fillStyle = hov ? rgba(acc, 60 / 255) : "rgba(12,18,40,.96)"; c.fill();
    pen(c, hov ? rgba(acc) : rgba(acc, 120 / 255), hov ? 1.6 : 1.1); c.stroke();
    c.font = '16px "Segoe Fluent Icons", "Segoe MDL2 Assets"';
    c.fillStyle = hov ? "#EAF6FF" : rgba(acc); c.textAlign = "center"; c.textBaseline = "middle";
    c.fillText(it.icon, qx, qy + 1);
    if (/^\d+$/.test(it.hint)) {
      const bx = qx + r * 0.72, by = qy - r * 0.72;
      ell(c, bx, by, 8, 8); c.fillStyle = GOLD; c.fill(); pen(c, "rgb(3,8,14)", 1.5); c.stroke();
      c.font = '700 10.7px "Segoe UI Variable Text", "Segoe UI"'; c.fillStyle = "rgb(40,26,0)";
      c.fillText(it.hint.slice(0, 2), bx, by + 0.5);
    }
  });
  c.globalAlpha = fade;
  // readout: the hovered button's name (and hint), or Amrit's status
  let text = BOT.toUpperCase(), sub = menu.status, colr = "#EAF6FF";
  if (menu.hover >= 0) {
    const it = menu.items[menu.hover];
    text = it.label.toUpperCase(); sub = it.hint && !/^\d+$/.test(it.hint) ? it.hint : ""; colr = it.accent ? GOLD : "#EAF6FF";
  }
  const ax = clamp(C + (R_OUT + 72) * Math.cos(menu.facing), 110, SIZE - 110);
  const ay = clamp(C + (R_OUT + 72) * Math.sin(menu.facing), 30, SIZE - 40);
  c.font = '600 14.7px "Segoe UI Variable Display", "Segoe UI"';
  c.letterSpacing = "2px";
  const tw = c.measureText(text).width;
  c.font = '12px "Segoe UI Variable Text", "Segoe UI"';
  c.letterSpacing = "1px";
  const w = Math.min(Math.max(tw, c.measureText(sub).width) + 28, 220), h = sub ? 40 : 26;
  c.beginPath(); c.roundRect(ax - w / 2, ay - 20, w, h, 4);
  c.fillStyle = "rgba(12,18,40,.96)"; c.fill(); pen(c, "rgba(255,77,106,.47)", 1); c.stroke();
  c.textAlign = "center"; c.textBaseline = "middle";
  c.font = '600 14.7px "Segoe UI Variable Display", "Segoe UI"'; c.letterSpacing = "2px"; c.fillStyle = colr;
  c.fillText(text, ax, ay - 7);
  if (sub) {
    c.font = '12px "Segoe UI Variable Text", "Segoe UI"'; c.letterSpacing = "1px"; c.fillStyle = "rgb(127,149,168)";
    let s = sub;
    while (s.length > 1 && c.measureText(s).width > w - 16) s = s.slice(0, -2) + "…";
    c.fillText(s, ax, ay + 10);
  }
  c.letterSpacing = "0px"; c.textAlign = "start"; c.textBaseline = "alphabetic"; c.globalAlpha = 1;
}

function menuHit(x, y) {
  return menu.pos.findIndex(([px, py]) => Math.hypot(x - px, y - py) <= BTN + 6);
}
menuCv.addEventListener("pointermove", (e) => {
  const h = menuHit(e.offsetX, e.offsetY);
  if (h !== menu.hover) { menu.hover = h; menuCv.style.cursor = h >= 0 ? "pointer" : "default"; kick(); }
});
menuCv.addEventListener("pointerdown", (e) => { if (menuHit(e.offsetX, e.offsetY) < 0 && !overRobot(e)) closeMenu(); });
menuCv.addEventListener("pointerup", (e) => {
  const i = menuHit(e.offsetX, e.offsetY);
  if (i >= 0) closeMenu(menu.items[i].action);
});
function overRobot(e) { const r = cv.getBoundingClientRect(); return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom; }
addEventListener("keydown", (e) => {
  if (!menu.open) return;
  const n = menu.items.length;
  if (e.key === "Escape") closeMenu();
  else if (["ArrowRight", "ArrowDown"].includes(e.key) || (e.key === "Tab" && !e.shiftKey)) { menu.hover = (menu.hover + 1) % n; e.preventDefault(); }
  else if (["ArrowLeft", "ArrowUp"].includes(e.key) || (e.key === "Tab" && e.shiftKey)) { menu.hover = (menu.hover - 1 + n) % n; e.preventDefault(); }
  else if (["Enter", " "].includes(e.key) && menu.hover >= 0) closeMenu(menu.items[menu.hover].action);
  kick();
});
wv.onFocusChanged(({ payload }) => { if (!payload && menu.open) closeMenu(); });

// ---- actions ------------------------------------------------------------------------------

function openTab(tab) { invoke("open_tab", { tab }).catch(() => {}); }
function startDaemon() { invoke("start_daemon").catch(() => {}); chip.say(`Starting ${BOT}…`, 3); }
async function focus25() {
  const r = await call("timer", { action: "start", minutes: 25, label: "Focus", focus: true, by: "robot" });
  chip.say(r.type === "timer" ? "Focus for 25 min. Alerts are muted." : r.message || "error", 4);
  refreshState();
}
async function refreshState() {
  const s = await call("robot_state");
  if (s.type === "robot") { st = s; setOnline(true); lastState = Date.now(); }
}

// ---- mouse: click for the menu, drag to move ------------------------------------------------

let press = null;
cv.addEventListener("pointerdown", (e) => {
  if (e.button === 0) press = { x: e.screenX, y: e.screenY, dragged: false };
});
cv.addEventListener("pointermove", (e) => {
  if (!press || press.dragged || !(e.buttons & 1) || mode !== "compact") return;
  if (Math.abs(e.screenX - press.x) + Math.abs(e.screenY - press.y) > 3) {
    press.dragged = true;
    wv.startDragging().catch(() => {});
  }
});
cv.addEventListener("pointerup", (e) => {
  if (e.button !== 0 || !press) return;
  const dragged = press.dragged;
  press = null;
  if (dragged) return;
  if (menu.open) closeMenu(); else openMenu();
});
cv.addEventListener("contextmenu", (e) => { e.preventDefault(); menu.open ? closeMenu() : openMenu(); });
cv.addEventListener("pointerenter", () => { face.hover = true; kick(); });
cv.addEventListener("pointerleave", () => { face.hover = false; press = press && press.dragged ? press : null; });

// ---- frame loop: 30 fps while moving, 12 fps at rest, 6 fps asleep --------------------------

let last = performance.now(), timerId = 0;
function tick() {
  timerId = 0;
  const now = performance.now(), dt = (now - last) / 1000;
  last = now;
  if (online && Date.now() - lastState > 12000) setOnline(false);
  face.timerText = st.timer ? (() => {
    const rem = Math.max(0, st.timer.ends - Date.now() / 1000);
    return `${String(Math.floor(rem / 60)).padStart(2, "0")}:${String(Math.floor(rem % 60)).padStart(2, "0")}`;
  })() : "";
  face.badge = st.pending | 0;
  face.privacy = !!st.privacy;
  face.setMood(mood());
  const moving = face.step(dt);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, ROBOT, ROBOT);
  face.paint(ctx, ROBOT, ROBOT);
  chip.tick();
  if (menu.open) paintMenu(now / 1000);
  const busyUi = menu.open || chip.visible;
  const wait = moving || busyUi ? 33 : face.mood === "asleep" ? 160 : 80;
  timerId = setTimeout(tick, document.hidden ? 1000 : wait);
}
function kick() { if (timerId) { clearTimeout(timerId); } timerId = setTimeout(tick, 0); }

// ---- start ----------------------------------------------------------------------------------

(async () => {
  await wv.listen("amrit://reply", (e) => {
    const { rid: id, msg } = e.payload, done = waiting.get(id);
    if (done && !STREAMING.has(msg.type)) { waiting.delete(id); done(msg); }
  });
  await T.event.listen("amrit://event", (e) => onEvent(e.payload));
  await T.event.listen("amrit://state", (e) => { st = e.payload; lastState = Date.now(); setOnline(true); });
  await T.event.listen("amrit://online", (e) => { if (!e.payload) setOnline(false); });
  await T.event.listen("amrit://robot-say", (e) => chip.say(String(e.payload), 6));
  matchMedia(`(resolution: ${dpr}dppx)`).addEventListener("change", () => { dpr = sizeCanvas(cv, ROBOT, ROBOT); });
  setOnline(false);
  refreshState();
  tick();
})();

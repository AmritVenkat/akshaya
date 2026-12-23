//! Amrit's look and motion, ported from amrit/robot/face.py (same poses, springs and timings).
//! An original masked web-slinger hanging upside down from its silk thread; lens rims and
//! edge light follow the mood colour. Drawn in a 120x128 box, scaled to fit.

use super::gfx::*;
use tiny_skia::{LineCap, Shader};

const CYAN: &str = "#7FE7FF";
const BOLT: &str = "#FFFFFF";
const VOLT: &str = "#B38CFF";
pub const GOLD: &str = "#FFC94D";
const CRIMSON: &str = "#FF3D5E";
pub const SILK: &str = "#F4F6FF";
const INK: Rgb = [14.0, 8.0, 16.0];
const STRIKE_S: f32 = 0.9;
const SHIELD_S: f32 = 1.4;

fn glow(m: &str) -> &'static str {
    match m {
        "listening" => "#FF9BAE",
        "thinking" => VOLT,
        "needs_you" => GOLD,
        "happy" => "#FFFFFF",
        "worried" => "#FF9A3D",
        "asleep" => "#5B6683",
        _ => "#FF4D6A",
    }
}

/// eye openness, eye width, look x, look y, tilt
fn pose(m: &str) -> [f32; 5] {
    match m {
        "listening" => [1.15, 1.05, 0.0, -0.2, 0.0],
        "thinking" => [0.55, 1.10, -0.5, -0.6, 0.0],
        "working" => [0.60, 1.10, 0.0, 0.3, 0.0],
        "needs_you" => [1.05, 1.00, 0.0, 0.0, 0.0],
        "worried" => [0.85, 0.95, 0.0, 0.3, 14.0],
        "asleep" => [0.00, 1.00, 0.0, 0.4, 0.0],
        _ => [1.00, 1.00, 0.0, 0.0, 0.0],
    }
}

/// free arm: elbow x, elbow y, hand x, hand y
fn arm(m: &str) -> [f32; 4] {
    match m {
        "listening" => [86.0, 88.0, 94.0, 102.0],
        "thinking" => [84.0, 96.0, 76.0, 100.0],
        "working" => [88.0, 86.0, 100.0, 94.0],
        "needs_you" => [90.0, 84.0, 102.0, 72.0],
        "happy" => [90.0, 82.0, 102.0, 70.0],
        "worried" => [84.0, 94.0, 80.0, 108.0],
        "asleep" => [76.0, 98.0, 78.0, 116.0],
        _ => [86.0, 90.0, 92.0, 106.0],
    }
}

fn busy_mood(m: &str) -> bool {
    m == "thinking" || m == "working"
}

#[derive(Clone, Copy)]
pub struct Spring {
    pub value: f32,
    pub target: f32,
    pub vel: f32,
    k: f32,
    d: f32,
}

impl Spring {
    fn new(v: f32, k: f32, d: f32) -> Self {
        Spring { value: v, target: v, vel: 0.0, k, d }
    }
    fn step(&mut self, dt: f32) {
        let a = self.k * (self.target - self.value) - self.d * self.vel;
        self.vel += a * dt;
        self.value += self.vel * dt;
    }
    fn settled(&self) -> bool {
        (self.target - self.value).abs() < 0.002 && self.vel.abs() < 0.01
    }
}

/// Tiny xorshift: random timings, and seeded splats.
pub struct Rng(u64);
impl Rng {
    pub fn new(seed: u64) -> Self {
        Rng(seed.max(1))
    }
    pub fn next(&mut self) -> f32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 40) as f32 / (1u64 << 24) as f32
    }
    pub fn range(&mut self, a: f32, b: f32) -> f32 {
        a + self.next() * (b - a)
    }
}

pub struct Springs {
    eye: Spring,
    eye_w: Spring,
    look_x: Spring,
    look_y: Spring,
    tilt: Spring,
    bob: Spring,
    busy: Spring,
    squash: Spring,
    wing: Spring,
    guard: Spring,
    orb: Spring,
    hraise: Spring,
    hrest: Spring,
    hx: Spring,
    hy: Spring,
    ex: Spring,
    ey: Spring,
    wave: Spring,
}

impl Springs {
    fn all(&mut self) -> [&mut Spring; 18] {
        [
            &mut self.eye, &mut self.eye_w, &mut self.look_x, &mut self.look_y, &mut self.tilt, &mut self.bob,
            &mut self.busy, &mut self.squash, &mut self.wing, &mut self.guard, &mut self.orb, &mut self.hraise,
            &mut self.hrest, &mut self.hx, &mut self.hy, &mut self.ex, &mut self.ey, &mut self.wave,
        ]
    }
}

pub struct Face {
    pub mood: &'static str,
    pub badge: u32,
    pub timer_text: String,
    pub privacy: bool,
    pub offline: bool,
    pub hover: bool,
    pub reduced: bool,
    pub t: f32,
    sp: Springs,
    blink: f32,
    blink_at: f32,
    blink_start: f32,
    glance_at: f32,
    glance: (f32, f32),
    glance_until: f32,
    nudge_at: f32,
    spark_at: f32,
    spark_until: f32,
    strike_t: f32,
    shield_t: f32,
    flare_t: f32,
    glow: Rgb,
    rng: Rng,
}

impl Face {
    pub fn new(reduced: bool, seed: u64) -> Self {
        let s = |v| Spring::new(v, 170.0, 26.0);
        Face {
            mood: "idle", badge: 0, timer_text: String::new(), privacy: false, offline: false, hover: false, reduced,
            t: 0.0,
            sp: Springs {
                eye: s(1.0), eye_w: s(1.0), look_x: Spring::new(0.0, 120.0, 22.0), look_y: Spring::new(0.0, 120.0, 22.0),
                tilt: s(0.0), bob: Spring::new(0.0, 260.0, 16.0), busy: Spring::new(0.0, 90.0, 19.0),
                squash: Spring::new(0.0, 300.0, 18.0), wing: Spring::new(0.0, 220.0, 14.0),
                guard: Spring::new(0.0, 200.0, 22.0), orb: Spring::new(0.0, 140.0, 20.0),
                hraise: Spring::new(0.0, 160.0, 15.0), hrest: Spring::new(0.0, 120.0, 20.0),
                hx: Spring::new(92.0, 140.0, 20.0), hy: Spring::new(106.0, 140.0, 20.0),
                ex: Spring::new(86.0, 140.0, 20.0), ey: Spring::new(90.0, 140.0, 20.0), wave: Spring::new(0.0, 120.0, 18.0),
            },
            blink: 0.0, blink_at: 2.5, blink_start: -9.0, glance_at: 9.0, glance: (0.0, 0.0), glance_until: 0.0,
            nudge_at: 0.0, spark_at: 3.0, spark_until: -9.0, strike_t: -9.0, shield_t: -9.0, flare_t: -9.0,
            glow: hex(glow("idle")), rng: Rng::new(seed),
        }
    }

    pub fn set_mood(&mut self, m: &'static str) {
        if m == self.mood {
            return;
        }
        self.mood = m;
        if m == "happy" && !self.reduced {
            self.sp.bob.vel = -300.0;
            self.sp.squash.vel = 6.0;
            self.sp.wing.vel = 9.0;
        }
        if m == "needs_you" {
            self.nudge_at = self.t + 0.2;
        }
    }

    /// A task just finished: the free hand flicks up and shoots a line of web.
    pub fn strike(&mut self) {
        self.flare_t = self.t;
        if self.reduced {
            return;
        }
        self.strike_t = self.t;
        self.sp.wing.vel = 12.0;
        self.sp.squash.vel = -5.0;
        self.sp.hraise.vel = 16.0;
    }

    /// Guarding: asked before acting, or a No was kept.
    pub fn shield(&mut self) {
        self.shield_t = self.t;
    }

    /// Advance time. True while something visibly moves (the caller picks the frame rate).
    pub fn step(&mut self, dt: f32) -> bool {
        let dt = dt.min(0.05);
        self.t += dt;
        let t = self.t;
        let rm = self.reduced;
        let [e, w, mut lx, mut ly, tilt] = pose(self.mood);
        if (self.mood == "idle" || self.mood == "needs_you") && !rm {
            if t >= self.glance_at {
                let choices = [-0.8, 0.8, -0.5, 0.6];
                let i = (self.rng.next() * 4.0) as usize % 4;
                self.glance = (choices[i], self.rng.range(-0.3, 0.3));
                self.glance_until = t + self.rng.range(0.9, 1.6);
                self.glance_at = t + self.rng.range(9.0, 16.0);
            }
            if t < self.glance_until {
                (lx, ly) = self.glance;
            }
        }
        if busy_mood(self.mood) && !rm {
            lx = 0.75 * (t * 2.4).sin();
        }
        if self.mood != "asleep" {
            if t >= self.blink_at {
                self.blink_at = t + self.rng.range(3.0, 7.0);
                self.blink_start = t;
            }
            let bt = t - self.blink_start;
            self.blink = if bt < 0.07 { bt / 0.07 } else if bt < 0.19 { (1.0 - (bt - 0.07) / 0.12).max(0.0) } else { 0.0 };
        }
        if matches!(self.mood, "idle" | "listening" | "needs_you") && !rm && !self.offline && t >= self.spark_at {
            self.spark_until = t + 0.22;
            self.spark_at = t + self.rng.range(2.5, 5.5);
        }
        if self.mood == "needs_you" && !rm && t >= self.nudge_at {
            self.sp.bob.vel = -150.0;
            self.nudge_at = t + 6.0;
        }
        let guarding = t - self.shield_t < SHIELD_S;
        let sp = &mut self.sp;
        sp.eye.target = e * if guarding && self.mood != "asleep" { 0.55 } else { 1.0 };
        sp.eye_w.target = w * if guarding { 1.15 } else { 1.0 };
        sp.tilt.target = tilt;
        sp.look_x.target = lx;
        sp.look_y.target = ly;
        sp.busy.target = if busy_mood(self.mood) && !self.offline { 1.0 } else { 0.0 };
        sp.wing.target = if self.mood == "happy" { 0.8 } else { 0.0 };
        sp.guard.target = if guarding { 1.0 } else { 0.0 };
        sp.orb.target = if self.hover && !rm && !self.offline { 1.0 } else { 0.0 };
        sp.bob.target = 0.0;
        sp.squash.target = 0.0;
        sp.hraise.target = 0.0;
        sp.hrest.target = if self.mood == "asleep" || self.offline { 1.0 } else { 0.0 };
        let a = arm(if self.offline { "asleep" } else { self.mood });
        sp.ex.target = a[0];
        sp.ey.target = a[1];
        sp.hx.target = a[2];
        sp.hy.target = a[3];
        let waving = (self.mood == "happy" || (self.mood == "needs_you" && (t - self.nudge_at).rem_euclid(6.0) > 4.4)) && !rm;
        sp.wave.target = if waving && !self.offline { 1.0 } else { 0.0 };
        let mut settled = true;
        for s in sp.all() {
            s.step(dt);
            settled &= s.settled();
        }
        let target = hex(glow(if self.offline { "asleep" } else { self.mood }));
        self.glow = mix(self.glow, target, (dt * 8.0).min(1.0));

        !settled
            || self.blink > 0.0
            || busy_mood(self.mood)
            || self.mood == "listening"
            || t < self.glance_until + 0.5
            || t < self.spark_until
            || t - self.strike_t < STRIKE_S
            || guarding
            || t - self.flare_t < 0.6
            || self.sp.orb.value > 0.01
            || self.sp.wave.value > 0.02
    }

    /// Where a web shot leaves: the free hand, in the 120x128 box.
    pub fn hand(&self) -> P {
        self.free_hand().1
    }

    pub fn paint(&self, c: &mut Cv, w: f32, h: f32) {
        let s = (w / 120.0).min(h / 128.0);
        c.save();
        c.translate((w - 120.0 * s) / 2.0, (h - 128.0 * s) / 2.0);
        c.scale(s, s);
        let rm = self.reduced;
        let breathe = if rm {
            0.0
        } else {
            let (amp, per) = if self.mood == "asleep" { (1.0, 6.0) } else { (1.5, 4.0) };
            amp * (self.t * std::f32::consts::TAU / per).sin()
        };
        let bob = self.sp.bob.value * 0.1;
        let (cx, cy) = (60.0, 64.0 + bob + breathe);
        let since = self.t - self.strike_t;

        if (0.0..0.5).contains(&since) {
            let fa = 1.0 - since / 0.5;
            let g = radial(cx, cy - 10.0, 70.0, &[(0.0, col(hex(BOLT), 0.55 * fa)), (0.5, col(hex(CYAN), 0.18 * fa)), (1.0, col(hex(CYAN), 0.0))]);
            c.fill_shader(ell(cx, cy - 10.0, 70.0, 66.0), g);
        }
        let ga = if self.mood != "asleep" { 0.24 } else { 0.08 };
        let g = radial(cx, cy, 56.0, &[(0.0, col(self.glow, ga)), (1.0, col(self.glow, 0.0))]);
        c.fill_shader(ell(cx, cy, 56.0, 52.0), g);

        let busy = self.sp.busy.value.clamp(0.0, 1.0);
        let orb = self.sp.orb.value.clamp(0.0, 1.0);
        let rest = self.sp.hrest.value.clamp(0.0, 1.0);
        self.web_back(c, cx, cy, busy);
        if busy > 0.01 {
            self.storm(c, cx, cy, busy, true);
        }
        if orb > 0.01 {
            self.orb(c, cx, cy, orb, true);
        }
        self.hero(c, bob + breathe, rest);
        if busy > 0.01 {
            self.storm(c, cx, cy, busy, false);
            if self.mood == "thinking" && !rm {
                self.charge(c, cx, cy, busy);
            }
        }
        if orb > 0.01 {
            self.orb(c, cx, cy, orb, false);
        }
        if (0.0..STRIKE_S).contains(&since) {
            self.strike_shot(c, since);
        }
        if self.t - self.shield_t < SHIELD_S {
            self.shield_hex(c, cx, cy, (self.t - self.shield_t) / SHIELD_S);
        }
        if self.privacy {
            c.fill(ell(16.0, 118.0, 2.6, 2.6), col(hex(GOLD), 1.0)); // local-only mode
        }
        if self.mood == "asleep" {
            self.zzz(c, cx, cy);
        }
        if self.badge > 0 {
            self.badge_dot(c);
        }
        if !self.timer_text.is_empty() {
            self.pill(c);
        }
        c.restore();
    }

    fn suit(&self) -> (Rgb, Rgb, Rgb, tiny_skia::Color) {
        let d = if self.offline { 0.55 } else { 1.0 };
        (
            [216.0 * d, 34.0 * d, 54.0 * d],
            [255.0 * d, 96.0 * d, 110.0 * d],
            [50.0 * d, 54.0 * d, 70.0 * d],
            col([96.0 * d, 10.0 * d, 24.0 * d], 190.0 / 255.0),
        )
    }

    fn web_back(&self, c: &mut Cv, cx: f32, cy: f32, busy: f32) {
        let turn = if self.reduced { 0.0 } else { self.t * 12.0 * busy };
        let a = if self.offline { 0.10 } else { 0.16 + 0.10 * busy };
        c.save();
        c.translate(cx, cy - 4.0);
        c.rotate(turn);
        let silk = col(hex(SILK), a);
        let spokes: Vec<P> = (0..12).map(|k| ((k as f32 * std::f32::consts::TAU / 12.0).cos(), (k as f32 * std::f32::consts::TAU / 12.0).sin())).collect();
        for &(x, y) in &spokes {
            c.stroke_butt(line((0.0, 0.0), (56.0 * x, 56.0 * y)), silk, 0.7);
        }
        for ring in 1..6 {
            let r = 56.0 * ring as f32 / 5.6;
            let pts: Vec<P> = spokes.iter().chain(spokes.iter().take(1)).enumerate()
                .map(|(k, &(x, y))| { let f = if k % 2 == 1 { 0.94 } else { 1.0 }; (r * x * f, r * y * f) }).collect();
            c.stroke_butt(poly(&pts, false), silk, 0.7);
        }
        c.restore();
    }

    fn sway(&self) -> f32 {
        if self.reduced {
            0.0
        } else if self.mood == "working" {
            1.6 * (self.t * 3.2).sin()
        } else if self.mood == "asleep" || self.offline {
            1.2 * (self.t * 0.8).sin()
        } else {
            3.0 * (self.t * 1.25).sin() + 2.5 * self.sp.orb.value * (self.t * 2.6).sin()
        }
    }

    fn free_hand(&self) -> (P, P) {
        let sp = &self.sp;
        let mut e = (sp.ex.value, sp.ey.value);
        let mut h = (sp.hx.value, sp.hy.value);
        let w = sp.wave.value.clamp(0.0, 1.0);
        if w > 0.01 {
            let ang = (-75.0 + 28.0 * (self.t * 9.0).sin()).to_radians();
            let wh = (e.0 + 15.0 * ang.cos(), e.1 + 15.0 * ang.sin());
            h = (h.0 + (wh.0 - h.0) * w, h.1 + (wh.1 - h.1) * w);
        }
        let r = sp.hraise.value.clamp(0.0, 1.0);
        if r > 0.01 {
            e = (e.0 + (90.0 - e.0) * r, e.1 + (74.0 - e.1) * r);
            h = (h.0 + (106.0 - h.0) * r, h.1 + (56.0 - h.1) * r);
        }
        (e, h)
    }

    fn limb(c: &mut Cv, pts: &[P], width: f32, color: Rgb) {
        c.stroke(poly(pts, false), col(INK, 1.0), width + 2.4);
        c.stroke(poly(pts, false), col(color, 1.0), width);
    }

    fn hero(&self, c: &mut Cv, oy: f32, rest: f32) {
        let (red, hi, dark, seam) = self.suit();
        let ink = col(INK, 1.0);
        let spread = self.sp.wing.value.max(-0.2);
        let sq = self.sp.squash.value * 0.03;
        let kick = if self.reduced || self.mood != "working" || self.offline { 0.0 } else { (self.t * 7.0).sin() };
        let grip = (60.0, 46.0 + oy);
        c.save();
        c.translate(60.0, -4.0);
        c.rotate(self.sway());
        c.translate(-60.0, 4.0);

        // the silk thread: from the top, between the boots, into the gripping hand
        c.stroke(line((60.0, -6.0), grip), col(hex(SILK), 0.35), 3.0);
        let thread = col(hex(SILK), if self.offline { 0.5 } else { 0.95 });
        c.stroke_butt(line((60.0, -6.0), grip), thread, 1.1);
        c.stroke_butt(quad(grip, (61.5, grip.1 + 4.0), (60.5, grip.1 + 7.0)), thread, 1.1);

        c.translate(0.0, oy);
        c.translate(60.0, 64.0);
        c.scale(1.0 + sq, 1.0 - sq);
        c.translate(-60.0, -64.0);

        for side in [-1.0f32, 1.0] {
            let k = kick * side;
            let toe = (60.0 + side * 3.5, 8.0 + 4.0 * rest);
            let ankle = (60.0 + side * 7.5, 22.0 + 4.0 * rest);
            let knee = (60.0 + side * (32.0 + 6.0 * spread - 12.0 * rest), 44.0 - 6.0 * spread + 6.0 * rest + 3.0 * k);
            let hip = (60.0 + side * 8.0, 60.0);
            Self::limb(c, &[hip, knee], 8.6, dark);
            Self::limb(c, &[knee, ankle], 7.6, red);
            let mut pb = tiny_skia::PathBuilder::new();
            pb.move_to(ankle.0, ankle.1);
            pb.line_to(ankle.0 + side * 3.5, ankle.1 + 1.0);
            pb.quad_to(toe.0 + side * 3.0, toe.1 + 2.0, toe.0, toe.1);
            pb.quad_to(toe.0 - side * 3.0, toe.1 + 5.0, ankle.0 - side * 4.0, ankle.1 - 1.0);
            pb.close();
            let boot = pb.finish();
            c.fill(boot.clone(), col(red, 1.0));
            c.stroke(boot, ink, 1.4);
            c.stroke_butt(line((knee.0 * 0.8 + ankle.0 * 0.2, knee.1 * 0.8 + ankle.1 * 0.2), ((knee.0 + ankle.0) / 2.0, (knee.1 + ankle.1) / 2.0)), seam, 0.7);
            c.stroke_butt(line((knee.0 - side * 0.5, knee.1 - 4.5), (knee.0 + side * 2.5, knee.1 + 3.5)), ink, 1.2);
        }

        let (sh_l, sh_r, el_l) = ((46.0, 80.0), (74.0, 80.0), (38.0 + 4.0 * rest, 62.0));
        Self::limb(c, &[sh_l, el_l, grip], 6.4, red);
        c.fill(ell(grip.0, grip.1, 3.6, 3.4), col(hi, 1.0));
        c.stroke(ell(grip.0, grip.1, 3.6, 3.4), ink, 1.3);

        let torso = || {
            let mut pb = tiny_skia::PathBuilder::new();
            pb.move_to(50.0, 58.0);
            pb.line_to(70.0, 58.0);
            pb.quad_to(76.0, 68.0, 77.0, 80.0);
            pb.quad_to(60.0, 88.0, 43.0, 80.0);
            pb.quad_to(44.0, 68.0, 50.0, 58.0);
            pb.close();
            pb.finish()
        };
        let tg = linear((46.0, 60.0), (76.0, 84.0), &[(0.0, col(hi, 1.0)), (0.5, col(red, 1.0)), (1.0, col([red[0] * 0.6, red[1] * 0.6, red[2] * 0.6], 1.0))]);
        c.fill_shader(torso(), tg);
        c.stroke(torso(), ink, 1.6);
        c.save();
        c.clip(torso());
        for side in [-1.0f32, 1.0] {
            let pts = [(60.0 + side * 8.5, 56.0), (60.0 + side * 22.0, 56.0), (60.0 + side * 22.0, 90.0), (60.0 + side * 17.5, 90.0), (60.0 + side * 14.0, 72.0)];
            c.fill(poly(&pts, true), col(dark, 1.0));
        }
        for k in -3..=3 {
            c.stroke_butt(line((60.0, 74.0), (60.0 + k as f32 * 6.0, 56.0)), seam, 0.6);
        }
        for r in [6.0, 11.0] {
            c.stroke_butt(ell(60.0, 74.0, r * 1.1, r), seam, 0.6);
        }
        c.fill(poly(&[(40.0, 56.0), (80.0, 56.0), (80.0, 60.0), (40.0, 60.0)], true), col([20.0, 12.0, 20.0], 1.0));
        c.restore();
        let hexa: Vec<P> = (0..6).map(|i| { let a = (60.0 * i as f32 + 30.0).to_radians(); (60.0 + 4.2 * a.cos(), 75.0 + 4.2 * a.sin()) }).collect();
        c.stroke(poly(&hexa, true), col([16.0, 10.0, 18.0], 1.0), 2.4);
        let silver = if self.offline { col([150.0, 150.0, 160.0], 1.0) } else { col(hex(SILK), 0.95) };
        c.stroke_butt(poly(&hexa, true), silver, 1.1);
        for i in [0, 2, 4] {
            c.stroke_butt(line((60.0, 75.0), hexa[i]), silver, 1.1);
        }

        let (el, hand) = self.free_hand();
        Self::limb(c, &[sh_r, el, hand], 6.4, red);
        c.fill(ell(hand.0, hand.1, 3.4, 3.4), col(hi, 1.0));
        c.stroke(ell(hand.0, hand.1, 3.4, 3.4), ink, 1.2);
        let (dx, dy) = (hand.0 - el.0, hand.1 - el.1);
        let ln = (dx * dx + dy * dy).sqrt().max(1.0);
        let (ux, uy) = (dx / ln, dy / ln);
        let tips: Vec<(P, P)> = [-0.7f32, -0.25, 0.2, 0.65].iter().map(|&k| {
            let (co, si) = (k.cos(), k.sin());
            let (vx, vy) = (ux * co - uy * si, ux * si + uy * co);
            ((hand.0 + vx * 2.5, hand.1 + vy * 2.5), (hand.0 + vx * 6.0, hand.1 + vy * 6.0))
        }).collect();
        for &(a, b) in &tips {
            c.stroke(line(a, b), ink, 2.4);
        }
        for &(a, b) in &tips {
            c.stroke(line(a, b), col(hi, 1.0), 1.2);
        }
        self.head(c, (60.0, 98.0));
        c.restore();
    }

    fn head(&self, c: &mut Cv, ctr: P) {
        let (red, hi, _, seam) = self.suit();
        c.save();
        c.translate(ctr.0, ctr.1);
        c.rotate(180.0 + 0.4 * self.sway());
        let mask = || {
            let mut pb = tiny_skia::PathBuilder::new();
            pb.move_to(0.0, -17.0);
            pb.cubic_to(13.0, -17.0, 17.0, -6.0, 15.0, 3.0);
            pb.cubic_to(13.0, 12.0, 6.0, 17.0, 0.0, 17.0);
            pb.cubic_to(-6.0, 17.0, -13.0, 12.0, -15.0, 3.0);
            pb.cubic_to(-17.0, -6.0, -13.0, -17.0, 0.0, -17.0);
            pb.close();
            pb.finish()
        };
        let g = radial(-5.0, -8.0, 26.0, &[(0.0, col(hi, 1.0)), (0.55, col(red, 1.0)), (1.0, col([red[0] * 0.55, red[1] * 0.55, red[2] * 0.55], 1.0))]);
        c.fill_shader(mask(), g);
        c.stroke(mask(), col(INK, 1.0), 1.8);
        c.save();
        c.clip(mask());
        for k in 0..12 {
            let a = k as f32 * std::f32::consts::TAU / 12.0;
            c.stroke_butt(line((0.0, 3.0), (24.0 * a.cos(), 3.0 + 24.0 * a.sin())), seam, 0.6);
        }
        for r in [5.0, 10.0, 15.0] {
            c.stroke_butt(ell(0.0, 3.0, r, r * 1.05), seam, 0.6);
        }
        c.restore();
        c.fill(ell(-4.0, -11.5, 6.0, 3.5), col([255.0; 3], if self.offline { 10.0 / 255.0 } else { 26.0 / 255.0 }));
        self.eyes(c, 0.0, -2.5);
        c.restore();
    }

    fn eyes(&self, c: &mut Cv, cx: f32, cy: f32) {
        let sp = &self.sp;
        let open = (sp.eye.value * (1.0 - self.blink)).max(0.0);
        let ew = 10.5 * sp.eye_w.value;
        let (lx, ly) = (-sp.look_x.value * 1.6, sp.look_y.value * 1.2); // face is upside down
        let flare = self.t - self.flare_t < 0.6;
        let colr = if self.offline { [110.0, 120.0, 150.0] } else if flare { hex(BOLT) } else { self.glow };
        let glint = self.t < self.spark_until;
        let ink = col(INK, 1.0);
        for side in [-1.0f32, 1.0] {
            c.save();
            c.translate(cx + side * 6.8, cy);
            c.rotate(side * (-22.0 + sp.tilt.value * 0.8 + 10.0 * sp.guard.value));
            if self.mood == "happy" {
                c.stroke(quad((-5.0, 2.0), (0.0, -4.5), (5.0, 2.0)), ink, 4.2);
                c.stroke(quad((-5.0, 2.0), (0.0, -4.5), (5.0, 2.0)), col([255.0; 3], 1.0), 2.0);
            } else if open < 0.12 {
                c.stroke(line((-5.0, 0.5), (5.0, 0.5)), ink, 3.2);
                c.stroke(line((-4.5, 0.5), (4.5, 0.5)), col(colr, 0.8), 1.2);
            } else {
                let h = 8.4 * open;
                let dark = col([10.0, 6.0, 12.0], 1.0);
                c.fill(ell(0.0, 0.0, ew / 2.0 + 1.0, h / 2.0 + 1.0), dark);
                c.stroke(ell(0.0, 0.0, ew / 2.0 + 1.0, h / 2.0 + 1.0), dark, 2.2);
                let g = radial(lx, ly, ew * 0.62, &[(0.0, col([255.0; 3], 1.0)), (0.5, col(mix([255.0; 3], colr, 0.35), 1.0)), (1.0, col(colr, 1.0))]);
                c.fill_shader(ell(0.0, 0.0, ew / 2.0, h / 2.0), g);
            }
            if glint && side > 0.0 {
                let k = 1.0 - ((self.spark_until - self.t) / 0.22 * 2.0 - 1.0).abs();
                let (gx, gy) = (ew / 2.0 - 1.0, -4.0);
                let w = col([255.0; 3], k);
                c.stroke(line((gx - 3.5 * k, gy), (gx + 3.5 * k, gy)), w, 1.0);
                c.stroke(line((gx, gy - 3.5 * k), (gx, gy + 3.5 * k)), w, 1.0);
            }
            c.restore();
        }
    }

    /// Busy: a ring of silk spun round it (back half behind the figure, front half over).
    /// The conical gradient is drawn as short segments (tiny-skia has no sweep gradient).
    fn storm(&self, c: &mut Cv, cx: f32, cy: f32, busy: f32, back: bool) {
        let (rx, ry) = (56.0f32, 16.0f32);
        let speed = if self.mood == "working" { 380.0 } else { 200.0 };
        let ang = if self.reduced { 35.0 } else { (self.t * speed) % 360.0 };
        let head = self.glow;
        let silk = hex(SILK);
        c.save();
        c.translate(cx, cy + 10.0);
        c.rotate(-10.0);
        let clip = if back { poly(&[(-80.0, -40.0), (80.0, -40.0), (80.0, 0.0), (-80.0, 0.0)], true) } else { poly(&[(-80.0, 0.0), (80.0, 0.0), (80.0, 40.0), (-80.0, 40.0)], true) };
        c.clip(clip);
        c.stroke_dash(ell(0.0, 0.0, rx, ry), col(silk, 0.35 * busy), 1.0, &[4.0, 2.0]);
        let at = |f: f32| -> tiny_skia::Color {
            // stops: 0 silk, 0.5 clear, 0.6 head 0, 0.85 head 0.8, 1 silk
            let lerp = |a: (Rgb, f32), b: (Rgb, f32), t: f32| col(mix(a.0, b.0, t), a.1 + (b.1 - a.1) * t);
            if f < 0.5 { lerp((silk, busy), (silk, 0.0), f / 0.5) }
            else if f < 0.6 { col(head, 0.0) }
            else if f < 0.85 { lerp((head, 0.0), (head, 0.8 * busy), (f - 0.6) / 0.25) }
            else { lerp((head, 0.8 * busy), (silk, busy), (f - 0.85) / 0.15) }
        };
        let n = 72;
        for i in 0..n {
            let f0 = i as f32 / n as f32;
            let f1 = (i + 1) as f32 / n as f32;
            let p = |f: f32| { let a = (ang + f * 360.0).to_radians(); (rx * a.cos(), -ry * a.sin()) };
            let cl = at((f0 + f1) / 2.0);
            if cl.alpha() > 0.01 {
                c.stroke_full(line(p(f0), p(f1)), Shader::SolidColor(cl), 2.2, LineCap::Round, None);
            }
        }
        if !self.reduced {
            let a = ang.to_radians();
            let hp = (rx * a.cos(), -ry * a.sin());
            c.stroke_butt(line((0.0, -ry - 4.0), hp), col(silk, 0.6 * busy), 0.8);
            c.fill(ell(hp.0, hp.1, 6.0, 6.0), col(head, 0.35 * busy));
            c.fill(ell(hp.0, hp.1, 2.4, 2.4), col(silk, busy));
        }
        c.restore();
    }

    fn charge(&self, c: &mut Cv, cx: f32, cy: f32, busy: f32) {
        let n = 10;
        for i in 0..n {
            let f = (self.t * 0.7 + i as f32 / n as f32) % 1.0;
            let ang = i as f32 * (std::f32::consts::TAU / n as f32) + self.t * 0.3;
            let (r0, r1) = (62.0 * (1.0 - f) + 30.0, 62.0 * (1.0 - f) + 18.0);
            let a = busy * (f * 2.0).min(1.0) * (1.0 - f) * 2.0;
            let mr = (r0 + r1) / 2.0;
            let wob = 2.5 * (self.t * 20.0 + i as f32).sin();
            let p = quad(
                (cx + r0 * ang.cos(), cy + r0 * ang.sin() * 0.85),
                (cx + mr * ang.cos() + wob, cy + mr * ang.sin() * 0.85 - wob),
                (cx + r1 * ang.cos(), cy + r1 * ang.sin() * 0.85),
            );
            c.stroke(p, col(if i % 2 == 1 { hex(SILK) } else { self.glow }, a), 1.0);
        }
    }

    fn orb(&self, c: &mut Cv, cx: f32, cy: f32, orb: f32, back: bool) {
        let (rx, ry) = (48.0f32, 11.0f32);
        for i in 0..5 {
            let a = self.t * 6.0 - i as f32 * 0.18;
            let (x, y) = (rx * a.cos(), ry * a.sin());
            if (y < 0.0) != back {
                continue;
            }
            let (px, py) = (cx + x, cy + 24.0 + y);
            if i == 0 {
                c.fill(ell(px, py, 8.0, 8.0), col(self.glow, 0.3 * orb));
                let silk = col(hex(SILK), orb);
                for k in 0..4 {
                    let g = std::f32::consts::PI * k as f32 / 4.0 + self.t * 3.0;
                    c.stroke_butt(line((px - 4.0 * g.cos(), py - 4.0 * g.sin()), (px + 4.0 * g.cos(), py + 4.0 * g.sin())), silk, 0.8);
                }
                c.stroke_butt(ell(px, py, 2.6, 2.6), silk, 0.8);
            } else {
                let r = 1.8 - i as f32 * 0.25;
                c.fill(ell(px, py, r, r), col(hex(SILK), 0.4 * (1.0 - i as f32 / 5.0) * orb));
            }
        }
    }

    fn strike_shot(&self, c: &mut Cv, since: f32) {
        let start = self.hand();
        let end = (118.0, -14.0);
        let grow = (since / 0.14).min(1.0);
        let fade = if since < 0.5 { 1.0 } else { (1.0 - (since - 0.5) / (STRIKE_S - 0.5)).max(0.0) };
        let tip = (start.0 + (end.0 - start.0) * grow, start.1 + (end.1 - start.1) * grow);
        draw_web(c, start, tip, fade, 3.0 * (1.0 - grow), 1.8);
        if grow >= 1.0 {
            web_splat(c, end, 9.0, fade, (self.strike_t * 1000.0) as u64);
        }
    }

    fn shield_hex(&self, c: &mut Cv, cx: f32, cy: f32, f: f32) {
        let (r, a) = if self.reduced { (54.0, 0.6 * (1.0 - f)) } else { let e = 1.0 - (1.0 - f).powi(3); (44.0 + 16.0 * e, (1.0 - f).powf(1.5)) };
        let hexa: Vec<P> = (0..6).map(|i| { let t = (60.0 * i as f32 + 30.0).to_radians(); (cx + r * t.cos(), cy + r * 0.92 * t.sin()) }).collect();
        c.fill(poly(&hexa, true), col(hex(GOLD), 0.08 * a));
        c.stroke(poly(&hexa, true), col(hex(GOLD), 0.9 * a), 2.0);
        let inner: Vec<P> = hexa.iter().map(|&(x, y)| (cx + (x - cx) * 0.82, cy + (y - cy) * 0.82)).collect();
        c.stroke_butt(poly(&inner, true), col(hex("#FFE9A8"), 0.45 * a), 1.0);
    }

    fn zzz(&self, c: &mut Cv, cx: f32, cy: f32) {
        for i in 0..3 {
            let ph = (self.t * if self.reduced { 0.0 } else { 0.3 } + i as f32 / 3.0) % 1.0;
            let px = ((7.0 + 4.0 * ph) as i32) as f32 * 1.333;
            c.text("z", cx + 32.0 + 10.0 * ph, cy - 32.0 - 22.0 * ph - px * 0.3, px, col([150.0, 160.0, 190.0], 0.9 * (1.0 - ph)), Font::Semi, Align::Left, 0.0);
        }
    }

    fn badge_dot(&self, c: &mut Cv) {
        let txt = if self.badge < 100 { self.badge.to_string() } else { "99".into() };
        let wd = if txt.len() == 1 { 18.0 } else { 24.0 };
        c.fill(round_rect(98.0 - wd / 2.0, 18.0, wd, 18.0, 9.0), col(hex(GOLD), 1.0));
        c.stroke(round_rect(98.0 - wd / 2.0, 18.0, wd, 18.0, 9.0), col([12.0, 18.0, 40.0], 1.0), 2.0);
        c.text(&txt, 98.0, 27.0, 10.7, col([40.0, 26.0, 0.0], 1.0), Font::Semi, Align::Center, 0.0);
    }

    fn pill(&self, c: &mut Cv) {
        c.fill(round_rect(2.0, 108.0, 42.0, 18.0, 9.0), col([12.0, 18.0, 40.0], 0.94));
        c.stroke(round_rect(2.0, 108.0, 42.0, 18.0, 9.0), col(hex(CYAN), 0.25), 1.0);
        c.text(&self.timer_text, 23.0, 117.0, 10.7, col(hex(CYAN), 1.0), Font::Semi, Align::Center, 0.0);
    }
}

pub fn draw_web(c: &mut Cv, a: P, b: P, alpha: f32, sag: f32, width: f32) {
    if alpha <= 0.0 {
        return;
    }
    let mid = ((a.0 + b.0) / 2.0, (a.1 + b.1) / 2.0 + sag);
    c.stroke(quad(a, mid, b), col(hex(CRIMSON), 0.25 * alpha), width * 4.0);
    c.stroke(quad(a, mid, b), col(hex(SILK), alpha), width);
    let (dx, dy) = (b.0 - a.0, b.1 - a.1);
    let n = (dx * dx + dy * dy).sqrt().max(1.0);
    let (ox, oy) = (-dy / n * width * 1.2, dx / n * width * 1.2);
    for s in [-1.0, 1.0] {
        c.stroke(quad(a, (mid.0 + s * ox, mid.1 + s * oy), b), col(hex(SILK), 0.45 * alpha), width * 0.4);
    }
}

pub fn web_splat(c: &mut Cv, ctr: P, r: f32, alpha: f32, seed: u64) {
    if alpha <= 0.0 {
        return;
    }
    let mut rng = Rng::new(seed.wrapping_mul(2654435761).wrapping_add(7));
    let pts: Vec<P> = (0..9).map(|k| {
        let ang = std::f32::consts::TAU * k as f32 / 9.0 + rng.range(-0.15, 0.15);
        let rr = r * rng.range(0.75, 1.15);
        (ctr.0 + rr * ang.cos(), ctr.1 + rr * ang.sin())
    }).collect();
    let silk = col(hex(SILK), alpha);
    for &q in &pts {
        c.stroke(line(ctr, q), silk, 0.9);
    }
    for f in [0.45, 0.8] {
        let ring: Vec<P> = pts.iter().map(|&(x, y)| (ctr.0 + (x - ctr.0) * f, ctr.1 + (y - ctr.1) * f)).collect();
        c.stroke(poly(&ring, true), silk, 0.9);
    }
}

#[cfg(test)]
mod bench {
    use super::*;
    use std::time::Instant;

    #[test]
    #[ignore]
    fn parts_cost() {
        let fonts = Fonts::load();
        let mut face = Face::new(false, 7);
        face.badge = 35;
        face.step(0.03);
        let mut pm = tiny_skia::Pixmap::new(210, 210).unwrap();
        let n = 200;
        let mut time = |name: &str, f: &dyn Fn(&Face, &mut Cv)| {
            let t = Instant::now();
            for _ in 0..n {
                let mut c = Cv::new(&mut pm, &fonts);
                c.scale(1.5 * 1.09, 1.5 * 1.09);
                f(&face, &mut c);
            }
            println!("{name}: {:.3} ms", t.elapsed().as_secs_f64() * 1000.0 / n as f64);
        };
        time("glow", &|f, c| { let g = radial(60.0, 64.0, 56.0, &[(0.0, col(f.glow, 0.24)), (1.0, col(f.glow, 0.0))]); c.fill_shader(ell(60.0, 64.0, 56.0, 52.0), g); });
        time("web_back", &|f, c| f.web_back(c, 60.0, 64.0, 0.0));
        time("hero", &|f, c| f.hero(c, 0.0, 0.0));
        time("head", &|f, c| f.head(c, (60.0, 98.0)));
        time("badge", &|f, c| f.badge_dot(c));
        time("one stroke line", &|_, c| c.stroke(line((10.0, 10.0), (100.0, 80.0)), col([255.0; 3], 1.0), 2.0));
        time("one fill ellipse", &|_, c| c.fill(ell(60.0, 60.0, 4.0, 4.0), col([255.0; 3], 1.0)));
        time("one clip", &|_, c| { c.save(); c.clip(ell(60.0, 60.0, 14.0, 14.0)); c.restore(); });
    }
}

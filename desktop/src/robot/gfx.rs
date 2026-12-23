//! A small canvas over tiny-skia: a transform/clip stack like QPainter, plus text drawn with
//! ab_glyph from the Windows fonts. Everything is premultiplied RGBA.

use std::cell::RefCell;
use ab_glyph::{point, Font as _, FontVec, PxScale, ScaleFont};
use std::collections::HashMap;
use tiny_skia::{
    Color, FillRule, GradientStop, LineCap, LineJoin, LinearGradient, Mask, Paint, Path, PathBuilder, Pixmap, Point,
    PremultipliedColorU8, RadialGradient, Rect, Shader, SpreadMode, Stroke, StrokeDash, Transform,
};

pub type P = (f32, f32);
pub type Rgb = [f32; 3];

pub fn hex(s: &str) -> Rgb {
    let s = s.trim_start_matches('#');
    let v = |i: usize| u8::from_str_radix(&s[i..i + 2], 16).unwrap_or(0) as f32;
    [v(0), v(2), v(4)]
}

pub fn col(c: Rgb, a: f32) -> Color {
    let f = |v: f32| (v / 255.0).clamp(0.0, 1.0);
    Color::from_rgba(f(c[0]), f(c[1]), f(c[2]), a.clamp(0.0, 1.0)).unwrap_or(Color::TRANSPARENT)
}

pub fn mix(a: Rgb, b: Rgb, t: f32) -> Rgb {
    [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]
}

pub fn ell(cx: f32, cy: f32, rx: f32, ry: f32) -> Option<Path> {
    PathBuilder::from_oval(Rect::from_xywh(cx - rx, cy - ry, 2.0 * rx.max(0.01), 2.0 * ry.max(0.01))?)
}

pub fn line(a: P, b: P) -> Option<Path> {
    let mut pb = PathBuilder::new();
    pb.move_to(a.0, a.1);
    pb.line_to(b.0, b.1);
    pb.finish()
}

pub fn poly(pts: &[P], close: bool) -> Option<Path> {
    let mut pb = PathBuilder::new();
    for (i, p) in pts.iter().enumerate() {
        if i == 0 {
            pb.move_to(p.0, p.1)
        } else {
            pb.line_to(p.0, p.1)
        }
    }
    if close {
        pb.close();
    }
    pb.finish()
}

pub fn quad(a: P, c: P, b: P) -> Option<Path> {
    let mut pb = PathBuilder::new();
    pb.move_to(a.0, a.1);
    pb.quad_to(c.0, c.1, b.0, b.1);
    pb.finish()
}

pub fn round_rect(x: f32, y: f32, w: f32, h: f32, r: f32) -> Option<Path> {
    let r = r.min(w / 2.0).min(h / 2.0);
    let k = 0.5523 * r;
    let mut pb = PathBuilder::new();
    pb.move_to(x + r, y);
    pb.line_to(x + w - r, y);
    pb.cubic_to(x + w - r + k, y, x + w, y + r - k, x + w, y + r);
    pb.line_to(x + w, y + h - r);
    pb.cubic_to(x + w, y + h - r + k, x + w - r + k, y + h, x + w - r, y + h);
    pb.line_to(x + r, y + h);
    pb.cubic_to(x + r - k, y + h, x, y + h - r + k, x, y + h - r);
    pb.line_to(x, y + r);
    pb.cubic_to(x, y + r - k, x + r - k, y, x + r, y);
    pb.close();
    pb.finish()
}

pub fn stops(s: &[(f32, Color)]) -> Vec<GradientStop> {
    s.iter().map(|(p, c)| GradientStop::new(*p, *c)).collect()
}

pub fn radial(cx: f32, cy: f32, r: f32, s: &[(f32, Color)]) -> Option<Shader<'static>> {
    RadialGradient::new(Point::from_xy(cx, cy), Point::from_xy(cx, cy), r, stops(s), SpreadMode::Pad, Transform::identity())
}

pub fn linear(a: P, b: P, s: &[(f32, Color)]) -> Option<Shader<'static>> {
    LinearGradient::new(Point::from_xy(a.0, a.1), Point::from_xy(b.0, b.1), stops(s), SpreadMode::Pad, Transform::identity())
}

// ---- fonts -----------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub enum Font {
    Ui,
    Semi,
    Icons,
}

/// A rasterized glyph: bitmap placed at (left, top) from the pen on the baseline.
#[derive(Clone)]
struct Glyph {
    left: i32,
    top: i32,
    w: usize,
    h: usize,
    cov: Vec<u8>,
    advance: f32,
}

/// Windows fonts, read lazily glyph by glyph (ab_glyph keeps only the file bytes).
pub struct Fonts {
    ui: Option<FontVec>,
    semi: Option<FontVec>,
    icons: Option<FontVec>,
    cache: RefCell<HashMap<(Font, char, u32), Glyph>>,
}

impl Fonts {
    pub fn load() -> Self {
        let dir = std::path::PathBuf::from(std::env::var("WINDIR").unwrap_or_else(|_| r"C:\Windows".into())).join("Fonts");
        let load = |names: &[&str]| names.iter().find_map(|n| FontVec::try_from_vec(std::fs::read(dir.join(n)).ok()?).ok());
        Fonts {
            ui: load(&["segoeui.ttf", "arial.ttf"]),
            semi: load(&["seguisb.ttf", "segoeuib.ttf", "segoeui.ttf"]),
            icons: load(&["SegoeIcons.ttf", "segmdl2.ttf"]),
            cache: RefCell::new(HashMap::new()),
        }
    }

    fn font(&self, f: Font) -> Option<&FontVec> {
        match f {
            Font::Ui => self.ui.as_ref(),
            Font::Semi => self.semi.as_ref(),
            Font::Icons => self.icons.as_ref(),
        }
    }

    /// Width of `s` at `px` (device pixels).
    pub fn measure(&self, s: &str, px: f32, f: Font, spacing: f32) -> f32 {
        let Some(font) = self.font(f) else { return 0.0 };
        let sf = font.as_scaled(PxScale::from(px));
        s.chars().map(|c| sf.h_advance(sf.glyph_id(c)) + spacing).sum()
    }

    fn glyph(&self, f: Font, c: char, px: f32) -> Option<Glyph> {
        let key = (f, c, (px * 4.0).round() as u32);
        if let Some(g) = self.cache.borrow().get(&key) {
            return Some(g.clone());
        }
        let font = self.font(f)?;
        let sf = font.as_scaled(PxScale::from(px));
        let id = sf.glyph_id(c);
        let advance = sf.h_advance(id);
        let mut g = Glyph { left: 0, top: 0, w: 0, h: 0, cov: Vec::new(), advance };
        if let Some(o) = font.outline_glyph(id.with_scale_and_position(px, point(0.0, 0.0))) {
            let b = o.px_bounds();
            g.left = b.min.x as i32;
            g.top = b.min.y as i32;
            g.w = b.width() as usize;
            g.h = b.height() as usize;
            g.cov = vec![0; g.w * g.h];
            let w = g.w;
            o.draw(|x, y, v| {
                if let Some(c) = g.cov.get_mut(y as usize * w + x as usize) {
                    *c = (v.clamp(0.0, 1.0) * 255.0) as u8;
                }
            });
        }
        let mut cache = self.cache.borrow_mut();
        if cache.len() > 400 {
            cache.clear();
        }
        cache.insert(key, g.clone());
        Some(g)
    }

    fn ascent_descent(&self, f: Font, px: f32) -> (f32, f32) {
        self.font(f)
            .map(|x| {
                let sf = x.as_scaled(PxScale::from(px));
                (sf.ascent(), sf.descent())
            })
            .unwrap_or((px * 0.8, -px * 0.2))
    }
}

#[derive(Clone, Copy, PartialEq)]
pub enum Align {
    Left,
    Center,
}

// ---- canvas ----------------------------------------------------------------------------

pub struct Cv<'a> {
    pub pm: &'a mut Pixmap,
    pub fonts: &'a Fonts,
    pub ts: Transform,
    mask: Option<Mask>,
    stack: Vec<(Transform, Option<Mask>, f32)>,
    pub alpha: f32,
}

impl<'a> Cv<'a> {
    pub fn new(pm: &'a mut Pixmap, fonts: &'a Fonts) -> Self {
        Cv { pm, fonts, ts: Transform::identity(), mask: None, stack: Vec::new(), alpha: 1.0 }
    }

    pub fn save(&mut self) {
        self.stack.push((self.ts, self.mask.clone(), self.alpha));
    }
    pub fn restore(&mut self) {
        if let Some((t, m, a)) = self.stack.pop() {
            self.ts = t;
            self.mask = m;
            self.alpha = a;
        }
    }
    pub fn translate(&mut self, x: f32, y: f32) {
        self.ts = self.ts.pre_translate(x, y);
    }
    pub fn rotate(&mut self, deg: f32) {
        self.ts = self.ts.pre_rotate(deg);
    }
    pub fn scale(&mut self, sx: f32, sy: f32) {
        self.ts = self.ts.pre_scale(sx, sy);
    }

    pub fn clip(&mut self, path: Option<Path>) {
        let Some(path) = path else { return };
        match self.mask.as_mut() {
            Some(m) => m.intersect_path(&path, FillRule::Winding, true, self.ts),
            None => {
                if let Some(mut m) = Mask::new(self.pm.width(), self.pm.height()) {
                    m.fill_path(&path, FillRule::Winding, true, self.ts);
                    self.mask = Some(m);
                }
            }
        }
    }

    fn paint(&self, mut shader: Shader<'static>) -> Paint<'static> {
        if self.alpha < 0.999 {
            shader.apply_opacity(self.alpha.max(0.0));
        }
        Paint { shader, anti_alias: true, ..Default::default() }
    }

    pub fn fill(&mut self, path: Option<Path>, c: Color) {
        self.fill_shader(path, Some(Shader::SolidColor(c)));
    }

    pub fn fill_shader(&mut self, path: Option<Path>, s: Option<Shader<'static>>) {
        if let (Some(p), Some(s)) = (path, s) {
            let paint = self.paint(s);
            self.pm.fill_path(&p, &paint, FillRule::Winding, self.ts, self.mask.as_ref());
        }
    }

    pub fn stroke(&mut self, path: Option<Path>, c: Color, width: f32) {
        self.stroke_full(path, Shader::SolidColor(c), width, LineCap::Round, None);
    }

    pub fn stroke_butt(&mut self, path: Option<Path>, c: Color, width: f32) {
        self.stroke_full(path, Shader::SolidColor(c), width, LineCap::Butt, None);
    }

    pub fn stroke_dash(&mut self, path: Option<Path>, c: Color, width: f32, dash: &[f32]) {
        self.stroke_full(path, Shader::SolidColor(c), width, LineCap::Butt, StrokeDash::new(dash.to_vec(), 0.0));
    }

    pub fn stroke_full(&mut self, path: Option<Path>, s: Shader<'static>, width: f32, cap: LineCap, dash: Option<StrokeDash>) {
        let Some(p) = path else { return };
        let paint = self.paint(s);
        let st = Stroke { width, line_cap: cap, line_join: LineJoin::Round, dash, ..Default::default() };
        self.pm.stroke_path(&p, &paint, &st, self.ts, self.mask.as_ref());
    }

    fn dev_scale(&self) -> f32 {
        (self.ts.sx * self.ts.sx + self.ts.ky * self.ts.ky).sqrt()
    }

    /// Width of `s` in the current (local) units.
    pub fn measure(&self, s: &str, px: f32, f: Font, spacing: f32) -> f32 {
        let k = self.dev_scale().max(0.01);
        self.fonts.measure(s, px * k, f, spacing * k) / k
    }

    /// Draw text upright; `y` is the vertical middle of the line. Clip is ignored.
    pub fn text(&mut self, s: &str, x: f32, y: f32, px: f32, c: Color, f: Font, align: Align, spacing: f32) {
        let k = self.dev_scale();
        let dpx = px * k;
        if dpx < 2.0 || c.alpha() * self.alpha <= 0.0 {
            return;
        }
        let mut pt = Point::from_xy(x, y);
        self.ts.map_point(&mut pt);
        let width = self.fonts.measure(s, dpx, f, spacing * k);
        let (asc, desc) = self.fonts.ascent_descent(f, dpx);
        let mut pen = if align == Align::Center { pt.x - width / 2.0 } else { pt.x };
        let base = pt.y + (asc + desc) / 2.0;
        let a = c.alpha() * self.alpha;
        let (r, g, b) = (c.red(), c.green(), c.blue());
        let (w, h) = (self.pm.width() as i32, self.pm.height() as i32);
        for ch in s.chars() {
            let Some(m) = self.fonts.glyph(f, ch, dpx) else { continue };
            let gx = pen.round() as i32 + m.left;
            let gy = base.round() as i32 + m.top;
            let px_ = self.pm.pixels_mut();
            for yy in 0..m.h as i32 {
                let dy = gy + yy;
                if dy < 0 || dy >= h {
                    continue;
                }
                for xx in 0..m.w as i32 {
                    let dx = gx + xx;
                    if dx < 0 || dx >= w {
                        continue;
                    }
                    let cov = m.cov[(yy * m.w as i32 + xx) as usize] as f32 / 255.0;
                    if cov <= 0.0 {
                        continue;
                    }
                    let sa = a * cov;
                    let i = (dy * w + dx) as usize;
                    let d = px_[i];
                    let inv = 1.0 - sa;
                    let na = (sa * 255.0 + d.alpha() as f32 * inv).round().min(255.0);
                    let ch = |sc: f32, dc: u8| (sc * sa * 255.0 + dc as f32 * inv).round().min(na) as u8;
                    if let Some(nc) = PremultipliedColorU8::from_rgba(ch(r, d.red()), ch(g, d.green()), ch(b, d.blue()), na as u8)
                        .or_else(|| PremultipliedColorU8::from_rgba(0, 0, 0, na as u8))
                    {
                        px_[i] = nc;
                    }
                }
            }
            pen += m.advance + spacing * k;
        }
    }
}

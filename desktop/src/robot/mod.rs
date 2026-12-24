//! The floating robot, drawn natively: tiny-skia paints into a per-pixel-alpha (layered)
//! Win32 window on its own thread, so there is no browser behind it. The window grows round
//! the robot for the status chip and the ring menu; UpdateLayeredWindow moves, resizes and
//! repaints in one step, so the robot never jumps. Clicks on clear pixels go to the window
//! behind. The app feeds it daemon events and state through `send`; it acts through the app's
//! own functions (allow-listed daemon methods only).

mod face;
mod gfx;

use face::{draw_web, web_splat, Face, Rng, GOLD, SILK};
use gfx::*;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::AppHandle;
use tiny_skia::Pixmap;
use windows::core::w;
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, SelectObject, AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO,
    BITMAPINFOHEADER, BI_RGB, BLENDFUNCTION, DIB_RGB_COLORS, HBITMAP, HDC, HGDIOBJ,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{GetDpiForWindow, SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, ReleaseCapture, SetCapture, TrackMouseEvent, TME_LEAVE, TRACKMOUSEEVENT, VK_DOWN, VK_ESCAPE, VK_LEFT, VK_RETURN,
    VK_RIGHT, VK_SPACE, VK_TAB, VK_UP,
};
use windows::Win32::UI::WindowsAndMessaging::*;

const ROBOT: f32 = 140.0;
const SIZE: f32 = 580.0;
const HALF: f32 = (SIZE - ROBOT) / 2.0;
const R_OUT: f32 = 166.0;
const R_IN: f32 = 100.0;
const BTN: f32 = 20.0;
const WM_ROBOT: u32 = WM_APP + 7;
/// push-to-talk key events from the low-level keyboard hook (wparam: 1 down, 0 up, 2 chord)
const WM_VOICE: u32 = WM_APP + 8;
const VOICE_TIMER: usize = 2;
const VOICE_HOLD_MS: u32 = 300;

// The keyboard hook runs on this thread's message loop and only posts messages: it never blocks.
static HOTKEY_MODE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0); // 0 off, 1 right ctrl, 2 ctrl+space
static KEY_HELD: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static ROBOT_HWND: AtomicIsize = AtomicIsize::new(0);

unsafe extern "system" fn key_hook(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 {
        let k = &*(lp.0 as *const KBDLLHOOKSTRUCT);
        let injected = k.flags.0 & 0x10 != 0; // LLKHF_INJECTED: our own deck key presses etc.
        let down = matches!(wp.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN);
        let up = matches!(wp.0 as u32, WM_KEYUP | WM_SYSKEYUP);
        let hwnd = HWND(ROBOT_HWND.load(Ordering::Relaxed) as *mut _);
        let post = |w: usize| {
            let _ = PostMessageW(Some(hwnd), WM_VOICE, WPARAM(w), LPARAM(0));
        };
        if !injected && !hwnd.0.is_null() {
            match HOTKEY_MODE.load(Ordering::Relaxed) {
                1 => {
                    // hold Right Ctrl alone; any other key while it is down makes it a shortcut
                    if k.vkCode == 0xA3 {
                        if down && !KEY_HELD.swap(true, Ordering::Relaxed) {
                            post(1);
                        } else if up && KEY_HELD.swap(false, Ordering::Relaxed) {
                            post(0);
                        }
                    } else if down && KEY_HELD.load(Ordering::Relaxed) {
                        post(2);
                    }
                }
                2 => {
                    // Ctrl+Space: the Space is swallowed while it means "talk"
                    let ctrl = GetAsyncKeyState(0x11) as u16 & 0x8000 != 0;
                    if k.vkCode == 0x20 {
                        if down && (ctrl || KEY_HELD.load(Ordering::Relaxed)) {
                            if !KEY_HELD.swap(true, Ordering::Relaxed) {
                                post(1);
                            }
                            return LRESULT(1);
                        }
                        if up && KEY_HELD.swap(false, Ordering::Relaxed) {
                            post(0);
                            return LRESULT(1);
                        }
                    }
                }
                _ => {}
            }
        }
    }
    CallNextHookEx(None, code, wp, lp)
}
const MOUSE_LEAVE: u32 = 0x02A3;

// ---- link from the app -------------------------------------------------------------------

pub enum Msg {
    Event(Value),
    State(Value),
    Online(bool),
    Say(String),
    Show,
    /// push-to-talk: "off" | "right_ctrl" | "ctrl_space" from the daemon's voice_config
    VoiceHotkey(String),
    /// voice_stop stream: daemon state ("thinking", "loading", "idle"), heard text, answer, error
    VoiceState(String),
    VoiceHeard(String),
    VoiceDone(String),
    VoiceError(String),
}

struct Link {
    q: Mutex<VecDeque<Msg>>,
    hwnd: AtomicIsize,
}

static LINK: Mutex<Option<Arc<Link>>> = Mutex::new(None);

fn link() -> Option<Arc<Link>> {
    LINK.lock().ok().and_then(|l| l.clone())
}

/// Hand the robot something to show. Dropped when the robot isn't running.
pub fn send(m: Msg) {
    let Some(l) = link() else { return };
    let h = l.hwnd.load(Ordering::SeqCst);
    if h == 0 {
        return;
    }
    if let Ok(mut q) = l.q.lock() {
        if q.len() > 500 {
            q.pop_front();
        }
        q.push_back(m);
    }
    unsafe {
        let _ = PostMessageW(Some(HWND(h as *mut _)), WM_ROBOT, WPARAM(0), LPARAM(0));
    }
}

/// Show the robot, starting its thread if needed. `pos` is the robot box's physical top-left.
pub fn show(app: &AppHandle, pos: (i32, i32)) {
    if link().is_some() {
        send(Msg::Show);
        return;
    }
    let l = Arc::new(Link { q: Mutex::new(VecDeque::new()), hwnd: AtomicIsize::new(0) });
    *LINK.lock().unwrap() = Some(l.clone());
    let app = app.clone();
    std::thread::Builder::new()
        .name("amrit-robot".into())
        .spawn(move || {
            run(app, pos, l);
            *LINK.lock().unwrap() = None;
        })
        .ok();
}

// ---- the window ---------------------------------------------------------------------------

thread_local! {
    static ROBOT_STATE: RefCell<Option<Robot>> = const { RefCell::new(None) };
}

fn reduced_motion() -> bool {
    let mut on = windows::core::BOOL(1);
    unsafe {
        let _ = SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, Some(&mut on as *mut _ as *mut _), Default::default());
    }
    !on.as_bool()
}

fn run(app: AppHandle, pos: (i32, i32), l: Arc<Link>) {
    unsafe {
        SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let Ok(module) = GetModuleHandleW(None) else { return };
        let hinst = windows::Win32::Foundation::HINSTANCE(module.0);
        let class = w!("AmritRobot");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(wndproc),
            hInstance: hinst,
            hCursor: LoadCursorW(None, IDC_HAND).unwrap_or_default(),
            lpszClassName: class,
            ..Default::default()
        };
        RegisterClassW(&wc); // a second robot after a close finds the class already there
        let Ok(hwnd) = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            class,
            w!("Amrit robot"),
            WS_POPUP,
            pos.0,
            pos.1,
            140,
            140,
            None,
            None,
            Some(hinst),
            None,
        ) else {
            return;
        };
        l.hwnd.store(hwnd.0 as isize, Ordering::SeqCst);
        ROBOT_HWND.store(hwnd.0 as isize, Ordering::SeqCst);
        let hook = SetWindowsHookExW(WH_KEYBOARD_LL, Some(key_hook), Some(hinst), 0).ok();
        let scale = GetDpiForWindow(hwnd).max(96) as f32 / 96.0;
        let seed = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(7);
        let reduced = reduced_motion();
        let robot = Robot {
            app,
            hwnd,
            link: l.clone(),
            fonts: Fonts::load(),
            face: Face::new(reduced, seed),
            reduced,
            st: json!({}),
            online: false,
            last_state: Instant::now() - Duration::from_secs(60),
            transient: None,
            last_type: String::new(),
            chip: Chip::default(),
            menu: Menu::default(),
            base: pos,
            scale,
            dib: None,
            last_tick: Instant::now(),
            t0: Instant::now(),
            press: None,
            in_drag: false,
            tracking: false,
            hidden_until: None,
            timer_ms: 0,
            shot: None,
            opening: Some(Instant::now() + Duration::from_millis(700)),
            voice: "idle",
            voice_key: "right_ctrl".into(),
        };
        ROBOT_STATE.with(|r| *r.borrow_mut() = Some(robot));
        with_robot(|r| {
            r.present();
            r.set_timer(33);
        });
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        with_robot(|r| r.send_refresh());
        tauri::async_runtime::spawn(async {
            let c = crate::daemon::call("voice_config", json!({})).await;
            let on = c["enabled"].as_bool().unwrap_or(false);
            let key = c["hotkey"].as_str().unwrap_or("right_ctrl").to_string();
            send(Msg::VoiceHotkey(if on { key } else { "off".into() }));
        });
        if cfg!(debug_assertions) && std::env::var("AMRIT_ROBOT_DEMO").as_deref() == Ok("menu") {
            with_robot(|r| r.open_menu());
        }

        let mut msg = MSG::default();
        while GetMessageW(&mut msg, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        l.hwnd.store(0, Ordering::SeqCst);
        ROBOT_HWND.store(0, Ordering::SeqCst);
        if let Some(h) = hook {
            let _ = UnhookWindowsHookEx(h);
        }
        ROBOT_STATE.with(|r| {
            if let Some(rb) = r.borrow_mut().take() {
                rb.free_dib();
            }
        });
    }
}

fn with_robot<T>(f: impl FnOnce(&mut Robot) -> T) -> Option<T> {
    ROBOT_STATE.with(|r| r.try_borrow_mut().ok().and_then(|mut g| g.as_mut().map(f)))
}

/// Work that must run with the robot unborrowed (it re-enters the window procedure).
enum After {
    Drag,
    Destroy,
}

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if msg == WM_DESTROY {
        PostQuitMessage(0);
        return LRESULT(0);
    }
    let res = with_robot(|r| r.handle(msg, wp, lp));
    match res {
        Some((Some(lr), after)) => {
            match after {
                Some(After::Drag) => {
                    with_robot(|r| r.in_drag = true);
                    let _ = ReleaseCapture();
                    SendMessageW(hwnd, WM_NCLBUTTONDOWN, Some(WPARAM(HTCAPTION as usize)), Some(LPARAM(0)));
                    with_robot(|r| r.drag_done());
                }
                Some(After::Destroy) => {
                    let _ = DestroyWindow(hwnd);
                }
                None => {}
            }
            lr
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

/// Copy a premultiplied RGBA pixmap into a BGRA DIB and hand it to a layered window
/// (position, size and pixels change in one step).
fn layered_present(hwnd: HWND, slot: &mut Option<Dib>, pm: &Pixmap, pos: Option<POINT>) {
    let (w, h) = (pm.width() as i32, pm.height() as i32);
    unsafe {
        if slot.as_ref().is_none_or(|d| d.w != w || d.h != h) {
            free_dib(slot);
            let bi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let hdc = CreateCompatibleDC(None);
            let mut bits: *mut core::ffi::c_void = std::ptr::null_mut();
            let Ok(bmp) = CreateDIBSection(Some(hdc), &bi, DIB_RGB_COLORS, &mut bits, None, 0) else {
                let _ = DeleteDC(hdc);
                return;
            };
            let old = SelectObject(hdc, bmp.into());
            *slot = Some(Dib { hdc, bmp, old, bits: bits as *mut u8, w, h });
        }
        let Some(d) = slot.as_ref() else { return };
        let dst = std::slice::from_raw_parts_mut(d.bits, (w * h * 4) as usize);
        for (i, p) in pm.pixels().iter().enumerate() {
            let o = i * 4;
            dst[o] = p.blue();
            dst[o + 1] = p.green();
            dst[o + 2] = p.red();
            dst[o + 3] = p.alpha();
        }
        let size = SIZE { cx: w, cy: h };
        let src = POINT { x: 0, y: 0 };
        let blend = BLENDFUNCTION { BlendOp: AC_SRC_OVER as u8, BlendFlags: 0, SourceConstantAlpha: 255, AlphaFormat: AC_SRC_ALPHA as u8 };
        let pp = pos.as_ref().map(|p| p as *const POINT);
        let _ = UpdateLayeredWindow(hwnd, None, pp, Some(&size), Some(d.hdc), Some(&src), Default::default(), Some(&blend), ULW_ALPHA);
    }
}

fn free_dib(slot: &mut Option<Dib>) {
    if let Some(d) = slot.take() {
        unsafe {
            SelectObject(d.hdc, d.old);
            let _ = DeleteObject(d.bmp.into());
            let _ = DeleteDC(d.hdc);
        }
    }
}

// ---- the web shot (M4) ----------------------------------------------------------------------

const SHOT_LIFE: f32 = 0.9;

/// A click-through layer for the web shot: when a task finishes Amrit shoots a line of web from
/// its free hand up toward the middle of the screen, where it sticks with a splat, slackens and
/// fades (~0.9 s, no flashing). The window covers only the shot's box, so frames stay cheap.
struct Shot {
    hwnd: HWND,
    dib: Option<Dib>,
    start: Instant,
    seed: u64,
    /// physical top-left and size of the layer
    rect: (i32, i32, i32, i32),
    /// start and end of the line, logical px inside the layer
    a: P,
    end: P,
    scale: f32,
    live: bool,
}

unsafe extern "system" fn shot_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    DefWindowProcW(hwnd, msg, wp, lp)
}

fn shot_window() -> Option<HWND> {
    unsafe {
        let module = GetModuleHandleW(None).ok()?;
        let hinst = windows::Win32::Foundation::HINSTANCE(module.0);
        let class = w!("AmritShot");
        let wc = WNDCLASSW { lpfnWndProc: Some(shot_proc), hInstance: hinst, lpszClassName: class, ..Default::default() };
        RegisterClassW(&wc);
        CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
            class,
            w!("Amrit web shot"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            Some(hinst),
            None,
        )
        .ok()
    }
}

struct Dib {
    hdc: HDC,
    bmp: HBITMAP,
    old: HGDIOBJ,
    bits: *mut u8,
    w: i32,
    h: i32,
}

#[derive(Default)]
struct Chip {
    visible: bool,
    state: &'static str, // busy | done | error | say
    text: String,
    started: f32,
    last_event: f32,
    last_type: String,
    hide_at: Option<f32>,
    left: bool,
    width: f32,
    shown_at: f32,
    leaving_at: Option<f32>,
}

#[derive(Clone)]
enum Action {
    Tab(&'static str),
    Hide,
    Close,
    Start,
    Focus,
    StopFocus,
    Voice,
    Note,
    Privacy(bool),
}

struct Item {
    icon: char,
    label: String,
    hint: String,
    accent: bool,
    action: Action,
}

#[derive(Default)]
struct Menu {
    open: bool,
    items: Vec<Item>,
    n_main: usize,
    pos: Vec<P>,
    hover: i32,
    t0: f32,
    closing: Option<f32>,
    facing: f32,
    status: String,
}

struct Robot {
    app: AppHandle,
    hwnd: HWND,
    link: Arc<Link>,
    fonts: Fonts,
    face: Face,
    reduced: bool,
    st: Value,
    online: bool,
    last_state: Instant,
    transient: Option<(&'static str, Instant)>,
    last_type: String,
    chip: Chip,
    menu: Menu,
    /// physical top-left of the robot box
    base: (i32, i32),
    scale: f32,
    dib: Option<Dib>,
    last_tick: Instant,
    t0: Instant,
    press: Option<(i32, i32)>,
    in_drag: bool,
    tracking: bool,
    hidden_until: Option<Instant>,
    timer_ms: u32,
    shot: Option<Shot>,
    opening: Option<Instant>,
    /// push-to-talk: idle | pending (key down, waiting for the hold) | listening | thinking
    voice: &'static str,
    voice_key: String,
}

fn ease_out(t: f32) -> f32 {
    1.0 - (1.0 - t.clamp(0.0, 1.0)).powi(4)
}

fn ease_back(x: f32) -> f32 {
    let c1 = 1.4;
    let x = x - 1.0;
    1.0 + (c1 + 1.0) * x.powi(3) + c1 * x.powi(2)
}

/// "2026-12-23T16:12:03+05:30" -> unix seconds.
fn iso_epoch(ts: &str) -> Option<i64> {
    let b = ts.as_bytes();
    if b.len() < 19 {
        return None;
    }
    let n = |a: usize, l: usize| ts.get(a..a + l)?.parse::<i64>().ok();
    let (y, mo, d, h, mi, s) = (n(0, 4)?, n(5, 2)?, n(8, 2)?, n(11, 2)?, n(14, 2)?, n(17, 2)?);
    let rest = &ts[19..];
    let off = match rest.find(['+', '-']) {
        Some(i) => {
            let sign = if rest.as_bytes()[i] == b'-' { -1 } else { 1 };
            let oh = rest.get(i + 1..i + 3)?.parse::<i64>().ok()?;
            let om = rest.get(i + 4..i + 6).and_then(|x| x.parse::<i64>().ok()).unwrap_or(0);
            sign * (oh * 3600 + om * 60)
        }
        None => 0,
    };
    // days from civil (Howard Hinnant)
    let y2 = if mo <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let mp = (mo + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + doe - 719468;
    Some(days * 86400 + h * 3600 + mi * 60 + s - off)
}

impl Robot {
    fn now(&self) -> f32 {
        self.t0.elapsed().as_secs_f32()
    }

    fn set_timer(&mut self, ms: u32) {
        if ms != self.timer_ms {
            self.timer_ms = ms;
            unsafe {
                SetTimer(Some(self.hwnd), 1, ms, None);
            }
        }
    }

    // ---- messages ------------------------------------------------------------------------

    fn handle(&mut self, msg: u32, wp: WPARAM, lp: LPARAM) -> (Option<LRESULT>, Option<After>) {
        let done = (Some(LRESULT(0)), None);
        let pt = || {
            let x = (lp.0 & 0xFFFF) as u16 as i16 as i32;
            let y = ((lp.0 >> 16) & 0xFFFF) as u16 as i16 as i32;
            (x, y)
        };
        match msg {
            WM_TIMER if wp.0 == VOICE_TIMER => {
                unsafe {
                    let _ = KillTimer(Some(self.hwnd), VOICE_TIMER);
                }
                if self.voice == "pending" {
                    self.voice_start();
                }
                done
            }
            WM_TIMER => {
                self.tick();
                done
            }
            WM_VOICE => {
                self.voice_key_event(wp.0);
                done
            }
            WM_ROBOT => {
                self.drain();
                done
            }
            WM_MOUSEMOVE => {
                let (x, y) = pt();
                if !self.tracking {
                    let mut tme = TRACKMOUSEEVENT {
                        cbSize: std::mem::size_of::<TRACKMOUSEEVENT>() as u32,
                        dwFlags: TME_LEAVE,
                        hwndTrack: self.hwnd,
                        dwHoverTime: 0,
                    };
                    unsafe {
                        let _ = TrackMouseEvent(&mut tme);
                    }
                    self.tracking = true;
                }
                let (lx, ly) = self.logical(x, y);
                self.face.hover = self.over_robot(lx, ly);
                if self.menu.open {
                    let h = self.menu_hit(lx, ly);
                    if h != self.menu.hover {
                        self.menu.hover = h;
                    }
                }
                if let Some(p) = self.press {
                    let down = (wp.0 & 0x0001) != 0;
                    if down && !self.menu.open && ((x - p.0).abs() + (y - p.1).abs()) > 3 {
                        self.press = None;
                        return (Some(LRESULT(0)), Some(After::Drag));
                    }
                }
                self.kick();
                done
            }
            WM_CAPTURECHANGED => {
                self.press = None;
                done
            }
            MOUSE_LEAVE => {
                self.tracking = false;
                self.face.hover = false;
                self.menu.hover = -1;
                done
            }
            WM_LBUTTONDOWN => {
                let (x, y) = pt();
                let (lx, ly) = self.logical(x, y);
                if self.menu.open {
                    if self.menu_hit(lx, ly) < 0 && !self.over_robot(lx, ly) {
                        self.close_menu(None);
                    }
                    return done;
                }
                self.press = Some((x, y));
                unsafe {
                    SetCapture(self.hwnd);
                }
                done
            }
            WM_LBUTTONUP => {
                let (x, y) = pt();
                let (lx, ly) = self.logical(x, y);
                unsafe {
                    let _ = ReleaseCapture();
                }
                if self.menu.open {
                    let i = self.menu_hit(lx, ly);
                    if i >= 0 {
                        let a = self.menu.items[i as usize].action.clone();
                        return (Some(LRESULT(0)), self.close_menu(Some(a)));
                    }
                    if self.over_robot(lx, ly) {
                        self.close_menu(None);
                    }
                    return done;
                }
                if self.press.take().is_some() {
                    if self.chip.visible && self.over_chip(lx, ly) {
                        self.run(Action::Tab("activity"));
                    } else {
                        self.open_menu();
                    }
                }
                done
            }
            WM_RBUTTONUP => {
                if self.menu.open {
                    self.close_menu(None);
                } else {
                    self.open_menu();
                }
                done
            }
            WM_KEYDOWN if self.menu.open => {
                let n = self.menu.items.len() as i32;
                let k = wp.0 as u16;
                if k == VK_ESCAPE.0 {
                    self.close_menu(None);
                } else if k == VK_RIGHT.0 || k == VK_DOWN.0 || k == VK_TAB.0 {
                    self.menu.hover = (self.menu.hover + 1).rem_euclid(n);
                } else if k == VK_LEFT.0 || k == VK_UP.0 {
                    self.menu.hover = (self.menu.hover - 1).rem_euclid(n);
                } else if (k == VK_RETURN.0 || k == VK_SPACE.0) && self.menu.hover >= 0 {
                    let a = self.menu.items[self.menu.hover as usize].action.clone();
                    return (Some(LRESULT(0)), self.close_menu(Some(a)));
                }
                self.kick();
                done
            }
            WM_ACTIVATE => {
                if (wp.0 & 0xFFFF) == 0 && self.menu.open {
                    self.close_menu(None); // clicked somewhere else
                }
                (None, None)
            }
            WM_DPICHANGED => {
                self.scale = ((wp.0 >> 16) & 0xFFFF).max(96) as f32 / 96.0;
                self.present();
                done
            }
            _ => (None, None),
        }
    }

    fn logical(&self, x: i32, y: i32) -> (f32, f32) {
        (x as f32 / self.scale, y as f32 / self.scale)
    }

    fn margins(&self) -> (f32, f32, f32, f32) {
        if self.menu.open {
            (HALF, HALF, HALF, HALF)
        } else if self.chip.visible {
            let m = self.chip.width - 6.0;
            if self.chip.left { (m, 0.0, 0.0, 0.0) } else { (0.0, 0.0, m, 0.0) }
        } else {
            (0.0, 0.0, 0.0, 0.0)
        }
    }

    fn over_robot(&self, lx: f32, ly: f32) -> bool {
        let (l, t, _, _) = self.margins();
        (l..l + ROBOT).contains(&lx) && (t..t + ROBOT).contains(&ly)
    }

    fn chip_rect(&self) -> (f32, f32, f32, f32) {
        let (l, t, _, _) = self.margins();
        let x = if self.chip.left { l - self.chip.width + 6.0 } else { l + ROBOT - 6.0 };
        (x, t + 36.0, self.chip.width, 34.0)
    }

    fn over_chip(&self, lx: f32, ly: f32) -> bool {
        let (x, y, w, h) = self.chip_rect();
        lx >= x && lx <= x + w && ly >= y && ly <= y + h && !self.over_robot(lx, ly)
    }

    fn drag_done(&mut self) {

        self.in_drag = false;
        let mut r = RECT::default();
        unsafe {
            let _ = GetWindowRect(self.hwnd, &mut r);
        }
        let (l, t, _, _) = self.margins();
        self.base = (r.left + (l * self.scale).round() as i32, r.top + (t * self.scale).round() as i32);
        let (x, y) = (self.base.0 as f32 / self.scale, self.base.1 as f32 / self.scale);
        let _ = std::fs::write(crate::robot_file(), json!({"x": x.round() as i64, "y": y.round() as i64}).to_string());
    }

    fn kick(&mut self) {
        self.set_timer(16);
    }

    // ---- app link -----------------------------------------------------------------------------

    fn drain(&mut self) {
        let msgs: Vec<Msg> = self.link.q.lock().map(|mut q| q.drain(..).collect()).unwrap_or_default();
        for m in msgs {
            match m {
                Msg::Event(ev) => self.on_event(&ev),
                Msg::State(s) => {
                    self.st = s;
                    self.last_state = Instant::now();
                    self.online = true;
                }
                Msg::Online(ok) => {
                    if !ok {
                        self.online = false;
                    }
                }
                Msg::Say(s) => self.say(&s, 5.0),
                Msg::VoiceHotkey(k) => {
                    self.voice_key = k.clone();
                    HOTKEY_MODE.store(match k.as_str() { "right_ctrl" => 1, "ctrl_space" => 2, _ => 0 }, Ordering::Relaxed);
                }
                Msg::VoiceState(s) => match s.as_str() {
                    "loading" => self.say("Loading the voice model (first time downloads ~150 MB)…", 30.0),
                    "thinking" => {
                        self.voice = "thinking";
                        self.say("Got it, thinking…", 30.0);
                    }
                    "idle" => {
                        if self.voice != "listening" {
                            self.voice = "idle";
                        }
                    }
                    _ => {}
                },
                Msg::VoiceHeard(text) => {
                    if text.is_empty() {
                        self.voice = "idle";
                        self.say("I didn't catch that. Hold the key a bit longer.", 4.0);
                    } else {
                        self.say(&format!("You: {text}"), 30.0);
                    }
                }
                Msg::VoiceDone(text) => {
                    self.voice = "idle";
                    self.flash("happy", 2.5);
                    let short: String = text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(160).collect();
                    self.say(if short.is_empty() { "Done." } else { &short }, 12.0);
                }
                Msg::VoiceError(e) => {
                    self.voice = "idle";
                    self.flash("worried", 3.0);
                    self.say(&e, 8.0);
                }
                Msg::Show => {
                    self.hidden_until = None;
                    unsafe {
                        let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
                    }
                }
            }
        }
        self.kick();
    }

    fn on_event(&mut self, ev: &Value) {
        let now_unix = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
        let fresh = ev["ts"].as_str().and_then(iso_epoch).is_some_and(|t| (now_unix - t).abs() < 10);
        if !fresh {
            return; // backlog: the window shows it, the robot doesn't act on it
        }
        let t = ev["type"].as_str().unwrap_or("");
        let summary = ev["summary"].as_str().unwrap_or("");
        self.chip_event(ev);
        self.last_type = t.to_string();
        if t == "approval_requested" || (t == "approval_answer" && summary.starts_with("NO")) {
            self.face.shield();
        }
        if t == "approval_requested" {
            let n = self.st["pending"].as_u64().unwrap_or(0) + 1;
            self.st["pending"] = json!(n);
        }
        if t == "error" || (ev["ok"] == json!(false) && t != "tool_result") {
            self.flash("worried", 4.0);
        }
        if t == "approval_answer" || (t == "file_write" && ev["trigger"] != "system") {
            self.flash("happy", 2.5);
        }
        let d = &ev["data"];
        if t == "system" {
            match d["deck_screen"].as_str() {
                Some("on") => {
                    self.face.shield();
                    self.say("Your phone can see this screen for 30 min. Turn off: amrit deck screen off", 12.0);
                }
                Some("off") => self.say("Phone screen view is off.", 4.0),
                _ => {}
            }
        }
        if t == "agent_hook" {
            let human = ev["human"].as_str().unwrap_or(summary).to_string();
            match d["event"].as_str().unwrap_or("") {
                "Stop" | "SubagentStop" => {
                    self.flash("happy", 2.5);
                    self.face.strike();
                    self.fire_shot();
                    self.say(&human, 6.0);
                }
                "Notification" => {
                    self.face.shield();
                    self.flash("worried", 6.0);
                    self.say(&human, 12.0);
                }
                _ => {}
            }
        }
        if t == "system" && d.get("timer_done").is_some() {
            if d["timer_done"].as_bool().unwrap_or(false) {
                self.flash("happy", 4.0);
                let label = d["label"].as_str().unwrap_or("timer").to_string();
                self.say(&format!("Time's up: {label}. Nice work!"), 10.0);
            }
            self.st["timer"] = Value::Null;
        }
    }

    fn flash(&mut self, m: &'static str, secs: f32) {
        self.transient = Some((m, Instant::now() + Duration::from_secs_f32(secs)));
    }

    fn mood(&self) -> &'static str {
        if self.voice == "listening" {
            return "listening";
        }
        if self.voice == "thinking" {
            return "thinking";
        }
        if let Some((m, until)) = self.transient {
            if Instant::now() < until {
                return m;
            }
        }
        if self.chip.visible && self.chip.state == "busy" {
            return if matches!(self.last_type.as_str(), "tool_call" | "tool_result" | "file_read" | "file_write") { "working" } else { "thinking" };
        }
        if !self.online || self.st["night"].as_bool().unwrap_or(false) || self.st["focus"].as_bool().unwrap_or(false) {
            return "asleep";
        }
        if self.st["worried"].as_bool().unwrap_or(false) {
            return "worried";
        }
        if self.st["pending"].as_u64().unwrap_or(0) > 0 {
            return "needs_you";
        }
        "idle"
    }

    fn send_refresh(&self) {
        tauri::async_runtime::spawn(async move {
            let s = crate::daemon::call("robot_state", json!({})).await;
            if s["type"] == "robot" {
                send(Msg::State(s));
            }
        });
    }

    // ---- status chip ------------------------------------------------------------------------

    fn chip_event(&mut self, ev: &Value) {
        const WORK: [&str; 8] = ["user_input", "plan", "tool_call", "tool_result", "file_read", "file_write", "approval_answer", "model_call"];
        let t = ev["type"].as_str().unwrap_or("");
        if !WORK.contains(&t) && t != "error" {
            return;
        }
        let now = self.now();
        if self.chip.state != "busy" || !self.chip.visible {
            self.chip.started = now;
        }
        self.chip.last_event = now;
        self.chip.last_type = t.to_string();
        self.chip.hide_at = None;
        let text = ev["human"].as_str().unwrap_or(t).to_string();
        self.show_chip(text, if t == "error" { "error" } else { "busy" });
    }

    fn say(&mut self, text: &str, secs: f32) {
        let now = self.now();
        self.chip.hide_at = Some(now + secs);
        self.show_chip(text.to_string(), "say");
    }

    fn show_chip(&mut self, text: String, state: &'static str) {
        if self.menu.open {
            return;
        }
        let mut shown: String = text.chars().take(120).collect();
        let k = self.scale;
        while shown.chars().count() > 2 && self.fonts.measure(&shown, 12.0 * k, Font::Ui, 0.0) / k > 300.0 {
            shown.pop();
            shown.pop();
            shown.push('…');
        }
        let tw = self.fonts.measure(&shown, 12.0 * k, Font::Ui, 0.0) / k;
        let width = 22.0 + 8.0 + tw + 8.0 + if state == "busy" { 34.0 } else { 6.0 } + 14.0;
        if !self.chip.visible || self.chip.leaving_at.is_some() {
            let room = self.room();
            self.chip.left = room.0 > width + 12.0;
            self.chip.shown_at = self.now();
            self.chip.leaving_at = None;
        }
        self.chip.visible = true;
        self.chip.width = width.max(self.chip.width * if self.chip.state == state { 1.0 } else { 0.0 }).min(420.0);
        self.chip.width = width;
        self.chip.text = shown;
        self.chip.state = state;
    }

    fn chip_tick(&mut self) {
        if !self.chip.visible {
            return;
        }
        let now = self.now();
        if let Some(at) = self.chip.leaving_at {
            if now - at > 0.2 {
                self.chip.visible = false;
                self.chip.leaving_at = None;
            }
            return;
        }
        let quiet = now - self.chip.last_event;
        let settle = if matches!(self.chip.last_type.as_str(), "model_call" | "approval_answer") { 1.2 } else { 4.0 };
        if self.chip.state == "busy" && quiet > settle {
            self.show_chip("Done".into(), "done");
            self.chip.hide_at = Some(now + 2.5);
            self.face.strike();
            self.fire_shot();
        }
        if self.chip.state == "error" && self.chip.hide_at.is_none() {
            self.chip.hide_at = Some(now + 6.0);
        }
        if let Some(h) = self.chip.hide_at {
            if now >= h {
                self.chip.hide_at = None;
                self.chip.leaving_at = Some(if self.reduced { now - 1.0 } else { now });
            }
        }
    }

    /// Free space (logical) left/top/right/bottom of the robot box on its screen.
    fn room(&self) -> (f32, f32, f32, f32) {
        unsafe {
            let pt = POINT { x: self.base.0 + 70, y: self.base.1 + 70 };
            let mon = windows::Win32::Graphics::Gdi::MonitorFromPoint(pt, windows::Win32::Graphics::Gdi::MONITOR_DEFAULTTONEAREST);
            let mut mi = windows::Win32::Graphics::Gdi::MONITORINFO {
                cbSize: std::mem::size_of::<windows::Win32::Graphics::Gdi::MONITORINFO>() as u32,
                ..Default::default()
            };
            if !windows::Win32::Graphics::Gdi::GetMonitorInfoW(mon, &mut mi).as_bool() {
                return (999.0, 0.0, 0.0, 0.0);
            }
            let w = mi.rcWork;
            let s = self.scale;
            let box_ = (ROBOT * s) as i32;
            (
                (self.base.0 - w.left) as f32 / s,
                (self.base.1 - w.top) as f32 / s,
                (w.right - self.base.0 - box_) as f32 / s,
                (w.bottom - self.base.1 - box_) as f32 / s,
            )
        }
    }

    // ---- ring menu ----------------------------------------------------------------------------

    fn menu_items(&mut self) -> Vec<Item> {
        let pending = self.st["pending"].as_u64().unwrap_or(0);
        let timer = !self.st["timer"].is_null() && self.st.get("timer").is_some();
        let priv_ = self.st["privacy"].as_bool().unwrap_or(false);
        let tt = self.face.timer_text.clone();
        self.menu.status = if !self.online {
            "Not running".into()
        } else if self.chip.visible && self.chip.state == "busy" {
            self.chip.text.clone()
        } else if timer {
            format!("Focus: {} · {tt} left", self.st["timer"]["label"].as_str().unwrap_or("timer"))
        } else if pending > 0 {
            format!("{pending} waiting for your yes or no")
        } else {
            format!("Ready{}", if priv_ { " · local only" } else { "" })
        };
        let it = |icon: char, label: &str, action: Action, hint: &str, accent: bool| Item {
            icon, label: label.into(), hint: hint.into(), accent, action,
        };
        let mut v = vec![
            it('\u{E945}', "Open Amrit", Action::Tab("core"), "", false),
            it('\u{E8BD}', "Chat", Action::Tab("chat"), "", false),
            it('\u{E715}', "Inbox", Action::Tab("inbox"), &if pending > 0 { pending.to_string() } else { String::new() }, false),
            it('\u{E787}', "Forecast", Action::Tab("today"), "", false),
            it('\u{E77B}', "Profile", Action::Tab("profile"), "", false),
            it('\u{E8B7}', "Vault", Action::Tab("vault"), "", false),
            it('\u{E81C}', "Activity", Action::Tab("activity"), "", false),
            it('\u{E8D7}', "Access", Action::Tab("access"), "", false),
            it('\u{ED1A}', "Hide for an hour", Action::Hide, "", false),
            it('\u{E7E8}', "Close robot", Action::Close, "tray icon brings it back", false),
        ];
        self.menu.n_main = v.len();
        if !self.online {
            v.push(it('\u{E768}', "Start Amrit", Action::Start, "", true));
        }
        if timer {
            v.push(it('\u{E71A}', "Stop focus", Action::StopFocus, &tt, false));
        } else {
            v.push(it('\u{E916}', "Focus 25 min", Action::Focus, "mutes alerts", false));
        }
        v.push(it('\u{E720}', "Talk to Amrit", Action::Voice, "", false));
        v.push(it('\u{E70F}', "Quick note", Action::Note, "", false));
        v.push(if priv_ {
            it('\u{E785}', "Use cloud again", Action::Privacy(false), "", true)
        } else {
            it('\u{E72E}', "Local only", Action::Privacy(true), "AI stays on this laptop", false)
        });
        v
    }

    fn open_menu(&mut self) {
        if self.menu.open {
            return;
        }
        self.chip.visible = false;
        self.chip.leaving_at = None;
        let room = self.room();
        let (dx, dy) = ((room.2 - room.0) / 2.0, (room.3 - room.1) / 2.0);
        self.menu.facing = if dx != 0.0 || dy != 0.0 { dy.atan2(dx) } else { -std::f32::consts::FRAC_PI_2 };
        self.menu.items = self.menu_items();
        let n_in = self.menu.items.len() - self.menu.n_main;
        let c = SIZE / 2.0;
        let mut pos = self.arc(c, R_OUT, self.menu.n_main, (150.0f32).max((self.menu.n_main as f32 - 1.0) * 17.0).to_radians());
        pos.extend(self.arc(c, R_IN, n_in, (96.0f32).max((n_in as f32 - 1.0) * 30.0).to_radians()));
        self.menu.pos = pos;
        self.menu.hover = -1;
        self.menu.closing = None;
        self.menu.open = true;
        self.menu.t0 = self.now();
        self.present();
        unsafe {
            let _ = SetForegroundWindow(self.hwnd);
        }
        self.kick();
    }

    fn arc(&self, c: f32, r: f32, n: usize, span: f32) -> Vec<P> {
        (0..n)
            .map(|i| {
                let a = if n == 1 { self.menu.facing } else { self.menu.facing - span / 2.0 + span * i as f32 / (n - 1) as f32 };
                (c + r * a.cos(), c + r * a.sin())
            })
            .collect()
    }

    fn close_menu(&mut self, run: Option<Action>) -> Option<After> {
        if !self.menu.open {
            return None;
        }
        if run.is_none() && !self.reduced && self.menu.closing.is_none() {
            self.menu.closing = Some(self.now());
            self.kick();
            return None;
        }
        self.menu.open = false;
        self.menu.closing = None;
        self.present();
        run.and_then(|a| self.run(a))
    }

    fn menu_hit(&self, lx: f32, ly: f32) -> i32 {
        if !self.menu.open {
            return -1;
        }
        self.menu.pos.iter().position(|&(px, py)| ((lx - px).powi(2) + (ly - py).powi(2)).sqrt() <= BTN + 6.0).map(|i| i as i32).unwrap_or(-1)
    }

    fn progress(&self, i: usize, now: f32) -> f32 {
        if self.reduced { 1.0 } else { ((now - self.menu.t0 - 0.03 * i as f32) / 0.26).clamp(0.0, 1.0) }
    }

    // ---- actions --------------------------------------------------------------------------------

    fn run(&mut self, a: Action) -> Option<After> {
        let app = self.app.clone();
        match a {
            Action::Tab(t) => {
                let h = app.clone();
                let _ = app.run_on_main_thread(move || {
                    let _ = crate::open_panel_tab(&h, Some(t));
                });
            }
            Action::Hide => {
                self.hidden_until = Some(Instant::now() + Duration::from_secs(3600));
                unsafe {
                    let _ = ShowWindow(self.hwnd, SW_HIDE);
                }
            }
            Action::Close => return Some(After::Destroy),
            Action::Start => {
                crate::start_daemon();
                self.say("Starting Amrit…", 3.0);
            }
            Action::Focus => {
                tauri::async_runtime::spawn(async move {
                    let r = crate::daemon::call("timer", json!({"action": "start", "minutes": 25, "label": "Focus", "focus": true, "by": "robot"})).await;
                    send(Msg::Say(if r["type"] == "timer" { "Focus for 25 min. Alerts are muted.".into() } else { r["message"].as_str().unwrap_or("error").to_string() }));
                    let s = crate::daemon::call("robot_state", json!({})).await;
                    if s["type"] == "robot" {
                        send(Msg::State(s));
                    }
                });
            }
            Action::StopFocus => {
                tauri::async_runtime::spawn(async move {
                    crate::daemon::call("timer", json!({"action": "stop"})).await;
                    let s = crate::daemon::call("robot_state", json!({})).await;
                    if s["type"] == "robot" {
                        send(Msg::State(s));
                    }
                });
            }
            Action::Privacy(on) => {
                tauri::async_runtime::spawn(async move {
                    crate::daemon::call("privacy", json!({"on": on})).await;
                    let s = crate::daemon::call("robot_state", json!({})).await;
                    if s["type"] == "robot" {
                        send(Msg::State(s));
                    }
                });
            }
            Action::Voice => {
                if self.voice == "listening" {
                    self.voice_stop();
                } else if self.voice == "idle" {
                    self.voice_start();
                }
            }
            Action::Note => {
                let h = app.clone();
                let _ = app.run_on_main_thread(move || {
                    let _ = crate::open_note(&h);
                });
            }
        }
        None
    }

    // ---- push-to-talk ---------------------------------------------------------------------------

    fn voice_key_event(&mut self, what: usize) {
        match what {
            1 if self.voice == "idle" => {
                if HOTKEY_MODE.load(Ordering::Relaxed) == 2 {
                    self.voice_start(); // Ctrl+Space is deliberate: start at once
                } else {
                    self.voice = "pending"; // Right Ctrl: only a real hold starts listening
                    unsafe {
                        SetTimer(Some(self.hwnd), VOICE_TIMER, VOICE_HOLD_MS, None);
                    }
                }
            }
            0 => match self.voice {
                "pending" => self.voice = "idle", // a quick tap, or Ctrl used normally
                "listening" => self.voice_stop(),
                _ => {}
            },
            2 => match self.voice {
                "pending" => self.voice = "idle", // Right Ctrl + another key = a shortcut
                "listening" => {
                    self.voice = "idle";
                    tauri::async_runtime::spawn(async {
                        crate::daemon::call("voice_cancel", json!({})).await;
                    });
                }
                _ => {}
            },
            _ => {}
        }
        self.kick();
    }

    fn voice_start(&mut self) {
        self.voice = "listening";
        let hold = if self.voice_key == "ctrl_space" { "Ctrl+Space" } else { "Right Ctrl" };
        self.say(&format!("Listening… release {hold} to send"), 60.0);
        tauri::async_runtime::spawn(async {
            let r = crate::daemon::call("voice_start", json!({})).await;
            if r["type"] == "error" {
                send(Msg::VoiceError(r["message"].as_str().unwrap_or("Voice didn't start").to_string()));
            }
        });
        self.kick();
    }

    fn voice_stop(&mut self) {
        self.voice = "thinking";
        tauri::async_runtime::spawn(async {
            let mut answered = false;
            let res = crate::daemon::stream("voice_stop", json!({}), |m| {
                match m["type"].as_str().unwrap_or("") {
                    "voice" => send(Msg::VoiceState(m["state"].as_str().unwrap_or("").to_string())),
                    "transcript" => send(Msg::VoiceHeard(m["text"].as_str().unwrap_or("").to_string())),
                    "done" => {
                        answered = true;
                        send(Msg::VoiceDone(m["text"].as_str().unwrap_or("").to_string()));
                    }
                    "error" => send(Msg::VoiceError(m["message"].as_str().unwrap_or("Voice failed").to_string())),
                    _ => {}
                }
                true
            })
            .await;
            if let Err(e) = res {
                send(Msg::VoiceError(e));
            } else if !answered {
                send(Msg::VoiceState("idle".into()));
            }
        });
        self.kick();
    }

    // ---- web shot ---------------------------------------------------------------------------------

    fn fire_shot(&mut self) {
        if self.reduced || self.hidden_until.is_some() || !unsafe { IsWindowVisible(self.hwnd) }.as_bool() {
            return;
        }
        let mon = unsafe {
            let pt = POINT { x: self.base.0 + 70, y: self.base.1 + 70 };
            let m = windows::Win32::Graphics::Gdi::MonitorFromPoint(pt, windows::Win32::Graphics::Gdi::MONITOR_DEFAULTTONEAREST);
            let mut mi = windows::Win32::Graphics::Gdi::MONITORINFO {
                cbSize: std::mem::size_of::<windows::Win32::Graphics::Gdi::MONITORINFO>() as u32,
                ..Default::default()
            };
            if !windows::Win32::Graphics::Gdi::GetMonitorInfoW(m, &mut mi).as_bool() {
                return;
            }
            mi.rcMonitor
        };
        let s = self.scale;
        let seed = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(9);
        let mut rng = Rng::new(seed);
        // the free hand, from the face's 120x128 box to the robot box, then to the screen
        let k = (ROBOT / 120.0).min(ROBOT / 128.0);
        let hand = self.face.hand();
        let (ox, oy) = ((ROBOT - 120.0 * k) / 2.0, (ROBOT - 128.0 * k) / 2.0);
        let (l, t, _, _) = self.margins();
        let mut wr = RECT::default();
        unsafe {
            let _ = GetWindowRect(self.hwnd, &mut wr);
        }
        let sx = wr.left as f32 + (l + ox + hand.0 * k) * s;
        let sy = wr.top as f32 + (t + oy + hand.1 * k) * s;
        let mw = (mon.right - mon.left) as f32;
        let mh = (mon.bottom - mon.top) as f32;
        // aim up and toward the middle of the screen (the robot usually sits in a corner)
        let toward = if sx > mon.left as f32 + mw / 2.0 { -1.0 } else { 1.0 };
        let ex = sx + toward * rng.range(0.12, 0.3) * mw;
        let ey = mon.top as f32 + rng.range(0.04, 0.12) * mh;
        let pad = 46.0 * s;
        let x0 = (sx.min(ex) - pad).max(mon.left as f32);
        let y0 = (sy.min(ey) - pad).max(mon.top as f32);
        let x1 = (sx.max(ex) + pad).min(mon.right as f32);
        let y1 = (sy.max(ey) + pad + 40.0 * s).min(mon.bottom as f32);
        let (w, h) = ((x1 - x0).round() as i32, (y1 - y0).round() as i32);
        if w < 4 || h < 4 {
            return;
        }
        let hwnd = match self.shot.as_ref() {
            Some(sh) => sh.hwnd,
            None => match shot_window() {
                Some(hw) => hw,
                None => return,
            },
        };
        let dib = self.shot.take().and_then(|mut sh| sh.dib.take());
        self.shot = Some(Shot {
            hwnd,
            dib,
            start: Instant::now(),
            seed,
            rect: (x0.round() as i32, y0.round() as i32, w, h),
            a: ((sx - x0) / s, (sy - y0) / s),
            end: ((ex - x0) / s, (ey - y0) / s),
            scale: s,
            live: true,
        });
        self.shot_frame();
        unsafe {
            let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        }
        self.kick();
    }

    /// Paint one frame of the shot; false once it is over (the layer is hidden, its pixels freed).
    fn shot_frame(&mut self) -> bool {
        let Some(sh) = self.shot.as_mut() else { return false };
        if !sh.live {
            return false;
        }
        let since = sh.start.elapsed().as_secs_f32();
        if since > SHOT_LIFE {
            sh.live = false;
            unsafe {
                let _ = ShowWindow(sh.hwnd, SW_HIDE);
            }
            free_dib(&mut sh.dib);
            return false;
        }
        let (x, y, w, h) = sh.rect;
        let Some(mut pm) = Pixmap::new(w as u32, h as u32) else { return false };
        let grow = 1.0 - (1.0 - (since / 0.16).min(1.0)).powi(3); // flies out fast
        let fade = if since < 0.55 { 1.0 } else { (1.0 - (since - 0.55) / (SHOT_LIFE - 0.55)).max(0.0) };
        let slack = if since < 0.4 { 0.0 } else { ((since - 0.4) / 0.4).min(1.0) };
        let (a, e) = (sh.a, sh.end);
        let tip = (a.0 + (e.0 - a.0) * grow, a.1 + (e.1 - a.1) * grow);
        {
            let mut c = Cv::new(&mut pm, &self.fonts);
            c.scale(sh.scale, sh.scale);
            draw_web(&mut c, a, tip, fade, 40.0 * slack, 2.4);
            if grow >= 1.0 {
                web_splat(&mut c, e, 26.0 + 6.0 * ((since - 0.16) / 0.1).clamp(0.0, 1.0), fade, sh.seed);
            }
        }
        layered_present(sh.hwnd, &mut sh.dib, &pm, Some(POINT { x, y }));
        true
    }

    // ---- frame loop -------------------------------------------------------------------------

    fn tick(&mut self) {
        let dt = self.last_tick.elapsed().as_secs_f32();
        self.last_tick = Instant::now();
        if let Some(t) = self.hidden_until {
            if Instant::now() >= t {
                self.hidden_until = None;
                unsafe {
                    let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
                }
            } else {
                self.set_timer(1000);
                return;
            }
        }
        if self.online && self.last_state.elapsed() > Duration::from_secs(12) {
            self.online = false;
        }
        self.face.offline = !self.online;
        self.face.timer_text = match self.st["timer"]["ends"].as_f64() {
            Some(ends) => {
                let now = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0);
                let rem = (ends - now).max(0.0) as u64;
                format!("{:02}:{:02}", rem / 60, rem % 60)
            }
            None => String::new(),
        };
        self.face.badge = self.st["pending"].as_u64().unwrap_or(0) as u32;
        self.face.privacy = self.st["privacy"].as_bool().unwrap_or(false);
        let m = self.mood();
        self.face.set_mood(m);
        let moving = self.face.step(dt);
        self.chip_tick();
        if let Some(c) = self.menu.closing {
            if self.now() - c > 0.16 {
                self.menu.open = false;
                self.menu.closing = None;
            }
        }
        self.present();
        if self.opening.is_some_and(|t| Instant::now() >= t) {
            self.opening = None;
            self.face.strike();
            self.fire_shot();
        }
        let shooting = self.shot_frame();
        let ms = if shooting { 16 } else if moving || self.chip.visible || self.menu.open { 33 } else if self.face.mood == "asleep" { 160 } else { 80 };
        self.set_timer(ms);
    }

    // ---- drawing ---------------------------------------------------------------------------------

    fn present(&mut self) {
        let (l, t, r, b) = self.margins();
        let s = self.scale;
        let w = ((ROBOT + l + r) * s).round() as i32;
        let h = ((ROBOT + t + b) * s).round() as i32;
        let x = self.base.0 - (l * s).round() as i32;
        let y = self.base.1 - (t * s).round() as i32;
        let Some(mut pm) = Pixmap::new(w as u32, h as u32) else { return };
        let now = self.now();
        {
            let mut c = Cv::new(&mut pm, &self.fonts);
            c.scale(s, s);
            if self.menu.open {
                self.paint_menu(&mut c, now);
            }
            c.save();
            c.translate(l, t);
            self.face.paint(&mut c, ROBOT, ROBOT);
            c.restore();
            if self.chip.visible && !self.menu.open {
                self.paint_chip(&mut c, now);
            }
        }
        self.blit(&pm, x, y);
    }

    fn blit(&mut self, pm: &Pixmap, x: i32, y: i32) {
        // while Windows is moving the window (drag), keep its position: only repaint
        let pos = if self.in_drag { None } else { Some(POINT { x, y }) };
        layered_present(self.hwnd, &mut self.dib, pm, pos);
    }

    fn free_dib_mut(&mut self) {
        free_dib(&mut self.dib);
        if let Some(s) = self.shot.as_mut() {
            free_dib(&mut s.dib);
        }
    }

    fn free_dib(mut self) {
        self.free_dib_mut();
    }

    fn paint_chip(&self, c: &mut Cv, now: f32) {
        let (x, y, w, h) = self.chip_rect();
        let appear = ease_out((now - self.chip.shown_at) / 0.22);
        let mut alpha = ((now - self.chip.shown_at) / 0.18).clamp(0.0, 1.0);
        if let Some(at) = self.chip.leaving_at {
            alpha *= 1.0 - ((now - at) / 0.2).clamp(0.0, 1.0);
        }
        let slide = if self.reduced { 0.0 } else { (1.0 - appear) * if self.chip.left { 10.0 } else { -10.0 } };
        c.save();
        c.alpha = alpha;
        c.translate(x + slide, y);
        c.fill(round_rect(0.0, 0.0, w, h, h / 2.0), col([12.0, 18.0, 40.0], 0.96));
        c.stroke(round_rect(0.5, 0.5, w - 1.0, h - 1.0, h / 2.0), col([255.0; 3], 0.09), 1.0);
        let (ix, iy) = (19.0, h / 2.0);
        match self.chip.state {
            "busy" => {
                let a = if self.reduced { 0.0 } else { (now * 360.0) % 360.0 };
                c.stroke(ell(ix, iy, 7.0, 7.0), col([255.0; 3], 0.12), 2.0);
                let mut pb = tiny_skia::PathBuilder::new();
                for k in 0..=16 {
                    let t = (a + k as f32 * 6.8).to_radians();
                    let p = (ix + 7.0 * t.cos(), iy + 7.0 * t.sin());
                    if k == 0 { pb.move_to(p.0, p.1) } else { pb.line_to(p.0, p.1) }
                }
                c.stroke(pb.finish(), col(hex("#FF5A78"), 1.0), 2.0);
            }
            "done" => c.stroke(poly(&[(ix - 4.5, iy + 0.5), (ix - 1.2, iy + 3.5), (ix + 4.5, iy - 3.5)], false), col(hex("#7FE7FF"), 1.0), 2.0),
            "error" => {
                c.stroke(line((ix, iy - 5.0), (ix, iy + 1.5)), col(hex("#FF8A7A"), 1.0), 2.0);
                c.fill(ell(ix, iy + 4.8, 1.2, 1.2), col(hex("#FF8A7A"), 1.0));
            }
            _ => c.fill(ell(ix, iy, 3.0, 3.0), col(hex("#FF5A78"), 1.0)),
        }
        c.text(&self.chip.text, 38.0, iy, 12.0, col(hex("#E6EAF7"), 1.0), Font::Ui, Align::Left, 0.0);
        if self.chip.state == "busy" {
            let secs = format!("{}s", (now - self.chip.started).max(0.0).round() as i64);
            c.text(&secs, w - 36.0, iy, 11.0, col(hex("#8E98B8"), 1.0), Font::Ui, Align::Left, 0.0);
        }
        c.restore();
    }

    fn paint_menu(&self, c: &mut Cv, now: f32) {
        let cc = SIZE / 2.0;
        let mut fade = 1.0;
        if let Some(cl) = self.menu.closing {
            fade = (1.0 - (now - cl) / 0.16).max(0.0);
        }
        c.save();
        c.alpha = fade;
        let el = now - self.menu.t0;
        let ring = if self.reduced { 1.0 } else { (el / 0.3).clamp(0.0, 1.0) };
        let spin = if self.reduced { 0.0 } else { el * 14.0 };
        let disc = col([6.0, 8.0, 18.0], 0.0);
        let g = radial(cc, cc, R_OUT + 34.0, &[(0.0, disc), (0.3, col([6.0, 8.0, 18.0], 0.72)), (1.0, col([6.0, 8.0, 18.0], 0.86))]);
        c.fill_shader(ell(cc, cc, (R_OUT + 34.0) * ring, (R_OUT + 34.0) * ring), g);
        let arc_path = |r: f32, a0: f32, a1: f32| {
            let mut pb = tiny_skia::PathBuilder::new();
            let n = ((a1 - a0).abs() / 3.0).ceil().max(2.0) as i32;
            for k in 0..=n {
                let a = (a0 + (a1 - a0) * k as f32 / n as f32).to_radians();
                if k == 0 { pb.move_to(r * a.cos(), r * a.sin()) } else { pb.line_to(r * a.cos(), r * a.sin()) }
            }
            pb.finish()
        };
        c.save();
        c.translate(cc, cc);
        c.stroke_butt(arc_path(R_OUT + 30.0, 0.0, 360.0 * ring), col(hex("#FF4D6A"), 0.35), 1.0);
        c.rotate(spin);
        for k in 0..60 {
            let a = (k as f32 * 6.0).to_radians();
            let (r0, r1) = (R_OUT + 30.0, R_OUT + if k % 10 == 0 { 36.0 } else { 33.0 });
            c.stroke_butt(line((r0 * a.cos(), r0 * a.sin()), (r1 * a.cos(), r1 * a.sin())), col(hex(SILK), 0.18), 1.0);
        }
        c.stroke_butt(arc_path(R_OUT + 22.0, 0.0, 70.0), col(hex("#FF4D6A"), 0.5), 2.0);
        c.stroke_butt(arc_path(R_OUT + 22.0, 180.0, 250.0), col(hex("#FF4D6A"), 0.5), 2.0);
        c.restore();
        for k in 0..16 {
            let a = (k as f32 * 22.5).to_radians();
            c.stroke_butt(line((cc + 66.0 * a.cos(), cc + 66.0 * a.sin()), (cc + (R_OUT + 30.0) * a.cos() * ring, cc + (R_OUT + 30.0) * a.sin() * ring)), col(hex(SILK), 0.06), 1.0);
        }
        for (i, &(x, y)) in self.menu.pos.iter().enumerate() {
            let t = ease_back(self.progress(i, now));
            let (qx, qy) = (cc + (x - cc) * t, cc + (y - cc) * t);
            let d = ((qx - cc).powi(2) + (qy - cc).powi(2)).sqrt().max(1.0);
            let a = (cc + (qx - cc) / d * 62.0, cc + (qy - cc) / d * 62.0);
            let b = (cc + (qx - cc) / d * (d - BTN), cc + (qy - cc) / d * (d - BTN));
            if i as i32 == self.menu.hover {
                c.stroke_butt(line(a, b), col(hex("#FF4D6A"), 0.35), 1.0);
            } else {
                c.stroke_dash(line(a, b), col(hex("#FF4D6A"), 0.11), 1.0, &[4.0, 2.0]);
            }
        }
        for (i, it) in self.menu.items.iter().enumerate() {
            let pr = self.progress(i, now);
            if pr <= 0.0 {
                continue;
            }
            let t = ease_back(pr);
            let (x, y) = self.menu.pos[i];
            let (qx, qy) = (cc + (x - cc) * t, cc + (y - cc) * t);
            let hov = i as i32 == self.menu.hover;
            let r = BTN * if hov { 1.14 } else { 1.0 } * (0.6 + 0.4 * (pr * 1.4).min(1.0));
            let acc = if it.accent { hex(GOLD) } else { hex("#7FE7FF") };
            c.alpha = fade * (pr * 2.0).min(1.0);
            if hov {
                c.fill(ell(qx, qy, r + 7.0, r + 7.0), col(acc, 55.0 / 255.0));
            }
            c.fill(ell(qx, qy, r, r), if hov { col(acc, 60.0 / 255.0) } else { col([12.0, 18.0, 40.0], 0.96) });
            c.stroke(ell(qx, qy, r, r), if hov { col(acc, 1.0) } else { col(acc, 120.0 / 255.0) }, if hov { 1.6 } else { 1.1 });
            c.text(&it.icon.to_string(), qx, qy, 16.0, if hov { col(hex("#EAF6FF"), 1.0) } else { col(acc, 1.0) }, Font::Icons, Align::Center, 0.0);
            if !it.hint.is_empty() && it.hint.chars().all(|ch| ch.is_ascii_digit()) {
                let (bx, by) = (qx + r * 0.72, qy - r * 0.72);
                c.fill(ell(bx, by, 8.0, 8.0), col(hex(GOLD), 1.0));
                c.stroke(ell(bx, by, 8.0, 8.0), col([3.0, 8.0, 14.0], 1.0), 1.5);
                let h2: String = it.hint.chars().take(2).collect();
                c.text(&h2, bx, by, 10.7, col([40.0, 26.0, 0.0], 1.0), Font::Semi, Align::Center, 0.0);
            }
        }
        c.alpha = fade;
        let (text, sub, colr) = if self.menu.hover >= 0 {
            let it = &self.menu.items[self.menu.hover as usize];
            let sub = if it.hint.chars().all(|ch| ch.is_ascii_digit()) { String::new() } else { it.hint.clone() };
            (it.label.to_uppercase(), sub, if it.accent { hex(GOLD) } else { hex("#EAF6FF") })
        } else {
            ("AMRIT".to_string(), self.menu.status.clone(), hex("#EAF6FF"))
        };
        let ax = (cc + (R_OUT + 72.0) * self.menu.facing.cos()).clamp(110.0, SIZE - 110.0);
        let ay = (cc + (R_OUT + 72.0) * self.menu.facing.sin()).clamp(30.0, SIZE - 40.0);
        let tw = c.measure(&text, 14.7, Font::Semi, 2.0);
        let mut sub_s = sub.clone();
        let maxw = 220.0 - 16.0;
        while sub_s.chars().count() > 2 && c.measure(&sub_s, 12.0, Font::Ui, 1.0) > maxw {
            sub_s.pop();
            sub_s.pop();
            sub_s.push('…');
        }
        let w = (tw.max(c.measure(&sub_s, 12.0, Font::Ui, 1.0)) + 28.0).min(220.0);
        let h = if sub.is_empty() { 26.0 } else { 40.0 };
        c.fill(round_rect(ax - w / 2.0, ay - 20.0, w, h, 4.0), col([12.0, 18.0, 40.0], 0.96));
        c.stroke(round_rect(ax - w / 2.0, ay - 20.0, w, h, 4.0), col(hex("#FF4D6A"), 0.47), 1.0);
        c.text(&text, ax, ay - 7.0, 14.7, col(colr, 1.0), Font::Semi, Align::Center, 2.0);
        if !sub.is_empty() {
            c.text(&sub_s, ax, ay + 10.0, 12.0, col([127.0, 149.0, 168.0], 1.0), Font::Ui, Align::Center, 1.0);
        }
        c.restore();
    }
}

#[cfg(test)]
mod bench {
    use super::*;

    /// `cargo test --release paint_cost -- --nocapture --ignored`: time one robot frame.
    #[test]
    #[ignore]
    fn paint_cost() {
        let fonts = Fonts::load();
        for mood in ["idle", "needs_you", "working"] {
            let mut face = Face::new(false, 7);
            face.set_mood(mood);
            face.badge = 35;
            let mut pm = Pixmap::new(210, 210).unwrap();
            let n = 300;
            let t = Instant::now();
            for _ in 0..n {
                face.step(1.0 / 30.0);
                pm.fill(tiny_skia::Color::TRANSPARENT);
                let mut c = Cv::new(&mut pm, &fonts);
                c.scale(1.5, 1.5);
                face.paint(&mut c, ROBOT, ROBOT);
            }
            println!("{mood}: {:.2} ms per frame", t.elapsed().as_secs_f64() * 1000.0 / n as f64);
        }
    }
}

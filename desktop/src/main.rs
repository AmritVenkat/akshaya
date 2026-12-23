//! Amrit desktop app (Tauri). Lives in the tray with the floating robot (robot.html, a small
//! transparent always-on-top window). The Amrit window runs the same page as the Qt app and is
//! destroyed when closed, so it uses no RAM until opened again.
//! `--hidden` starts in the tray only, `--panel` also opens the window. A second launch opens it.
//! The page reaches the daemon only through `request`, which checks ALLOWED (same list as
//! amrit/robot/panel.py). Vault files are picked and opened here, never by the page.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod daemon;

use serde_json::{json, Value};
use std::collections::{HashSet, VecDeque};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Duration;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::PageLoadEvent;
use tauri::{
    AppHandle, Emitter, EventTarget, Manager, RunEvent, State, Theme, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;

/// What the page may ask the daemon for (no shutdown, no key or file-index admin).
/// vault_add / vault_open are not here: they only run through the commands below.
const ALLOWED: &[&str] = &[
    "chat", "inbox", "decide", "brief", "morning", "local", "tasks", "calendar", "leetcode", "github",
    "mail", "scout", "timer", "capture", "privacy", "robot_state", "status", "google_changed",
    "chat_end", "access", "google_logout", "profile_get", "profile_save", "vault_list", "vault_update",
    "vault_remove", "vault_status", "vault_setup", "vault_unlock", "vault_lock", "vault_change",
];
/// Opened with Explorer (shown, never run).
const RUNNABLE: &[&str] = &[
    "exe", "bat", "cmd", "com", "ps1", "vbs", "vbe", "js", "jse", "wsf", "wsh", "msi", "msp", "lnk",
    "scr", "pif", "hta", "cpl", "reg", "jar",
];
const BACKLOG_MAX: usize = 300;
/// Tabs the robot menu may open in the Amrit window.
const TABS: &[&str] = &["core", "chat", "inbox", "today", "profile", "vault", "activity", "access"];
/// The robot box in logical pixels (same as the Qt robot).
const ROBOT: f64 = 140.0;
/// WebView2 flags, the same for every window (they share one browser process). Tauri's own
/// defaults plus software drawing: the robot is small, and the graphics process it saves is
/// the biggest memory cost of a transparent window.
const BROWSER_ARGS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection --disable-gpu";

/// Where the robot box sits (logical, top-left) and how far the window currently reaches past
/// it on each side (left, top, right, bottom) for the chip or the ring menu.
#[derive(Default)]
struct RobotPos {
    base: Mutex<(f64, f64)>,
    margin: Mutex<(f64, f64, f64, f64)>,
    save_gen: AtomicU64,
}

#[derive(Default)]
struct Events {
    list: Mutex<VecDeque<Value>>,
    seen: Mutex<HashSet<String>>,
}

fn reply(app: &AppHandle, label: &str, rid: &str, msg: Value) {
    let _ = app.emit_to(EventTarget::webview_window(label), "amrit://reply", json!({"rid": rid, "msg": msg}));
}

fn err(message: impl Into<String>) -> Value {
    json!({"type": "error", "message": message.into()})
}

/// Forward one allow-listed request; every reply line goes back to the asking window.
fn forward(app: AppHandle, label: String, rid: String, method: String, params: Value) {
    tauri::async_runtime::spawn(async move {
        let res = daemon::stream(&method, params, |m| {
            reply(&app, &label, &rid, m);
            true
        })
        .await;
        if let Err(e) = res {
            reply(&app, &label, &rid, err(e));
        }
    });
}

#[tauri::command]
fn request(app: AppHandle, window: WebviewWindow, rid: String, method: String, params: String) {
    let label = window.label().to_string();
    if !ALLOWED.contains(&method.as_str()) {
        reply(&app, &label, &rid, err(format!("not allowed: {method}")));
        return;
    }
    let mut p: Value = serde_json::from_str(&params).unwrap_or_else(|_| json!({}));
    if !p.is_object() {
        p = json!({});
    }
    if method == "chat" {
        p["trigger"] = json!("robot");
    }
    forward(app, label, rid, method, p);
}

#[tauri::command]
fn backlog(events: State<Events>) -> Vec<Value> {
    events.list.lock().map(|l| l.iter().cloned().collect()).unwrap_or_default()
}

#[tauri::command]
fn open_url(app: AppHandle, url: String) {
    if url.starts_with("https://") || url.starts_with("http://") {
        let _ = app.opener().open_url(url, None::<&str>);
    }
}

#[tauri::command]
fn google_login() {
    let shim = daemon::home().join("bin").join("amrit.cmd");
    let mut cmd = std::process::Command::new(shim);
    cmd.args(["google", "login"]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let _ = cmd.spawn();
}

async fn strip_type(method: &str) -> String {
    let mut v = daemon::call(method, json!({})).await;
    if let Some(o) = v.as_object_mut() {
        o.remove("type");
    }
    v.to_string()
}

#[tauri::command]
async fn sys_stats() -> String {
    strip_type("sys_stats").await
}

#[tauri::command]
async fn setup_state() -> String {
    strip_type("setup_state").await
}

/// Pick files with the Windows dialog and copy them into the vault. The page never sees paths.
#[tauri::command]
fn vault_add(app: AppHandle, window: WebviewWindow, rid: String, category: String) {
    let label = window.label().to_string();
    let title = format!("Add to your vault: {}", if category.is_empty() { "Other" } else { &category });
    let mut dlg = app.dialog().file().set_title(title).set_parent(&window);
    if let Ok(dl) = app.path().download_dir() {
        dlg = dlg.set_directory(dl);
    }
    let app2 = app.clone();
    dlg.pick_files(move |files| {
        let paths: Vec<String> = files
            .unwrap_or_default()
            .into_iter()
            .filter_map(|f| f.into_path().ok())
            .map(|p| p.to_string_lossy().into_owned())
            .collect();
        if paths.is_empty() {
            reply(&app2, &label, &rid, json!({"type": "cancel"}));
            return;
        }
        forward(app2, label, rid, "vault_add".into(), json!({"paths": paths, "category": category}));
    });
}

/// Decrypt a copy into vault/.open and open it with its normal program. Programs and scripts
/// are only shown in Explorer, never run.
#[tauri::command]
async fn open_vault(app: AppHandle, window: WebviewWindow, rid: String, item_id: String) {
    let label = window.label().to_string();
    let m = daemon::call("vault_open", json!({"id": item_id})).await;
    let out = if m["type"] == "vault_path" {
        let open_dir = daemon::home().join("vault").join(".open");
        match (Path::new(m["path"].as_str().unwrap_or("")).canonicalize(), open_dir.canonicalize()) {
            (Ok(p), Ok(dir)) if p.starts_with(&dir) && p.is_file() => {
                let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
                if RUNNABLE.contains(&ext.as_str()) {
                    let _ = app.opener().reveal_item_in_dir(&p);
                } else {
                    let _ = app.opener().open_path(p.to_string_lossy(), None::<&str>);
                }
                json!({"type": "vault_opened"})
            }
            _ => err("That file could not be opened."),
        }
    } else {
        m
    };
    reply(&app, &label, &rid, out);
}

/// Live events (with a plain-English "human" line), kept for the window's backlog.
async fn watch_loop(app: AppHandle) {
    loop {
        let _ = daemon::stream("watch", json!({"backlog": 40, "human": true}), |m| {
            if m["type"] == "event" {
                let ev = m["event"].clone();
                let key = format!("{}|{}|{}", ev["ts"], ev["type"], ev["summary"]);
                let events = app.state::<Events>();
                let fresh = events.seen.lock().map(|mut s| s.insert(key)).unwrap_or(false);
                if fresh {
                    if let Ok(mut l) = events.list.lock() {
                        l.push_back(ev.clone());
                        while l.len() > BACKLOG_MAX {
                            l.pop_front();
                        }
                    }
                    let _ = app.emit("amrit://event", ev);
                }
            }
            true
        })
        .await;
        tokio::time::sleep(Duration::from_secs(3)).await;
    }
}

/// Robot state (busy, timer, focus...) every few seconds; "amrit://online" says if the daemon answers.
async fn state_loop(app: AppHandle) {
    loop {
        let st = daemon::call("robot_state", json!({})).await;
        let ok = st["type"] == "robot";
        if ok {
            let _ = app.emit("amrit://state", st);
        }
        let _ = app.emit("amrit://online", ok);
        tokio::time::sleep(Duration::from_secs(if ok { 3 } else { 6 })).await;
    }
}

fn open_panel(app: &AppHandle) -> tauri::Result<()> {
    open_panel_tab(app, None)
}

fn show_tab_js(tab: &str) -> String {
    format!("window.showTab && window.showTab({})", json!(tab))
}

fn open_panel_tab(app: &AppHandle, tab: Option<&'static str>) -> tauri::Result<()> {
    if let Some(w) = app.get_webview_window("panel") {
        let _ = w.unminimize();
        if let Some(t) = tab {
            let _ = w.eval(show_tab_js(t));
        }
        return w.set_focus();
    }
    let opener = app.clone();
    WebviewWindowBuilder::new(app, "panel", WebviewUrl::App("panel.html".into()))
        .on_page_load(move |w, p| {
            if let (Some(t), PageLoadEvent::Finished) = (tab, p.event()) {
                let _ = w.eval(show_tab_js(t));
            }
        })
        .title("Amrit")
        .additional_browser_args(BROWSER_ARGS)
        .inner_size(1180.0, 760.0)
        .min_inner_size(900.0, 600.0)
        .theme(Some(Theme::Dark))
        .initialization_script("window.__BOT = 'Amrit';")
        .on_navigation(move |url| {
            // only the app's own pages load here; web links open in your normal browser
            let local = url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost");
            if !local && matches!(url.scheme(), "http" | "https") {
                let _ = opener.opener().open_url(url.as_str(), None::<&str>);
            }
            local
        })
        .build()?;
    Ok(())
}

// ---- the robot -------------------------------------------------------------------------

fn robot_file() -> PathBuf {
    daemon::home().join("robot.json")
}

/// Saved spot if it is still on a screen, else bottom right of the main screen's work area.
fn robot_start_pos(app: &AppHandle) -> (f64, f64) {
    let monitors = app.available_monitors().unwrap_or_default();
    let on_screen = |x: f64, y: f64| {
        monitors.iter().any(|m| {
            let s = m.scale_factor();
            let a = m.work_area();
            let (ax, ay) = (a.position.x as f64 / s, a.position.y as f64 / s);
            let (aw, ah) = (a.size.width as f64 / s, a.size.height as f64 / s);
            x + 10.0 >= ax && y + 10.0 >= ay && x + 10.0 < ax + aw && y + 10.0 < ay + ah
        })
    };
    if let Ok(text) = std::fs::read_to_string(robot_file()) {
        if let Ok(v) = serde_json::from_str::<Value>(&text) {
            if let (Some(x), Some(y)) = (v["x"].as_f64(), v["y"].as_f64()) {
                if on_screen(x, y) {
                    return (x, y);
                }
            }
        }
    }
    match app.primary_monitor().ok().flatten() {
        Some(m) => {
            let s = m.scale_factor();
            let a = m.work_area();
            (
                (a.position.x as f64 + a.size.width as f64) / s - ROBOT - 24.0,
                (a.position.y as f64 + a.size.height as f64) / s - ROBOT - 24.0,
            )
        }
        None => (100.0, 100.0),
    }
}

fn save_robot_pos(app: &AppHandle) {
    let st = app.state::<RobotPos>();
    let gen = st.save_gen.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(Duration::from_millis(600)).await;
        let st = app.state::<RobotPos>();
        if st.save_gen.load(Ordering::SeqCst) == gen {
            let (x, y) = *st.base.lock().unwrap();
            let _ = std::fs::write(robot_file(), json!({"x": x.round(), "y": y.round()}).to_string());
        }
    });
}

fn show_robot(app: &AppHandle) -> tauri::Result<()> {
    if let Some(w) = app.get_webview_window("robot") {
        return w.show();
    }
    let (x, y) = robot_start_pos(app);
    let st = app.state::<RobotPos>();
    *st.base.lock().unwrap() = (x, y);
    *st.margin.lock().unwrap() = (0.0, 0.0, 0.0, 0.0);
    let w = WebviewWindowBuilder::new(app, "robot", WebviewUrl::App("robot.html".into()))
        .title("Amrit robot")
        .additional_browser_args(BROWSER_ARGS)
        .inner_size(ROBOT, ROBOT)
        .position(x, y)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .focused(false)
        .on_navigation(|url| url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost"))
        .build()?;
    let app2 = app.clone();
    let w2 = w.clone();
    w.on_window_event(move |e| {
        // dragged (or re-framed): the robot box is the window corner plus the current margin
        if let WindowEvent::Moved(p) = e {
            let s = w2.scale_factor().unwrap_or(1.0);
            let st = app2.state::<RobotPos>();
            let (l, t, _, _) = *st.margin.lock().unwrap();
            let base = (p.x as f64 / s + l, p.y as f64 / s + t);
            let changed = {
                let mut b = st.base.lock().unwrap();
                let moved = (b.0 - base.0).abs() > 1.0 || (b.1 - base.1).abs() > 1.0;
                *b = base;
                moved
            };
            if changed {
                save_robot_pos(&app2);
            }
        }
    });
    Ok(())
}

/// Move and resize in one step, so the robot doesn't jump while the window grows.
#[cfg(windows)]
fn set_bounds(w: &WebviewWindow, x: i32, y: i32, cw: i32, ch: i32) {
    use windows::Win32::UI::WindowsAndMessaging::{SetWindowPos, SWP_NOACTIVATE, SWP_NOZORDER};
    if let Ok(h) = w.hwnd() {
        unsafe {
            let _ = SetWindowPos(h, None, x, y, cw, ch, SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }
}

#[cfg(not(windows))]
fn set_bounds(w: &WebviewWindow, x: i32, y: i32, cw: i32, ch: i32) {
    let _ = w.set_position(tauri::PhysicalPosition::new(x, y));
    let _ = w.set_size(tauri::PhysicalSize::new(cw as u32, ch as u32));
}

/// Grow the robot window past the robot box by l/t/r/b logical pixels (0s = just the robot).
#[tauri::command]
fn robot_frame(app: AppHandle, l: f64, t: f64, r: f64, b: f64) -> Result<(), String> {
    let w = app.get_webview_window("robot").ok_or("no robot")?;
    let lim = |v: f64| v.clamp(0.0, 600.0);
    let (l, t, r, b) = (lim(l), lim(t), lim(r), lim(b));
    let st = app.state::<RobotPos>();
    let base = *st.base.lock().unwrap();
    *st.margin.lock().unwrap() = (l, t, r, b);
    let s = w.scale_factor().map_err(|e| e.to_string())?;
    let px = |v: f64| (v * s).round() as i32;
    set_bounds(&w, px(base.0 - l), px(base.1 - t), px(ROBOT + l + r), px(ROBOT + t + b));
    Ok(())
}

/// Free space (logical px) between the robot box and the edges of its screen's work area.
#[tauri::command]
fn robot_room(app: AppHandle) -> Value {
    let st = app.state::<RobotPos>();
    let (x, y) = *st.base.lock().unwrap();
    let m = app.get_webview_window("robot").and_then(|w| w.current_monitor().ok().flatten());
    match m {
        Some(m) => {
            let s = m.scale_factor();
            let a = m.work_area();
            let (ax, ay) = (a.position.x as f64 / s, a.position.y as f64 / s);
            let (aw, ah) = (a.size.width as f64 / s, a.size.height as f64 / s);
            json!({"left": x - ax, "top": y - ay, "right": ax + aw - x - ROBOT, "bottom": ay + ah - y - ROBOT})
        }
        None => json!({"left": 999, "top": 999, "right": 0, "bottom": 0}),
    }
}

#[tauri::command]
fn open_tab(app: AppHandle, tab: String) {
    if let Some(t) = TABS.iter().find(|t| **t == tab) {
        let _ = open_panel_tab(&app, Some(t));
    }
}

#[tauri::command]
fn robot_hide(app: AppHandle, minutes: u64) {
    if let Some(w) = app.get_webview_window("robot") {
        let _ = w.hide();
        let mins = minutes.clamp(1, 24 * 60);
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(Duration::from_secs(mins * 60)).await;
            if let Some(w) = app.get_webview_window("robot") {
                let _ = w.show();
            }
        });
    }
}

/// Close the robot window (frees its memory); the tray menu brings it back.
#[tauri::command]
fn robot_close(app: AppHandle) {
    if let Some(w) = app.get_webview_window("robot") {
        let _ = w.close();
    }
}

#[tauri::command]
fn start_daemon() {
    let shim = daemon::home().join("bin").join("amrit.cmd");
    let mut cmd = std::process::Command::new(shim);
    cmd.args(["daemon", "start"]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let _ = cmd.spawn();
}

fn tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open Amrit", true, None::<&str>)?;
    let robot = MenuItem::with_id(app, "robot", "Show robot", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit the Amrit app", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &robot, &quit])?;
    let mut b = TrayIconBuilder::with_id("main")
        .tooltip("Amrit: built by Amrit")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, e| match e.id.as_ref() {
            "open" => {
                let _ = open_panel(app);
            }
            "robot" => {
                let _ = show_robot(app);
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, e| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
                let _ = open_panel(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        b = b.icon(icon.clone());
    }
    b.build(app)?;
    Ok(())
}

fn main() {
    tauri::Builder::default()
        // first: a second launch hands over to this one and just opens the window
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            let _ = open_panel(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(Events::default())
        .manage(RobotPos::default())
        .invoke_handler(tauri::generate_handler![
            request, backlog, open_url, google_login, sys_stats, setup_state, vault_add, open_vault,
            robot_frame, robot_room, open_tab, robot_hide, robot_close, start_daemon
        ])
        .setup(|app| {
            let h = app.handle().clone();
            tauri::async_runtime::spawn(watch_loop(h.clone()));
            tauri::async_runtime::spawn(state_loop(h.clone()));
            tray(&h)?;
            let args: Vec<String> = std::env::args().collect();
            if !args.iter().any(|a| a == "--hidden") {
                show_robot(&h)?;
            }
            if args.iter().any(|a| a == "--panel") {
                open_panel(&h)?;
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while starting Amrit")
        .run(|_app, ev| {
            // closing the window keeps the app in the tray; only "Quit" (exit code set) ends it
            if let RunEvent::ExitRequested { api, code, .. } = ev {
                if code.is_none() {
                    api.prevent_exit();
                }
            }
        });
}

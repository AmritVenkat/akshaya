//! Amrit desktop app (Tauri). Lives in the tray; the Amrit window runs the same page as the
//! Qt app and is destroyed when closed, so it uses no RAM until opened again.
//! `--hidden` starts in the tray only (autostart). A second launch just opens the window.
//! The page reaches the daemon only through `request`, which checks ALLOWED (same list as
//! amrit/robot/panel.py). Vault files are picked and opened here, never by the page.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod daemon;

use serde_json::{json, Value};
use std::collections::{HashSet, VecDeque};
use std::path::Path;
use std::sync::Mutex;
use std::time::Duration;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, EventTarget, Manager, RunEvent, State, Theme, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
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

/// Robot state (busy, timer, focus...) every few seconds.
async fn state_loop(app: AppHandle) {
    loop {
        let st = daemon::call("robot_state", json!({})).await;
        let ok = st["type"] == "robot";
        if ok {
            let _ = app.emit("amrit://state", st);
        }
        tokio::time::sleep(Duration::from_secs(if ok { 3 } else { 6 })).await;
    }
}

fn open_panel(app: &AppHandle) -> tauri::Result<()> {
    if let Some(w) = app.get_webview_window("panel") {
        let _ = w.unminimize();
        return w.set_focus();
    }
    let opener = app.clone();
    WebviewWindowBuilder::new(app, "panel", WebviewUrl::App("panel.html".into()))
        .title("Amrit")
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

fn tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Open Amrit", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit the Amrit app", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &quit])?;
    let mut b = TrayIconBuilder::with_id("main")
        .tooltip("Amrit: built by Amrit")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, e| match e.id.as_ref() {
            "open" => {
                let _ = open_panel(app);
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
        .invoke_handler(tauri::generate_handler![
            request, backlog, open_url, google_login, sys_stats, setup_state, vault_add, open_vault
        ])
        .setup(|app| {
            let h = app.handle().clone();
            tauri::async_runtime::spawn(watch_loop(h.clone()));
            tauri::async_runtime::spawn(state_loop(h.clone()));
            tray(&h)?;
            if !std::env::args().any(|a| a == "--hidden") {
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

//! Talks to the Python daemon: TCP on 127.0.0.1, one JSON line per message.
//! The per-start token is read from ~/.amrit/daemon.json here and never reaches the page.

use serde_json::{json, Value};
use std::path::PathBuf;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::net::TcpStream;

/// ~/.amrit, or AMRIT_HOME when set (same rule as the Python side).
pub fn home() -> PathBuf {
    if let Ok(v) = std::env::var("AMRIT_HOME") {
        if !v.is_empty() {
            return PathBuf::from(v);
        }
    }
    let base = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_default();
    PathBuf::from(base).join(".amrit")
}

fn state() -> Option<(u16, String)> {
    let raw = std::fs::read_to_string(home().join("daemon.json")).ok()?;
    let v: Value = serde_json::from_str(&raw).ok()?;
    let port = u16::try_from(v.get("port")?.as_u64()?).ok()?;
    Some((port, v.get("token")?.as_str()?.to_string()))
}

/// Send one request; call `on_msg` for every reply line until the daemon closes the
/// connection or `on_msg` returns false.
pub async fn stream<F: FnMut(Value) -> bool>(method: &str, params: Value, mut on_msg: F) -> Result<(), String> {
    let (port, token) = state().ok_or("Amrit's daemon isn't running. Start it: amrit start")?;
    let sock = TcpStream::connect(("127.0.0.1", port))
        .await
        .map_err(|_| "Amrit's daemon isn't answering. Start it: amrit start".to_string())?;
    let (r, mut w) = sock.into_split();
    let req = json!({"token": token, "method": method, "params": params});
    w.write_all(format!("{req}\n").as_bytes()).await.map_err(|e| e.to_string())?;
    let mut lines = BufReader::new(r).lines();
    while let Some(line) = lines.next_line().await.map_err(|e| e.to_string())? {
        if line.trim().is_empty() {
            continue;
        }
        if let Ok(v) = serde_json::from_str::<Value>(&line) {
            if !on_msg(v) {
                break;
            }
        }
    }
    Ok(())
}

/// Request with a single reply; errors come back as {"type": "error", ...}.
pub async fn call(method: &str, params: Value) -> Value {
    let mut first = None;
    match stream(method, params, |v| {
        first = Some(v);
        false
    })
    .await
    {
        Ok(()) => first.unwrap_or(json!({"type": "error", "message": "daemon closed the connection"})),
        Err(e) => json!({"type": "error", "message": e}),
    }
}

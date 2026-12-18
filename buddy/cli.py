"""The `buddy` command."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from buddy import __version__, client, config
from buddy.render import event_line

console = Console(highlight=False)
err = Console(stderr=True, highlight=False)


# ---- daemon ---------------------------------------------------------------

def _pythonw() -> str:
    exe = Path(sys.executable)
    if os.name == "nt":
        w = exe.with_name("pythonw.exe")
        if w.exists():
            return str(w)
    return str(exe)


def daemon_start() -> int:
    config.ensure_home()
    if asyncio.run(client.is_running()):
        console.print("[green]Buddy's daemon is already running.[/]")
        return 0
    config.state_path().unlink(missing_ok=True)
    log = open(config.daemon_log_path(), "a", encoding="utf-8")
    cmd = [_pythonw(), "-m", "buddy", "daemon", "run"]
    kwargs: dict = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL,
                    "cwd": str(config.home())}
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
    with console.status("Starting Buddy…"):
        for _ in range(50):
            time.sleep(0.2)
            if asyncio.run(client.is_running()):
                st = client.read_state() or {}
                console.print(f"[green]● Buddy is running[/] (pid {st.get('pid')}, "
                              f"port {st.get('port')})")
                return 0
    err.print(f"[red]Daemon didn't start.[/] See {config.daemon_log_path()}")
    return 1


def daemon_stop() -> int:
    if not asyncio.run(client.is_running()):
        console.print("Buddy's daemon isn't running.")
        config.state_path().unlink(missing_ok=True)
        return 0
    asyncio.run(client.call("shutdown"))
    for _ in range(25):
        time.sleep(0.2)
        if not asyncio.run(client.is_running()):
            console.print("[yellow]● Buddy stopped.[/]")
            return 0
    err.print("[red]Daemon didn't stop in time.[/]")
    return 1


def daemon_status() -> int:
    try:
        st = asyncio.run(client.call("status"))
    except client.DaemonNotRunning:
        console.print("[red]● Buddy is not running.[/]  Start it: [bold]buddy daemon start[/]")
        return 1
    up = st["uptime_s"]
    console.print(f"[green]● Buddy is running[/]  v{st['version']}  pid {st['pid']}  "
                  f"up {up // 3600}h {up % 3600 // 60}m")
    console.print(f"  model: {st['model']}")
    console.print(f"  data:  {st['home']}")
    return 0


# ---- chat -----------------------------------------------------------------

def chat(verbosity: str | None) -> int:
    cfg = config.load()
    level = verbosity or cfg.verbosity
    if not asyncio.run(client.is_running()):
        console.print("[dim]Daemon not running; starting it…[/]")
        if daemon_start() != 0:
            return 1
    console.print(f"[bold cyan]Buddy[/] v{__version__}  ·  [dim]/quit to leave, /clear to forget, "
                  f"/verbose quiet|normal|debug[/]")
    history: list[dict] = []
    while True:
        try:
            text = console.input("\n[bold green]you ›[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            return 0
        if not text:
            continue
        if text in ("/quit", "/exit", "/q"):
            return 0
        if text == "/clear":
            history.clear()
            console.print("[dim]Conversation cleared.[/]")
            continue
        if text.startswith("/verbose"):
            parts = text.split()
            if len(parts) == 2 and parts[1] in ("quiet", "normal", "debug"):
                level = parts[1]
            console.print(f"[dim]verbosity: {level}[/]")
            continue
        history.append({"role": "user", "content": text})
        try:
            answer = asyncio.run(_chat_turn(history, level))
        except KeyboardInterrupt:
            console.print("\n[dim](stopped)[/]")
            history.pop()
            continue
        except client.DaemonNotRunning as e:
            err.print(f"[red]{e}[/]")
            return 1
        if answer is None:
            history.pop()
        else:
            history.append({"role": "assistant", "content": answer})


async def _chat_turn(history: list[dict], level: str) -> str | None:
    started_text = False
    async for msg in client.stream("chat", {"messages": history, "trigger": "you"}):
        kind = msg.get("type")
        if kind == "event":
            if level == "quiet":
                continue
            if started_text:
                console.print()
                started_text = False
            line = event_line(msg["event"], show_trigger=False, debug=level == "debug")
            line.stylize("dim")
            console.print(line)
        elif kind == "chunk":
            if not started_text:
                console.print("[bold cyan]buddy ›[/] ", end="")
                started_text = True
            console.print(msg["text"], end="", markup=False)
        elif kind == "error":
            if started_text:
                console.print()
            err.print(f"[red]✖ {msg['message']}[/]")
            return None
        elif kind == "done":
            if started_text:
                console.print()
            return msg.get("text", "")
    return None


# ---- watch / log ----------------------------------------------------------

def watch(types: list[str] | None, debug: bool) -> int:
    console.print("[bold]Buddy live feed[/]  [dim](Ctrl+C to stop)[/]")

    async def run() -> None:
        async for msg in client.stream("watch", {"types": types or [], "backlog": 10}):
            if msg.get("type") == "event":
                console.print(event_line(msg["event"], debug=debug))
            elif msg.get("type") == "error":
                err.print(f"[red]{msg['message']}[/]")
                return

    while True:
        try:
            asyncio.run(run())
            console.print("[yellow]Daemon went away. Reconnecting…[/]")
        except KeyboardInterrupt:
            return 0
        except client.DaemonNotRunning:
            console.print("[yellow]Waiting for the daemon (buddy daemon start)…[/]")
        try:
            time.sleep(3)
        except KeyboardInterrupt:
            return 0


def log_cmd(since: str | None, type_: str | None, run: int | None, limit: int, debug: bool) -> int:
    try:
        msg = asyncio.run(client.call("log", {"since": since, "type": type_, "run": run,
                                              "limit": limit}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") == "error":
        err.print(f"[red]{msg['message']}[/]")
        return 1
    events = msg.get("events", [])
    if not events:
        console.print("[dim]No events match.[/]")
    for ev in events:
        console.print(event_line(ev, debug=debug))
    return 0


def usage_cmd(since: str) -> int:
    try:
        msg = asyncio.run(client.call("log", {"since": since, "type": "model_call",
                                              "limit": 100000}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") == "error":
        err.print(f"[red]{msg['message']}[/]")
        return 1
    totals: dict[tuple[str, str, str], list[int]] = {}
    for ev in msg.get("events", []):
        d = ev["data"]
        k = (d.get("provider", "?"), d.get("model", "?"), d.get("key_label", "?"))
        row = totals.setdefault(k, [0, 0, 0])
        row[0] += 1
        row[1] += int(d.get("prompt_tokens", 0))
        row[2] += int(d.get("output_tokens", 0))
    table = Table(title=f"Model usage since {since}")
    for col in ("provider", "model", "key", "calls", "input tokens", "output tokens"):
        table.add_column(col, justify="right" if col in ("calls",) or "tokens" in col else "left")
    for (p, m, k), (c, i, o) in sorted(totals.items()):
        table.add_row(p, m, k, str(c), f"{i:,}", f"{o:,}")
    console.print(table if totals else "[dim]No model calls yet.[/]")
    return 0


# ---- init / notify --------------------------------------------------------

def init_cmd() -> int:
    from buddy.llm import ollama_models

    config.ensure_home()
    cfg = config.load()
    console.print(f"[green]✔[/] Data folder: {config.home()}")
    console.print(f"[green]✔[/] Settings:    {config.config_path()}")
    try:
        models = asyncio.run(ollama_models(cfg.ollama_url))
        console.print(f"[green]✔[/] Ollama is running ({len(models)} models)")
        if cfg.local_model in models:
            console.print(f"[green]✔[/] Local model {cfg.local_model} is ready")
        else:
            console.print(f"[yellow]![/] Model {cfg.local_model} missing. Run: "
                          f"[bold]ollama pull {cfg.local_model}[/]")
    except Exception:
        console.print(f"[red]✖[/] Can't reach Ollama at {cfg.ollama_url}. Open the Ollama app.")
    if cfg.ntfy_topic:
        console.print("[green]✔[/] Phone alerts: ntfy topic set")
    else:
        console.print("[yellow]![/] Phone alerts off. Set ntfy_topic in config.toml, then "
                      "[bold]buddy notify test[/]")
    console.print("\nNext: [bold]buddy daemon start[/], then [bold]buddy chat[/] and, in a second "
                  "terminal, [bold]buddy watch[/]")
    return 0


def notify_cmd(message: str) -> int:
    try:
        msg = asyncio.run(client.call("notify", {"message": message, "title": "Buddy"}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") == "error":
        err.print(f"[red]✖ {msg['message']}[/]")
        return 1
    console.print("[green]✔ Sent. Check your phone.[/]")
    return 0


# ---- entry ----------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="buddy", description="Buddy, your personal AI agent.")
    p.add_argument("--version", action="version", version=f"buddy {__version__}")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("init", help="set up ~/.buddy and check Ollama")

    d = sub.add_parser("daemon", help="start, stop or check the background service")
    d.add_argument("action", choices=["start", "stop", "status", "restart", "run"])

    c = sub.add_parser("chat", help="talk to Buddy")
    c.add_argument("-v", "--verbosity", choices=["quiet", "normal", "debug"])

    w = sub.add_parser("watch", help="live feed of everything Buddy does")
    w.add_argument("--type", action="append", dest="types", help="only this event type")
    w.add_argument("--debug", action="store_true", help="show full event details")

    lg = sub.add_parser("log", help="browse history")
    lg.add_argument("--since", help="today, yesterday, 30m, 2h, 7d or 2026-12-18")
    lg.add_argument("--type", dest="type_", help="event type, e.g. model_call")
    lg.add_argument("--run", type=int, help="replay everything one request did")
    lg.add_argument("--limit", type=int, default=200)
    lg.add_argument("--debug", action="store_true")

    u = sub.add_parser("usage", help="tokens per provider and key")
    u.add_argument("--since", default="today")

    n = sub.add_parser("notify", help="phone alerts")
    n.add_argument("action", choices=["test", "send"])
    n.add_argument("message", nargs="?", default="Hello from Buddy 👋")
    return p


def main(argv: list[str] | None = None) -> int:
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    args = build_parser().parse_args(argv)
    if args.cmd == "init":
        return init_cmd()
    if args.cmd == "daemon":
        if args.action == "run":
            from buddy.daemon import run_foreground
            run_foreground()
            return 0
        if args.action == "restart":
            daemon_stop()
            return daemon_start()
        return {"start": daemon_start, "stop": daemon_stop, "status": daemon_status}[args.action]()
    if args.cmd == "chat":
        return chat(args.verbosity)
    if args.cmd == "watch":
        return watch(args.types, args.debug)
    if args.cmd == "log":
        return log_cmd(args.since, args.type_, args.run, args.limit, args.debug)
    if args.cmd == "usage":
        return usage_cmd(args.since)
    if args.cmd == "notify":
        return notify_cmd(args.message)
    return chat(None)

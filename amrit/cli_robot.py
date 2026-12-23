"""CLI for Phase 6: the floating robot, voice, timers and autostart."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from rich.console import Console

from amrit.naming import bot_name
from amrit import client, config

console = Console(highlight=False)
err = Console(stderr=True, highlight=False)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AmritAgent"
LEGACY_RUN_NAMES = ("AkshayaAgent", "BuddyAgent")


def _pythonw() -> str:
    w = Path(sys.executable).with_name("pythonw.exe")
    return str(w) if os.name == "nt" and w.exists() else sys.executable


# ---- robot ------------------------------------------------------------------

def robot_pid_path() -> Path:
    return config.home() / "robot.pid"


def robot_stop() -> bool:
    """Close the robot started by `amrit robot` (and its window). True if one was running."""
    p = robot_pid_path()
    try:
        pid = int(p.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    p.unlink(missing_ok=True)
    if os.name != "nt":
        return False
    r = subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0


def robot_cmd(foreground: bool, no_voice: bool) -> int:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        err.print('[red]The robot needs Qt.[/] Install it: pip install -e ".[robot]"')
        return 1
    if not asyncio.run(client.is_running()):
        from amrit.cli import daemon_start

        daemon_start()
    if foreground:
        from amrit.robot.app import main

        return main(with_voice=not no_voice)
    args = [_pythonw(), "-m", "amrit", "robot", "--foreground"] + (["--no-voice"] if no_voice else [])
    log = open(config.home() / "robot.log", "a", encoding="utf-8")
    kw: dict = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    proc = subprocess.Popen(args, **kw)
    robot_pid_path().write_text(str(proc.pid), encoding="utf-8")
    console.print(f"[green]🤖 {bot_name()} is on your screen[/] (bottom right). Click him for the menu, "
                  "drag him anywhere.")
    if not no_voice:
        cfg = config.load()
        console.print(f"   🎙 hold [bold]{cfg.ask_hotkey}[/] to talk, "
                      f"[bold]{cfg.dictate_hotkey}[/] to dictate into any app")
    return 0


# ---- timer ------------------------------------------------------------------

def timer_cmd(action: str, minutes: float | None, label: str, no_focus: bool) -> int:
    params: dict = {"action": action}
    if action == "start":
        params.update(minutes=minutes or 25, label=label, focus=not no_focus, by="you")
    try:
        res = asyncio.run(client.call("timer", params))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if res.get("type") == "error":
        err.print(f"[red]✖ {res['message']}[/]")
        return 1
    t = res["timer"]
    if t:
        r = t["remaining_s"]
        kind = "🎯 Focus" if t["focus"] else "⏱ Timer"
        console.print(f"{kind}: [bold]{t['label']}[/]  {r // 60:02d}:{r % 60:02d} left"
                      + ("  [dim](Amrit's notifications muted)[/]" if t["focus"] else ""))
    else:
        console.print("[dim]No timer running.[/]" if action != "stop" else "⏹ Timer stopped.")
    console.print(f"[dim]Focus today: {res['focus_today_min']:.0f} min[/]")
    return 0


# ---- voice ------------------------------------------------------------------

def voice_test(seconds: int) -> int:
    try:
        import numpy as np
        import sounddevice as sd

        from amrit.voice import SAMPLE_RATE, Voice, cleanup
    except ImportError:
        err.print('[red]Voice needs extra packages.[/] Install: pip install -e ".[voice]"')
        return 1
    cfg = config.load()
    v = Voice(cfg.whisper_model, cfg.whisper_device, cfg.ask_hotkey, cfg.dictate_hotkey,
              lambda s: None, lambda t: None)
    with console.status(f"Loading speech model {cfg.whisper_model} "
                        "(first time downloads it)…"):
        v._load()
    dev = sd.query_devices(kind="input")["name"]
    console.print(f"🎙 Mic: {dev}. Speak for {seconds} seconds…")
    audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
    sd.wait()
    level = float(np.abs(audio).max())
    if level < 0.01:
        console.print("[yellow]! Very quiet: check the mic isn't muted (Windows Settings → "
                      "Privacy → Microphone).[/]")
    t0 = time.time()
    with console.status("Transcribing on this laptop…"):
        raw = v.transcribe(audio[:, 0])
    console.print(f"[dim]heard:[/]   {raw or '(nothing)'}")
    console.print(f"[dim]cleaned:[/] [bold]{cleanup(raw) or '(nothing)'}[/]  "
                  f"[dim]{time.time() - t0:.1f}s, audio not saved[/]")
    return 0


# ---- autostart ------------------------------------------------------------------

def autostart_cmd(action: str) -> int:
    if os.name != "nt":
        err.print("Autostart is Windows-only for now.")
        return 1
    import winreg

    cmd = f'"{_pythonw()}" -m amrit start --tray'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        if action == "on":
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
            for old in LEGACY_RUN_NAMES:
                try:
                    winreg.DeleteValue(k, old)
                except FileNotFoundError:
                    pass
            console.print("[green]✔ Amrit starts when you sign in[/] (service + tray app).")
        elif action == "off":
            for name in (RUN_NAME, *LEGACY_RUN_NAMES):
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
            console.print("✔ Autostart off.")
        else:
            try:
                val, _ = winreg.QueryValueEx(k, RUN_NAME)
                console.print(f"Autostart [green]on[/]: {val}")
            except FileNotFoundError:
                console.print("Autostart [dim]off[/]. Turn on: amrit autostart on")
    return 0


# ---- wiring ----------------------------------------------------------------------

def add_parsers(sub) -> None:
    rb = sub.add_parser("robot", help="show the floating robot")
    rb.add_argument("--foreground", action="store_true", help=argparse_hidden())
    rb.add_argument("--no-voice", action="store_true", help="no push-to-talk hotkeys")
    tm = sub.add_parser("timer", help="focus timer: amrit timer 25 \"essay\"")
    tm.add_argument("minutes", nargs="?", help="minutes, or 'stop' / 'status'")
    tm.add_argument("label", nargs="*")
    tm.add_argument("--no-focus", action="store_true", help="don't mute notifications")
    vo = sub.add_parser("voice", help="test the mic and speech-to-text")
    vo.add_argument("action", choices=["test"], nargs="?", default="test")
    vo.add_argument("--seconds", type=int, default=5)
    sub.add_parser("doctor", help="check setup: what works, what's missing, how to fix")
    au = sub.add_parser("autostart", help="start Amrit when you sign in")
    au.add_argument("action", choices=["on", "off", "status"], nargs="?", default="status")


def argparse_hidden():
    import argparse

    return argparse.SUPPRESS


def dispatch(args) -> int | None:
    if args.cmd == "robot":
        return robot_cmd(args.foreground, args.no_voice)
    if args.cmd == "timer":
        m = args.minutes
        if m in (None, "status"):
            return timer_cmd("status", None, "", False)
        if m == "stop":
            return timer_cmd("stop", None, "", False)
        try:
            minutes = float(m)
        except ValueError:
            err.print("[red]Usage:[/] amrit timer 25 \"what you're doing\" | stop | status")
            return 1
        return timer_cmd("start", minutes, " ".join(args.label), args.no_focus)
    if args.cmd == "voice":
        return voice_test(args.seconds)
    if args.cmd == "doctor":
        from amrit.doctor import run

        return run()
    if args.cmd == "autostart":
        return autostart_cmd(args.action)
    return None

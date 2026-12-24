"""amrit doctor: one screen that says what works, what's missing, and the exact fix."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import shutil
import sys

from rich.console import Console

from amrit import client, config

console = Console(highlight=False)

OK, WARN, BAD = "[green]✔[/]", "[yellow]![/]", "[red]✖[/]"


def _dir_size(path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def checks() -> list[tuple[str, str, str, str]]:
    """(status, area, detail, fix). Never raises: a broken check is itself a finding."""
    out: list[tuple[str, str, str, str]] = []

    def add(st, area, detail, fix=""):
        out.append((st, area, detail, fix))

    v = sys.version_info
    add(OK if v >= (3, 11) else BAD, "python", f"{v.major}.{v.minor}.{v.micro}",
        "" if v >= (3, 11) else "install Python 3.12")

    try:
        cfg = config.load()
        add(OK, "config", str(config.config_path()))
    except Exception as e:  # tomllib error, BOM, bad value
        add(BAD, "config", f"can't read: {e}", "fix or delete ~/.amrit/config.toml, then amrit init")
        return out

    running = asyncio.run(client.is_running())
    st = client.read_state() or {}
    add(OK if running else BAD, "daemon",
        f"running (pid {st.get('pid')}, port {st.get('port')})" if running else "not running",
        "" if running else "amrit daemon start")

    local_on = True
    try:
        import json as _json
        import sqlite3

        with sqlite3.connect(str(config.db_path())) as db:
            row = db.execute("SELECT v FROM settings WHERE k='local_model'").fetchone()
        local_on = _json.loads(row[0]) if row else True
    except Exception:
        pass
    try:
        if not local_on:
            raise LookupError
        from amrit.llm import ollama_models

        models = asyncio.run(ollama_models(cfg.ollama_url))
        base = {m.split(":")[0] for m in models}
        add(OK if cfg.local_model in models or cfg.local_model.split(":")[0] in base else WARN,
            "ollama", f"{len(models)} models; chat model {cfg.local_model}",
            "" if cfg.local_model in models else f"ollama pull {cfg.local_model}")
        emb = cfg.embed_model.split(":")[0] in base
        add(OK if emb else WARN, "embeddings",
            cfg.embed_model if emb else "missing: file search is keyword-only",
            "" if emb else f"ollama pull {cfg.embed_model}")
    except LookupError:
        add(OK, "ollama", "off by you (saves RAM); mail and file questions need it",
            "amrit local on")
    except Exception:
        add(BAD, "ollama", f"not reachable at {cfg.ollama_url}",
            "install from ollama.com and start it")

    try:
        import keyring

        from amrit.keys import KeyStore

        backend = type(keyring.get_keyring()).__name__
        ks = KeyStore(config.db_path())
        counts = {p: sum(1 for k in ks.list(p) if k.available)
                  for p in ("groq", "gemini", "tavily", "brave", "github", "telegram")}
        add(OK, "keyring", backend)
        for p, n in counts.items():
            fix = f"amrit keys add {p}" if n == 0 else ""
            need = p in ("groq", "gemini")
            add(OK if n else (WARN if need else "[dim]·[/]"), f"keys.{p}",
                f"{n} usable" if n else "none", fix)
    except Exception as e:
        add(BAD, "keyring", str(e)[:80], "pip install keyring")

    try:
        from amrit.connectors import google as gg

        if gg.is_connected():
            add(OK, "google", "connected")
        elif gg.client_file().exists():
            add(WARN, "google", "client file present, not signed in", "amrit google login")
        else:
            add(WARN, "google", "not set up (Gmail, Calendar, Tasks)",
                "save the OAuth client as ~/.amrit/credentials.json, then amrit google login")
        for a in gg.extra_accounts():
            add(OK, f"google.{a['label']}", f"{a['email'] or 'connected'} (mail only)")
    except Exception as e:
        add(WARN, "google", str(e)[:80])

    add(OK if cfg.ntfy_topic else WARN, "phone", "ntfy topic set" if cfg.ntfy_topic
        else "no ntfy topic: no phone pushes or Yes/No buttons",
        "" if cfg.ntfy_topic else "set \\[notify] ntfy_topic in ~/.amrit/config.toml")

    on_path = shutil.which("amrit") is not None
    add(OK if on_path else WARN, "PATH", "amrit command found" if on_path
        else "amrit only works by full path",
        "" if on_path else "add %USERPROFILE%\\.amrit\\bin to your user PATH")

    for extra, mods in (("robot", ("PySide6",)), ("voice", ("faster_whisper", "sounddevice",
                                                         "keyboard", "comtypes"))):
        missing = [m for m in mods if importlib.util.find_spec(m) is None]
        add(OK if not missing else WARN, extra, "installed" if not missing
            else f"missing {', '.join(missing)}", "" if not missing else
            f'pip install -e ".[{extra}]"')

    if importlib.util.find_spec("sounddevice"):
        try:
            import sounddevice as sd

            add(OK, "mic", sd.query_devices(kind="input")["name"])
        except Exception:
            add(WARN, "mic", "no input device", "check Windows Settings → Privacy → Microphone")

    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
                winreg.QueryValueEx(k, "AmritAgent")
            add(OK, "autostart", "on")
        except OSError:
            add("[dim]·[/]", "autostart", "off", "amrit autostart on")

    size = _dir_size(config.home()) / 1e6
    add(OK if size < 2000 else WARN, "storage", f"~/.amrit uses {size:.0f} MB",
        "" if size < 2000 else "lower [logs] keep_days")
    return out


def run() -> int:
    rows = checks()
    console.print("[bold]Amrit doctor[/]\n")
    for st, area, detail, fix in rows:
        console.print(f" {st} {area:<12} {detail}" + (f"\n   [dim]→ {fix}[/]" if fix else ""))
    bad = sum(1 for r in rows if r[0] == BAD)
    warn = sum(1 for r in rows if r[0] == WARN)
    console.print(f"\n{'[red]' if bad else '[green]'}{bad} broken[/], {warn} to set up.")
    return 1 if bad else 0

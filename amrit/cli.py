"""The `amrit` command."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from amrit.naming import bot_name
from amrit import __version__, agent_bridge, client, config
from amrit.render import event_line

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
        console.print(f"[green]{bot_name()}'s daemon is already running.[/]")
        return 0
    config.state_path().unlink(missing_ok=True)
    log = open(config.daemon_log_path(), "a", encoding="utf-8")
    cmd = [_pythonw(), "-m", "amrit", "daemon", "run"]
    kwargs: dict = {"stdout": log, "stderr": log, "stdin": subprocess.DEVNULL,
                    "cwd": str(config.home())}
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
    with console.status(f"Starting {bot_name()}…"):
        for _ in range(50):
            time.sleep(0.2)
            if asyncio.run(client.is_running()):
                st = client.read_state() or {}
                console.print(f"[green]● {bot_name()} is running[/] (pid {st.get('pid')}, "
                              f"port {st.get('port')})")
                return 0
    err.print(f"[red]Daemon didn't start.[/] See {config.daemon_log_path()}")
    return 1


def daemon_stop() -> int:
    if not asyncio.run(client.is_running()):
        console.print(f"{bot_name()}'s daemon isn't running.")
        config.state_path().unlink(missing_ok=True)
        return 0
    asyncio.run(client.call("shutdown"))
    for _ in range(25):
        time.sleep(0.2)
        if not asyncio.run(client.is_running()):
            console.print(f"[yellow]● {bot_name()} stopped.[/]")
            return 0
    err.print("[red]Daemon didn't stop in time.[/]")
    return 1


def daemon_status() -> int:
    try:
        st = asyncio.run(client.call("status"))
    except client.DaemonNotRunning:
        console.print(f"[red]● {bot_name()} is not running.[/]  Start it: [bold]amrit daemon start[/]")
        return 1
    up = st["uptime_s"]
    console.print(f"[green]● {bot_name()} is running[/]  v{st['version']}  pid {st['pid']}  "
                  f"up {up // 3600}h {up % 3600 // 60}m")
    console.print(f"  local model: {st['local_model']}")
    keys = "  ".join(f"{p}:{n}" for p, n in st["keys"].items())
    console.print(f"  usable keys: {keys}")
    console.print(f"  chat route:  {' → '.join(st['routes'].get('chat', []))}")
    console.print(f"  privacy:     {'[bold yellow]ON (local only)[/]' if st['privacy'] else 'off'}")
    console.print(f"  data:        {st['home']}")
    return 0


# ---- chat -----------------------------------------------------------------

def chat(verbosity: str | None) -> int:
    cfg = config.load()
    level = verbosity or cfg.verbosity
    if not asyncio.run(client.is_running()):
        console.print("[dim]Daemon not running; starting it…[/]")
        if daemon_start() != 0:
            return 1
    console.print(f"[bold cyan]{bot_name()}[/] v{__version__}  ·  [dim]/quit to leave, /clear to forget, "
                  f"/verbose quiet|normal|debug[/]")
    history: list[dict] = []
    try:
        return _chat_loop(history, level)
    finally:
        _save_summary(history)


def _save_summary(history: list[dict]) -> None:
    if sum(m["role"] == "user" for m in history) < 2:
        return
    try:
        with console.status("[dim]Saving a short note of this chat…[/]"):
            asyncio.run(asyncio.wait_for(client.call("chat_end", {"messages": history}), 120))
    except (client.DaemonNotRunning, asyncio.TimeoutError, KeyboardInterrupt, OSError):
        pass


def _chat_loop(history: list[dict], level: str) -> int:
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
    return await _render(client.stream("chat", {"messages": history, "trigger": "you"}), level)


async def _render(stream, level: str) -> str | None:
    """Print one streamed answer. Returns its text, or None if it failed."""
    started_text = False
    async for msg in stream:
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
                console.print("[bold cyan]amrit ›[/] ", end="")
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


def recipe_cmd(action: str, arg: str | None, name: str | None) -> int:
    if action == "list":
        res = _call("recipe_list")
        if res is None:
            return 1
        if not res["recipes"]:
            console.print('No recipes yet. Add one: amrit recipe add "<prompt>"')
        for r in res["recipes"]:
            console.print(f"  {r['name']}  [dim]runs: {r['runs']}[/]  {escape(r['title'])}")
        return 0
    if not arg:
        err.print(f"[red]Usage:[/] amrit recipe {action} <{'prompt' if action == 'add' else 'name'}>")
        return 1
    if action == "add":
        res = _call("recipe_add", {"prompt": arg, "name": name})
        if res is None:
            return 1
        console.print(f"Saved. Run it: amrit recipe run {res['recipe']['name']}")
        return 0
    if action == "rm":
        if _call("recipe_delete", {"name": arg}) is None:
            return 1
        console.print(f"Removed {escape(arg)}.")
        return 0
    try:
        level = config.load().verbosity
        text = asyncio.run(_render(client.stream("recipe_run", {"name": arg}), level))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    return 0 if text is not None else 1


def job_cmd(action: str, arg: str | None, recipe: str | None, prompt: str | None,
            title: str | None) -> int:
    if action == "list":
        res = _call("job_list")
        if res is None:
            return 1
        if not res["jobs"]:
            console.print(escape('No jobs yet. Try: amrit job add "weekdays 08:00" --recipe <name>'))
        for j in res["jobs"]:
            when = ("paused" if j["paused"] else
                    "next " + time.strftime("%a %d %b %H:%M", time.localtime(j["next_run"])))
            failed = "  [red]last run failed[/]" if j["last_ok"] is False else ""
            console.print(f"  #{j['id']}  {escape(j['title'])}  [dim]{j['describe']}, {when}[/]{failed}")
        if not res["enabled"]:
            console.print(escape("The schedule is off ([jobs] enabled = false in config.toml)."))
        return 0
    if not arg:
        what = 'add "<schedule>" (--recipe <name> | --prompt "...")' if action == "add" else f"{action} <id>"
        err.print(f"[red]Usage:[/] amrit job {escape(what)}")
        return 1
    if action == "add":
        res = _call("job_add", {"schedule": arg, "recipe": recipe, "prompt": prompt, "title": title})
        if res is None:
            return 1
        j = res["job"]
        console.print(f"Job #{j['id']} saved: {escape(j['title'])}, {j['describe']}.")
        return 0
    if action == "run":
        try:
            text = asyncio.run(_render(client.stream("job_run", {"id": arg}), config.load().verbosity))
        except client.DaemonNotRunning as e:
            err.print(f"[red]{e}[/]")
            return 1
        return 0 if text is not None else 1
    method, done = {"pause": ("job_pause", "Paused"), "resume": ("job_resume", "Resumed"),
                    "rm": ("job_delete", "Removed")}[action]
    if _call(method, {"id": arg}) is None:
        return 1
    console.print(f"{done} job {escape(arg)}.")
    return 0


# ---- watch / log ----------------------------------------------------------

def watch(types: list[str] | None, debug: bool) -> int:
    console.print(f"[bold]{bot_name()} live feed[/]  [dim](Ctrl+C to stop)[/]")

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
            console.print("[yellow]Waiting for the daemon (amrit daemon start)…[/]")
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

def _fix_user_path(bin_dir: str) -> None:
    """Put ~/.amrit/bin on the user PATH, replacing the folders of older app names."""
    try:
        import ctypes
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            try:
                val, kind = winreg.QueryValueEx(k, "Path")
            except FileNotFoundError:
                val, kind = "", winreg.REG_EXPAND_SZ
            parts = [p for p in val.split(";") if p and not any(
                p.rstrip("\\").lower().endswith(f"\\.{n}\\bin") for n in ("akshaya", "buddy"))]
            if bin_dir.lower() not in (p.lower() for p in parts):
                parts.append(bin_dir)
            new = ";".join(parts)
            if new != val:
                winreg.SetValueEx(k, "Path", 0, kind, new)
                ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 2000, None)
    except Exception:
        pass


def init_cmd() -> int:
    from amrit.llm import ollama_models

    config.ensure_home()
    cfg = config.load()
    shim = config.home() / "bin" / "amrit.cmd"
    if os.name == "nt":
        shim.parent.mkdir(exist_ok=True)
        shim.write_text(f'@echo off\r\n"{Path(sys.executable).with_name("amrit.exe")}" %*\r\n',
                        encoding="ascii")
        for old in ("akshaya.cmd", "buddy.cmd"):   # shims from older names
            (shim.parent / old).unlink(missing_ok=True)
        _fix_user_path(str(shim.parent))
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
                      "[bold]amrit notify test[/]")
    console.print("\nNext: [bold]amrit daemon start[/], then [bold]amrit chat[/] and, in a second "
                  "terminal, [bold]amrit watch[/]")
    return 0


def notify_cmd(message: str) -> int:
    try:
        msg = asyncio.run(client.call("notify", {"message": message, "title": bot_name()}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") == "error":
        err.print(f"[red]✖ {msg['message']}[/]")
        return 1
    console.print("[green]✔ Sent. Check your phone.[/]")
    return 0


def hook_setup() -> int:
    shim = config.home() / "bin" / "amrit.cmd"
    # plain print: rich would wrap long lines and break the JSON
    print(agent_bridge.settings_snippet())
    print(f'\nMerge this "hooks" block into {Path.home() / ".claude" / "settings.json"} '
          f"yourself, or run `amrit hook install` (a Yes/No card does it).")
    if os.name == "nt" and not shim.exists():
        console.print("[yellow]![/] That shim doesn't exist yet. Run: [bold]amrit init[/]")
    return 0


def hook_install() -> int:
    try:
        msg = asyncio.run(client.call("hook_install", {}))
    except client.DaemonNotRunning as e:
        console.print(f"[red]✖[/] {e}")
        return 1
    if msg.get("type") == "error":
        print(f"✖ {msg['message']}")
        return 1
    print(msg["message"])
    if msg.get("card"):
        print("On Yes:")
        for line in msg["plan"]:
            print(f"  - {line}")
        print(f"Answer: amrit inbox yes {msg['card']}")
        if os.name == "nt" and not (config.home() / "bin" / "amrit.cmd").exists():
            console.print("[yellow]![/] The hook's shim doesn't exist yet. Run: [bold]amrit init[/]")
    return 0


def phone_app_cmd() -> int:
    """Show the QR that pairs the Android app."""
    try:
        msg = asyncio.run(client.call("app_pair_code"))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") != "app_code":
        why = msg.get("message", "failed")
        err.print(why, style="red", markup=False)
        if "Tailscale" in why:
            console.print("Install Tailscale from https://tailscale.com/download on this laptop "
                          "and on your phone,\nsign in on both with the same account, then run: "
                          "amrit phone app", highlight=False)
        return 1
    import segno

    print()
    segno.make(msg["qr_text"], error="m").terminal(compact=True, border=2)
    console.print(msg["qr_text"], highlight=False, markup=False, soft_wrap=True)
    console.print(f"\nOpen the {bot_name()} app on your phone → Pair → scan "
                  "(the code works once, for 10 minutes).", highlight=False)
    return 0


def phone_devices_cmd(action: str, device_id: str | None) -> int:
    """List or remove paired phones; works on the file when the daemon is down."""
    if action == "revoke" and not device_id:
        err.print("Which one? amrit phone revoke <id> (see amrit phone devices)", markup=False)
        return 1
    try:
        if action == "revoke":
            msg = asyncio.run(client.call("app_revoke", {"id": device_id}))
        else:
            msg = asyncio.run(client.call("app_devices"))
    except client.DaemonNotRunning:
        from amrit.daemon import _owner_only
        from amrit.remote import DeviceStore

        store = DeviceStore(_owner_only)
        if action == "revoke":
            msg = ({"type": "ok"} if store.revoke(device_id) else
                   {"type": "error", "message": f"no device {device_id!r}"})
        else:
            msg = {"type": "app_devices", "devices": store.public()}
    if msg.get("type") == "error":
        err.print(msg.get("message", "failed"), style="red", markup=False)
        return 1
    if action == "revoke":
        console.print(f"Removed {device_id}.", highlight=False, markup=False)
        return 0
    if not msg["devices"]:
        console.print("No phone app paired yet: amrit phone app", highlight=False)
    for d in msg["devices"]:
        console.print(f"{d['id']}  {d['device']}  paired {d['paired']}  "
                      f"last seen {d['last_seen'] or 'never'}", highlight=False, markup=False)
    return 0


def phone_cmd(action: str, device_id: str | None = None) -> int:
    if action == "app":
        return phone_app_cmd()
    if action in ("devices", "revoke"):
        return phone_devices_cmd(action, device_id)
    try:
        msg = asyncio.run(client.call("phone", {"action": action}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg.get("type") == "error":
        err.print(msg.get("message", "failed"), style="red", markup=False)
        return 1
    if action == "pair":
        console.print(f"Send [bold]/pair {msg['code']}[/] to your bot "
                      f"(valid {msg['minutes']} minutes).")
        return 0
    console.print(f"Phone chat paired: {'yes' if msg['paired'] else 'no'}")
    if not msg["running"]:
        console.print("[dim]Bot not running: amrit keys add telegram main, then "
                      "amrit daemon restart.[/]", highlight=False)
    elif msg["privacy"]:
        console.print("[dim]Paused: local-only mode is on.[/]")
    return 0


def deck_cmd(action: str) -> int:
    """The phone's screen view. Changes the config file, so no daemon is needed."""
    try:
        if action != "status":
            config.set_deck_screen_view(action == "on")
        config.ensure_home()
    except (OSError, ValueError) as e:
        err.print(str(e), style="red", markup=False)
        return 1
    if config.deck_screen_view():
        console.print("[yellow]Screen view on[/]: a paired phone can see this laptop's screen. "
                      "Turn it off with: amrit deck screen off", highlight=False)
    else:
        console.print("Screen view off: phones cannot see this screen. Allow it with: "
                      "amrit deck screen on", highlight=False)
    return 0


# ---- keys / privacy -------------------------------------------------------

def _keystore():
    from amrit.keys import KeyStore

    config.ensure_home()
    return KeyStore(config.db_path())


def keys_add(provider: str, label: str | None, note: str) -> int:
    import getpass

    from amrit.keys import PROVIDERS

    provider = provider.lower()
    if provider not in PROVIDERS:
        err.print(f"[red]Unknown provider.[/] Use one of: {', '.join(PROVIDERS)}")
        return 1
    ks = _keystore()
    if not label:
        n = len(ks.list(provider)) + 1
        label = f"{provider}{n}"
    console.print(f"Adding [bold]{provider}[/] key as [bold]{label}[/]. "
                  "Paste it and press Enter (nothing will show):")
    secret = getpass.getpass("key: ").strip()
    if not secret:
        err.print("[red]No key entered.[/]")
        return 1
    ks.add(provider, label, secret, note)
    ks.close()
    console.print(f"[green]✔ Saved to Windows Credential Manager as amrit-agent / {provider}:{label}[/]")
    console.print(f"  Check it: [bold]amrit keys test {provider} {label}[/]")
    return 0


KEY_TEMPLATE = """# Amrit one-time key import. Fill in values, then run:  amrit keys import
# Amrit moves every key into Windows Credential Manager and DELETES this file.
# Label = left side (any name), key = right side in quotes. Leave unused lines empty.

[groq]
groq1 = ""
groq2 = ""
groq3 = ""
groq4 = ""
groq5 = ""

[gemini]
gem1 = ""
gem2 = ""

[tavily]
tavily1 = ""

[brave]
brave1 = ""
brave2 = ""
brave3 = ""

[github]
github1 = ""

[telegram]
main = ""
"""


def key_import_path() -> Path:
    return config.home() / "keys-import.toml"


def keys_import(path: str | None) -> int:
    import tomllib

    from amrit.keys import PROVIDERS

    f = Path(path) if path else key_import_path()
    if not f.exists():
        config.ensure_home()
        f.write_text(KEY_TEMPLATE, encoding="utf-8")
        console.print(f"Created [bold]{f}[/]. Fill in your keys, save, then run "
                      "[bold]amrit keys import[/] again.")
        return 0
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as e:
        err.print(f"[red]Can't read {f.name}:[/] {e}. Check the quotes around each key.")
        return 1
    todo, skipped = [], []
    for provider, entries in data.items():
        if provider not in PROVIDERS or not isinstance(entries, dict):
            skipped.append(provider)
            continue
        for label, secret in entries.items():
            if isinstance(secret, str) and secret.strip():
                if ":" in label or not label:
                    err.print(f"[red]Bad label {label!r} in [{provider}]: no ':' allowed.[/] "
                              "Nothing was imported.")
                    return 1
                todo.append((provider, label, secret.strip()))
    if not todo:
        console.print("[yellow]No keys filled in yet.[/] The file was left in place.")
        return 1
    ks = _keystore()
    backend = type(getattr(ks.backend, "get_keyring", lambda: ks.backend)()).__name__
    if os.name == "nt" and "WinVault" not in backend and "Dict" not in backend:
        err.print(f"[red]Keyring backend is {backend}, not Windows Credential Manager.[/] "
                  "Refusing to import.")
        ks.close()
        return 1
    added = []
    try:
        for provider, label, secret in todo:
            ks.add(provider, label, secret, note="imported")
            added.append(f"{provider}:{label}")
    finally:
        ks.close()
        # overwrite then delete, so the plain-text keys don't linger on disk
        try:
            f.write_text("#" * len(f.read_text(encoding="utf-8-sig")), encoding="utf-8")
        except OSError:
            pass
        try:
            f.unlink(missing_ok=True)
        except OSError as e:
            err.print(f"[red]Could not delete {f}: {e}. Delete it by hand now.[/]")
    console.print(f"[green]✔ Imported {len(added)} keys into Windows Credential Manager:[/] "
                  + ", ".join(added))
    if skipped:
        console.print(f"[yellow]Skipped unknown sections:[/] {', '.join(skipped)}")
    if not f.exists():
        console.print(f"[green]✔ Deleted {f}[/]. Now run: [bold]amrit keys test[/]")
    console.print("[dim]If your editor keeps backups or unsaved tabs (Notepad, VS Code), "
                  "close that tab without saving.[/]")
    return 0


def keys_list() -> int:
    import time as _t

    from amrit.events import EventLog

    ks = _keystore()
    log = EventLog(config.db_path(), config.logs_dir())
    used = log.tokens_today()
    table = Table(title=f"{bot_name()} keys (labels only, secrets stay in the keyring)")
    for col in ("provider", "label", "status", "tokens today", "note"):
        table.add_column(col, justify="right" if col == "tokens today" else "left")
    for k in ks.list():
        if k.disabled:
            status = f"[red]disabled[/] {k.last_error}"
        elif k.cooldown_until > _t.time():
            status = f"[yellow]cooling {int(k.cooldown_until - _t.time())}s[/]"
        else:
            status = "[green]ok[/]"
        table.add_row(k.provider, k.label, status, f"{used.get((k.provider, k.label), 0):,}", k.note)
    console.print(table if ks.list() else "[dim]No keys yet. Add one: amrit keys add groq[/]")
    ks.close()
    log.close()
    return 0


def keys_remove(provider: str, label: str) -> int:
    ks = _keystore()
    ok = ks.remove(provider, label)
    ks.close()
    console.print("[green]✔ Removed.[/]" if ok else "[yellow]No such key.[/]")
    return 0 if ok else 1


def keys_test(provider: str | None, label: str | None) -> int:
    from amrit.keytest import check_key

    cfg = config.load()
    ks = _keystore()
    keys = [k for k in ks.list(provider) if not label or k.label == label]
    if not keys:
        console.print("[dim]No matching keys.[/]")
        return 1
    bad = 0
    for k in keys:
        secret = ks.secret(k.provider, k.label)
        if not secret:
            ok, why = False, "secret missing from keyring"
        else:
            with console.status(f"testing {k.provider}:{k.label}…"):
                ok, why = check_key(k.provider, secret, cfg)
        if ok:
            ks.mark_ok(k.provider, k.label)
        bad += not ok
        mark = "[green]✔[/]" if ok else "[red]✖[/]"
        console.print(f"{mark} {k.provider}:{k.label}  {why}")
    ks.close()
    return 1 if bad else 0


def start_cmd(no_robot: bool, qt: bool = False, tray: bool = False) -> int:
    """One command for everything: daemon, Ollama (if the local model is on) and the app:
    the Tauri app (tray + window) by default, the Qt robot with --qt or if it isn't built."""
    from amrit import ollama_ctl

    rc = daemon_start()
    if rc:
        return rc
    try:
        local_on = asyncio.run(client.call("local", {})).get("on", True)
    except Exception:
        local_on = True
    if local_on:
        console.print(f"Ollama: {ollama_ctl.start()}")
    else:
        console.print("Ollama: not started (local model is off; amrit local on)")
    if no_robot:
        return 0
    if not qt:
        from amrit import desktop_ctl

        if desktop_ctl.launch(hidden=tray):
            console.print(f"[green]{bot_name()} app:[/] " + ("in the tray (bottom right)" if tray
                          else "window open; it stays in the tray when you close it"))
            return 0
        console.print("[yellow]Desktop app not built yet[/] (cd desktop; cargo build --release). "
                      "Using the Qt robot.")
    from amrit.cli_robot import robot_cmd

    return robot_cmd(False, False)


def stop_cmd() -> int:
    """Close the robot, stop the daemon and quit Ollama."""
    from amrit import ollama_ctl
    from amrit import desktop_ctl
    from amrit.cli_robot import robot_stop

    if robot_stop():
        console.print("Robot closed.")
    if desktop_ctl.stop():
        console.print(f"{bot_name()} app closed.")
    rc = daemon_stop()
    console.print(f"Ollama: {ollama_ctl.stop()}")
    return rc


def local_cmd(action: str) -> int:
    params = {} if action == "status" else {"on": action == "on"}
    try:
        msg = asyncio.run(client.call("local", params))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg["on"]:
        console.print("[green]Local model on[/]: mail, files and private chats run on this laptop. "
                      "Ollama started; it frees its RAM after 2 minutes idle.")
    else:
        console.print("[yellow]Local model off[/]: Ollama quit, no RAM used. Chat uses the cloud; mail, "
                      "file and private questions are refused until: amrit local on")
    return 0


def privacy_cmd(action: str) -> int:
    params = {} if action == "status" else {"on": action == "on"}
    try:
        msg = asyncio.run(client.call("privacy", params))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1
    if msg["on"]:
        extra = " (forced by config.toml)" if msg.get("forced_by_config") else ""
        console.print(f"[bold yellow]🔒 Privacy mode ON[/]: everything stays on the local model{extra}.")
    else:
        console.print("Privacy mode off: cloud models allowed by the router.")
    return 0


# ---- memory / projects / files -------------------------------------------

def _call(method: str, params: dict | None = None) -> dict | None:
    try:
        msg = asyncio.run(client.call(method, params or {}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return None
    if msg.get("type") == "error":
        err.print(f"[red]✖ {msg['message']}[/]")
        return None
    return msg


def memory_cmd(action: str, args: list[str]) -> int:
    params: dict = {"action": action}
    try:
        if action == "add":
            params.update(kind=args[0], text=" ".join(args[1:]))
        elif action == "edit":
            params.update(id=int(args[0]), text=" ".join(args[1:]))
        elif action in ("remove", "forget_summary"):
            params.update(id=int(args[0]))
    except (IndexError, ValueError):
        err.print("[red]Usage:[/] amrit memory add <kind> <text> | edit <id> <text> | "
                  "remove <id> | forget-summary <id>")
        return 1
    msg = _call("memory", params)
    if msg is None:
        return 1
    if not msg["facts"]:
        console.print("[dim]No facts yet. Add some, e.g.:[/]")
        console.print('  amrit memory add goal "Win a hackathon before March"')
        console.print('  amrit memory add skill "Python, React, Flask"')
        console.print(f"[dim]  kinds: {', '.join(msg['kinds'])}[/]")
    else:
        table = Table(title=f"What {bot_name()} knows about you")
        table.add_column("id", justify="right")
        table.add_column("kind")
        table.add_column("fact")
        table.add_column("from", style="dim")
        for f in msg["facts"]:
            table.add_row(str(f["id"]), f["kind"], f["text"],
                          "learned" if f.get("source") == "auto" else f.get("source", "you"))
        console.print(table)
        if any(f.get("source") == "auto" for f in msg["facts"]):
            console.print("[dim]'learned' = picked up from your chats. Wrong? amrit memory remove <id>[/]")
    if msg["summaries"] and action in ("list", "forget_summary"):
        console.print("\n[bold]Recent chat notes[/] [dim](amrit memory forget-summary <id>)[/]")
        from datetime import datetime as _dt
        for s in msg["summaries"][-10:]:
            console.print(f"  [dim]#{s['id']} {_dt.fromtimestamp(s['t']):%d %b %H:%M}[/]  {s['text']}")
    return 0


def _age(t: float) -> str:
    if not t:
        return "-"
    d = time.time() - t
    if d < 3600:
        return f"{int(d // 60)}m"
    if d < 86400:
        return f"{int(d // 3600)}h"
    return f"{int(d // 86400)}d"


def projects_cmd(scan: bool, name: str | None) -> int:
    if name:
        msg = _call("project_show", {"name": name})
        if msg is None:
            return 1
        p, d = msg["project"], msg["detail"]
        console.print(f"[bold cyan]{p['name']}[/]  [dim]{p['path']}[/]")
        console.print(f"  stack:   {', '.join(p['stack']) or '?'}")
        console.print(f"  branch:  {p['branch']}   commits: {p['commits']}   remote: {p['remote'] or '-'}")
        if d["recent_commits"]:
            console.print("  [bold]recent commits[/]")
            for c in d["recent_commits"]:
                console.print(f"    {c}")
        if d["uncommitted"]:
            console.print(f"  [yellow]uncommitted ({len(d['uncommitted'])})[/]")
            for s in d["uncommitted"][:10]:
                console.print(f"    {s}")
        if d["todos"]:
            console.print(f"  [bold]TODO/FIXME[/] ({d['todo_total']})")
            for s in d["todos"]:
                console.print(f"    {s}", markup=False)
        return 0
    with console.status("Scanning your repos…" if scan else "Loading projects…"):
        msg = _call("projects", {"scan": scan})
    if msg is None:
        return 1
    table = Table(title=f"Your projects ({len(msg['projects'])})")
    for col in ("name", "stack", "branch", "last commit", "message", "dirty", "TODOs"):
        table.add_column(col, justify="right" if col in ("dirty", "TODOs", "last commit") else "left",
                         overflow="fold")
    for p in msg["projects"]:
        table.add_row(p["name"], ", ".join(p["stack"][:3]), p["branch"],
                      _age(p["last_commit_t"]), p["last_commit_msg"][:40],
                      f"[yellow]{p['dirty']}[/]" if p["dirty"] else "0", str(p["todos"]))
    console.print(table)
    console.print("[dim]Details: amrit projects show <name>   Re-scan: amrit projects --scan[/]")
    return 0


def files_cmd(action: str, query: list[str], full: bool) -> int:
    if action == "status":
        msg = _call("files_status")
        if msg is None:
            return 1
        console.print(f"files: {msg['files']:,}   chunks: {msg['chunks']:,}   "
                      f"with embeddings: {msg['embedded_chunks']:,}")
        console.print("search by meaning: " + ("[green]on[/]" if msg["embeddings"] else
                      f"[yellow]off[/] (run: ollama pull {msg['embed_model']})"))
        console.print("roots: " + ", ".join(msg["roots"]))
        return 0
    if action == "index":
        async def run() -> int:
            async for m in client.stream("files_index", {"full": full}):
                if m["type"] == "progress":
                    console.print(f"[dim]  {m['message']}[/]")
                elif m["type"] == "error":
                    err.print(f"[red]✖ {m['message']}[/]")
                    return 1
                elif m["type"] == "done":
                    r = m["result"]
                    console.print(f"[green]✔ indexed {r['indexed']} files ({r['chunks']} chunks), "
                                  f"removed {r['removed']}, {r['seconds']}s[/]"
                                  + ("" if r["embeddings"] else "  [yellow]keyword-only[/]"))
                    return 0
            return 1
        try:
            with console.status("Indexing files (first run can take a while)…"):
                return asyncio.run(run())
        except client.DaemonNotRunning as e:
            err.print(f"[red]{e}[/]")
            return 1
    q = " ".join(query)
    if not q:
        err.print('[red]Usage:[/] amrit files search "where is the auth code"')
        return 1
    msg = _call("files_search", {"query": q, "k": 8})
    if msg is None:
        return 1
    if not msg["hits"]:
        console.print("[dim]No matches. Index first: amrit files index[/]")
    for h in msg["hits"]:
        console.print(f"[bold]{h['path']}[/]  [dim]score {h['score']}[/]")
        snippet = " ".join(h["text"].split())[:200]
        console.print("  " + snippet, style="dim", markup=False)
    return 0


# ---- entry ----------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="amrit", description=f"{bot_name()}, your personal AI agent.")
    p.add_argument("--version", action="version", version=f"amrit {__version__}  (built by Amrit, github.com/AmritVenkat)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("init", help="set up ~/.amrit and check Ollama")

    k = sub.add_parser("keys", help="add, list, test or remove API keys")
    ksub = k.add_subparsers(dest="keys_action", required=True)
    ka = ksub.add_parser("add", help="store a key in the OS keyring (you paste it, hidden)")
    ka.add_argument("provider", help="groq, gemini, tavily, brave, github or telegram")
    ka.add_argument("name", nargs="?", help="same as --label")
    ka.add_argument("--label", help="name for this key, e.g. personal or groq2")
    ka.add_argument("--note", default="", help="what this key is reserved for")
    ksub.add_parser("list", help="show keys (labels only) and today's usage")
    ki = ksub.add_parser("import", help="move keys from ~/.amrit/keys-import.toml into the "
                         "keyring, then delete the file")
    ki.add_argument("path", nargs="?")
    kr = ksub.add_parser("remove", help="delete a key from the keyring")
    kr.add_argument("provider")
    kr.add_argument("label")
    kt = ksub.add_parser("test", help="make one tiny real request per key")
    kt.add_argument("provider", nargs="?")
    kt.add_argument("label", nargs="?")

    mem = sub.add_parser("memory", help=f"view and edit what {bot_name()} knows about you")
    mem.add_argument("action", nargs="?", default="list",
                     choices=["list", "add", "edit", "remove", "forget-summary"])
    mem.add_argument("rest", nargs="*", help="kind and text, or id")

    pj = sub.add_parser("projects", help="dashboard of your git repos")
    pj.add_argument("show", nargs="?", choices=["show"], help="show one project")
    pj.add_argument("name", nargs="?")
    pj.add_argument("--scan", action="store_true", help="re-scan your folders first")

    fl = sub.add_parser("files", help="search your files by meaning")
    fl.add_argument("action", choices=["index", "search", "status"])
    fl.add_argument("query", nargs="*")
    fl.add_argument("--full", action="store_true", help="re-index everything")

    from amrit.cli_connectors import add_parsers
    from amrit.cli_robot import add_parsers as add_robot

    add_parsers(sub)
    add_robot(sub)

    st = sub.add_parser("start", help="start everything: daemon, robot, Ollama")
    st.add_argument("--no-robot", action="store_true", help="no app or robot, just the service")
    st.add_argument("--qt", action="store_true", help="use the old Qt robot instead of the app")
    st.add_argument("--tray", action="store_true", help="start the app in the tray, no window")
    sub.add_parser("stop", help="stop everything: robot, daemon, Ollama")
    lo = sub.add_parser("local", help="turn the local model (Ollama) on or off to save RAM")
    lo.add_argument("action", choices=["on", "off", "status"], nargs="?", default="status")
    pv = sub.add_parser("privacy", help="force everything onto the local model")
    pv.add_argument("action", choices=["on", "off", "status"], nargs="?", default="status")

    d = sub.add_parser("daemon", help="start, stop or check the background service")
    d.add_argument("action", choices=["start", "stop", "status", "restart", "run"])

    c = sub.add_parser("chat", help=f"talk to {bot_name()}")
    c.add_argument("-v", "--verbosity", choices=["quiet", "normal", "debug"])

    rc = sub.add_parser("recipe", help="saved requests you can run again by name")
    rc.add_argument("action", nargs="?", choices=["list", "run", "rm", "add"], default="list")
    rc.add_argument("arg", nargs="?", help="recipe name, or the prompt for add")
    rc.add_argument("--name", help="name for a new recipe")

    jb = sub.add_parser("job", help="run a recipe or a request on a schedule")
    jb.add_argument("action", nargs="?", choices=["list", "add", "pause", "resume", "rm", "run"],
                    default="list")
    jb.add_argument("arg", nargs="?", help='job id, or the schedule for add ("weekdays 08:00")')
    jb.add_argument("--recipe", help="saved recipe to run")
    jb.add_argument("--prompt", help="plain request to run")
    jb.add_argument("--title", help="name shown with the answer")

    w = sub.add_parser("watch", help=f"live feed of everything {bot_name()} does")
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

    h = sub.add_parser("hook", help="coding agent bridge: reads a Claude Code hook from stdin")
    h.add_argument("action", nargs="?", choices=["setup", "install"],
                   help="setup = print the settings.json snippet; "
                        "install = make a card that adds it for you")

    ph = sub.add_parser("phone", help="your phone: the Android app and the Telegram bot")
    ph.add_argument("action", nargs="?", default="status",
                    choices=["app", "devices", "revoke", "pair", "unpair", "status"],
                    help="app = pair the Android app; pair = pair the Telegram bot")
    ph.add_argument("id", nargs="?", help="device id for revoke")

    dk = sub.add_parser("deck", help="the phone app's control deck")
    dk.add_argument("what", choices=["screen"], help="screen = let the phone see this screen")
    dk.add_argument("action", choices=["on", "off", "status"], nargs="?", default="status")

    n = sub.add_parser("notify", help="phone alerts")
    n.add_argument("action", choices=["test", "send"])
    n.add_argument("message", nargs="?", default=f"Hello from {bot_name()} 👋")
    return p


def main(argv: list[str] | None = None) -> int:
    if os.name == "nt":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    args = build_parser().parse_args(argv)
    if args.cmd == "hook":
        if args.action == "install":
            return hook_install()
        return hook_setup() if args.action == "setup" else agent_bridge.run_hook()
    if args.cmd == "init":
        return init_cmd()
    if args.cmd == "keys":
        a = args.keys_action
        if a == "add":
            return keys_add(args.provider, args.label or args.name, args.note)
        if a == "list":
            return keys_list()
        if a == "import":
            return keys_import(args.path)
        if a == "remove":
            return keys_remove(args.provider, args.label)
        return keys_test(args.provider, args.label)
    from amrit.cli_connectors import dispatch
    from amrit.cli_robot import dispatch as robot_dispatch

    res = dispatch(args)
    if res is None:
        res = robot_dispatch(args)
    if res is not None:
        return res
    if args.cmd == "memory":
        return memory_cmd(args.action.replace("-", "_"), args.rest)
    if args.cmd == "projects":
        return projects_cmd(args.scan, args.name)
    if args.cmd == "files":
        return files_cmd(args.action, args.query, args.full)
    if args.cmd == "privacy":
        return privacy_cmd(args.action)
    if args.cmd == "local":
        return local_cmd(args.action)
    if args.cmd == "start":
        return start_cmd(args.no_robot, args.qt, args.tray)
    if args.cmd == "stop":
        return stop_cmd()
    if args.cmd == "daemon":
        if args.action == "run":
            from amrit.daemon import run_foreground
            run_foreground()
            return 0
        if args.action == "restart":
            daemon_stop()
            return daemon_start()
        return {"start": daemon_start, "stop": daemon_stop, "status": daemon_status}[args.action]()
    if args.cmd == "chat":
        return chat(args.verbosity)
    if args.cmd == "recipe":
        return recipe_cmd(args.action, args.arg, args.name)
    if args.cmd == "job":
        return job_cmd(args.action, args.arg, args.recipe, args.prompt, args.title)
    if args.cmd == "watch":
        return watch(args.types, args.debug)
    if args.cmd == "log":
        return log_cmd(args.since, args.type_, args.run, args.limit, args.debug)
    if args.cmd == "usage":
        return usage_cmd(args.since)
    if args.cmd == "phone":
        return phone_cmd(args.action, args.id)
    if args.cmd == "deck":
        return deck_cmd(args.action)
    if args.cmd == "notify":
        return notify_cmd(args.message)
    return chat(None)

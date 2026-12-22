"""Start and quit the Ollama app so `akshaya start` / `akshaya stop` handle it with the bot.

Ollama is only started while the local model is on (`akshaya local on`); with it off,
Ollama would just sit in RAM doing nothing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

_NAMES = ("ollama app.exe", "ollama.exe", "llama-server.exe")


def _app() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    p = Path(base) / "Programs" / "Ollama" / "ollama app.exe" if base else None
    return p if p and p.exists() else None


def _hidden() -> dict:
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    return kw


def running() -> bool:
    if os.name != "nt":
        return False
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                         **({"creationflags": subprocess.CREATE_NO_WINDOW}))
    low = out.stdout.lower()
    return any(f'"{n}"' in low for n in _NAMES[:2])


def start() -> str:
    """Start Ollama if it isn't running. Returns what happened, for the CLI."""
    if running():
        return "already running"
    app = _app()
    if app:
        subprocess.Popen([str(app)], **_hidden())
        return "started"
    exe = shutil.which("ollama")
    if exe:
        subprocess.Popen([exe, "serve"], **_hidden())
        return "started"
    return "not installed (ollama.com)"


def stop() -> str:
    """Quit Ollama, its tray app and any model runner. Frees all of its RAM."""
    if os.name != "nt":
        return "skipped"
    was = running()
    for n in _NAMES:
        subprocess.run(["taskkill", "/F", "/T", "/IM", n], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return "stopped" if was else "wasn't running"

"""Start and close the Tauri desktop app (desktop/) for `amrit start` / `amrit stop`.

The app lives in the tray; `--hidden` starts it without opening the window (autostart).
Only one copy runs: launching it again just opens the window.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

EXE = "amrit-desktop.exe"


def find_exe() -> Path | None:
    """AMRIT_DESKTOP, else the release build, else the debug build in the repo."""
    env = os.environ.get("AMRIT_DESKTOP")
    if env and Path(env).is_file():
        return Path(env)
    repo = Path(__file__).resolve().parents[1] / "desktop" / "target"
    for kind in ("release", "debug"):
        p = repo / kind / EXE
        if p.is_file():
            return p
    return None


def launch(hidden: bool = False, panel: bool = False) -> Path | None:
    """`panel` opens the window too (a second launch always does)."""
    exe = find_exe()
    if not exe:
        return None
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([str(exe)] + (["--hidden"] if hidden else []) + (["--panel"] if panel else []), **kw)
    return exe


def stop() -> bool:
    """Close the app (and its WebView2 processes). True if it was running."""
    if os.name != "nt":
        return False
    r = subprocess.run(["taskkill", "/F", "/T", "/IM", EXE], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0

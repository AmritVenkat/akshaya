"""Amrit's app window (the black HUD): Core, Chat, Activity, Inbox, Forecast, Profile, Vault
and Access, so nothing needs the terminal.

The page (amrit/robot/ui/) is local HTML. It talks to Python through QWebChannel; Python
forwards an allow-listed set of daemon methods. The page never loads anything remote, and
links open in your normal browser.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtWidgets import QFileDialog
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from amrit.naming import bot_name
from amrit import config
from amrit.robot import sysinfo
from amrit.vault import root as vault_root, runnable

UI_DIR = Path(__file__).with_name("ui")

# what the page may ask the daemon for (no shutdown, no key or file-index admin)
ALLOWED = {"chat", "inbox", "decide", "brief", "morning", "local", "tasks", "calendar", "leetcode", "github",
           "mail", "scout", "timer", "capture", "privacy", "robot_state", "status",
           "google_changed", "chat_end", "access", "google_logout",
           "profile_get", "profile_save", "vault_list", "vault_update", "vault_remove",
           "vault_status", "vault_setup", "vault_unlock", "vault_lock", "vault_change", "job_list",
           "job_pause", "job_resume", "job_delete", "job_run",
           "skill_list", "skill_add", "skill_update", "skill_delete", "skill_log", "skill_unlog",
           "skill_plan", "skill_milestone", "skill_resource"}
# vault_add and vault_open are not here: files are only ever picked with the Windows file
# dialog (vaultAdd), and decrypted paths are handled in Python (openVault), never by the page.


class Bridge(QObject):
    """The page calls request(); answers come back through reply() one message at a time."""

    reply = Signal(str, str)      # request id, JSON message
    event = Signal(str)           # JSON event, with a plain-English "human" line
    state = Signal(str)           # JSON robot state

    def __init__(self, link, backlog):
        super().__init__()
        self.link = link
        self._backlog = backlog
        self.window = None            # set by Panel, parent for the file dialog

    @Slot(str, str, str)
    def request(self, rid: str, method: str, params: str) -> None:
        if method not in ALLOWED:
            self.reply.emit(rid, json.dumps({"type": "error", "message": f"not allowed: {method}"}))
            return
        try:
            p = json.loads(params or "{}")
        except ValueError:
            p = {}
        if method == "chat":
            p["trigger"] = "robot"
        self.link.request(method, p, lambda m: self.reply.emit(rid, json.dumps(m, default=str)))

    @Slot(result=str)
    def backlog(self) -> str:
        return json.dumps(list(self._backlog()), default=str)

    @Slot(str)
    def openUrl(self, url: str) -> None:
        if url.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(url))

    @Slot()
    def googleLogin(self) -> None:
        """Start the Google sign-in (opens your browser) without a terminal window."""
        shim = config.home() / "bin" / "amrit.cmd"
        args = [str(shim), "google", "login"] if shim.exists() else \
            [sys.executable, "-m", "amrit", "google", "login"]
        subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    @Slot(result=str)
    def sysStats(self) -> str:
        return json.dumps(sysinfo.snapshot())

    @Slot(str, str)
    def vaultAdd(self, rid: str, category: str) -> None:
        """Pick files with the Windows dialog and copy them into the vault."""
        paths, _ = QFileDialog.getOpenFileNames(
            self.window, f"Add to your vault: {category or 'Other'}",
            str(Path.home() / "Downloads"))
        if not paths:
            self.reply.emit(rid, json.dumps({"type": "cancel"}))
            return
        self.link.request("vault_add", {"paths": paths, "category": category},
                          lambda m: self.reply.emit(rid, json.dumps(m, default=str)))

    @Slot(str, str)
    def openVault(self, rid: str, item_id: str) -> None:
        """Decrypt a copy into vault/.open and open it with its normal program. Programs and
        scripts are only shown in Explorer, never run. The reply carries any error."""
        def got(m):
            if m.get("type") == "vault_path":
                p = Path(m["path"]).resolve()
                if p.is_relative_to((vault_root() / ".open").resolve()) and p.is_file():
                    if runnable(p):
                        self._reveal(p)
                    else:
                        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
                    m = {"type": "vault_opened"}
                else:
                    m = {"type": "error", "message": "That file could not be opened."}
            self.reply.emit(rid, json.dumps(m, default=str))
        self.link.call("vault_open", {"id": item_id}, got)

    @staticmethod
    def _reveal(p: Path) -> None:
        subprocess.Popen(["explorer", "/select,", str(p)])

    @Slot(result=str)
    def setupState(self) -> str:
        from amrit.connectors import google as gg

        return json.dumps({"google_client": gg.client_file().exists(),
                           "google": gg.is_connected(),
                           "ntfy": bool(config.load().ntfy_topic)})


class _Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if url.scheme() == "file":
            try:
                return Path(url.toLocalFile()).resolve().is_relative_to(UI_DIR.resolve())
            except (OSError, ValueError):
                return False
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)
        return False

    def createWindow(self, _type):
        return None

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level != QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel:
            print(f"[panel] {message} ({source.rsplit('/', 1)[-1]}:{line})", file=sys.stderr)


class Panel(QWebEngineView):
    def __init__(self, link, backlog, icon: QIcon | None = None):
        super().__init__()
        self.setWindowTitle(bot_name())
        if icon:
            self.setWindowIcon(icon)
        from PySide6.QtWidgets import QApplication

        g = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1040, int(g.width() * 0.85)), min(700, int(g.height() * 0.88)))
        self.move(g.center() - self.rect().center())
        self.setMinimumSize(760, 520)
        page = _Page(self)
        s = page.settings()
        s.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
        s.setAttribute(QWebEngineSettings.JavascriptCanOpenWindows, False)
        s.setAttribute(QWebEngineSettings.LocalStorageEnabled, True)
        page.setBackgroundColor(Qt_color("#020407"))
        self.setPage(page)
        # the bot's name goes in before any page script runs, so the header, the intro and
        # the chat box use it from the first frame (the page keeps no storage between opens)
        boot = QWebEngineScript()
        boot.setName("bot-name")
        boot.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        boot.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        boot.setSourceCode(f"window.__BOT = {json.dumps(bot_name())};")
        page.scripts().insert(boot)
        self._boot = boot
        self.bridge = Bridge(link, backlog)
        self.bridge.window = self
        self.channel = QWebChannel(self)
        self.channel.registerObject("amrit", self.bridge)
        page.setWebChannel(self.channel)
        self._ready = False
        self._want_tab = ""
        self.loadFinished.connect(self._on_loaded)
        # the page sets document.title to the bot name you chose in Profile
        self.titleChanged.connect(lambda s: self.setWindowTitle(s) if s and "/" not in s else None)
        self.load(QUrl.fromLocalFile(str(UI_DIR / "panel.html")))
        self._dark_title_bar()

    def _on_loaded(self, ok: bool) -> None:
        self._ready = ok
        if ok and self._want_tab:
            # the page reads this once its channel is up, instead of its remembered tab
            self.page().runJavaScript(f"window.wantTab = {json.dumps(self._want_tab)};"
                                      f"window.showTab && window.showTab(window.wantTab)")

    def show_tab(self, tab: str) -> None:
        self._want_tab = tab
        name = json.dumps(bot_name())
        self.page().scripts().remove(self._boot)        # a reload also gets the latest name
        self._boot.setSourceCode(f"window.__BOT = {name};")
        self.page().scripts().insert(self._boot)
        if self._ready:
            self.page().runJavaScript(f"window.applyBot && window.applyBot({name})")
            self.page().runJavaScript(f"window.showTab && window.showTab({json.dumps(tab)})")
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def push_event(self, ev: dict) -> None:
        self.bridge.event.emit(json.dumps(ev, default=str))

    def push_state(self, st: dict) -> None:
        self.bridge.state.emit(json.dumps(st, default=str))

    def _dark_title_bar(self) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), 4)
            cap = ctypes.c_int(0x002A1712)   # caption colour #12172A (COLORREF is BGR)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap), 4)
        except Exception:
            pass

    def closeEvent(self, e):
        self.hide()   # keep chat state; the robot reopens it instantly
        e.ignore()


def Qt_color(hex_: str):
    from PySide6.QtGui import QColor

    return QColor(hex_)

"""The phone's control deck (contract: docs/PHONE_APP.md, "Control deck").

A fixed list of actions on this laptop (media, volume and slide keys, lock, screen off, sleep,
focus timer, open the window), a small live state for the phone's side display, and a
downscaled picture of the screen that is off unless the user turned it on at the laptop.

Everything that touches Windows is in `Win32`, so tests swap it for a fake. No free keys, no
commands and no paths come from the phone. Screen frames are never written to disk or logged.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import io
import time
from collections import deque
from ctypes import wintypes
from datetime import datetime, timedelta

from amrit import config, desktop_ctl
from amrit.humanize import humanize
from amrit.redact import redact
from amrit.robot import sysinfo   # ctypes only, no Qt

VK_ESCAPE, VK_LEFT, VK_RIGHT, VK_F5 = 0x1B, 0x25, 0x27, 0x74
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK, VK_MEDIA_PLAY_PAUSE = 0xB0, 0xB1, 0xB3

# action -> (virtual key, presses)
KEYS = {
    "play_pause": (VK_MEDIA_PLAY_PAUSE, 1),
    "next_track": (VK_MEDIA_NEXT_TRACK, 1),
    "prev_track": (VK_MEDIA_PREV_TRACK, 1),
    "vol_up": (VK_VOLUME_UP, 2),
    "vol_down": (VK_VOLUME_DOWN, 2),
    "mute": (VK_VOLUME_MUTE, 1),
    "slide_next": (VK_RIGHT, 1),
    "slide_prev": (VK_LEFT, 1),
    "slide_start": (VK_F5, 1),
    "slide_end": (VK_ESCAPE, 1),
}
ACTIONS = frozenset(KEYS) | {"lock", "screen_off", "sleep", "focus_25", "open_window"}
# arrows and media keys live on the "extended" part of a keyboard
_EXTENDED = {VK_LEFT, VK_RIGHT, VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP,
             VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK, VK_MEDIA_PLAY_PAUSE}

RATE_MAX, RATE_WINDOW_S = 20, 10
SLEEP_DELAY_S = 1.0          # the "ok" has to reach the phone before the laptop sleeps
FRAME_GAP_S = 0.5            # 2 frames a second per device
MIN_WIDTH, MAX_WIDTH, DEFAULT_WIDTH = 320, 1280, 960
JPEG_QUALITY = 55
CALENDAR_EVERY_S = 600
MAX_TODAY = 8
SCREEN_OFF_MESSAGE = "screen view is off: run amrit deck screen on"


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                ("compression", wintypes.DWORD), ("image_size", wintypes.DWORD),
                ("xppm", wintypes.LONG), ("yppm", wintypes.LONG),
                ("used", wintypes.DWORD), ("important", wintypes.DWORD),
                ("colors", wintypes.DWORD * 3)]


def _dll(name: str):
    """A private handle, so the argtypes set here don't leak into other modules."""
    return ctypes.WinDLL(name, use_last_error=True)


class Win32:
    """The only code here that touches the machine. DLLs load on first use."""

    def __init__(self, user32=None, powrprof=None, gdi32=None):
        self._user32, self._powrprof, self._gdi32 = user32, powrprof, gdi32

    @property
    def user32(self):
        self._user32 = self._user32 or _dll("user32")
        return self._user32

    @property
    def powrprof(self):
        self._powrprof = self._powrprof or _dll("powrprof")
        return self._powrprof

    @property
    def gdi32(self):
        self._gdi32 = self._gdi32 or _dll("gdi32")
        return self._gdi32

    def press(self, vk: int) -> None:
        flags = 0x0001 if vk in _EXTENDED else 0            # KEYEVENTF_EXTENDEDKEY
        scan = self.user32.MapVirtualKeyW(vk, 0)
        self.user32.keybd_event(vk, scan, flags, 0)
        self.user32.keybd_event(vk, scan, flags | 0x0002, 0)   # KEYEVENTF_KEYUP

    def lock(self) -> None:
        if not self.user32.LockWorkStation():
            raise OSError("Windows would not lock")

    def screen_off(self) -> None:
        # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2 = off. Posted, not sent, so a
        # hung window can't block us.
        if not self.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2):
            raise OSError("Windows would not turn the screen off")

    def sleep(self) -> None:
        # (hibernate=False, force=False, wake events on); returns only after the laptop wakes
        if not self.powrprof.SetSuspendState(0, 0, 0):
            raise OSError("Windows would not sleep")

    def capture(self) -> tuple[int, int, bytes]:
        """(width, height, top-down BGRX pixels) of the primary monitor."""
        u, g, p = self.user32, self.gdi32, ctypes.c_void_p
        u.GetDC.restype, u.GetDC.argtypes = p, [p]
        u.ReleaseDC.argtypes = [p, p]
        g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = p, [p]
        g.CreateDIBSection.restype = p
        g.CreateDIBSection.argtypes = [p, p, wintypes.UINT, ctypes.POINTER(p), p, wintypes.DWORD]
        g.SelectObject.restype, g.SelectObject.argtypes = p, [p, p]
        g.BitBlt.argtypes = [p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, p,
                             ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        g.DeleteObject.argtypes = [p]
        g.DeleteDC.argtypes = [p]
        # without this a scaled display (125%, 150%) gives a cropped picture
        aware = getattr(u, "SetThreadDpiAwarenessContext", None)
        old = None
        if aware:
            aware.restype, aware.argtypes = p, [p]
            old = aware(p(-4))               # per-monitor aware v2, this thread only
        screen = mem = bmp = previous = None
        try:
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
            screen = u.GetDC(None)
            mem = g.CreateCompatibleDC(screen) if screen else None
            info = _BitmapInfo(size=40, width=w, height=-h, planes=1, bits=32)  # -h: top-down
            bits = p()
            if mem and w > 0 and h > 0:
                bmp = g.CreateDIBSection(screen, ctypes.byref(info), 0, ctypes.byref(bits),
                                         None, 0)
            if not bmp or not bits:
                raise OSError("could not capture the screen")
            previous = g.SelectObject(mem, bmp)
            if not g.BitBlt(mem, 0, 0, w, h, screen, 0, 0, 0x00CC0020):      # SRCCOPY
                raise OSError("could not capture the screen (is the laptop locked?)")
            return w, h, ctypes.string_at(bits, w * h * 4)
        finally:
            if previous:
                g.SelectObject(mem, previous)
            if bmp:
                g.DeleteObject(bmp)
            if mem:
                g.DeleteDC(mem)
            if screen:
                u.ReleaseDC(None, screen)
            if old:
                aware(old)


def encode_jpeg(width: int, height: int, bgrx: bytes, max_width: int) -> tuple[bytes, int, int]:
    from PIL import Image

    img = Image.frombuffer("RGB", (width, height), bgrx, "raw", "BGRX", 0, 1)
    if width > max_width:
        img = img.resize((max_width, max(1, round(height * max_width / width))),
                         Image.Resampling.BILINEAR, reducing_gap=2.0)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=JPEG_QUALITY)
    return out.getvalue(), img.width, img.height


class Deck:
    def __init__(self, daemon):
        self.d = daemon
        self.win = Win32()
        self.clock = lambda: datetime.now().astimezone()   # tests set their own
        self._recent: deque[float] = deque()          # times of accepted actions
        self._frame_at: dict[str, float] = {}         # device -> when its next frame may start
        self._calendar: list[dict] = []
        self._calendar_at: float | None = None        # last time Google was asked (or tried)
        self.phone_until = 0.0                        # screen view turned on from the phone, until
        self.wall = time.time                         # tests set their own
        try:
            sysinfo.cpu_percent()                     # first reading is always empty
        except Exception:
            pass

    # ---- actions -------------------------------------------------------

    async def run(self, action: str, confirm: bool, source: str = "phone app") -> None:
        """Do one action from the list. Raises ValueError / OSError with the reason."""
        if action not in ACTIONS:
            raise ValueError("unknown action")
        if action == "sleep" and confirm is not True:
            raise ValueError("sleep needs confirm")
        now = time.monotonic()
        while self._recent and now - self._recent[0] >= RATE_WINDOW_S:
            self._recent.popleft()
        if len(self._recent) >= RATE_MAX:
            raise ValueError("too many actions, wait a few seconds")
        self._recent.append(now)
        self.d.log.emit("system", f"{source}: deck {action}",
                        trigger="app" if source == "phone app" else "you", action=action)
        if action in KEYS:
            vk, times = KEYS[action]
            for _ in range(times):
                self.win.press(vk)
        elif action == "lock":
            self.win.lock()
        elif action == "screen_off":
            self.win.screen_off()
        elif action == "sleep":
            self.d._spawn(self._sleep_soon())
        elif action == "focus_25":
            self.d.start_timer(25, "Focus", focus=True, by="phone")
        elif action == "open_window":
            if not await asyncio.to_thread(desktop_ctl.launch, panel=True):
                raise ValueError("the desktop app is not built (cargo build in desktop/)")

    async def _sleep_soon(self) -> None:
        await asyncio.sleep(SLEEP_DELAY_S)
        try:
            await asyncio.to_thread(self.win.sleep)
        except OSError as e:
            self.d.log.emit("error", f"deck sleep: {e}", ok=False, trigger="app")

    # ---- screen --------------------------------------------------------

    PHONE_SCREEN_MINUTES = 30

    def screen_allowed(self) -> bool:
        """On at the laptop ([deck] screen_view), or from the phone for 30 minutes."""
        return config.deck_screen_view() or self.wall() < self.phone_until

    def set_screen_from_phone(self, on: bool, by: str = "app") -> dict:
        """The phone (after a fingerprint / screen-lock check in the app) turns screen view on
        for PHONE_SCREEN_MINUTES, or off. Off also clears the laptop's own setting."""
        if on:
            if self.d.router.privacy:
                raise ValueError("screen view is off in local-only mode")
            self.phone_until = self.wall() + self.PHONE_SCREEN_MINUTES * 60
            self.d.log.emit("system", f"phone screen view on for {self.PHONE_SCREEN_MINUTES} min",
                            trigger=by, deck_screen="on")
        else:
            self.phone_until = 0.0
            if config.deck_screen_view():
                config.set_deck_screen_view(False)
            self.d.log.emit("system", "phone screen view off", trigger=by, deck_screen="off")
        return self.screen_status()

    def screen_status(self) -> dict:
        until = self.phone_until if self.wall() < self.phone_until else None
        return {"type": "deck_screen_set", "on": self.screen_allowed(),
                "laptop_setting": config.deck_screen_view(),
                "until": round(until) if until else None}

    async def screen(self, max_width, device: str) -> dict:
        if not self.screen_allowed():
            raise ValueError(SCREEN_OFF_MESSAGE)
        if self.d.router.privacy:
            raise ValueError("screen view is off in local-only mode")
        try:
            max_width = int(max_width)
        except (TypeError, ValueError, OverflowError):
            max_width = DEFAULT_WIDTH
        max_width = min(MAX_WIDTH, max(MIN_WIDTH, max_width))
        # each frame books the next free slot; a phone asking too fast waits for it
        now = time.monotonic()
        slot = max(now, self._frame_at.get(device, 0.0))
        if slot - now > 2 * FRAME_GAP_S:
            raise ValueError("screen view is limited to 2 frames a second")
        self._frame_at[device] = slot + FRAME_GAP_S
        if slot > now:
            await asyncio.sleep(slot - now)

        def grab():
            return encode_jpeg(*self.win.capture(), max_width)

        jpeg, w, h = await asyncio.to_thread(grab)
        return {"type": "deck_screen", "jpeg_b64": base64.b64encode(jpeg).decode("ascii"),
                "w": w, "h": h}

    # ---- state ---------------------------------------------------------

    async def state(self) -> dict:
        now = datetime.now()
        cpu, mem, battery = sysinfo.cpu_percent(), sysinfo.memory(), sysinfo.battery()
        t = self.d.timer_state()
        return {
            "type": "deck_state",
            "time": f"{now:%H:%M}",
            "date": f"{now:%a} {now.day} {now:%b}",
            "cpu": round(cpu or 0),
            "ram": {"used_gb": mem["used_gb"], "total_gb": mem["total_gb"], "pct": mem["percent"]}
                   if mem else {"used_gb": 0, "total_gb": 0, "pct": 0},
            "battery": {"pct": battery["percent"], "charging": battery["plugged"]}
                       if battery and battery["percent"] is not None else None,
            "timer": {"label": t["label"], "remaining_s": t["remaining_s"], "focus": t["focus"]}
                     if t else None,
            "pending": self.d.approvals.pending_count(),
            "next_event": self._next_event(),
            "today": self._today(),
            "claude": self.d.claude.view(),
            "privacy": self.d.router.privacy,
            "screen_view": self.screen_allowed(),
            "screen_until": (round(self.phone_until) if self.wall() < self.phone_until else None),
            "activity": self._activity(),
        }

    def _activity(self) -> str | None:
        for ev in reversed(self.d.log.query(limit=60)):
            # the phone's own polling and the background calendar read say nothing useful
            if ev["summary"].startswith(("phone app", "daemon started")):
                continue
            if ev["trigger"] == "system" and ev["type"] in ("tool_call", "tool_result"):
                continue
            line = humanize(ev)
            if line:
                return redact(line)
        return None

    def _events(self) -> list[tuple[datetime, datetime | None, bool, str]]:
        """(start, end, all_day, title) from what was last read, earliest first, all-day first.
        Google is asked in the background, at most once in CALENDAR_EVERY_S, and never in
        local-only mode."""
        if self.d.router.privacy:
            return []
        now = time.monotonic()
        if self._calendar_at is None or now - self._calendar_at >= CALENDAR_EVERY_S:
            self._calendar_at = now
            self.d._spawn(self._read_calendar())
        out = []
        for e in self._calendar:
            try:
                start = datetime.fromisoformat(str(e["start"]).replace("Z", "+00:00")).astimezone()
            except (KeyError, ValueError):
                continue
            try:
                end = datetime.fromisoformat(str(e["end"]).replace("Z", "+00:00")).astimezone()
            except (KeyError, ValueError):
                end = None
            out.append((start, end, bool(e.get("all_day")),
                        redact(str(e.get("summary", "")))[:80]))
        return sorted(out, key=lambda x: (x[0], not x[2]))

    def _next_event(self) -> dict | None:
        here = self.clock()
        for start, _, all_day, title in self._events():
            if not all_day and start > here:
                return {"title": title, "start": f"{start:%H:%M}",
                        "in_min": int((start - here).total_seconds() // 60)}
        return None

    def _today(self) -> list[dict]:
        here = self.clock()
        midnight = here.replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
        first, last = midnight.astimezone(), (midnight + timedelta(days=1)).astimezone()
        rows = []
        for start, end, all_day, title in self._events():
            if all_day:   # Google's end date is the day after the last one
                if start < last and (end or start + timedelta(days=1)) > first:
                    rows.append({"title": title, "start": "all day", "end": None,
                                 "in_min": None, "now": False, "past": False})
                continue
            if start >= last or (end or start) < first or (end == first and start < first):
                continue
            over = (end or start) <= here
            rows.append({"title": title, "start": f"{start:%H:%M}",
                         "end": f"{end:%H:%M}" if end else None,
                         "in_min": int((start - here).total_seconds() // 60)
                                   if start > here else None,
                         "now": start <= here and not over, "past": over})
        rows.sort(key=lambda r: r["start"] != "all day")   # stable: timed ones stay in order
        while len(rows) > MAX_TODAY:   # a full day: finished events make room first
            gone = next((i for i, r in enumerate(rows) if r["past"]), None)
            if gone is None:
                break
            del rows[gone]
        return rows[:MAX_TODAY]

    async def _read_calendar(self) -> None:
        from amrit.connectors import google as gg
        from amrit.hub import ConnectorError

        try:
            if not await asyncio.to_thread(gg.is_connected):
                self._calendar = []
                return
            self._calendar = await self.d.hub.calendar_day()
        except ConnectorError:
            pass   # already logged by the hub; try again in ten minutes

"""CPU, memory and battery for the window's HUD, read straight from Windows (no extra
packages). Everything returns None off Windows or on error."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

_last: tuple[int, int] | None = None


class _FT(ctypes.Structure):
    _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]


def _v(ft: _FT) -> int:
    return (ft.hi << 32) | ft.lo


def cpu_percent() -> float | None:
    """Busy share of all cores since the previous call."""
    global _last
    if sys.platform != "win32":
        return None
    idle, kern, user = _FT(), _FT(), _FT()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern),
                                                 ctypes.byref(user)):
        return None
    i, total = _v(idle), _v(kern) + _v(user)      # kernel time includes idle time
    prev, _last = _last, (i, total)
    if not prev or total == prev[1]:
        return None
    return round(100.0 * (1 - (i - prev[0]) / (total - prev[1])), 1)


class _Mem(ctypes.Structure):
    _fields_ = [("len", wintypes.DWORD), ("load", wintypes.DWORD),
                ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong),
                ("ve", ctypes.c_ulonglong)]


def memory() -> dict | None:
    if sys.platform != "win32":
        return None
    m = _Mem()
    m.len = ctypes.sizeof(_Mem)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return None
    return {"percent": m.load, "used_gb": round((m.total - m.avail) / 2**30, 1),
            "total_gb": round(m.total / 2**30, 1)}


class _Power(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte), ("life", wintypes.DWORD), ("full", wintypes.DWORD)]


def battery() -> dict | None:
    if sys.platform != "win32":
        return None
    p = _Power()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)) or p.flag == 128:
        return None                                   # 128 = no battery
    return {"percent": None if p.pct == 255 else p.pct, "plugged": p.ac == 1}


def snapshot() -> dict:
    return {"cpu": cpu_percent(), "mem": memory(), "battery": battery()}

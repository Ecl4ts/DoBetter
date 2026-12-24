from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Optional

from PySide6.QtGui import QGuiApplication, QScreen

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    shcore = ctypes.windll.shcore
    dwmapi = ctypes.windll.dwmapi
else:
    user32 = None
    shcore = None
    dwmapi = None

WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


def set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def allow_front() -> None:
    """Let another program take the foreground. Windows only lets a program
    the user has just started pass that on."""
    if sys.platform == "win32":
        user32.AllowSetForegroundWindow(wintypes.DWORD(-1))  # any program


def set_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DoBetter.App.1")
        except Exception:
            pass


def set_overlay_styles(hwnd: int) -> None:
    """Click-through, no-activate, tool window, and hidden from screen capture."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        ex = user32.GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
        ex |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        user32.SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE, ex)
        user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def set_floating_panel_styles(hwnd: int) -> None:
    """Like the overlay, but clickable: no-activate tool window hidden from
    screen capture (so it never covers the board in a scan)."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        ex = user32.GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE)
        ex |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        user32.SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_EXSTYLE, ex)
        user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def raise_no_activate(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
    except Exception:
        pass


def physical_screen_rect(screen: QScreen) -> tuple[int, int, int, int]:
    """Return the monitor rect in physical pixels for a QScreen, if possible."""
    if sys.platform == "win32":
        wanted = screen.name()
        found: list[tuple[int, int, int, int]] = []

        MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(RECT),
            wintypes.LPARAM,
        )

        def callback(hmonitor, hdc, lprect, lparam):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                if info.szDevice == wanted:
                    r = info.rcMonitor
                    found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
                    return False
            return True

        try:
            user32.EnumDisplayMonitors(0, 0, MonitorEnumProc(callback), 0)
        except Exception:
            pass
        if found:
            return found[0]

    geo = screen.geometry()
    dpr = screen.devicePixelRatio()
    return (
        int(round(geo.x() * dpr)),
        int(round(geo.y() * dpr)),
        int(round(geo.width() * dpr)),
        int(round(geo.height() * dpr)),
    )


VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
SM_SWAPBUTTON = 23


def primary_button_down() -> bool:
    """True while the main mouse button is held down (left, or right when
    the buttons are swapped in Windows' mouse settings)."""
    if sys.platform != "win32":
        return False
    try:
        vk = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def cursor_pos() -> Optional[tuple[int, int]]:
    """The mouse position in physical screen pixels (None if unknown)."""
    if sys.platform != "win32":
        return None
    try:
        point = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(point)):
            return int(point.x), int(point.y)
    except Exception:
        pass
    return None


def message_beep() -> None:
    if sys.platform == "win32":
        try:
            user32.MessageBeep(0x00000040)
        except Exception:
            pass


# ---- Following the window the board is in --------------------------------
# Separate function prototypes, so setting argtypes here never changes how
# the shared ``user32`` object behaves elsewhere.
GA_ROOT = 2
DWMWA_CLOAKED = 14

if sys.platform == "win32":
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _dwm = ctypes.WinDLL("dwmapi")
    _u32.WindowFromPoint.argtypes = [wintypes.POINT]
    _u32.WindowFromPoint.restype = wintypes.HWND
    _u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _u32.GetAncestor.restype = wintypes.HWND
    _u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL
    _u32.IsWindow.argtypes = [wintypes.HWND]
    _u32.IsWindow.restype = wintypes.BOOL
    _u32.IsIconic.argtypes = [wintypes.HWND]
    _u32.IsIconic.restype = wintypes.BOOL
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.IsWindowVisible.restype = wintypes.BOOL
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.GetShellWindow.argtypes = []
    _u32.GetShellWindow.restype = wintypes.HWND
    _u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _u32.GetClassNameW.restype = ctypes.c_int
    _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    _dwm.DwmGetWindowAttribute.restype = ctypes.c_long
else:
    _u32 = _k32 = _dwm = None

_OWN_PID = 0


def _own_pid() -> int:
    global _OWN_PID
    if not _OWN_PID:
        import os

        _OWN_PID = os.getpid()
    return _OWN_PID


def root_window_at(x: int, y: int) -> Optional[int]:
    """Top-level window under a physical screen point (None if unknown)."""
    if _u32 is None:
        return None
    try:
        hwnd = _u32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return None
        root = _u32.GetAncestor(hwnd, GA_ROOT)
        return int(root or hwnd)
    except Exception:
        return None


def window_pid(hwnd: int) -> int:
    if _u32 is None or not hwnd:
        return 0
    try:
        pid = wintypes.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def window_class(hwnd: int) -> str:
    if _u32 is None or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(128)
        _u32.GetClassNameW(hwnd, buf, 128)
        return buf.value
    except Exception:
        return ""


def is_desktop_window(hwnd: int) -> bool:
    """The desktop (wallpaper) or the taskbar: not something to follow."""
    if _u32 is None or not hwnd:
        return True
    try:
        if hwnd == _u32.GetShellWindow():
            return True
    except Exception:
        pass
    return window_class(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def is_own_window(hwnd: int) -> bool:
    return window_pid(hwnd) == _own_pid()


def window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """(x, y, w, h) in physical pixels (this process is per-monitor DPI aware)."""
    if _u32 is None or not hwnd:
        return None
    try:
        rect = RECT()
        if not _u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top)
    except Exception:
        return None


def window_alive(hwnd: int) -> bool:
    if _u32 is None or not hwnd:
        return False
    try:
        return bool(_u32.IsWindow(hwnd))
    except Exception:
        return False


def window_minimized(hwnd: int) -> bool:
    if _u32 is None or not hwnd:
        return False
    try:
        return bool(_u32.IsIconic(hwnd)) or not bool(_u32.IsWindowVisible(hwnd))
    except Exception:
        return False


def window_cloaked(hwnd: int) -> bool:
    """Hidden by the system, e.g. on another virtual desktop."""
    if _dwm is None or not hwnd:
        return False
    try:
        value = wintypes.DWORD(0)
        if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)) != 0:
            return False
        return bool(value.value)
    except Exception:
        return False


def board_covered(hwnd: int, rect: tuple[int, int, int, int]) -> bool:
    """True when most of the board (physical rect) is under another
    program's window. Our own windows and the board window's own pop-ups
    (same process) don't count."""
    if _u32 is None or not hwnd:
        return False
    x, y, w, h = rect
    points = [(0.5, 0.5), (0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)]
    pid = window_pid(hwnd)
    own = _own_pid()
    covered = 0
    for fx, fy in points:
        root = root_window_at(x + int(w * fx), y + int(h * fy))
        if root is None or root == hwnd:
            continue
        other = window_pid(root)
        if other in (pid, own):
            continue
        covered += 1
    return covered >= 3


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def on_battery() -> bool:
    """True when the PC has a battery and runs on it right now."""
    if _k32 is None:
        return False
    try:
        status = SYSTEM_POWER_STATUS()
        if not _k32.GetSystemPowerStatus(ctypes.byref(status)):
            return False
        if status.BatteryFlag == 128:  # no system battery
            return False
        return status.ACLineStatus == 0
    except Exception:
        return False

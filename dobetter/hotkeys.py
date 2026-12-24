from __future__ import annotations

import ctypes
import queue
import sys
import threading
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_USER = 0x0400
WM_RUN_CALLS = WM_USER + 0x2A
PM_NOREMOVE = 0x0000

if sys.platform == "win32":
    # Private DLL handles so these argtypes never clash with other ctypes users.
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

VK_NAMES = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "PLUS": 0xBB,
    "MINUS": 0xBD,
}


def _vk_for_key(key: str) -> Optional[int]:
    key = key.strip().upper()
    if len(key) == 1:
        if "A" <= key <= "Z":
            return ord(key)
        if "0" <= key <= "9":
            return ord(key)
    if key.startswith("F") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    return VK_NAMES.get(key)


def parse_hotkey(text: str) -> tuple[int, int]:
    """Parse "Ctrl+Alt+B" style text. Raises ValueError with a readable reason.

    Global hotkeys must include Ctrl, Alt or Win; a bare key (or Shift+key)
    would swallow normal typing in every other application.
    """
    mods = MOD_NOREPEAT
    key = ""
    if not text or not text.strip():
        raise ValueError("Hotkey is empty")
    for part in text.replace("-", "+").split("+"):
        token = part.strip().upper()
        if not token:
            continue
        if token in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif token == "ALT":
            mods |= MOD_ALT
        elif token == "SHIFT":
            mods |= MOD_SHIFT
        elif token in ("WIN", "WINDOWS", "META"):
            mods |= MOD_WIN
        else:
            if key:
                raise ValueError(f"Only one non-modifier key is allowed: {text}")
            key = token
    if not key:
        raise ValueError(f"No key given: {text}")
    vk = _vk_for_key(key)
    if vk is None:
        raise ValueError(f"Unknown key '{key}' in {text}")
    if not mods & (MOD_CONTROL | MOD_ALT | MOD_WIN):
        raise ValueError(f"{text} needs Ctrl, Alt or Win")
    return mods, vk


def normalise_hotkey(text: str) -> str:
    """Return a canonical "Ctrl+Alt+Key" spelling, or "" for an empty value."""
    if not text or not text.strip():
        return ""
    parse_hotkey(text)
    parts = [p.strip() for p in text.replace("-", "+").split("+") if p.strip()]
    order = {"CTRL": 0, "CONTROL": 0, "ALT": 1, "SHIFT": 2, "WIN": 3, "WINDOWS": 3, "META": 3}
    names = {0: "Ctrl", 1: "Alt", 2: "Shift", 3: "Win"}
    mods = sorted({order[p.upper()] for p in parts if p.upper() in order})
    key = next(p for p in parts if p.upper() not in order)
    key = key.upper() if len(key) == 1 else key[:1].upper() + key[1:].lower()
    return "+".join([names[m] for m in mods] + [key])


_VK_TO_NAME = {vk: name for name, vk in reversed(list(VK_NAMES.items()))}
_VK_TO_NAME.update({0x20: "Space", 0x1B: "Esc", 0x0D: "Enter", 0xBB: "Plus", 0xBD: "Minus"})


def key_name_for_vk(vk: int) -> Optional[str]:
    """Name used in hotkey text for a Windows virtual-key code, or None."""
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x70 + 1}"
    if 0x60 <= vk <= 0x69:  # numpad digits behave like the number row
        return chr(0x30 + vk - 0x60)
    name = _VK_TO_NAME.get(vk)
    if name is None:
        return None
    return name if len(name) <= 1 else name[:1].upper() + name[1:].lower()


def hotkey_available(text: str) -> bool:
    """True when ``text`` can be registered right now, i.e. no other program
    (or a hotkey of ours that is still registered) owns it."""
    if sys.platform != "win32" or not text:
        return True
    try:
        mods, vk = parse_hotkey(text)
    except ValueError:
        return True  # reported as a format error elsewhere
    user32 = _user32
    probe_id = 0xBFFE
    if user32.RegisterHotKey(None, probe_id, mods, vk):
        user32.UnregisterHotKey(None, probe_id)
        return True
    return False


def hotkey_label(text: str) -> str:
    return text.replace("+", " + ")


class _HotkeyThread(threading.Thread):
    """Owns the registered hotkeys and runs its own Windows message loop.

    Hotkeys registered without a window are posted to the queue of the thread
    that registered them. Qt's main loop does not reliably hand those thread
    messages to a native event filter while another application is in the
    foreground, so the hotkeys only worked while our window had focus. A
    dedicated thread with a plain GetMessage loop always receives them.
    """

    def __init__(self, on_hotkey) -> None:
        super().__init__(name="DoBetterHotkeys", daemon=True)
        self._on_hotkey = on_hotkey
        self._calls: "queue.Queue[tuple]" = queue.Queue()
        self._ready = threading.Event()
        self.thread_id = 0

    def run(self) -> None:
        self.thread_id = _kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        # Make sure the thread has a message queue before anyone posts to it.
        _user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)
        self._ready.set()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                try:
                    self._on_hotkey(int(msg.wParam))
                except Exception:
                    pass
            elif msg.message == WM_RUN_CALLS:
                self._drain_calls()
        self._drain_calls()

    def _drain_calls(self) -> None:
        while True:
            try:
                fn, done, box = self._calls.get_nowait()
            except queue.Empty:
                return
            try:
                box.append(fn())
            except Exception as exc:  # pragma: no cover - defensive
                box.append(exc)
            done.set()

    def call(self, fn, timeout: float = 3.0):
        """Run ``fn`` on the hotkey thread and return its result."""
        if not self._ready.wait(timeout) or not self.is_alive():
            raise RuntimeError("hotkey thread is not running")
        done, box = threading.Event(), []
        self._calls.put((fn, done, box))
        _user32.PostThreadMessageW(self.thread_id, WM_RUN_CALLS, 0, 0)
        if not done.wait(timeout):
            raise RuntimeError("hotkey thread did not respond")
        result = box[0]
        if isinstance(result, Exception):
            raise result
        return result

    def stop(self) -> None:
        if self._ready.is_set() and self.is_alive():
            _user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            self.join(2.0)


class HotkeyManager(QObject):
    triggered = Signal(str)
    registration_failed = Signal(list)
    _hit = Signal(int)  # emitted from the hotkey thread

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._registered: dict[int, str] = {}
        # action -> key text for hotkeys that could not be registered
        # (usually because another program already owns that combination).
        self.failed: dict[str, str] = {}
        self._next_id = 1000
        self._thread: Optional[_HotkeyThread] = None
        self._hit.connect(self._fire, Qt.ConnectionType.QueuedConnection)

    def install(self, app: Optional[QCoreApplication] = None) -> None:
        if sys.platform != "win32" or self._thread is not None:
            return
        self._thread = _HotkeyThread(self._hit.emit)
        self._thread.start()

    def _fire(self, hotkey_id: int) -> None:
        action = self._registered.get(hotkey_id)
        if action:
            self.triggered.emit(action)

    def register(self, mapping: dict[str, str]) -> list[str]:
        """Register every non-empty hotkey. Returns readable descriptions of
        the ones that could not be registered; ``failed`` maps their actions
        to the key text."""
        self.unregister_all()
        failures: list[str] = []
        self.failed = {}
        if sys.platform != "win32":
            return failures
        self.install()
        wanted: list[tuple[int, int, int, str, str]] = []
        for action, text in mapping.items():
            if not text or not str(text).strip():
                continue  # disabled
            try:
                mods, vk = parse_hotkey(text)
            except Exception:
                failures.append(f"{text} ({action})")
                self.failed[action] = text
                continue
            wanted.append((self._next_id, mods, vk, action, text))
            self._next_id += 1

        def do_register():
            return [bool(_user32.RegisterHotKey(None, hid, mods, vk)) for hid, mods, vk, _a, _t in wanted]

        try:
            results = self._thread.call(do_register) if wanted else []
        except Exception:
            results = [False] * len(wanted)
        for (hotkey_id, _mods, _vk, action, text), ok in zip(wanted, results):
            if ok:
                self._registered[hotkey_id] = action
            else:
                failures.append(f"{text} ({action})")
                self.failed[action] = text
        if failures:
            QTimer.singleShot(0, lambda: self.registration_failed.emit(failures))
        return failures

    def unregister_all(self) -> None:
        if sys.platform != "win32" or not self._registered:
            self._registered.clear()
            return
        ids = list(self._registered)
        self._registered.clear()
        if self._thread is None:
            return

        def do_unregister():
            for hotkey_id in ids:
                _user32.UnregisterHotKey(None, hotkey_id)

        try:
            self._thread.call(do_unregister)
        except Exception:
            pass

    def close(self) -> None:
        self.unregister_all()
        if self._thread is not None:
            self._thread.stop()
            self._thread = None

"""The Windows side: windows, foreground check, scan-code input (SendInput) and screenshots.

Importing this module works everywhere; using it needs Windows.
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .keys import Key
from .route import WindowMatch

IS_WINDOWS = sys.platform == "win32"

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
GA_ROOT = 2
# Console control events that end the process as soon as the handlers return.
CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 2, 5, 6
# Console hosts often show the command line (and so the target title) in their own title.
_SKIP_CLASSES = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow"}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def key_input(key: Key, up: bool) -> INPUT:
    """The INPUT record for one scan-code key change."""
    flags = KEYEVENTF_SCANCODE
    if key.extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if up:
        flags |= KEYEVENTF_KEYUP
    record = INPUT(type=INPUT_KEYBOARD)
    record.u.ki = KEYBDINPUT(wVk=0, wScan=key.scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return record


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str


class WinApiError(OSError):
    pass


def _user32():
    if not IS_WINDOWS:
        raise WinApiError("this needs Windows")
    return ctypes.WinDLL("user32", use_last_error=True)


def make_dpi_aware() -> None:
    """Window rectangles in real pixels, so screenshots are not cut or scaled on high-DPI screens."""
    if not IS_WINDOWS:
        return
    user32 = _user32()
    try:
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # per monitor v2
            return
    except AttributeError:
        pass
    user32.SetProcessDPIAware()


class WinApi:
    """Thin ctypes wrappers. One instance per run."""

    def __init__(self) -> None:
        self.user32 = _user32()
        u = self.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = wintypes.UINT
        self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def title(self, hwnd: int) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def class_name(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def windows(self) -> list[Window]:
        """Visible top-level windows with a title, leaving out consoles and this process."""
        found: list[Window] = []
        me = os.getpid()

        def visit(hwnd, _lparam):
            if self.user32.IsWindowVisible(hwnd) and self.user32.GetWindowTextLengthW(hwnd) > 0:
                pid = wintypes.DWORD()
                self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value != me and self.class_name(hwnd) not in _SKIP_CLASSES:
                    found.append(Window(int(hwnd), self.title(hwnd)))
            return True

        self.user32.EnumWindows(self._enum_proc(visit), 0)
        return found

    def find_all(self, match: WindowMatch) -> list[Window]:
        return [w for w in self.windows() if match.matches(w.title)]

    def find(self, match: WindowMatch) -> Window | None:
        found = self.find_all(match)
        return found[0] if found else None

    def is_window(self, hwnd: int) -> bool:
        return bool(self.user32.IsWindow(hwnd))

    def is_foreground(self, hwnd: int) -> bool:
        fg = self.user32.GetForegroundWindow()
        if not fg:
            return False
        root = self.user32.GetAncestor(fg, GA_ROOT) or fg
        return int(root) == int(hwnd) and not self.user32.IsIconic(hwnd)

    def client_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        """The window's inside (no frame or title bar) in screen pixels: left, top, right, bottom."""
        rect = wintypes.RECT()
        self.user32.GetClientRect(hwnd, ctypes.byref(rect))
        origin = wintypes.POINT(0, 0)
        self.user32.ClientToScreen(hwnd, ctypes.byref(origin))
        return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom

    def send_key(self, key: Key, up: bool) -> None:
        record = key_input(key, up)
        if self.user32.SendInput(1, ctypes.byref(record), ctypes.sizeof(INPUT)) != 1:
            err = ctypes.get_last_error()
            raise WinApiError(f"SendInput failed for {key.name} (error {err}); input to a window of "
                                "a program running as administrator needs this tool to run as "
                                "administrator too")


def console_close_handler(on_close: Callable[[], None]) -> Callable[[int], bool]:
    """The handler body: run `on_close` for close, logoff and shutdown events.

    It returns False so the other handlers (Python's Ctrl+C and Ctrl+Break) still run.
    """

    def handle(event: int) -> bool:
        if event in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT):
            try:
                on_close()
            except Exception:
                pass  # the process is about to end; nothing else can be done
        return False

    return handle


def install_console_close_handler(on_close: Callable[[], None]) -> object | None:
    """Call `on_close` when the console window is closed (or on logoff or shutdown).

    Windows ends the process as soon as the console handlers return, before Python's own
    clean-up (finally, atexit) can run, so the keys are let go inside the handler itself.
    Keep the returned object alive for as long as the handler is needed.
    """
    if not IS_WINDOWS:
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    routine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)(console_close_handler(on_close))
    kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
    if not kernel32.SetConsoleCtrlHandler(ctypes.cast(routine, ctypes.c_void_p), True):
        return None
    return routine


class WindowBackend:
    """What the replayer needs from Windows, for one target window."""

    def __init__(self, api: WinApi, window: Window | None):
        self.api = api
        self.window = window

    def key(self, key: Key, down: bool) -> None:
        self.api.send_key(key, up=not down)

    def foreground(self) -> bool:
        return self.window is None or self.api.is_foreground(self.window.hwnd)

    def alive(self) -> bool:
        return self.window is None or self.api.is_window(self.window.hwnd)

    def title(self) -> str:
        return self.api.title(self.window.hwnd) if self.window else ""

    def screenshot(self, path: Path) -> tuple[int, int]:
        from PIL import ImageGrab  # Pillow is only needed for pictures

        if self.window is None:
            image = ImageGrab.grab(all_screens=True)
        else:
            left, top, right, bottom = self.api.client_rect(self.window.hwnd)
            if right - left < 2 or bottom - top < 2:
                raise WinApiError("the window has no visible inside (minimized?)")
            image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        return image.size

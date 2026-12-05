"""Recording key timings into a route with a low-level keyboard hook (Windows).

Only keys pressed while the target window is in front are kept, so typing in other windows
(passwords, chat) never ends up in the file. Keys sent by programs (injected) are ignored.
"""

from __future__ import annotations

import ctypes
import math
import time
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

from .keys import Key, key_from_code
from .route import DEFAULT_HOLD_LIMIT_MS, WindowMatch


@dataclass(frozen=True)
class KeyEvent:
    t: float
    key: Key
    down: bool


def events_to_route(events: list[KeyEvent], *, stop_t: float, name: str = "recorded",
                    window: WindowMatch | None = None) -> dict:
    """A route (as a JSON-ready dict) of taps with their hold times.

    Auto-repeat downs are dropped, an up without a down is dropped, and a key still down at the
    end is let go at `stop_t`.
    """
    down_at: dict[Key, float] = {}
    taps: list[tuple[float, Key, float]] = []
    for e in sorted(events, key=lambda e: (e.t, e.down)):
        if e.down:
            down_at.setdefault(e.key, e.t)
        elif e.key in down_at:
            start = down_at.pop(e.key)
            taps.append((start, e.key, e.t))
    for key, start in down_at.items():
        taps.append((start, key, max(stop_t, start)))
    taps.sort(key=lambda tap: (tap[0], tap[1].name))
    route: dict = {"name": name}
    if window is not None:
        route["window"] = window.text if window.mode == "contains" else {
            "title": window.text, "match": window.mode}
    route["max_duration_s"] = max(1, math.ceil(stop_t))
    route["hold_limit_ms"] = DEFAULT_HOLD_LIMIT_MS
    route["events"] = [
        {"t": round(start, 3), "key": key.name, "hold_ms": max(1, round((end - start) * 1000))}
        for start, key, end in taps
    ]
    return route


WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
LLKHF_EXTENDED, LLKHF_INJECTED = 0x01, 0x10
PM_REMOVE = 0x0001
LRESULT = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


def record_keys(api, target_hwnd: int, *, stop_key: Key, max_s: float,
                log: Callable[[str], None] = print) -> tuple[list[KeyEvent], float]:
    """Record until `stop_key` is pressed or `max_s` pass. Returns the events and the stop time.

    `api` is a winapi.WinApi. Downs count only while the target window is in front; ups always
    count, so a key let go after switching away still gets its end.
    """
    user32 = api.user32
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hook_proc_type = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hook_proc_type, wintypes.HINSTANCE,
                                         wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM,
                                      wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                    wintypes.UINT, wintypes.UINT]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    events: list[KeyEvent] = []
    state = {"stop": False}
    start = time.monotonic()

    def on_key(n_code, w_param, l_param):
        if n_code == 0:
            info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if not info.flags & LLKHF_INJECTED:
                key = key_from_code(info.scanCode & 0xFF, bool(info.flags & LLKHF_EXTENDED))
                down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                if key == stop_key:
                    if down:
                        state["stop"] = True
                elif not down or api.is_foreground(target_hwnd):
                    events.append(KeyEvent(time.monotonic() - start, key, down))
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    callback = hook_proc_type(on_key)  # keep a reference while the hook is set
    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, callback, kernel32.GetModuleHandleW(None), 0)
    if not hook:
        raise OSError(f"could not set the keyboard hook (error {ctypes.get_last_error()})")
    log(f"recording: press {stop_key.name} to stop (at most {max_s:g} s)")
    msg = wintypes.MSG()
    try:
        while not state["stop"] and time.monotonic() - start < max_s:
            # A low-level hook runs inside this thread's message handling.
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                pass
            time.sleep(0.005)
    finally:
        user32.UnhookWindowsHookEx(hook)
    return events, time.monotonic() - start

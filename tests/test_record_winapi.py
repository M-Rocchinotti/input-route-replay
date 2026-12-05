import ctypes
import sys

import pytest

from route_replay import winapi
from route_replay.keys import KEYS
from route_replay.record import KeyEvent, events_to_route
from route_replay.route import WindowMatch, parse_route
from route_replay.timeline import build_timeline

W, A, SPACE = KEYS["W"], KEYS["A"], KEYS["SPACE"]


def test_recorded_events_become_taps_that_replay_the_same():
    events = [
        KeyEvent(1.0, W, True), KeyEvent(1.3, W, True), KeyEvent(1.6, W, True),  # auto-repeat
        KeyEvent(2.0, A, True), KeyEvent(2.25, A, False),
        KeyEvent(3.5, W, False),
        KeyEvent(4.0, SPACE, False),  # up without down (pressed before recording)
        KeyEvent(5.0, A, True),  # still down when recording stopped
    ]
    route = events_to_route(events, stop_t=6.2, name="rec", window=WindowMatch("Game"))
    assert route["window"] == "Game" and route["max_duration_s"] == 7
    assert route["events"] == [
        {"t": 1.0, "key": "W", "hold_ms": 2500},
        {"t": 2.0, "key": "A", "hold_ms": 250},
        {"t": 5.0, "key": "A", "hold_ms": 1200},
    ]
    timeline = build_timeline(parse_route(route))
    assert [(a.t, a.key.name, a.kind) for a in timeline.actions if a.kind != "refresh"] == [
        (1.0, "W", "down"), (2.0, "A", "down"), (2.25, "A", "up"), (3.5, "W", "up"),
        (5.0, "A", "down"), (6.2, "A", "up")]


def test_regex_window_is_kept_as_an_object():
    route = events_to_route([KeyEvent(0.0, W, True)], stop_t=1, window=WindowMatch("^G", "regex"))
    assert route["window"] == {"title": "^G", "match": "regex"}


def test_key_input_flags():
    down = winapi.key_input(W, up=False).u.ki
    assert down.wScan == 0x11 and down.wVk == 0
    assert down.dwFlags == winapi.KEYEVENTF_SCANCODE
    up = winapi.key_input(KEYS["UP"], up=True).u.ki
    assert up.dwFlags == (winapi.KEYEVENTF_SCANCODE | winapi.KEYEVENTF_EXTENDEDKEY
                          | winapi.KEYEVENTF_KEYUP)


def test_input_struct_has_the_size_windows_expects():
    # SendInput rejects every record when cbSize is wrong; 40 bytes on 64-bit, 28 on 32-bit.
    expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(winapi.INPUT) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_window_list_reads_titles_without_sending_input():
    api = winapi.WinApi()
    windows = api.windows()
    assert all(w.title for w in windows)
    assert api.find(WindowMatch("\0no such window\0", "exact")) is None


def test_console_close_handler_lets_go_on_close_logoff_and_shutdown_only():
    calls = []
    handle = winapi.console_close_handler(lambda: calls.append(1))
    assert handle(0) is False and handle(1) is False  # Ctrl+C, Ctrl+Break: Python handles them
    assert calls == []
    for event in (winapi.CTRL_CLOSE_EVENT, winapi.CTRL_LOGOFF_EVENT, winapi.CTRL_SHUTDOWN_EVENT):
        assert handle(event) is False
    assert calls == [1, 1, 1]


def test_console_close_handler_survives_a_failing_callback():
    def boom():
        raise OSError("no input")

    assert winapi.console_close_handler(boom)(winapi.CTRL_CLOSE_EVENT) is False

"""Key names and their keyboard scan codes (scan code set 1, as Windows SendInput expects).

Games usually read raw scan codes (DirectInput, Raw Input) and ignore virtual-key messages,
so the replayer sends scan codes only. Keys whose code starts with E0 are "extended".
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Key:
    name: str
    scan: int
    extended: bool = False


_BASIC = {
    "ESC": 0x01,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "MINUS": 0x0C, "EQUALS": 0x0D, "BACKSPACE": 0x0E, "TAB": 0x0F,
    "Q": 0x10, "W": 0x11, "E": 0x12, "R": 0x13, "T": 0x14,
    "Y": 0x15, "U": 0x16, "I": 0x17, "O": 0x18, "P": 0x19,
    "LBRACKET": 0x1A, "RBRACKET": 0x1B, "ENTER": 0x1C, "LCTRL": 0x1D,
    "A": 0x1E, "S": 0x1F, "D": 0x20, "F": 0x21, "G": 0x22,
    "H": 0x23, "J": 0x24, "K": 0x25, "L": 0x26,
    "SEMICOLON": 0x27, "APOSTROPHE": 0x28, "GRAVE": 0x29, "LSHIFT": 0x2A, "BACKSLASH": 0x2B,
    "Z": 0x2C, "X": 0x2D, "C": 0x2E, "V": 0x2F, "B": 0x30, "N": 0x31, "M": 0x32,
    "COMMA": 0x33, "PERIOD": 0x34, "SLASH": 0x35, "RSHIFT": 0x36,
    "NUMPAD_MULTIPLY": 0x37, "LALT": 0x38, "SPACE": 0x39, "CAPSLOCK": 0x3A,
    "F1": 0x3B, "F2": 0x3C, "F3": 0x3D, "F4": 0x3E, "F5": 0x3F,
    "F6": 0x40, "F7": 0x41, "F8": 0x42, "F9": 0x43, "F10": 0x44,
    "NUMLOCK": 0x45, "SCROLLLOCK": 0x46,
    "NUMPAD7": 0x47, "NUMPAD8": 0x48, "NUMPAD9": 0x49, "NUMPAD_MINUS": 0x4A,
    "NUMPAD4": 0x4B, "NUMPAD5": 0x4C, "NUMPAD6": 0x4D, "NUMPAD_PLUS": 0x4E,
    "NUMPAD1": 0x4F, "NUMPAD2": 0x50, "NUMPAD3": 0x51, "NUMPAD0": 0x52, "NUMPAD_PERIOD": 0x53,
    "F11": 0x57, "F12": 0x58,
}

_EXTENDED = {
    "NUMPAD_ENTER": 0x1C, "RCTRL": 0x1D, "NUMPAD_DIVIDE": 0x35, "RALT": 0x38,
    "HOME": 0x47, "UP": 0x48, "PAGEUP": 0x49, "LEFT": 0x4B, "RIGHT": 0x4D,
    "END": 0x4F, "DOWN": 0x50, "PAGEDOWN": 0x51, "INSERT": 0x52, "DELETE": 0x53,
}

ALIASES = {
    "ESCAPE": "ESC", "RETURN": "ENTER", "SHIFT": "LSHIFT", "CTRL": "LCTRL", "CONTROL": "LCTRL",
    "ALT": "LALT", "PGUP": "PAGEUP", "PGDN": "PAGEDOWN", "DEL": "DELETE", "INS": "INSERT",
    "CAPS": "CAPSLOCK",
}

KEYS: dict[str, Key] = {name: Key(name, code) for name, code in _BASIC.items()}
KEYS.update({name: Key(name, code, True) for name, code in _EXTENDED.items()})

_BY_CODE = {(k.scan, k.extended): k for k in KEYS.values()}


class UnknownKeyError(ValueError):
    """An unknown key name."""


def parse_key(text: str) -> Key:
    """A key from its name ("W", "space", "Up") or a raw scan code ("SC:0x1E", "SC:0xE048")."""
    if not isinstance(text, str) or not text.strip():
        raise UnknownKeyError(f"key must be a non-empty string, got {text!r}")
    name = text.strip().upper()
    if name.startswith("SC:"):
        try:
            value = int(name[3:], 16)
        except ValueError:
            raise UnknownKeyError(f"bad raw scan code {text!r} (use SC:0x1E or SC:0xE048)") from None
        extended = (value >> 8) == 0xE0
        scan = value & 0xFF
        if not (0 < scan < 0x80) or (value > 0xFF and not extended):
            raise UnknownKeyError(f"bad raw scan code {text!r} (use SC:0x1E or SC:0xE048)")
        return key_from_code(scan, extended)
    name = ALIASES.get(name, name)
    try:
        return KEYS[name]
    except KeyError:
        raise UnknownKeyError(f"unknown key {text!r} (run 'route-replay keys' for the list)") from None


def key_from_code(scan: int, extended: bool) -> Key:
    """The named key for a scan code, or a raw "SC:" key when it has no name."""
    known = _BY_CODE.get((scan, extended))
    if known:
        return known
    raw = (0xE000 | scan) if extended else scan
    return Key(f"SC:0x{raw:02X}", scan, extended)

"""evdev keyboard reader with a US layout and simple key repeat.

The CardputerZero keyboard is a plain Linux evdev device (tca8418).  We read
it directly so the app has no Python package dependency on the device.
"""

from __future__ import annotations

import errno
import os
import select
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional


# --------------------------------------------------------------------------
# Linux key codes (linux/input-event-codes.h)
# --------------------------------------------------------------------------

KEY_ESC = 1
KEY_1, KEY_0 = 2, 11
KEY_MINUS, KEY_EQUAL = 12, 13
KEY_BACKSPACE = 14
KEY_TAB = 15
KEY_Q, KEY_P = 16, 25
KEY_LEFTBRACE, KEY_RIGHTBRACE = 26, 27
KEY_ENTER = 28
KEY_LEFTCTRL = 29
KEY_A, KEY_L = 30, 38
KEY_SEMICOLON, KEY_APOSTROPHE, KEY_GRAVE = 39, 40, 41
KEY_LEFTSHIFT = 42
KEY_BACKSLASH = 43
KEY_Z, KEY_M = 44, 50
KEY_COMMA, KEY_DOT, KEY_SLASH = 51, 52, 53
KEY_RIGHTSHIFT = 54
KEY_KPASTERISK = 55
KEY_LEFTALT = 56
KEY_SPACE = 57
KEY_CAPSLOCK = 58
KEY_F1, KEY_F10 = 59, 68
KEY_NUMLOCK = 69
KEY_F11, KEY_F12 = 87, 88
KEY_KPENTER = 96
KEY_RIGHTCTRL = 97
KEY_RIGHTALT = 100
KEY_HOME, KEY_UP, KEY_PAGEUP = 102, 103, 104
KEY_LEFT, KEY_RIGHT = 105, 106
KEY_END, KEY_DOWN, KEY_PAGEDOWN = 107, 108, 109
KEY_INSERT, KEY_DELETE = 110, 111
KEY_LEFTMETA, KEY_RIGHTMETA = 125, 126


LETTERS = {
    KEY_Q: "q", 17: "w", 18: "e", 19: "r", 20: "t", 21: "y", 22: "u",
    23: "i", 24: "o", KEY_P: "p", KEY_A: "a", 31: "s", 32: "d", 33: "f",
    34: "g", 35: "h", 36: "j", 37: "k", KEY_L: "l", KEY_Z: "z", 45: "x",
    46: "c", 47: "v", 48: "b", 49: "n", KEY_M: "m",
}

DIGITS = {KEY_1: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", KEY_0: "0"}

PUNCT = {
    KEY_MINUS: ("-", "_"),
    KEY_EQUAL: ("=", "+"),
    KEY_LEFTBRACE: ("[", "{"),
    KEY_RIGHTBRACE: ("]", "}"),
    KEY_SEMICOLON: (";", ":"),
    KEY_APOSTROPHE: ("'", '"'),
    KEY_GRAVE: ("`", "~"),
    KEY_BACKSLASH: ("\\", "|"),
    KEY_COMMA: (",", "<"),
    KEY_DOT: (".", ">"),
    KEY_SLASH: ("/", "?"),
    KEY_KPASTERISK: ("*", "*"),
}

NAMES = {
    KEY_ESC: "esc", KEY_BACKSPACE: "backspace", KEY_TAB: "tab",
    KEY_ENTER: "enter", KEY_KPENTER: "enter", KEY_LEFTCTRL: "ctrl",
    KEY_RIGHTCTRL: "ctrl", KEY_LEFTSHIFT: "shift", KEY_RIGHTSHIFT: "shift",
    KEY_LEFTALT: "alt", KEY_RIGHTALT: "alt", KEY_SPACE: "space",
    KEY_CAPSLOCK: "caps", KEY_UP: "up", KEY_DOWN: "down", KEY_LEFT: "left",
    KEY_RIGHT: "right", KEY_HOME: "home", KEY_END: "end",
    KEY_PAGEUP: "pageup", KEY_PAGEDOWN: "pagedown", KEY_INSERT: "insert",
    KEY_DELETE: "delete", KEY_LEFTMETA: "meta", KEY_RIGHTMETA: "meta",
    KEY_F1: "f1", 60: "f2", 61: "f3", 62: "f4", 63: "f5", 64: "f6",
    65: "f7", 66: "f8", 67: "f9", KEY_F10: "f10", KEY_F11: "f11",
    KEY_F12: "f12",
}

# The CardputerZero's symbol row can report these TCA8418 raw codes directly.
CUSTOM_SYMBOLS = {
    183: "!", 184: "@", 185: "#", 186: "$", 187: "%", 188: "^", 189: "&",
    190: "*", 191: "(", 192: ")", 193: "~", 194: "`", 195: "+", 196: "-",
    197: "/", 198: "\\", 199: "{", 200: "}", 201: "[", 202: "]", 209: "=",
    210: ":", 211: ";", 212: "_", 213: "?", 214: "<", 215: ">", 216: "'",
    217: '"', 231: ",", 232: ".", 233: "|",
}

REPEATABLE = set(NAMES) | set(LETTERS) | set(DIGITS) | set(PUNCT) | set(CUSTOM_SYMBOLS)


@dataclass
class KeyEvent:
    code: int
    name: str = ""
    char: Optional[str] = None
    shift: bool = False
    ctrl: bool = False
    alt: bool = False
    repeat: bool = False

    def __str__(self) -> str:  # for logging
        return self.name or repr(self.char)


def _key_name(code: int) -> str:
    if code in NAMES:
        return NAMES[code]
    if code in LETTERS:
        return LETTERS[code]
    if code in DIGITS:
        return DIGITS[code]
    if code in PUNCT:
        return PUNCT[code][0]
    if code in CUSTOM_SYMBOLS:
        return CUSTOM_SYMBOLS[code]
    return f"key{code}"


def translate(code: int, shift: bool, caps: bool) -> Optional[str]:
    """Return the character produced by ``code`` with the given modifiers."""
    if code in CUSTOM_SYMBOLS:
        return CUSTOM_SYMBOLS[code]
    if code in LETTERS:
        ch = LETTERS[code]
        return ch.upper() if (shift != caps) else ch
    if code in DIGITS:
        ch = DIGITS[code]
        if shift:
            return "!@#$%^&*()"[int(ch) - 1]
        return ch
    if code in PUNCT:
        return PUNCT[code][1 if shift else 0]
    if code == KEY_SPACE:
        return " "
    return None


class InputReader(threading.Thread):
    def __init__(
        self,
        on_key: Callable[[KeyEvent], None],
        path: Optional[str] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(name="carddrop-input", daemon=True)
        self.on_key = on_key
        self.on_error = on_error
        self.path = path or find_keyboard()
        self._stop = threading.Event()
        self._fd: Optional[int] = None
        self._shift = False
        self._ctrl = False
        self._alt = False
        self._caps = False
        self._held: Optional[int] = None
        self._next_repeat = 0.0
        self._buffer = b""

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            self._fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exc:
            if self.on_error:
                self.on_error(f"Keyboard unavailable: {exc.strerror}")
            return

        try:
            while not self._stop.is_set():
                r, _, _ = select.select([self._fd], [], [], 0.05)
                if r:
                    try:
                        data = os.read(self._fd, 8192)
                    except OSError as exc:
                        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                            data = b""
                        else:
                            break
                    self._buffer += data
                    self._parse()
                self._maybe_repeat()
        finally:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None

    def _parse(self) -> None:
        size = 24
        while len(self._buffer) >= size:
            sec, usec, etype, code, value = struct.unpack("<qqHHI", self._buffer[:size])
            self._buffer = self._buffer[size:]
            if etype != 1:  # EV_KEY
                continue
            self._handle(code, value)

    def _handle(self, code: int, value: int) -> None:
        if value == 0:
            if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
                self._shift = False
            elif code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
                self._ctrl = False
            elif code in (KEY_LEFTALT, KEY_RIGHTALT):
                self._alt = False
            if self._held == code:
                self._held = None
            return

        pressed = value == 1
        if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
            self._shift = True
            return
        if code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
            self._ctrl = True
            return
        if code in (KEY_LEFTALT, KEY_RIGHTALT):
            self._alt = True
            return
        if code == KEY_CAPSLOCK:
            if pressed:
                self._caps = not self._caps
            return

        ev = KeyEvent(
            code=code,
            name=_key_name(code),
            char=translate(code, self._shift, self._caps),
            shift=self._shift,
            ctrl=self._ctrl,
            alt=self._alt,
            repeat=value == 2,
        )
        # Ignore presses of keys we do not use at all, but pass F-keys and
        # navigation keys through so screens can offer extra shortcuts.
        if pressed:
            self._held = code
            self._next_repeat = time.monotonic() + 0.45
        elif value == 2:
            self._next_repeat = time.monotonic() + 0.07
        self.on_key(ev)

    def _maybe_repeat(self) -> None:
        if self._held is None or time.monotonic() < self._next_repeat:
            return
        code = self._held
        if code not in REPEATABLE:
            self._held = None
            return
        ev = KeyEvent(
            code=code,
            name=_key_name(code),
            char=translate(code, self._shift, self._caps),
            shift=self._shift,
            ctrl=self._ctrl,
            alt=self._alt,
            repeat=True,
        )
        self._next_repeat = time.monotonic() + 0.07
        self.on_key(ev)


def find_keyboard() -> str:
    """Pick the keyboard node, preferring whatever the launcher handed us.

    Gh0st OS names the node it wants the app to read in the environment, and
    inside a sandbox that is the app's own keyboard rather than the hardware
    one.  Reading the hardware node instead gets no events at all, because the
    shell holds it, so the environment wins over our own guesses.
    """
    for key in ("CARDROP_INPUT", "APPLAUNCH_LINUX_KEYBOARD_DEVICE", "LV_LINUX_KEYBOARD_DEVICE"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    for candidate in (
        "/dev/input/by-path/platform-3f804000.i2c-event",
        "/dev/input/by-path/platform-3f804000.i2c-event-kbd",
    ):
        if Path(candidate).exists():
            return str(Path(candidate).resolve())
    for event in sorted(Path("/dev/input").glob("event*")):
        name_file = Path("/sys/class/input") / event.name / "device" / "name"
        try:
            name = name_file.read_text().strip().lower()
        except OSError:
            continue
        if "tca8418" in name or "keyboard" in name or "keypad" in name:
            return str(event)
    return "/dev/input/event2"

"""evdev keyboard reader with a US layout and simple key repeat.

The CardputerZero keyboard is a plain Linux evdev device (tca8418).  We read
it directly so the app has no Python package dependency on the device.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import select
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("carddrop.input")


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

# Keysym names as a kbd keymap file writes them (``keycode 92 = slash``).
KEYSYM_CHARS = {
    "exclam": "!", "at": "@", "numbersign": "#", "dollar": "$", "percent": "%",
    "asciicircum": "^", "ampersand": "&", "asterisk": "*", "parenleft": "(",
    "parenright": ")", "asciitilde": "~", "grave": "`", "underscore": "_",
    "minus": "-", "plus": "+", "equal": "=", "bracketleft": "[",
    "bracketright": "]", "braceleft": "{", "braceright": "}",
    "semicolon": ";", "colon": ":", "apostrophe": "'", "quotedbl": '"',
    "less": "<", "greater": ">", "backslash": "\\", "bar": "|",
    "comma": ",", "period": ".", "slash": "/", "question": "?", "space": " ",
}

_KEYCODE_LINE = re.compile(r"^\s*keycode\s+(\d+)\s*=\s*(\S+)")

#: Where Gh0st OS keeps the CardputerZero's map when nothing names one.
DEFAULT_KEYMAP = "/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map"


def parse_keymap(text: str) -> dict[int, str]:
    """Read ``keycode N = keysym`` lines into keycode -> character."""
    mapping: dict[int, str] = {}
    for line in text.splitlines():
        match = _KEYCODE_LINE.match(line)
        if not match:
            continue
        name = match.group(2)
        char = KEYSYM_CHARS.get(name, name if len(name) == 1 else None)
        if char is not None:
            mapping[int(match.group(1))] = char
    return mapping


def load_keymap(env: Optional[dict] = None) -> dict[int, str]:
    """The keymap the launcher names, or the CardputerZero's own.

    The 46-key keyboard has no room for a symbol row, so Fn chords send
    keycodes of their own: ``/`` is 92, not the 53 a PC keyboard sends, and 53
    here is ``(``.  Guessing from a US layout types the wrong character, which
    is why an address could not be typed.  The map is the authority.
    """
    environ = os.environ if env is None else env
    for key in ("CARDROP_KEYMAP", "APPLAUNCH_LINUX_KEYBOARD_MAP"):
        value = environ.get(key, "").strip()
        if value:
            try:
                return parse_keymap(Path(value).read_text())
            except OSError:
                log.warning("cannot read keymap %s", value)
    try:
        return parse_keymap(Path(DEFAULT_KEYMAP).read_text())
    except OSError:
        return {}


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


def _key_name(code: int, keymap: Optional[dict] = None) -> str:
    if code in NAMES:
        return NAMES[code]
    if keymap and code in keymap:
        return keymap[code]
    if code in LETTERS:
        return LETTERS[code]
    if code in DIGITS:
        return DIGITS[code]
    if code in PUNCT:
        return PUNCT[code][0]
    if code in CUSTOM_SYMBOLS:
        return CUSTOM_SYMBOLS[code]
    return f"key{code}"


def translate(
    code: int, shift: bool, caps: bool, keymap: Optional[dict] = None
) -> Optional[str]:
    """Return the character produced by ``code`` with the given modifiers."""
    if keymap and code in keymap:
        # A symbol key carries its own code and is not shifted into existence.
        return keymap[code]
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


class KeyDecoder:
    """Raw evdev codes in, :class:`KeyEvent` out, with the modifiers tracked.

    Both key sources decode the same way: the keyboard device we open
    ourselves, and the ``key`` messages the Gh0st shell forwards when it is
    the one holding the keyboard.
    """

    def __init__(self, keymap: Optional[dict] = None) -> None:
        self.keymap = load_keymap() if keymap is None else keymap
        self.shift = False
        self.ctrl = False
        self.alt = False
        self.caps = False

    def feed(self, code: int, value: int) -> Optional[KeyEvent]:
        """Return the event for one evdev key report, or None for a modifier."""
        if value == 0:
            if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
                self.shift = False
            elif code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
                self.ctrl = False
            elif code in (KEY_LEFTALT, KEY_RIGHTALT):
                self.alt = False
            return None

        if code in (KEY_LEFTSHIFT, KEY_RIGHTSHIFT):
            self.shift = True
            return None
        if code in (KEY_LEFTCTRL, KEY_RIGHTCTRL):
            self.ctrl = True
            return None
        if code in (KEY_LEFTALT, KEY_RIGHTALT):
            self.alt = True
            return None
        if code == KEY_CAPSLOCK:
            if value == 1:
                self.caps = not self.caps
            return None

        return self.event(code, repeat=value == 2)

    def event(self, code: int, repeat: bool = False) -> KeyEvent:
        return KeyEvent(
            code=code,
            name=_key_name(code, self.keymap),
            char=translate(code, self.shift, self.caps, self.keymap),
            shift=self.shift,
            ctrl=self.ctrl,
            alt=self.alt,
            repeat=repeat,
        )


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
        self._decoder = KeyDecoder()
        self._saw_event = False
        self._held: Optional[int] = None
        self._next_repeat = 0.0
        self._buffer = b""

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            self._fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exc:
            log.warning("cannot open %s: %s", self.path, exc.strerror)
            if self.on_error:
                self.on_error(f"Keyboard unavailable: {exc.strerror}")
            return
        log.info("reading %s", self.path)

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
        if self._buffer and not self._saw_event:
            # Opening a grabbed device succeeds and then reads nothing, so the
            # first byte that arrives is worth saying out loud.
            self._saw_event = True
            log.info("first event from %s", self.path)
        while len(self._buffer) >= size:
            sec, usec, etype, code, value = struct.unpack("<qqHHI", self._buffer[:size])
            self._buffer = self._buffer[size:]
            if etype != 1:  # EV_KEY
                continue
            self._handle(code, value)

    def _handle(self, code: int, value: int) -> None:
        if value == 0 and self._held == code:
            self._held = None
        ev = self._decoder.feed(code, value)
        if ev is None:
            return
        if value == 1:
            self._held = code
            self._next_repeat = time.monotonic() + 0.45
        elif value == 2:
            self._next_repeat = time.monotonic() + 0.07
        self.on_key(ev)

    def _maybe_repeat(self) -> None:
        if self._held is None or time.monotonic() < self._next_repeat:
            return
        code = self._held
        if code not in REPEATABLE and code not in self._decoder.keymap:
            self._held = None
            return
        self._next_repeat = time.monotonic() + 0.07
        self.on_key(self._decoder.event(code, repeat=True))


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

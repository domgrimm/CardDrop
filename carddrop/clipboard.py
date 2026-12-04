"""Put text on the clipboard every app on the device shares.

Gh0st OS keeps one clipboard behind a session D-Bus service, ``org.gh0st
.Clipboard``, so a message received here can be pasted in another app.  Only
the app in front may write to it, and a write is one D-Bus message, so there
is a size ceiling.

There is no Python D-Bus binding on the device and this project adds no
dependencies, so the call goes out through ``dbus-send`` or ``busctl``,
whichever is installed.  Both ship with the base system.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from typing import Optional

log = logging.getLogger("carddrop.clipboard")

BUS_NAME = "org.gh0st.Clipboard"
OBJECT_PATH = "/org/gh0st/Clipboard"
INTERFACE = "org.gh0st.Clipboard"
MIME = "text/plain;charset=utf-8"

#: One D-Bus message carries 1 MiB less its header.  Nothing a message screen
#: holds comes near this, and refusing is kinder than a half-copied note.
MAX_BYTES = 64 * 1024

_TIMEOUT = 4.0


def _environment() -> dict:
    """The session bus, named explicitly if the launcher left it out."""
    env = dict(os.environ)
    if not env.get("DBUS_SESSION_BUS_ADDRESS"):
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
    return env


def _dbus_send(data: bytes) -> list[str]:
    return [
        "dbus-send",
        "--session",
        # Without a reply to wait for, dbus-send reports success whatever the
        # service decides, and a refused copy would look like a copied one.
        "--print-reply",
        "--reply-timeout=3000",
        f"--dest={BUS_NAME}",
        "--type=method_call",
        OBJECT_PATH,
        f"{INTERFACE}.Set",
        f"string:{MIME}",
        "array:byte:" + ",".join(str(b) for b in data),
    ]


def _busctl(data: bytes) -> list[str]:
    return [
        "busctl",
        "--user",
        "call",
        BUS_NAME,
        OBJECT_PATH,
        INTERFACE,
        "Set",
        "say",
        MIME,
        str(len(data)),
        *(str(b) for b in data),
    ]


def _busctl_get() -> list[str]:
    return [
        "busctl",
        "--user",
        "--json=short",
        "call",
        BUS_NAME,
        OBJECT_PATH,
        INTERFACE,
        "Get",
        "s",
        MIME,
    ]


def _dbus_send_get() -> list[str]:
    return [
        "dbus-send",
        "--session",
        "--print-reply",
        "--reply-timeout=3000",
        f"--dest={BUS_NAME}",
        "--type=method_call",
        OBJECT_PATH,
        f"{INTERFACE}.Get",
        f"string:{MIME}",
    ]


def parse_bytes(tool: str, stdout: str) -> Optional[bytes]:
    """Pull the ``ay`` reply out of whichever tool answered.

    busctl prints JSON when asked; dbus-send prints a human listing that ends
    up as ``array of bytes [ 68 69 ]``.
    """
    if not stdout.strip():
        return None
    if tool == "busctl":
        import json

        try:
            payload = json.loads(stdout)
        except ValueError:
            return None
        data = payload.get("data")
        while isinstance(data, list) and data and isinstance(data[0], list):
            data = data[0]
        if not isinstance(data, list):
            return None
        try:
            return bytes(int(b) for b in data)
        except (TypeError, ValueError):
            return None
    inside = re.search(r"\[([^\]]*)\]", stdout, re.S)
    if inside is None:
        return None
    try:
        return bytes(int(part) for part in inside.group(1).split())
    except ValueError:
        return None


def paste() -> tuple[Optional[str], str]:
    """Read the shared clipboard.  Returns the text, or None and a reason."""
    last = "No clipboard on this device"
    for tool, build in (("busctl", _busctl_get), ("dbus-send", _dbus_send_get)):
        argv = build()
        if not shutil.which(argv[0]):
            continue
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT,
                env=_environment(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            last = "Clipboard unavailable"
            log.warning("%s failed: %s", tool, exc)
            continue
        if done.returncode != 0:
            log.warning("%s refused: %s", tool, done.stderr.strip())
            if "unknown" in (done.stderr or "").lower() and tool == "busctl":
                continue  # An older busctl without --json; try the other one.
            return None, _explain(done.stderr)
        data = parse_bytes(tool, done.stdout)
        if data is None:
            last = "Could not read the clipboard"
            continue
        if not data:
            return None, "The clipboard is empty"
        return data.decode("utf-8", "replace"), "Pasted"
    return None, last


def available() -> bool:
    """True when there is any way to reach the clipboard at all."""
    return bool(shutil.which("dbus-send") or shutil.which("busctl"))


def copy(text: str) -> tuple[bool, str]:
    """Put ``text`` on the shared clipboard.

    Returns whether it worked and a line to show for it either way.  This
    talks to another process, so it belongs off the drawing thread.
    """
    data = text.encode("utf-8")
    if not data:
        return False, "Nothing to copy"
    if len(data) > MAX_BYTES:
        return False, "Too long for the clipboard"

    last = "No clipboard on this device"
    for build in (_dbus_send, _busctl):
        argv = build(data)
        if not shutil.which(argv[0]):
            continue
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT,
                env=_environment(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            last = "Clipboard unavailable"
            log.warning("%s failed: %s", argv[0], exc)
            continue
        if done.returncode == 0:
            return True, "Copied"
        # The tool ran and the service said no.  The other tool would ask the
        # same service and get the same answer, so this is the answer.
        log.warning("%s refused: %s", argv[0], done.stderr.strip())
        return False, _explain(done.stderr)
    return False, last


def _explain(stderr: str) -> str:
    """Turn a D-Bus error into something worth reading on a 320px screen."""
    text = (stderr or "").strip().lower()
    if "in front" in text or "access denied" in text or "accessdenied" in text:
        # The shell hands the clipboard to whatever is on the panel.
        return "Only the app in front can use the clipboard"
    if "serviceunknown" in text or "was not provided" in text:
        return "No clipboard on this device"
    return "Could not copy"

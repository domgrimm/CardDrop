"""The Gh0st OS shell link.

Gh0st launches apps with one end of a ``SOCK_SEQPACKET`` socket already open,
named by ``GH0ST_SHELL_FD``.  Each packet is one message: tab-separated
fields, first field the verb, and both sides ignore verbs they do not know.

Speaking it matters for two reasons.  The shell holds the keyboard
(``EVIOCGRAB``) while an app is in front unless it knows the app reads the
device itself, so an app that never says hello can come up with a keyboard
that never delivers a key.  And the shell freezes a backgrounded app's process
group, so the only chance to let go of the keyboard is the ``pause`` message
that arrives first.

Off Gh0st OS there is no such socket and :func:`connect` returns ``None``.
"""

from __future__ import annotations

import logging
import os
import re
import socket
import time
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("carddrop.gh0st")

#: The desktop file stem; notices are named ``carddrop.<tag>``.
APP_ID = "carddrop"

#: The protocol version this client speaks.
PROTOCOL = "5"

#: One message may not exceed a packet; the shell sends nothing near this.
MAX_PACKET = 8192


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat[: limit - 1] + "…" if len(flat) > limit else flat


def notice_dir() -> Path:
    """Where Gh0st reads app notices, as the shell documents it."""
    state = os.environ.get("XDG_STATE_HOME", "").strip()
    return (Path(state) if state else Path.home() / ".local" / "state") / "gh0st" / "notify"


def _notice_tag(text: str) -> str:
    tag = re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-")[:64]
    return tag or "notice"


def write_notice(
    tag: str,
    title: str,
    body: str = "",
    tone: str = "warning",
    count: Optional[int] = None,
) -> None:
    """Post or replace ``carddrop.<tag>``; Enter on it opens CardDrop.

    Write hidden then rename, so the shell never reads half a notice.
    Raises ``OSError``: a notice is a nicety, so the app decides to ignore it.
    """
    name = f"{APP_ID}.{_notice_tag(tag)}"
    lines = [
        f"title={_one_line(title, 60)}",
        *([f"body={_one_line(body, 120)}"] if body else []),
        f"tone={tone}",
        f"time={int(time.time())}",
        f"open={APP_ID}",
        *([f"count={count}"] if count is not None else []),
    ]
    directory = notice_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = directory / f".{name}"
    tmp.write_text("\n".join(lines) + "\n", "utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(directory / name)


def remove_notice(tag: str) -> None:
    """Clear ``carddrop.<tag>`` if it is there."""
    try:
        (notice_dir() / f"{APP_ID}.{_notice_tag(tag)}").unlink()
    except OSError:
        pass


class ShellLink:
    """A live link to the shell.  Build it with :func:`connect`."""

    def __init__(
        self,
        sock: socket.socket,
        on_pause: Callable[[], None],
        on_resume: Callable[[], None],
        on_key: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        self._sock = sock
        self._on_pause = on_pause
        self._on_resume = on_resume
        self._on_key = on_key
        self._closed = False
        #: Set once the shell has told us we are in the background.
        self.paused = False
        #: What the shell said it can do, from its own hello.
        self.offers: set[str] = set()

    # ------------------------------------------------------------- outgoing

    def send(self, *parts: str) -> None:
        if self._closed:
            return
        try:
            self._sock.send("\t".join(parts).encode("utf-8"), socket.MSG_NOSIGNAL)
        except OSError as exc:
            # The shell went away.  Keep running as a plain app.
            log.debug("shell link send failed: %s", exc)
            self._closed = True

    def hello(self) -> None:
        """Announce ourselves and ask for keys.

        Asking matters more than it looks.  The shell holds the keyboard while
        an app is in front, and an app that says nothing is left to open the
        device itself and hope the shell has let go.  ``keys`` instead has the
        shell forward every press over this socket, which works whether or not
        it is holding the device.  If it does not offer ``keys`` we fall back
        to reading the device, so nothing is lost by asking.
        """
        self.send("hello", PROTOCOL, "keys")

    def toast(self, text: str) -> None:
        """Ask the shell to show a line over whatever is in front."""
        self.send("toast", _one_line(text, 60))

    def awake(self, keep: bool) -> None:
        """Ask the shell to hold the screen on (during a transfer)."""
        self.send("awake", "1" if keep else "0")

    # ------------------------------------------------------------- incoming

    def fileno(self) -> int:
        return self._sock.fileno()

    def on_readable(self) -> None:
        """Read and act on whatever the shell has sent.  Call this when the
        socket is readable."""
        if self._closed:
            return
        try:
            packet = self._sock.recv(MAX_PACKET)
        except BlockingIOError:
            return
        except OSError as exc:
            log.debug("shell link read failed: %s", exc)
            self.close()
            return
        if not packet:  # The shell closed its end.
            self.close()
            return
        verb, _, rest = packet.decode("utf-8", "replace").partition("\t")
        self._dispatch(verb, rest.split("\t") if rest else [])

    def _dispatch(self, verb: str, args: list[str]) -> None:
        if verb == "pause":
            log.info("shell: pause")
            self.paused = True
            self._on_pause()
            # The shell waits up to 100 ms for this before freezing us.
            self.send("paused")
        elif verb == "resume":
            log.info("shell: resume")
            self.paused = False
            self._on_resume()
        elif verb == "hello":
            self.offers = {a for a in args[1:] if a}
            log.info("shell: hello %s", " ".join(args))
        elif verb == "key":
            if self._on_key is not None and len(args) >= 2:
                try:
                    self._on_key(int(args[0]), int(args[1]))
                except ValueError:
                    log.debug("shell: unreadable key %s", args)
        else:
            log.debug("shell: ignoring %s", verb)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass


def connect_shell(
    on_pause: Callable[[], None],
    on_resume: Callable[[], None],
    on_key: Optional[Callable[[int, int], None]] = None,
    env: Optional[dict] = None,
) -> Optional[ShellLink]:
    """Return a :class:`ShellLink` on Gh0st OS, or ``None`` anywhere else."""
    raw = (env if env is not None else os.environ).get("GH0ST_SHELL_FD", "").strip()
    if not raw.isdigit():
        return None
    try:
        sock = socket.socket(fileno=int(raw))
    except OSError as exc:
        log.info("GH0ST_SHELL_FD=%s is not usable: %s", raw, exc)
        return None
    sock.setblocking(False)
    link = ShellLink(sock, on_pause, on_resume, on_key)
    link.hello()
    log.info("shell link open on fd %s", raw)
    return link

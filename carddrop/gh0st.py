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
import socket
from typing import Callable, Optional

log = logging.getLogger("carddrop.gh0st")

#: The protocol version this client speaks.
PROTOCOL = "5"

#: One message may not exceed a packet; the shell sends nothing near this.
MAX_PACKET = 8192


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat[: limit - 1] + "…" if len(flat) > limit else flat


class ShellLink:
    """A live link to the shell.  Build it with :func:`connect`."""

    def __init__(
        self,
        sock: socket.socket,
        on_pause: Callable[[], None],
        on_resume: Callable[[], None],
    ) -> None:
        self._sock = sock
        self._on_pause = on_pause
        self._on_resume = on_resume
        self._closed = False
        #: Set once the shell has told us we are in the background.
        self.paused = False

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
        """Announce ourselves.  We read the keyboard device ourselves, so we
        do not ask the shell for ``keys``."""
        self.send("hello", PROTOCOL)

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
            log.info("shell: hello %s", " ".join(args))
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
    link = ShellLink(sock, on_pause, on_resume)
    link.hello()
    log.info("shell link open on fd %s", raw)
    return link

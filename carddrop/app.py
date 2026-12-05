"""Application shell: event loop, screen stack, toasts and activity log."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

from . import __version__, ui
from . import clipboard
from .config import Config, normalize_server
from .fb import Display, find_panel
from .gh0st import ShellLink, connect_shell, remove_notice, write_notice
from .input import InputReader, KeyDecoder, KeyEvent
from .pairdrop import PairDropClient, Transfer
from .screens import (
    ActivityScreen,
    HelpScreen,
    HomeScreen,
    IncomingRequestModal,
    Screen,
)
from .util import human_size, plain_label

log = logging.getLogger("carddrop")


@dataclass
class Activity:
    kind: str
    text: str
    detail: str = ""
    peer: str = ""
    path: Optional[Path] = None
    ts: float = 0.0
    read: bool = True

    def __post_init__(self) -> None:
        if not self.ts:
            self.ts = time.time()


class App:
    def __init__(
        self,
        config: Config,
        *,
        device: Optional[str] = None,
        simulate: bool = False,
        headless: bool = False,
        no_input: bool = False,
        input_path: Optional[str] = None,
    ) -> None:
        self.config = config
        self.headless = headless
        self.no_input = no_input
        self.input_path = input_path
        self.display: Optional[Display] = None
        if not headless:
            self.display = Display(device or find_panel(), simulate=simulate)

        self.client = PairDropClient(config, self.on_event)
        self.stack: list[Screen] = []
        self.screen: Screen = HomeScreen(self)
        self.modal: Optional[Screen] = None
        self.request_queue: list[Transfer] = []
        self.toasts: list[tuple[float, str, str]] = []
        self.activities: list[Activity] = []
        self.unread = 0
        self.pair_state: dict = {}
        self.room_state: dict = {}
        self.dirty = True
        self.stop_event = asyncio.Event()
        self.key_queue: asyncio.Queue[Optional[KeyEvent]] = asyncio.Queue()
        self.input: Optional[InputReader] = None
        self.shell: Optional[ShellLink] = None
        #: True while the Gh0st shell has us in the background.
        self.paused = False
        #: Whichever of the two key sources spoke first; the other is ignored.
        self.key_source: Optional[str] = None
        self._shell_keys = KeyDecoder()
        self._last_render = 0.0
        self._activity_transfers: set[int] = set()
        self._last_status = "offline"
        self._text_waiting = False
        self._demo = simulate
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ---------------------------------------------------------------- events

    def on_event(self, name: str, **data) -> None:
        if name == "dirty":
            self.dirty = True
            return
        if name == "toast":
            self.toast(str(data.get("text", "")), str(data.get("kind", "info")))
            return
        if name == "request":
            transfer = data.get("transfer")
            if transfer is not None:
                self.request_queue.append(transfer)
                self._sync_notice()
                self._show_next_request()
            return
        if name == "text":
            peer = data.get("peer")
            text = str(data.get("text", ""))
            name_ = getattr(peer, "display_name", "Device")
            looking = isinstance(self.screen, ActivityScreen) and not self.paused
            self.add_activity("text", text, peer=name_, read=looking)
            if not looking:
                self.unread += 1
            preview = plain_label(text).strip().replace("\n", " ")
            self.toast(f"{name_}: {preview[:46]}", "message")
            if self.paused:
                self._text_waiting = True
                self._sync_text_notice()
            self.dirty = True
            return
        if name == "text_sent":
            peer = data.get("peer")
            self.add_activity("sent", "Message sent", peer=getattr(peer, "display_name", ""))
            self.toast("Message sent", "success")
            return
        if name == "file_received":
            path = data.get("path")
            peer = data.get("peer")
            pname = getattr(peer, "display_name", "Device")
            self.add_activity("file", f"Received {Path(path).name}", peer=pname, path=Path(path))
            return
        if name == "transfer":
            transfer = data.get("transfer")
            if isinstance(transfer, Transfer) and transfer.direction == "receive":
                self._sync_notice()
            self.dirty = True
            if isinstance(transfer, Transfer) and not transfer.active:
                key = id(transfer)
                if key not in self._activity_transfers:
                    self._activity_transfers.add(key)
                    if transfer.status == "done" and transfer.direction == "send":
                        n = len(transfer.files)
                        self.add_activity(
                            "sent",
                            f"Sent {n} file{'s' if n != 1 else ''} to {transfer.peer_name}",
                            detail=f"{human_size(transfer.total)}",
                        )
                    elif transfer.status == "failed":
                        self.add_activity(
                            "error",
                            f"Transfer with {transfer.peer_name} failed",
                            detail=transfer.error,
                        )
                self.dirty = True
            return
        if name == "pair":
            self.pair_state = dict(data)
            if data.get("status") == "error":
                self.toast(str(data.get("message", "Pairing failed")), "error")
            self.dirty = True
            return
        if name == "room":
            self.room_state = dict(data)
            status = data.get("status")
            if status == "invalid":
                self.toast("Room not found", "error")
            elif status == "left":
                self.toast("Left public room", "info")
            self.dirty = True
            return
        if name == "status":
            status = str(data.get("status", ""))
            if status == "offline" and self._last_status == "online":
                self.add_activity("error", "Disconnected", str(data.get("message", "")))
                self.toast("Connection lost — reconnecting…", "error")
            elif status == "online" and self._last_status != "online":
                self.add_activity("info", "Connected to PairDrop", self.config.server)
            self._last_status = status
            self.dirty = True
            return
        if name == "peer_name":
            self.dirty = True
            return
        if name == "error":
            self.add_activity("error", str(data.get("message", "Error")))
            self.toast(str(data.get("message", "Error")), "error")
            return
        log.debug("event %s %s", name, data)

    # ---------------------------------------------------------------- helpers

    def add_activity(
        self,
        kind: str,
        text: str,
        detail: str = "",
        peer: str = "",
        path: Optional[Path] = None,
        read: bool = True,
    ) -> None:
        self.activities.append(
            Activity(kind=kind, text=plain_label(text), detail=detail, peer=peer, path=path, read=read)
        )
        if len(self.activities) > 250:
            del self.activities[: len(self.activities) - 250]
        self.dirty = True

    def mark_read(self) -> None:
        for item in self.activities:
            if item.kind == "text":
                item.read = True
        self.unread = 0
        remove_notice("text")
        self.dirty = True

    def toast(self, text: str, kind: str = "info", seconds: float = 3.5) -> None:
        text = plain_label(text).strip()
        if not text:
            return
        items = [t for t in self.toasts if t[0] > time.monotonic()]
        items.append((time.monotonic() + seconds, text, kind))
        self.toasts = items[-3:]
        self.dirty = True

    def copy_text(self, text: str) -> None:
        """Copy to the shared clipboard and say how it went.

        The call leaves the process, so it runs off the loop; a frozen panel
        would be a worse answer than a slow toast.
        """
        loop = self._loop

        async def run() -> None:
            ok, message = await asyncio.to_thread(clipboard.copy, text)
            self.toast(message, "success" if ok else "error")

        if loop is None:
            ok, message = clipboard.copy(text)
            self.toast(message, "success" if ok else "error")
            return
        loop.create_task(run())

    def paste_into(self, screen: Screen, insert) -> None:
        """Read the shared clipboard and hand the text to ``screen``.

        The read leaves the process like the write does, so it runs off the
        loop, and the screen is checked again on the way back in case it was
        left in the meantime.
        """

        def deliver(text: Optional[str], message: str) -> None:
            if text is None:
                self.toast(message, "info")
                return
            if screen is not self.screen and screen is not self.modal:
                return
            insert(text.replace("\r\n", "\n").replace("\r", "\n"))
            self.dirty = True

        loop = self._loop
        if loop is None:
            deliver(*clipboard.paste())
            return

        async def run() -> None:
            deliver(*await asyncio.to_thread(clipboard.paste))

        loop.create_task(run())

    def push(self, screen: Screen) -> None:
        self.stack.append(self.screen)
        self.screen = screen
        screen.on_enter()
        self.dirty = True

    def pop(self) -> None:
        if self.stack:
            self.screen.on_exit()
            self.screen = self.stack.pop()
            self.dirty = True
        else:
            self.quit()

    def set_screen(self, screen: Screen) -> None:
        self.screen.on_exit()
        self.stack.clear()
        self.screen = screen
        screen.on_enter()
        self.dirty = True

    def set_modal(self, modal: Optional[Screen]) -> None:
        self.modal = modal
        if modal:
            modal.on_enter()
        self.dirty = True

    def close_modal(self) -> None:
        if self.modal:
            self.modal.on_exit()
            self.modal = None
            self.dirty = True
            self._show_next_request()

    def _show_next_request(self) -> None:
        if self.modal is not None or self.paused:
            return
        while self.request_queue:
            transfer = self.request_queue.pop(0)
            if transfer.active and transfer.status == "waiting":
                self.set_modal(IncomingRequestModal(self, transfer))
                return

    def request_finished(self) -> None:
        self.dirty = True
        self._show_next_request()

    def _sync_notice(self) -> None:
        waiting = [t for t in self.request_queue if t.active and t.status == "waiting"]
        on_screen = getattr(self.modal, "transfer", None) if isinstance(self.modal, IncomingRequestModal) else None
        if on_screen is not None and on_screen.active and on_screen.status == "waiting":
            waiting.insert(0, on_screen)
        if not self.paused or not waiting:
            remove_notice("request")
            return
        first = waiting[0]
        count = len(first.files)
        title = f"{first.peer_name} wants to send {count} file{'s' if count != 1 else ''}"
        if len(waiting) > 1:
            title = f"{len(waiting)} devices want to send files"
        try:
            write_notice(
                "request",
                title,
                body="Open CardDrop to accept",
                count=len(waiting),
            )
        except OSError as exc:
            log.debug("cannot post notice: %s", exc)

    def _sync_text_notice(self) -> None:
        latest = next(
            (a for a in reversed(self.activities) if a.kind == "text" and not a.read),
            None,
        )
        if not self.paused or not self.unread or latest is None:
            remove_notice("text")
            return
        title = f"{latest.peer}: {latest.text}" if latest.peer else latest.text
        try:
            write_notice(
                "text",
                title or "New message",
                body="Open CardDrop to read",
                tone="info",
                count=self.unread,
            )
        except OSError as exc:
            log.debug("cannot post text notice: %s", exc)

    def show_transfers(self) -> None:
        from .screens import TransfersScreen

        if not isinstance(self.screen, TransfersScreen):
            self.push(TransfersScreen(self))

    def show_activity(self) -> None:
        if not isinstance(self.screen, ActivityScreen):
            self.push(ActivityScreen(self))

    def send_files(self, peer_id: str, paths: list[Path]) -> None:
        self.show_transfers()
        asyncio.create_task(self.client.send_files_to(peer_id, paths))

    def set_name(self, name: str) -> None:
        self.client.set_display_name(name)

    def set_server(self, server: str) -> None:
        self.config.server = normalize_server(server)
        self.config.save()
        asyncio.create_task(self.client.reconnect())
        self.toast("Connecting to " + self.config.server, "info")

    def set_download_dir(self, directory: str) -> None:
        previous = self.config.download_dir
        self.config.download_dir = directory.strip()
        try:
            self.config.downloads.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.config.download_dir = previous
            self.toast(f"Cannot create folder: {exc.strerror}", "error")
            return
        self.config.save()
        self.toast("Downloads folder updated", "success")

    def quit(self) -> None:
        self.stop_event.set()
        self.key_queue.put_nowait(None)

    def peers(self):
        peers = list(self.client.peers.values())
        peers.sort(key=lambda p: (not p.info.connected, not p.info.paired, p.info.display_name.lower()))
        return peers

    # -------------------------------------------------------------- keyboard

    def _key_from_thread(self, ev: KeyEvent) -> None:
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._accept_key, "keyboard", ev)

    def _key_from_shell(self, code: int, value: int) -> None:
        """A press the Gh0st shell forwarded, because it holds the keyboard."""
        ev = self._shell_keys.feed(code, value)
        if ev is not None:
            self._accept_key("shell", ev)

    def _accept_key(self, source: str, ev: KeyEvent) -> None:
        """Take keys from one source only.

        Both sources are opened, because which one works depends on whether
        the shell is holding the keyboard, and that is not something we can
        ask.  The first to deliver wins, so a device that answers both does
        not type everything twice.
        """
        if self.key_source is None:
            self.key_source = source
            log.info("keys are coming from the %s", source)
            if source == "shell":
                # The shell has the device and is handing us the presses, so
                # our own open on it will never read anything.  Let it go.
                self._stop_input()
        elif source != self.key_source:
            return
        self.key_queue.put_nowait(ev)

    #: The keys the Cardputer prints its arrows on, as the arrows themselves.
    NAV_LETTERS = {"f": "up", "z": "left", "x": "down", "c": "right"}

    def _as_navigation(self, ev: KeyEvent, target: Screen) -> KeyEvent:
        """Let F, Z, X and C move, the way the keycaps say they do.

        The board has no arrow keys.  The arrows are printed on F, Z, X and C
        and reached with Fn, so outside a text field those four letters mean
        what the caps promise without the chord.  It costs the four letters as
        shortcuts, which is why Send files sits on S and Settings on O.
        """
        if target.takes_text or ev.ctrl or ev.alt:
            return ev
        name = self.NAV_LETTERS.get((ev.char or "").lower())
        if name is None:
            return ev
        return replace(ev, name=name, char=None)

    def handle_key(self, ev: KeyEvent) -> None:
        if ev.ctrl and ev.name == "q":
            self.quit()
            return
        if ev.name == "f12":
            self._screenshot_now()
            return
        target = self.modal if self.modal is not None else self.screen
        target.on_key(self._as_navigation(ev, target))
        self.dirty = True

    def _screenshot_now(self) -> None:
        if self.display and self.display.last_image:
            path = Path.home() / f"carddrop-{int(time.time())}.png"
            self.display.screenshot(self.display.last_image, path)
            self.toast(f"Saved {path.name}", "success")

    # ----------------------------------------------------------------- render

    def render(self) -> Image.Image:
        if not self.display:
            return Image.new("RGB", (320, 170), ui.BG)
        img = Image.new("RGB", (self.display.width, self.display.height), ui.BG)
        draw = ImageDraw.Draw(img)
        self.screen.draw(img, draw)
        if self.modal:
            self.modal.draw(img, draw)
        self._draw_toasts(draw)
        self.display.show(img)
        self.dirty = False
        self._last_render = time.monotonic()
        return img

    def render_to(self, path: str | Path) -> None:
        if not self.display:
            return
        self.render()
        if self.display.last_image:
            self.display.screenshot(self.display.last_image, path)

    def _draw_toasts(self, draw: ImageDraw.ImageDraw) -> None:
        """Toasts replace the footer hint instead of covering content."""
        now = time.monotonic()
        live = [t for t in self.toasts if t[0] > now]
        self.toasts = live
        if not live:
            return
        _expiry, text, kind = live[-1]
        font = ui.FONTS.get(8)
        color = {
            "success": ui.GREEN,
            "error": ui.RED,
            "message": ui.ACCENT,
            "info": ui.TEXT,
        }.get(kind, ui.TEXT)
        draw.rectangle((0, 152, 320, 170), fill=(19, 26, 35))
        draw.line((0, 152, 320, 152), fill=color, width=1)
        ui.draw_text(draw, (8, 161), ui.fit(text, font, 304), font, color, anchor="lm")

    # ------------------------------------------------------------ shell link

    def _start_input(self) -> None:
        """Open the keyboard.  A reader is a thread, so resuming makes a new one."""
        if self.no_input or self.headless or self.input is not None:
            return
        if self.key_source == "shell":
            return
        self.input = InputReader(
            self._key_from_thread,
            path=self.input_path,
            on_error=self._on_input_error,
        )
        self.input.start()
        log.info("keyboard %s", self.input.path)

    def _on_input_error(self, message: str) -> None:
        """A keyboard that never opens is worth saying out loud and leaving up.

        If the shell is forwarding keys we are fine and the line would be a
        lie, so it waits long enough to find out.
        """
        log.warning("%s", message)

        def announce() -> None:
            if self.key_source is None:
                self.toast(f"{message} — nothing will respond", "error", seconds=600)

        loop = self._loop
        if loop is not None:
            loop.call_later(2.0, announce)

    def _stop_input(self) -> None:
        if self.input is not None:
            self.input.stop()
            self.input = None

    def _on_shell_pause(self) -> None:
        """We are going to the back: let go of the keyboard and stop drawing.

        The shell freezes our process group right after this, so anything we
        still hold would stay held.
        """
        self.paused = True
        self._stop_input()
        self._sync_notice()
        self._sync_text_notice()
        if self.unread:
            self._text_waiting = True

    def _on_shell_resume(self) -> None:
        self.paused = False
        self._start_input()
        self._sync_notice()
        self._sync_text_notice()
        modal = self.modal
        if isinstance(modal, IncomingRequestModal) and not (
            modal.transfer.active and modal.transfer.status == "waiting"
        ):
            # It expired or was answered while we were in the background.
            self.close_modal()
        else:
            self._show_next_request()
        if self._text_waiting:
            self._text_waiting = False
            if isinstance(self.screen, ActivityScreen):
                self.mark_read()
            else:
                self.show_activity()
        self.dirty = True
        self.key_queue.put_nowait(None)  # wake the loop out of its background wait

    # --------------------------------------------------------------- lifecycle

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        loop = self._loop
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.quit)
            except (NotImplementedError, RuntimeError):
                pass

        remove_notice("request")
        remove_notice("text")

        if not self.headless:
            self.render()
            log.info("panel %s", self.display.device if self.display else "none")

        # Say hello before opening the keyboard: until the shell knows we read
        # the device ourselves it keeps the device grabbed.
        if not self.headless:
            self.shell = connect_shell(
                self._on_shell_pause, self._on_shell_resume, self._key_from_shell
            )
            if self.shell is not None:
                loop.add_reader(self.shell.fileno(), self.shell.on_readable)
        self._start_input()

        await self.client.start()

        try:
            while not self.stop_event.is_set():
                if self.paused:
                    # Nothing draws or reads keys in the background, so wait for
                    # a resume or stop sentinel instead of polling.
                    ev = await self.key_queue.get()
                else:
                    try:
                        ev = await asyncio.wait_for(self.key_queue.get(), 0.12)
                    except asyncio.TimeoutError:
                        ev = None
                if ev is not None:
                    self.handle_key(ev)
                now = time.monotonic()
                ticking = (
                    self.client.status in ("connecting", "offline")
                    or self.client.active_transfers()
                    or any(t[0] > now for t in self.toasts)
                    or self.client.pair_code
                )
                if self.paused:
                    # The panel is the shell's; network work and notices go on.
                    continue
                if self.dirty or (ticking and now - self._last_render > 0.22):
                    if not self.headless:
                        self.render()
                    else:
                        self.dirty = False
        finally:
            remove_notice("request")
            remove_notice("text")
            self._stop_input()
            if self.shell is not None:
                try:
                    loop.remove_reader(self.shell.fileno())
                except (OSError, ValueError):
                    pass
                self.shell.close()
            await self.client.stop()
            if self.display:
                self.display.close()

    async def run_headless(self) -> None:
        self.headless = True
        await self.run()


def run_app(config: Config, **kwargs) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = App(config, **kwargs)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass

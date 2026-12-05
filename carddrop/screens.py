"""All CardDrop screens.  Keyboard-driven, designed for 320x170."""

from __future__ import annotations

import asyncio
import base64
import io
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from PIL import Image, ImageDraw

from . import __version__, qr, ui
from .input import KeyEvent
from .pairdrop import PeerConnection, Transfer
from .util import (
    basename,
    file_mime,
    human_size,
    human_speed,
    human_time,
    peer_initial,
    plain_label,
    short_time,
)

if TYPE_CHECKING:
    from .app import App

W, H = 320, 170
HEADER_H = 22
BODY_TOP = 26
BODY_BOTTOM = 150
FOOTER_Y = 152


# ---------------------------------------------------------------------------
# Shared chrome
# ---------------------------------------------------------------------------


class Screen:
    #: True where every key is content, so none may be read as navigation.
    takes_text = False

    def __init__(self, app: "App") -> None:
        self.app = app
        self.sel = 0
        self.scroll = 0

    def on_enter(self) -> None:
        pass

    def on_exit(self) -> None:
        pass

    def on_key(self, ev: KeyEvent) -> None:
        pass

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        pass


def status_label(app: "App") -> str:
    status = app.client.status
    if status == "online":
        return "online"
    if status == "connecting":
        return "connecting"
    return "offline"


def draw_header(
    app: "App",
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    title: str,
    subtitle: str = "",
    *,
    back: bool = False,
    right: str = "",
    show_status: bool = True,
    identity: bool = False,
) -> None:
    """The bar across the top: who or where you are, then status on the right.

    ``identity`` swaps the back chevron for this device's own avatar, which is
    what another device has to pick out of a list.
    """
    draw.rectangle((0, 0, W, HEADER_H), fill=ui.SURFACE)
    draw.line((0, HEADER_H, W, HEADER_H), fill=ui.BORDER, width=1)

    if identity:
        ui.peer_avatar(
            draw, 6, 4, 15, peer_initial(app.config.display_name), ui.ACCENT
        )
        tx = 25
    elif back:
        ui.chevron(draw, 11, 11, "left", size=4, color=ui.TEXT_DIM, width=2)
        tx = 18
    else:
        ui.logo(draw, 7, 6, 0.85)
        tx = 24

    # The right slot is either a live status chip or a caller-supplied note.
    right_w = 0.0
    if right:
        right_w = ui.measure(right, ui.FONTS.get(8)) + 6
        ui.draw_text(draw, (W - 6, 11), right, ui.FONTS.get(8), ui.TEXT_DIM, anchor="rm")
    elif show_status:
        label = status_label(app).capitalize()
        right_w = ui.status_chip_width(label) + 6
        ui.status_chip(draw, W - 6 - ui.status_chip_width(label), 5, app.client.status, label)

    avail = W - tx - right_w - 4
    ui.draw_text(draw, (tx, 1), ui.fit(title, ui.FONTS.get(10, True), avail), ui.FONTS.get(10, True))
    if subtitle:
        ui.draw_text(
            draw,
            (tx, 12),
            ui.fit(subtitle, ui.FONTS.get(8), avail),
            ui.FONTS.get(8),
            ui.TEXT_DIM,
        )


def draw_footer(draw: ImageDraw.ImageDraw, items, right=None) -> None:
    """The key bar.  ``items`` are (key, label) or (key, label, tone) tuples.

    Hints that do not fit are dropped rather than clipped, so put the ones that
    matter first and name what the key will actually do.
    """
    draw.rectangle((0, FOOTER_Y, W, H), fill=ui.BG)
    draw.line((0, FOOTER_Y, W, FOOTER_Y), fill=ui.BORDER, width=1)
    ui.key_bar(draw, 6, FOOTER_Y + 3, W - 12, items, right=right)


def panel(draw: ImageDraw.ImageDraw, box: tuple[float, float, float, float]) -> None:
    ui.rounded(draw, box, 8, fill=ui.SURFACE, outline=ui.BORDER, width=1)


def empty_state(
    draw: ImageDraw.ImageDraw,
    title: str,
    lines: list[str],
    *,
    color=ui.TEXT,
    y: float = 62,
    spinner_phase: Optional[float] = None,
) -> None:
    ui.draw_center(draw, W / 2, y, title, ui.FONTS.get(13, True), color)
    yy = y + 22
    for line in lines:
        ui.draw_center(draw, W / 2, yy, line, ui.FONTS.get(8), ui.TEXT_DIM)
        yy += 13
    if spinner_phase is not None:
        ui.spinner(draw, W / 2, yy + 8, 6, spinner_phase)


_QR_CACHE: dict[str, Optional[list]] = {}


def qr_matrix(text: str) -> Optional[list]:
    """Encode ``text`` once and keep it; the home screen blits it every frame."""
    if text not in _QR_CACHE:
        if len(_QR_CACHE) > 8:
            _QR_CACHE.clear()
        try:
            _QR_CACHE[text] = qr.encode(text)
        except Exception:  # a malformed server URL must never take the UI down
            _QR_CACHE[text] = None
    return _QR_CACHE[text]


def server_host(server: str) -> str:
    return server.replace("https://", "").replace("http://", "").rstrip("/")


def numbered_step(draw: ImageDraw.ImageDraw, x: float, y: float, n: int, text: str, width: float) -> None:
    ui.rounded(draw, (x, y, x + 11, y + 11), 3, fill=ui.SURFACE_3)
    ui.draw_text(draw, (x + 5.5, y + 5.5), str(n), ui.FONTS.get(7), ui.TEXT_CHIP, anchor="mm")
    lines = ui.wrap(text, ui.FONTS.get(9), width - 16)[:2]
    ty = y
    for line in lines:
        ui.draw_text(draw, (x + 16, ty), line, ui.FONTS.get(9), ui.TEXT)
        ty += 11


def move_selection(screen: Screen, count: int, visible: int, delta: int) -> None:
    if count <= 0:
        screen.sel = 0
        screen.scroll = 0
        return
    screen.sel = max(0, min(count - 1, screen.sel + delta))
    if screen.sel < screen.scroll:
        screen.scroll = screen.sel
    elif screen.sel >= screen.scroll + visible:
        screen.scroll = screen.sel - visible + 1


# ---------------------------------------------------------------------------
# Home / peer list
# ---------------------------------------------------------------------------


class HomeScreen(Screen):
    VISIBLE = 4
    ROW_H = 27

    def peers(self) -> list[PeerConnection]:
        return self.app.peers()

    def on_key(self, ev: KeyEvent) -> None:
        peers = self.peers()
        ch = (ev.char or "").lower()
        if ev.name in ("up", "down"):
            move_selection(self, len(peers), self.VISIBLE, -1 if ev.name == "up" else 1)
        elif ev.name == "pageup":
            move_selection(self, len(peers), self.VISIBLE, -self.VISIBLE)
        elif ev.name == "pagedown":
            move_selection(self, len(peers), self.VISIBLE, self.VISIBLE)
        elif ev.name in ("home",):
            self.sel = 0
            self.scroll = 0
        elif ev.name == "end" and peers:
            self.sel = len(peers) - 1
            move_selection(self, len(peers), self.VISIBLE, 0)
        elif ev.name in ("enter", "space") and peers:
            self.app.set_modal(PeerMenuScreen(self.app, peers[self.sel]))
        elif ch == "t":
            self._peer_action("text")
        elif ch == "s":
            self._peer_action("files")
        elif ch == "p":
            self.app.push(PairScreen(self.app))
        elif ch == "r":
            self.app.push(RoomsScreen(self.app))
        elif ch == "o":
            self.app.push(SettingsScreen(self.app))
        elif ch == "a":
            self.app.show_activity()
        elif ch == "v":
            self.app.show_transfers()
        elif ch == "m" or ev.name == "tab":
            self.app.set_modal(MenuScreen(self.app))
        elif ch in ("?", "/"):
            self.app.push(HelpScreen(self.app))
        elif ev.name == "f1":
            self.app.push(HelpScreen(self.app))
        elif ev.name in ("esc", "q"):
            self.app.quit()

    def _peer_action(self, kind: str) -> None:
        peers = self.peers()
        if not peers:
            self.app.toast("No devices yet", "error")
            return
        peer = peers[self.sel]
        if not peer.info.connected:
            self.app.toast(f"Still connecting to {peer.info.display_name}", "info")
            return
        if kind == "text":
            self.app.push(TextScreen(self.app, peer))
        else:
            self.app.push(FileBrowserScreen(self.app, peer))

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        peers = self.peers()
        host = server_host(self.app.config.server)
        if self.app.client.status == "online":
            subtitle = f"{host} · {len(peers)} nearby" if peers else host
        else:
            subtitle = self.app.client.status_message or status_label(self.app)
        draw_header(
            self.app,
            img,
            draw,
            self.app.config.display_name,
            subtitle,
            identity=True,
        )

        if self.sel >= len(peers):
            self.sel = max(0, len(peers) - 1)
        if self.sel < self.scroll:
            self.scroll = self.sel
        elif self.sel >= self.scroll + self.VISIBLE:
            self.scroll = self.sel - self.VISIBLE + 1

        if not peers:
            if self.app.client.status == "online":
                self._draw_welcome(draw)
                draw_footer(
                    draw,
                    [("M", "Menu", "primary"), ("P", "Pair with a code")],
                    right=("O", "Server"),
                )
            elif self.app.client.status == "connecting":
                empty_state(
                    draw,
                    "Connecting…",
                    [host, "Make sure this device is on Wi-Fi."],
                    y=62,
                    spinner_phase=time.monotonic(),
                )
                draw_footer(draw, [("O", "Change server")], right=("M", "Menu"))
            else:
                empty_state(
                    draw,
                    "Offline",
                    [
                        self.app.client.status_message or "Check Wi-Fi and the server.",
                        "Press S to change the PairDrop server.",
                    ],
                    y=60,
                    color=ui.RED,
                )
                draw_footer(draw, [("O", "Change server")], right=("M", "Menu"))
            return

        for row, peer in enumerate(peers[self.scroll : self.scroll + self.VISIBLE]):
            index = self.scroll + row
            y = BODY_TOP + row * self.ROW_H
            self._draw_peer(draw, peer, y, index == self.sel)
        if len(peers) > self.VISIBLE:
            below = len(peers) - (self.scroll + self.VISIBLE)
            above = self.scroll
            if below > 0:
                note = f"↓ {below} more"
            elif above > 0:
                note = f"↑ {above} above"
            else:
                note = ""
            ui.draw_text(
                draw,
                (W - 8, BODY_BOTTOM - 2),
                f"{note} · {self.sel + 1}/{len(peers)}" if note else f"{self.sel + 1}/{len(peers)}",
                ui.FONTS.get(7),
                ui.TEXT_FAINT,
                anchor="rb",
            )

        name = peers[self.sel].info.display_name if peers else ""
        draw_footer(
            draw,
            [
                ("↵", ui.fit(f"Send to {name}", ui.FONTS.get(8, True), 120), "primary"),
                ("T", "Message"),
            ],
            right=("M", "Menu"),
        )

    def _draw_welcome(self, draw: ImageDraw.ImageDraw) -> None:
        """Nothing nearby: show a code a phone can point at instead of a URL."""
        matrix = qr_matrix(self.app.config.server)
        text_right = W - 12
        if matrix:
            module = 3 if len(matrix) <= 29 else 2
            side = (len(matrix) + 4) * module
            qx = W - 8 - side
            ui.draw_qr(draw, qx, 30, matrix, module=module)
            ui.draw_text(
                draw,
                (qx + side / 2, 32 + side),
                ui.fit(server_host(self.app.config.server), ui.FONTS.get(7), side + 8),
                ui.FONTS.get(7),
                ui.TEXT_DIM,
                anchor="ma",
            )
            text_right = qx - 8

        width = text_right - 10
        ui.draw_text(draw, (10, 30), "Nobody here yet", ui.FONTS.get(12, True), ui.TEXT)
        y = 46
        for line in ui.wrap("No device on this network has PairDrop open.", ui.FONTS.get(8), width)[:2]:
            ui.draw_text(draw, (10, y), line, ui.FONTS.get(8), ui.TEXT_DIM)
            y += 10
        y += 6
        if matrix:
            numbered_step(draw, 10, y, 1, "Point a phone camera at the code", width)
            y += 24
        else:
            numbered_step(draw, 10, y, 1, f"Open {server_host(self.app.config.server)} on a phone", width)
            y += 24
        numbered_step(draw, 10, y, 2, f"You appear there as {self.app.config.display_name}", width)
        ui.horizontal_rule(draw, 10, BODY_BOTTOM - 16, width)
        ui.draw_text(
            draw,
            (10, BODY_BOTTOM - 12),
            ui.fit("On another network? Press P for a code.", ui.FONTS.get(8), W - 20),
            ui.FONTS.get(8),
            ui.TEXT_DIM,
        )

    def _draw_peer(self, draw: ImageDraw.ImageDraw, peer: PeerConnection, y: float, selected: bool) -> None:
        info = peer.info
        if selected:
            ui.rounded(draw, (4, y, W - 4, y + 25), 5, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
            draw.rectangle((4, y + 7, 6, y + 18), fill=ui.ACCENT)
        ui.peer_avatar(
            draw,
            9,
            y + 4,
            17,
            info.initial,
            ui.ACCENT if info.paired else ui.SURFACE_3,
        )

        dot_color = ui.GREEN if info.connected else (ui.AMBER if info.connecting else ui.RED)
        draw.ellipse((W - 14, y + 10, W - 9, y + 15), fill=dot_color)
        right = W - 19

        transfer = self.app.client.transfers.get(info.id)
        if transfer and transfer.active:
            ui.progress(draw, W - 85, y + 17, 66, 3, transfer.progress, ui.ACCENT)
            ui.draw_text(
                draw,
                (right, y + 5),
                f"{int(transfer.progress * 100)}%",
                ui.FONTS.get(8),
                ui.ACCENT,
                anchor="ra",
            )
            right = W - 88
        elif info.paired:
            width = ui.measure("paired", ui.FONTS.get(7)) + 8
            ui.tag(draw, right - width, y + 7, "paired")
            right -= width + 4

        ui.draw_text(
            draw,
            (31, y + 3),
            ui.fit(info.display_name, ui.FONTS.get(10, True), right - 33),
            ui.FONTS.get(10, True),
            ui.TEXT,
        )
        if not info.connected:
            sub, color = ("Connecting…", ui.AMBER) if info.connecting else ("Not reachable", ui.RED)
        else:
            sub, color = (info.device_name or "Nearby device"), ui.TEXT_DIM
        ui.draw_text(draw, (31, y + 14), ui.fit(sub, ui.FONTS.get(8), right - 33), ui.FONTS.get(8), color)


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------


class MenuScreen(Screen):
    """Every action in one place, each printing the shortcut that reaches it.

    The letter keys all still work from the home screen; this exists so nobody
    has to know them first.
    """

    COLS = 2
    TILE_H = 26
    TILE_GAP = 4
    TOP = 25

    def __init__(self, app: "App", peer: Optional[PeerConnection] = None) -> None:
        super().__init__(app)
        if peer is None:
            peers = app.peers()
            peer = peers[0] if peers else None
            if peers and isinstance(app.screen, HomeScreen):
                index = min(app.screen.sel, len(peers) - 1)
                peer = peers[index]
        self.peer = peer
        if peer is None:
            # Nothing to send to yet, so start on the action that gets you there.
            self.sel = 2

    def items(self):
        app = self.app
        running = sum(1 for t in app.client.all_transfers() if t.active)
        secrets = len(app.config.room_secrets)
        target = self.peer.info.display_name if self.peer else ""
        return [
            ("S", "Send files", f"to {target}" if target else "No device yet", self._files, bool(self.peer)),
            ("T", "Send a message", f"to {target}" if target else "No device yet", self._text, bool(self.peer)),
            ("P", "Pair a device", "6-digit code", self._pair, True),
            ("R", "Join a room", "5-letter code", self._room, True),
            (
                "V",
                "Transfers",
                f"{running} running" if running else "Nothing running",
                self._transfers,
                True,
            ),
            (
                "A",
                "Activity",
                f"{app.unread} new" if app.unread else "Sent and received",
                self._activity,
                True,
            ),
            ("O", "Settings", f"{secrets} paired" if secrets else "Name, server, files", self._settings, True),
            ("?", "Help & keys", "Every shortcut", self._help, True),
        ]

    # --------------------------------------------------------------- actions

    def _go(self, screen: Screen) -> None:
        self.app.close_modal()
        self.app.push(screen)

    def _files(self) -> None:
        if self.peer:
            self._go(FileBrowserScreen(self.app, self.peer))

    def _text(self) -> None:
        if self.peer:
            self._go(TextScreen(self.app, self.peer))

    def _pair(self) -> None:
        self._go(PairScreen(self.app))

    def _room(self) -> None:
        self._go(RoomsScreen(self.app))

    def _transfers(self) -> None:
        self.app.close_modal()
        self.app.show_transfers()

    def _activity(self) -> None:
        self.app.close_modal()
        self.app.show_activity()

    def _settings(self) -> None:
        self._go(SettingsScreen(self.app))

    def _help(self) -> None:
        self._go(HelpScreen(self.app))

    # ------------------------------------------------------------------ keys

    def _run(self, index: int) -> None:
        items = self.items()
        if not (0 <= index < len(items)):
            return
        key, label, _sub, action, enabled = items[index]
        if not enabled:
            self.app.toast("No device to send to yet", "info")
            return
        action()

    def on_key(self, ev: KeyEvent) -> None:
        items = self.items()
        ch = (ev.char or "").lower()
        if ev.name == "up":
            self.sel = max(0, self.sel - self.COLS)
        elif ev.name == "down":
            self.sel = min(len(items) - 1, self.sel + self.COLS)
        elif ev.name == "left":
            self.sel = max(0, self.sel - 1)
        elif ev.name == "right":
            self.sel = min(len(items) - 1, self.sel + 1)
        elif ev.name in ("enter", "space"):
            self._run(self.sel)
        elif ev.name in ("esc", "tab"):
            self.app.close_modal()
        else:
            for i, item in enumerate(items):
                if ch == item[0].lower() or (item[0] == "?" and ch in ("?", "/")):
                    self._run(i)
                    return

    # ------------------------------------------------------------------ draw

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        items = self.items()
        self.sel = max(0, min(self.sel, len(items) - 1))
        draw.rectangle((0, 0, W, H), fill=(5, 8, 12))

        ui.draw_text(draw, (10, 4), "Menu", ui.FONTS.get(11, True), ui.TEXT)
        if self.peer:
            label = ui.fit(self.peer.info.display_name, ui.FONTS.get(8), 130)
            width = ui.measure(label, ui.FONTS.get(8)) + 20
            ui.rounded(draw, (W - 10 - width, 4, W - 10, 16), 3, fill=ui.SURFACE_2)
            ui.peer_avatar(draw, W - 7 - width, 6, 8, self.peer.info.initial, ui.ACCENT)
            ui.draw_text(draw, (W - 10 - width + 16, 10), label, ui.FONTS.get(8), ui.TEXT_CHIP, anchor="lm")
        draw.line((0, 20, W, 20), fill=ui.SURFACE_2, width=1)

        tile_w = (W - 20 - self.TILE_GAP) / self.COLS
        for i, (key, label, sub, _action, enabled) in enumerate(items):
            col = i % self.COLS
            row = i // self.COLS
            x = 10 + col * (tile_w + self.TILE_GAP)
            y = self.TOP + row * (self.TILE_H + self.TILE_GAP)
            selected = i == self.sel
            ui.rounded(
                draw,
                (x, y, x + tile_w, y + self.TILE_H),
                5,
                fill=ui.SURFACE_2 if selected else ui.SURFACE,
                outline=ui.ACCENT_DARK if selected else None,
            )
            ui.key_chip(draw, x + 5, y + 7, key, tone="primary" if selected else "normal")
            tx = x + 25
            ui.draw_text(
                draw,
                (tx, y + 4),
                ui.fit(label, ui.FONTS.get(9, True), tile_w - 30),
                ui.FONTS.get(9, True),
                ui.TEXT if enabled else ui.TEXT_FAINT,
            )
            ui.draw_text(
                draw,
                (tx, y + 15),
                ui.fit(sub, ui.FONTS.get(7), tile_w - 30),
                ui.FONTS.get(7),
                ui.TEXT_DIM if enabled else ui.TEXT_FAINT,
            )

        draw_footer(
            draw,
            [("↵", ui.fit(items[self.sel][1], ui.FONTS.get(8, True), 120), "primary")],
            right=("Esc", "Back"),
        )


# ---------------------------------------------------------------------------
# Peer action sheet
# ---------------------------------------------------------------------------


class PeerMenuScreen(Screen):
    def __init__(self, app: "App", peer: PeerConnection) -> None:
        super().__init__(app)
        self.peer = peer

    def actions(self):
        """Most-used first; the destructive ones sit at the bottom."""
        rows = [
            ("S", "Send files", self._files, ui.TEXT),
            ("T", "Send a message", self._text, ui.TEXT),
        ]
        if self.peer.info.paired:
            rows.append(("U", "Forget this pairing", self._forget, ui.AMBER))
        rows.append(("D", "Disconnect for now", self._disconnect, ui.TEXT_DIM))
        return rows

    def on_key(self, ev: KeyEvent) -> None:
        rows = self.actions()
        ch = (ev.char or "").lower()
        if ev.name in ("up", "down"):
            move_selection(self, len(rows), len(rows), -1 if ev.name == "up" else 1)
        elif ev.name in ("enter", "space"):
            rows[self.sel][2]()
        elif ev.name == "esc":
            self.app.close_modal()
        else:
            for key, _label, action, _color in rows:
                if ch == key.lower():
                    action()
                    return

    def _forget(self) -> None:
        name = self.peer.info.display_name
        self.app.close_modal()
        self.app.set_modal(
            ConfirmModal(
                self.app,
                "Forget this pairing?",
                f"{name} will need a new code to pair again. Other pairings are kept.",
                lambda: self._do_forget(name),
            )
        )

    def _do_forget(self, name: str) -> None:
        self.app.close_modal()
        if self.app.client.forget_peer(self.peer.info.id):
            self.app.toast(f"Forgot {name}", "info")
        else:
            self.app.toast("That device was not paired", "info")

    def _text(self) -> None:
        if not self.peer.info.connected:
            self.app.toast("Still connecting…", "info")
            return
        self.app.close_modal()
        self.app.push(TextScreen(self.app, self.peer))

    def _files(self) -> None:
        if not self.peer.info.connected:
            self.app.toast("Still connecting…", "info")
            return
        self.app.close_modal()
        self.app.push(FileBrowserScreen(self.app, self.peer))

    def _disconnect(self) -> None:
        self.app.client.disconnect_peer(self.peer.info.id)
        self.app.close_modal()
        self.app.toast("Disconnected", "info")

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        rows = self.actions()
        self.sel = max(0, min(self.sel, len(rows) - 1))
        info = self.peer.info

        draw.rectangle((0, 0, W, H), fill=(5, 8, 12))
        draw_header(
            self.app,
            img,
            draw,
            self.app.config.display_name,
            server_host(self.app.config.server),
            identity=True,
        )
        ui.rounded(draw, (0, 30, W, H + 10), 8, fill=ui.SURFACE)
        draw.line((0, 30, W, 30), fill=ui.BORDER, width=1)

        ui.peer_avatar(draw, 11, 36, 20, info.initial, ui.ACCENT if info.paired else ui.SURFACE_3)
        right = W - 10
        if info.paired:
            label = "Paired · encrypted"
            width = ui.measure(label, ui.FONTS.get(7)) + 8
            ui.tag(draw, right - width, 40, label)
            right -= width + 6
        ui.draw_text(
            draw,
            (37, 35),
            ui.fit(info.display_name, ui.FONTS.get(11, True), right - 39),
            ui.FONTS.get(11, True),
        )
        detail = info.device_name or "PairDrop device"
        detail += " · on this network" if info.connected else " · connecting…"
        ui.draw_text(draw, (37, 47), ui.fit(detail, ui.FONTS.get(8), right - 39), ui.FONTS.get(8), ui.TEXT_DIM)
        ui.horizontal_rule(draw, 10, 61, W - 20, ui.SURFACE_3)

        for i, (key, label, _action, color) in enumerate(rows):
            y = 65 + i * 20
            selected = i == self.sel
            if selected:
                ui.rounded(draw, (10, y, W - 10, y + 19), 5, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
            enabled = info.connected or key in ("U", "D")
            ui.draw_text(
                draw,
                (18, y + 5),
                label,
                ui.FONTS.get(9, selected),
                color if enabled else ui.TEXT_FAINT,
            )
            width = ui.hint_width(key)
            ui.key_chip(draw, W - 14 - width, y + 4, key, tone="primary" if selected else "normal")

        draw_footer(
            draw,
            [("↵", ui.fit(rows[self.sel][1], ui.FONTS.get(8, True), 130), "primary")],
            right=("Esc", "Back"),
        )


# ---------------------------------------------------------------------------
# Text message
# ---------------------------------------------------------------------------


class TextScreen(Screen):
    takes_text = True
    def __init__(self, app: "App", peer: PeerConnection) -> None:
        super().__init__(app)
        self.peer = peer
        self.text = ""
        self.cursor = 0
        self.scroll = 0

    def on_key(self, ev: KeyEvent) -> None:
        if ev.ctrl and (ev.char or "").lower() == "v":
            self.app.paste_into(self, self._insert)
        elif ev.name == "esc":
            self.app.pop()
        elif ev.name == "enter":
            if ev.shift:
                self._insert("\n")
            else:
                self._send()
        elif ev.name == "backspace":
            if self.cursor > 0:
                self.text = self.text[: self.cursor - 1] + self.text[self.cursor :]
                self.cursor -= 1
        elif ev.name == "delete":
            if self.cursor < len(self.text):
                self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]
        elif ev.name == "left":
            self.cursor = max(0, self.cursor - 1)
        elif ev.name == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
        elif ev.name == "home":
            self.cursor = 0
        elif ev.name == "end":
            self.cursor = len(self.text)
        elif ev.name == "up":
            self._move_line(-1)
        elif ev.name == "down":
            self._move_line(1)
        elif ev.char and not ev.ctrl:
            self._insert(ev.char)

    def _insert(self, text: str) -> None:
        if len(self.text) + len(text) > 2000:
            return
        self.text = self.text[: self.cursor] + text + self.text[self.cursor :]
        self.cursor += len(text)

    def _move_line(self, delta: int) -> None:
        # Simple line-aware movement using the wrapped layout.
        lines = self._layout()
        row, col = self._cursor_pos(lines)
        row = max(0, min(len(lines) - 1, row + delta))
        start = sum(len(line) + 1 for line in lines[:row])
        self.cursor = min(len(self.text), start + min(col, len(lines[row])))

    def _layout(self) -> list[str]:
        return ui.wrap(self.text, ui.FONTS.get(10), W - 24) or [""]

    def _cursor_pos(self, lines: list[str]) -> tuple[int, int]:
        remaining = self.cursor
        for i, line in enumerate(lines):
            if remaining <= len(line):
                return i, remaining
            remaining -= len(line) + 1
        return len(lines) - 1, len(lines[-1]) if lines else 0

    def _send(self) -> None:
        text = self.text.strip()
        if not text:
            self.app.toast("Type a message first", "info")
            return
        if self.app.client.send_text_to(self.peer.info.id, self.text):
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(
            self.app,
            img,
            draw,
            "Send message",
            self.peer.info.display_name,
            back=True,
            right=f"{len(self.text)} chars",
        )
        ui.rounded(draw, (7, BODY_TOP, W - 7, 146), 6, fill=ui.SURFACE, outline=ui.BORDER)
        font = ui.FONTS.get(10)
        lines = self._layout()
        row, col = self._cursor_pos(lines)
        visible = 8
        if row < self.scroll:
            self.scroll = row
        elif row >= self.scroll + visible:
            self.scroll = row - visible + 1
        y = BODY_TOP + 5
        for i in range(self.scroll, min(len(lines), self.scroll + visible)):
            line = lines[i]
            if not self.text and i == 0:
                ui.draw_text(draw, (13, y), "Type a message…", font, ui.TEXT_FAINT)
            else:
                ui.draw_text(draw, (13, y), line, font, ui.TEXT)
            if i == row:
                prefix = line[:col]
                cx = 13 + ui.measure(prefix, font)
                draw.rectangle((cx, y - 1, cx + 1, y + 11), fill=ui.ACCENT)
            y += 13
        draw_footer(
            draw,
            [("↵", "Send", "primary"), ("^V", "Paste"), ("⇧↵", "New line")],
            right=("Esc", "Cancel"),
        )


# ---------------------------------------------------------------------------
# File browser
# ---------------------------------------------------------------------------


class FileBrowserScreen(Screen):
    VISIBLE = 6
    ROW_H = 17
    BAR_Y = 135

    def __init__(self, app: "App", peer: PeerConnection, path: Optional[Path] = None) -> None:
        super().__init__(app)
        self.peer = peer
        self.path = path or Path.home()
        self.selected: set[Path] = set()
        self.entries: list[tuple[Path, bool, int]] = []
        self.show_hidden = False
        self.error = ""
        self.refresh()

    def refresh(self) -> None:
        self.entries = []
        self.error = ""
        self.sel = min(self.sel, 0)
        self.scroll = 0
        try:
            items = list(self.path.iterdir())
        except OSError as exc:
            self.error = str(exc)
            items = []
        dirs = []
        files = []
        for item in items:
            if not self.show_hidden and item.name.startswith("."):
                continue
            try:
                is_dir = item.is_dir()
                size = 0 if is_dir else item.stat().st_size
            except OSError:
                continue
            (dirs if is_dir else files).append((item, is_dir, size))
        dirs.sort(key=lambda x: x[0].name.lower())
        files.sort(key=lambda x: x[0].name.lower())
        self.entries = dirs + files
        self.selected = {p for p in self.selected if p.exists()}
        self.sel = max(0, min(self.sel, len(self.entries) - 1))

    def _current(self) -> Optional[tuple[Path, bool, int]]:
        if 0 <= self.sel < len(self.entries):
            return self.entries[self.sel]
        return None

    def _selection_paths(self) -> list[Path]:
        if self.selected:
            return sorted(self.selected)
        entry = self._current()
        if entry and not entry[1]:
            return [entry[0]]
        return []

    def on_key(self, ev: KeyEvent) -> None:
        ch = (ev.char or "").lower()
        if ev.name in ("up", "down"):
            move_selection(self, len(self.entries), self.VISIBLE, -1 if ev.name == "up" else 1)
        elif ev.name in ("pageup", "pagedown"):
            move_selection(
                self,
                len(self.entries),
                self.VISIBLE,
                -self.VISIBLE if ev.name == "pageup" else self.VISIBLE,
            )
        elif ev.name == "home":
            self.sel = 0
            self.scroll = 0
        elif ev.name == "end" and self.entries:
            self.sel = len(self.entries) - 1
            move_selection(self, len(self.entries), self.VISIBLE, 0)
        elif ev.name == "enter":
            entry = self._current()
            if not entry:
                return
            path, is_dir, _ = entry
            if is_dir:
                self.path = path
                self.selected.clear()
                self.sel = 0
                self.refresh()
            else:
                self._toggle(path)
        elif ev.name == "space":
            entry = self._current()
            if entry and not entry[1]:
                self._toggle(entry[0])
        elif ch == "s":
            paths = self._selection_paths()
            if not paths:
                self.app.toast("Select a file first", "info")
                return
            self.app.pop()
            self.app.send_files(self.peer.info.id, paths)
        elif ch == "h":
            self.path = Path.home()
            self.selected.clear()
            self.refresh()
        elif ch == "d":
            target = Path.home() / "Downloads"
            self.path = target if target.exists() else Path.home()
            self.selected.clear()
            self.refresh()
        elif ch == "u":
            if self.path.parent != self.path:
                self.path = self.path.parent
                self.selected.clear()
                self.sel = 0
                self.refresh()
        elif ch == ".":
            self.show_hidden = not self.show_hidden
            self.refresh()
        elif ev.name == "esc":
            if self.selected:
                self.selected.clear()
            else:
                self.app.pop()

    def _toggle(self, path: Path) -> None:
        if path in self.selected:
            self.selected.remove(path)
        else:
            self.selected.add(path)

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        total = 0
        for path in self.selected:
            try:
                total += path.stat().st_size
            except OSError:
                pass
        draw_header(
            self.app,
            img,
            draw,
            f"Send to {self.peer.info.display_name}",
            str(self.path).replace(str(Path.home()), "~"),
            back=True,
            right=f"{self.sel + 1}/{len(self.entries)}" if self.entries else "",
        )

        if self.error:
            empty_state(draw, "Cannot open folder", [self.error[:48]], y=62, color=ui.RED)
        elif not self.entries:
            empty_state(draw, "Nothing in here", ["Press U to go up a folder."], y=64)
        else:
            if self.sel < self.scroll:
                self.scroll = self.sel
            elif self.sel >= self.scroll + self.VISIBLE:
                self.scroll = self.sel - self.VISIBLE + 1
            for row, (path, is_dir, size) in enumerate(
                self.entries[self.scroll : self.scroll + self.VISIBLE]
            ):
                index = self.scroll + row
                y = BODY_TOP + row * self.ROW_H
                self._draw_entry(draw, path, is_dir, size, y, index == self.sel)

        self._draw_selection_bar(draw, total)

        entry = self._current()
        if self.selected:
            count = len(self.selected)
            primary = ("S", f"Send {count} file{'s' if count != 1 else ''}", "primary")
        elif entry and not entry[1]:
            primary = ("S", "Send this file", "primary")
        else:
            primary = ("↵", "Open folder", "primary")
        draw_footer(
            draw,
            [("Space", "pick"), ("U", "up")],
            right=primary,
        )

    def _draw_entry(
        self,
        draw: ImageDraw.ImageDraw,
        path: Path,
        is_dir: bool,
        size: int,
        y: float,
        selected: bool,
    ) -> None:
        if selected:
            ui.rounded(draw, (4, y, W - 4, y + 16), 4, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
        if not is_dir:
            ui.checkbox(draw, 9, y + 4, path in self.selected)
        if is_dir:
            ui.folder_icon(draw, 23, y + 3, ui.AMBER)
        else:
            ui.file_icon(draw, 23, y + 3, ui.ACCENT if path in self.selected else ui.TEXT_DIM)
        right = W - 10
        if is_dir:
            ui.chevron(draw, W - 12, y + 8, "right", 3, ui.TEXT_FAINT, 1)
            right = W - 18
        else:
            text = human_size(size)
            ui.draw_text(draw, (right, y + 3), text, ui.FONTS.get(8), ui.TEXT_DIM, anchor="ra")
            right -= ui.measure(text, ui.FONTS.get(8)) + 6
        ui.draw_text(
            draw,
            (38, y + 3),
            ui.fit(path.name, ui.FONTS.get(9), right - 40),
            ui.FONTS.get(9, selected or path in self.selected),
            ui.TEXT,
        )

    def _draw_selection_bar(self, draw: ImageDraw.ImageDraw, total: int) -> None:
        """What will be sent, and where, in words rather than a bare count."""
        y = self.BAR_Y
        count = len(self.selected)
        draw.rectangle((0, y, W, FOOTER_Y), fill=ui.ACCENT_TINT if count else ui.SURFACE)
        draw.line((0, y, W, y), fill=ui.ACCENT_DARK if count else ui.BORDER, width=1)
        if not count:
            ui.draw_text(
                draw,
                (8, y + 9),
                "Nothing picked yet · Space picks a file",
                ui.FONTS.get(8),
                ui.TEXT_DIM,
                anchor="lm",
            )
            return
        badge = str(count)
        badge_w = max(12, ui.measure(badge, ui.FONTS.get(7, True)) + 8)
        ui.rounded(draw, (8, y + 4, 8 + badge_w, y + 14), 3, fill=ui.ACCENT)
        ui.draw_text(draw, (8 + badge_w / 2, y + 9), badge, ui.FONTS.get(7), ui.ACCENT_INK, anchor="mm")
        x = 8 + badge_w + 5
        label = f"file{'s' if count != 1 else ''} picked"
        ui.draw_text(draw, (x, y + 9), label, ui.FONTS.get(8, True), ui.TEXT, anchor="lm")
        x += ui.measure(label, ui.FONTS.get(8, True)) + 8
        ui.draw_text(draw, (x, y + 9), human_size(total), ui.FONTS.get(8), ui.TEXT_DIM, anchor="lm")
        ui.draw_text(
            draw,
            (W - 8, y + 9),
            ui.fit(f"→ {self.peer.info.display_name}", ui.FONTS.get(8), 140),
            ui.FONTS.get(8),
            ui.TEXT_DIM,
            anchor="rm",
        )


# ---------------------------------------------------------------------------
# Incoming request
# ---------------------------------------------------------------------------


class IncomingRequestModal(Screen):
    def __init__(self, app: "App", transfer: Transfer) -> None:
        super().__init__(app)
        self.transfer = transfer
        self.thumb = self._thumbnail(transfer.thumbnail_data_url) if app.config.show_thumbnails else None

    @staticmethod
    def _thumbnail(data_url: str) -> Optional[Image.Image]:
        if not data_url.startswith("data:image/") or len(data_url) > 300_000:
            return None
        try:
            raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > 40_000_000:  # inbound data is untrusted
                    return None
                image.thumbnail((52, 52))
                return image.convert("RGB")
        except Exception:
            return None

    def _answer(self, accepted: bool) -> None:
        self.app.client.respond_to_request(self.transfer.peer_id, accepted)
        self.app.close_modal()
        if accepted:
            self.app.show_transfers()
        self.app.request_finished()

    def on_key(self, ev: KeyEvent) -> None:
        ch = (ev.char or "").lower()
        if ev.name == "enter" or ch == "y":
            self._answer(True)
        elif ev.name == "esc" or ch == "n":
            self._answer(False)

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        transfer = self.transfer
        peer = self.app.client.peer(transfer.peer_id)
        info = peer.info if peer else None
        count = len(transfer.files)

        draw.rectangle((0, 0, W, H), fill=(5, 8, 12))
        ui.rounded(draw, (7, 7, W - 7, H - 7), 8, fill=ui.SURFACE, outline=ui.ACCENT_DARK)

        ui.peer_avatar(
            draw,
            14,
            13,
            20,
            peer_initial(transfer.peer_name),
            ui.ACCENT if (info and info.paired) else ui.SURFACE_3,
        )
        size_text = human_size(transfer.total)
        ui.draw_text(draw, (W - 14, 13), size_text, ui.FONTS.get(10, True), ui.TEXT, anchor="ra")
        title_w = W - 54 - ui.measure(size_text, ui.FONTS.get(10, True)) - 8
        ui.draw_text(
            draw,
            (40, 12),
            ui.fit(f"{transfer.peer_name} is sending {count} file{'s' if count != 1 else ''}", ui.FONTS.get(11, True), title_w),
            ui.FONTS.get(11, True),
            ui.TEXT,
        )
        bits = []
        if info and info.device_name:
            bits.append(info.device_name)
        bits.append("paired" if (info and info.paired) else "not paired")
        bits.append("direct, encrypted")
        ui.draw_text(
            draw,
            (40, 25),
            ui.fit(" · ".join(bits), ui.FONTS.get(8), W - 54),
            ui.FONTS.get(8),
            ui.TEXT_DIM,
        )

        shown = transfer.files[:3] if count <= 3 else transfer.files[:2]
        panel_h = 6 + 13 * (len(shown) + (0 if count <= 3 else 1))
        if self.thumb:
            panel_h = max(panel_h, 58)
        ui.rounded(draw, (14, 40, W - 14, 40 + panel_h), 5, fill=(15, 21, 28))
        if self.thumb:
            left = 80
            img.paste(
                self.thumb,
                (20 + (52 - self.thumb.width) // 2, 44 + (52 - self.thumb.height) // 2),
            )
            draw.rectangle((19, 43, 72, 96), outline=ui.ACCENT_DARK)
        else:
            left = 34
        y = 43
        for meta in shown:
            if not self.thumb:
                ui.file_icon(draw, 20, y + 1, ui.TEXT_DIM)
            text = human_size(meta.size)
            ui.draw_text(draw, (W - 20, y), text, ui.FONTS.get(7), ui.TEXT_DIM, anchor="ra")
            ui.draw_text(
                draw,
                (left, y),
                ui.fit(meta.name, ui.FONTS.get(8), W - 20 - left - ui.measure(text, ui.FONTS.get(7)) - 6),
                ui.FONTS.get(8),
                ui.TEXT,
            )
            y += 13
        if count > 3:
            ui.draw_text(draw, (left, y), f"and {count - 2} more", ui.FONTS.get(8), ui.TEXT_DIM)

        dest_y = 40 + panel_h + 6
        folder = self.app.config.downloads
        ui.folder_icon(draw, 15, dest_y + 2, ui.TEXT_FAINT)
        free = ""
        try:
            probe = folder if folder.exists() else folder.parent
            free = f"{human_size(shutil.disk_usage(probe).free)} free"
        except OSError:
            free = ""
        right = W - 14
        if free:
            ui.draw_text(draw, (right, dest_y), free, ui.FONTS.get(8), ui.TEXT_FAINT, anchor="ra")
            right -= ui.measure(free, ui.FONTS.get(8)) + 8
        ui.draw_text(
            draw,
            (31, dest_y),
            ui.fit(str(folder).replace(str(Path.home()), "~"), ui.FONTS.get(8), right - 33),
            ui.FONTS.get(8),
            ui.TEXT_CHIP,
        )

        self._draw_button(draw, 14, 118, 160, 22, "Accept", "↵", ui.GREEN, ui.GREEN_INK, ui.GREEN)
        self._draw_button(draw, 182, 118, 124, 22, "Decline", "Esc", ui.SURFACE_3, ui.RED_SOFT, ui.RED_SOFT)
        ui.draw_text(
            draw,
            (W / 2, 147),
            "Nothing is written to disk until you accept.",
            ui.FONTS.get(7),
            ui.TEXT_FAINT,
            anchor="mm",
        )

    @staticmethod
    def _draw_button(
        draw: ImageDraw.ImageDraw,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        key: str,
        bg,
        fg,
        cap_fg,
    ) -> None:
        """A button with its key printed on it, so the keyboard maps to the screen."""
        ui.rounded(draw, (x, y, x + w, y + h), 5, fill=bg)
        font = ui.FONTS.get(10, True)
        cap_font = ui.FONTS.get(8, True)
        cap_w = ui.measure(key, cap_font) + 8
        group = ui.measure(label, font) + 7 + cap_w
        start = x + (w - group) / 2
        ui.draw_text(draw, (start, y + h / 2), label, font, fg, anchor="lm")
        cap_x = start + ui.measure(label, font) + 7
        # The cap is a hole punched in the button, so the key reads at any size.
        ui.rounded(draw, (cap_x, y + 4, cap_x + cap_w, y + h - 4), 3, fill=(8, 11, 15))
        ui.draw_text(draw, (cap_x + cap_w / 2, y + h / 2), key, cap_font, cap_fg, anchor="mm")


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


STATUS_LABEL = {
    "requesting": "Waiting for accept",
    "waiting": "Needs your accept",
    "sending": "Sending",
    "receiving": "Receiving",
    "done": "Done",
    "declined": "Declined",
    "failed": "Failed",
    "cancelled": "Stopped",
}

STATUS_COLOR = {
    "sending": ui.ACCENT,
    "receiving": ui.GREEN,
    "done": ui.GREEN,
    "failed": ui.RED,
    "declined": ui.RED,
    "cancelled": ui.TEXT_DIM,
    "waiting": ui.AMBER,
    "requesting": ui.AMBER,
}


class TransfersScreen(Screen):
    VISIBLE = 4
    ROW_H = 16
    LIST_TOP = 84

    def _rows(self) -> list[Transfer]:
        rows = list(self.app.client.all_transfers())
        rows.sort(key=lambda t: (not t.active, -(t.finished_at or t.started_at)))
        return rows

    def on_key(self, ev: KeyEvent) -> None:
        rows = self._rows()
        ch = (ev.char or "").lower()
        if ev.name in ("up", "down"):
            move_selection(self, len(rows), self.VISIBLE, -1 if ev.name == "up" else 1)
        elif ev.name == "enter" and rows:
            transfer = rows[self.sel]
            if transfer.status == "waiting":
                self.app.set_modal(IncomingRequestModal(self.app, transfer))
            elif transfer.status == "done":
                if transfer.received_paths:
                    self.app.toast(f"Saved {transfer.received_paths[-1].name}", "success")
                else:
                    self.app.toast("Transfer complete", "success")
            elif transfer.error:
                self.app.toast(transfer.error, "error")
        elif ch == "k" and rows:
            transfer = rows[self.sel]
            if transfer.active:
                peer = self.app.client.peer(transfer.peer_id)
                if peer:
                    self.app.set_modal(
                        ConfirmModal(
                            self.app,
                            "Stop transfer?",
                            f"Stop the transfer with {transfer.peer_name}?",
                            lambda: self._stop(peer),
                        )
                    )
        elif ev.name == "esc":
            self.app.pop()

    def _stop(self, peer: PeerConnection) -> None:
        self.app.close_modal()
        self.app.client.disconnect_peer(peer.info.id)
        self.app.toast("Transfer stopped", "info")

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        rows = self._rows()
        active = sum(1 for t in rows if t.active)
        draw_header(
            self.app,
            img,
            draw,
            "Transfers",
            f"{active} running" if active else "Nothing running",
            back=True,
            right=f"{self.sel + 1}/{len(rows)}" if rows else "",
        )
        if not rows:
            empty_state(
                draw,
                "No transfers yet",
                ["Pick a device on the home screen", "and press F to send files."],
                y=62,
            )
            draw_footer(draw, [], right=("Esc", "Back"))
            return

        self.sel = max(0, min(self.sel, len(rows) - 1))
        current = rows[self.sel]
        self._draw_hero(draw, current)

        # The list keeps the selected row in view below the detail card.
        if self.sel < self.scroll:
            self.scroll = self.sel
        elif self.sel >= self.scroll + self.VISIBLE:
            self.scroll = self.sel - self.VISIBLE + 1
        for row, transfer in enumerate(rows[self.scroll : self.scroll + self.VISIBLE]):
            y = self.LIST_TOP + row * self.ROW_H
            self._draw_row(draw, transfer, y, self.scroll + row == self.sel)

        items = []
        if current.active and current.status != "waiting":
            items.append(("K", ui.fit(f"Stop {current.peer_name}", ui.FONTS.get(8, True), 120), "danger"))
        elif current.status == "waiting":
            items.append(("↵", "Answer request", "primary"))
        else:
            items.append(("↵", "Details", "primary"))
        draw_footer(draw, items, right=("Esc", "Back"))

    def _draw_hero(self, draw: ImageDraw.ImageDraw, t: Transfer) -> None:
        """The selected transfer at full size: what, to whom, how far, how long."""
        color = STATUS_COLOR.get(t.status, ui.TEXT_DIM)
        ui.rounded(draw, (8, BODY_TOP, W - 8, 80), 7, fill=ui.SURFACE, outline=ui.ACCENT_DARK)

        ui.chevron(draw, 17, 36, "up" if t.direction == "send" else "down", 4, color, 2)
        pct = f"{int(t.progress * 100)}%" if t.active and t.total else ""
        right = W - 14
        if pct:
            ui.draw_text(draw, (right, 29), pct, ui.FONTS.get(13, True), color, anchor="ra")
            right -= ui.measure(pct, ui.FONTS.get(13, True)) + 8

        name = t.current_name or (t.files[0].name if len(t.files) == 1 else f"{len(t.files)} files")
        ui.draw_text(
            draw,
            (28, 30),
            ui.fit(name, ui.FONTS.get(10, True), right - 30),
            ui.FONTS.get(10, True),
            ui.TEXT,
        )
        verb = "Sending to" if t.direction == "send" else "Receiving from"
        if not t.active:
            verb = "Sent to" if t.direction == "send" else "Received from"
        ui.draw_text(
            draw,
            (28, 42),
            ui.fit(f"{verb} {t.peer_name}", ui.FONTS.get(8), right - 30),
            ui.FONTS.get(8),
            ui.TEXT_DIM,
        )

        ui.progress(draw, 14, 56, W - 28, 5, 1.0 if t.status == "done" else t.progress, color)

        if t.error and t.status != "done":
            ui.draw_text(draw, (14, 65), ui.fit(t.error, ui.FONTS.get(8), W - 28), ui.FONTS.get(8), ui.RED)
            return
        if t.status in ("sending", "receiving"):
            ui.draw_text(
                draw,
                (14, 65),
                f"{human_size(t.done)} of {human_size(t.total)}",
                ui.FONTS.get(8),
                ui.TEXT_CHIP,
            )
            ui.draw_text(draw, (138, 65), human_speed(t.speed()), ui.FONTS.get(8), ui.TEXT_CHIP)
            eta = t.eta()
            if eta:
                ui.draw_text(
                    draw,
                    (W - 14, 65),
                    f"about {human_time(eta)} left",
                    ui.FONTS.get(8),
                    ui.TEXT_DIM,
                    anchor="ra",
                )
        else:
            ui.draw_text(draw, (14, 65), STATUS_LABEL.get(t.status, t.status), ui.FONTS.get(8), color)
            ui.draw_text(
                draw,
                (W - 14, 65),
                f"{len(t.files)} file{'s' if len(t.files) != 1 else ''} · {human_size(t.total)}",
                ui.FONTS.get(8),
                ui.TEXT_DIM,
                anchor="ra",
            )

    def _draw_row(self, draw: ImageDraw.ImageDraw, t: Transfer, y: float, selected: bool) -> None:
        color = STATUS_COLOR.get(t.status, ui.TEXT_DIM)
        if selected:
            ui.rounded(draw, (8, y, W - 8, y + 15), 4, fill=ui.SURFACE_2)
        draw.ellipse((14, y + 5, 19, y + 10), fill=color)
        label = STATUS_LABEL.get(t.status, t.status)
        ui.draw_text(draw, (W - 14, y + 3), label, ui.FONTS.get(8), color, anchor="ra")
        name = t.current_name or (t.files[0].name if len(t.files) == 1 else f"{len(t.files)} files")
        width = W - 42 - ui.measure(label, ui.FONTS.get(8)) - 8
        ui.draw_text(draw, (26, y + 3), ui.fit(name, ui.FONTS.get(9), width), ui.FONTS.get(9, selected), ui.TEXT)


# ---------------------------------------------------------------------------
# Activity
# ---------------------------------------------------------------------------


class ActivityScreen(Screen):
    VISIBLE = 6
    ROW_H = 19

    def on_enter(self) -> None:
        self.app.mark_read()

    def _rows(self):
        return list(reversed(self.app.activities))

    def on_key(self, ev: KeyEvent) -> None:
        rows = self._rows()
        if ev.name in ("up", "down"):
            move_selection(self, len(rows), self.VISIBLE, -1 if ev.name == "up" else 1)
        elif ev.name in ("pageup", "pagedown"):
            move_selection(
                self,
                len(rows),
                self.VISIBLE,
                -self.VISIBLE if ev.name == "pageup" else self.VISIBLE,
            )
        elif ev.name == "enter" and rows:
            item = rows[self.sel]
            if item.kind == "text":
                self.app.push(TextViewerScreen(self.app, "Message", item.peer, item.text))
            elif item.path:
                self.app.toast(str(item.path), "info")
        elif ev.ctrl and (ev.char or "").lower() == "c" and rows:
            # A message is usually wanted somewhere else, so copying it should
            # not need opening it first.
            item = rows[self.sel]
            if item.kind == "text":
                self.app.copy_text(item.text)
            elif item.path:
                self.app.copy_text(str(item.path))
            else:
                self.app.toast("Nothing to copy here", "info")
        elif ev.name == "esc":
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        rows = self._rows()
        draw_header(
            self.app,
            img,
            draw,
            "Activity",
            f"{len(rows)} item{'s' if len(rows) != 1 else ''}",
            back=True,
        )
        if not rows:
            empty_state(draw, "Nothing here yet", ["Messages, files and events show up here."], y=72)
        else:
            if self.sel >= len(rows):
                self.sel = len(rows) - 1
            move_selection(self, len(rows), self.VISIBLE, 0)
            for row, item in enumerate(rows[self.scroll : self.scroll + self.VISIBLE]):
                y = BODY_TOP + row * self.ROW_H
                selected = self.scroll + row == self.sel
                if selected:
                    ui.rounded(draw, (5, y, W - 5, y + 18), 4, fill=ui.SURFACE_2)
                icon, color = {
                    "text": ("M", ui.ACCENT),
                    "sent": (">", ui.PURPLE),
                    "file": ("F", ui.GREEN),
                    "error": ("!", ui.RED),
                    "info": ("i", ui.TEXT_DIM),
                }.get(item.kind, ("i", ui.TEXT_DIM))
                ui.draw_text(draw, (10, y + 3), icon, ui.FONTS.get(9, True), color)
                prefix = f"{item.peer}: " if item.peer else ""
                ui.draw_text(
                    draw,
                    (24, y + 3),
                    ui.fit(prefix + item.text, ui.FONTS.get(8), 250),
                    ui.FONTS.get(8),
                    ui.TEXT if not item.read else ui.TEXT_DIM,
                )
                ui.draw_text(
                    draw,
                    (W - 9, y + 4),
                    short_time(item.ts),
                    ui.FONTS.get(7),
                    ui.TEXT_FAINT,
                    anchor="ra",
                )
        draw_footer(
            draw,
            [("↵", "Open", "primary"), ("^C", "Copy")],
            right=("Esc", "Back"),
        )


class TextViewerScreen(Screen):
    def __init__(self, app: "App", title: str, subtitle: str, text: str) -> None:
        super().__init__(app)
        self.title = title
        self.subtitle = subtitle
        self.text = text
        self.lines = ui.wrap(text, ui.FONTS.get(9), W - 20)

    def on_key(self, ev: KeyEvent) -> None:
        if ev.name == "esc":
            self.app.pop()
        elif ev.ctrl and (ev.char or "").lower() == "c":
            self.app.copy_text(self.text)
        elif ev.name in ("up", "down"):
            self.scroll = max(0, min(len(self.lines) - 1, self.scroll + (-1 if ev.name == "up" else 1)))
        elif ev.name in ("pageup", "pagedown"):
            self.scroll = max(
                0,
                min(
                    len(self.lines) - 1,
                    self.scroll + (-9 if ev.name == "pageup" else 9),
                ),
            )

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, self.title, self.subtitle, back=True)
        y = BODY_TOP + 3
        for line in self.lines[self.scroll : self.scroll + 9]:
            ui.draw_text(draw, (10, y), line, ui.FONTS.get(9), ui.TEXT)
            y += 13
        if len(self.lines) > 9:
            ui.draw_text(
                draw,
                (W - 8, BODY_BOTTOM - 2),
                f"{self.scroll + 1}/{len(self.lines)}",
                ui.FONTS.get(7),
                ui.TEXT_FAINT,
                anchor="rb",
            )
        draw_footer(draw, [("^C", "Copy", "primary")], right=("Esc", "Back"))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class SettingsScreen(Screen):
    VISIBLE = 5
    ROW_H = 17
    GROUP_H = 11

    def _rows(self):
        """(group, label, value, action, kind, verb) — verb is what the key bar says."""
        cfg = self.app.config
        secrets = len(cfg.room_secrets)
        auto = cfg.auto_accept_paired
        previews = cfg.show_thumbnails
        return [
            ("You", "Display name", cfg.display_name, self._edit_name, "text", "Change your name"),
            (
                "You",
                "Accept from paired devices",
                auto,
                self._toggle_auto,
                "toggle",
                "Turn auto-accept " + ("off" if auto else "on"),
            ),
            ("Network", "PairDrop server", server_host(cfg.server), self._edit_server, "text", "Change the server"),
            (
                "Network",
                "Save downloads to",
                str(cfg.downloads).replace(str(Path.home()), "~"),
                self._edit_dir,
                "path",
                "Change the folder",
            ),
            (
                "This device",
                "Image previews",
                previews,
                self._toggle_previews,
                "toggle",
                "Turn previews " + ("off" if previews else "on"),
            ),
            (
                "This device",
                "Forget all pairings",
                f"{secrets} saved" if secrets else "none",
                self._forget,
                "text",
                "Forget all pairings",
            ),
            ("This device", "Keyboard shortcuts", "", self._help, "text", "Open the shortcut list"),
            ("This device", "About CardDrop", f"v{__version__}", self._about, "text", "Open About"),
        ]

    def on_key(self, ev: KeyEvent) -> None:
        rows = self._rows()
        if ev.name in ("up", "down"):
            move_selection(self, len(rows), self.VISIBLE, -1 if ev.name == "up" else 1)
        elif ev.name in ("enter", "space"):
            rows[self.sel][3]()
        elif ev.name == "esc":
            self.app.pop()

    def _edit_name(self) -> None:
        self.app.push(
            EditScreen(
                self.app,
                "Display name",
                self.app.config.display_name,
                lambda v: self.app.set_name(v),
                max_len=32,
            )
        )

    def _edit_server(self) -> None:
        self.app.push(
            EditScreen(
                self.app,
                "PairDrop server",
                self.app.config.server,
                lambda v: self.app.set_server(v),
                max_len=120,
                hint="http://192.168.1.10:3000",
            )
        )

    def _edit_dir(self) -> None:
        self.app.push(
            EditScreen(
                self.app,
                "Downloads folder",
                self.app.config.download_dir,
                lambda v: self.app.set_download_dir(v),
                max_len=120,
                hint="~/Downloads/CardDrop",
            )
        )

    def _toggle_auto(self) -> None:
        self.app.config.auto_accept_paired = not self.app.config.auto_accept_paired
        self.app.config.save()
        self.app.toast(
            "Auto-accept paired devices " + ("on" if self.app.config.auto_accept_paired else "off"),
            "success",
        )

    def _toggle_previews(self) -> None:
        self.app.config.show_thumbnails = not self.app.config.show_thumbnails
        self.app.config.save()
        self.app.toast(
            "Image previews " + ("on" if self.app.config.show_thumbnails else "off"),
            "success",
        )

    def _forget(self) -> None:
        if not self.app.config.room_secrets:
            self.app.toast("No paired devices", "info")
            return
        self.app.set_modal(
            ConfirmModal(
                self.app,
                "Forget paired devices?",
                "This removes all saved pairing secrets. You can pair again later.",
                self._do_forget,
            )
        )

    def _do_forget(self) -> None:
        self.app.close_modal()
        self.app.client.forget_all_secrets()
        self.app.toast("Pairings removed", "info")

    def _help(self) -> None:
        self.app.push(HelpScreen(self.app))

    def _about(self) -> None:
        self.app.push(AboutScreen(self.app))

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        rows = self._rows()
        self.sel = max(0, min(self.sel, len(rows) - 1))
        move_selection(self, len(rows), self.VISIBLE, 0)
        draw_header(
            self.app,
            img,
            draw,
            "Settings",
            "Saved as you change them",
            back=True,
            right=f"{self.sel + 1}/{len(rows)}",
        )

        y = BODY_TOP
        group = None
        for index in range(self.scroll, min(len(rows), self.scroll + self.VISIBLE)):
            name, label, value, _action, kind, _verb = rows[index]
            if name != group:
                group = name
                ui.section_label(draw, 9, y + 1, name)
                y += self.GROUP_H
            selected = index == self.sel
            if selected:
                ui.rounded(draw, (4, y, W - 4, y + 16), 4, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
            right = W - 11
            if kind == "toggle":
                ui.toggle(draw, W - 30, y + 3, bool(value))
                right = W - 36
            elif value:
                shown = (
                    ui.fit_tail(str(value), ui.FONTS.get(8), 150)
                    if kind == "path"
                    else ui.fit(str(value), ui.FONTS.get(8), 150)
                )
                ui.draw_text(draw, (right, y + 4), shown, ui.FONTS.get(8), ui.TEXT_DIM, anchor="ra")
                right -= ui.measure(shown, ui.FONTS.get(8)) + 8
            ui.draw_text(
                draw,
                (11, y + 3),
                ui.fit(label, ui.FONTS.get(9), right - 13),
                ui.FONTS.get(9, selected),
                ui.TEXT,
            )
            y += self.ROW_H

        draw_footer(
            draw,
            [("↵", ui.fit(rows[self.sel][5], ui.FONTS.get(8, True), 150), "primary")],
            right=("Esc", "Back"),
        )


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------


class PairScreen(Screen):
    def on_key(self, ev: KeyEvent) -> None:
        state = self.app.pair_state.get("status")
        if state == "joined":
            if ev.name in ("enter", "esc", "space"):
                self.app.pop()
            return
        if state == "waiting":
            if ev.name == "esc":
                self.app.pair_state = {}
                self.app.pop()
            return
        if self.app.client.pair_code or self.app.client.pending_pair_secret:
            if ev.name == "esc":
                self.app.client.pair_cancel()
                self.app.pair_state = {}
            elif (ev.char or "").lower() == "e":
                # Swap directions: drop our outstanding code and type theirs.
                self.app.client.pair_cancel()
                self.app.pair_state = {}
                self.app.push(PinScreen(self.app))
            return
        if ev.name in ("up", "down"):
            move_selection(self, 3, 3, -1 if ev.name == "up" else 1)
        elif ev.name in ("enter", "space"):
            if self.sel == 0:
                if self.app.client.status != "online":
                    self.app.toast("Not connected to the PairDrop server", "error")
                    return
                self.app.pair_state = {"status": "waiting"}
                self.app.client.pair_initiate()
            elif self.sel == 1:
                self.app.push(PinScreen(self.app))
            else:
                self.app.pop()
        elif ev.name == "esc":
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, "Pair devices", "Encrypted direct connection", back=True)
        state = self.app.pair_state.get("status")
        if state == "joined":
            ui.draw_center(draw, W / 2, 56, "Paired", ui.FONTS.get(16, True), ui.GREEN)
            name = self.app.pair_state.get("peer_name", "the other device")
            ui.draw_center(draw, W / 2, 82, f"with {ui.fit(name, ui.FONTS.get(10), 240)}", ui.FONTS.get(10), ui.TEXT)
            ui.draw_center(draw, W / 2, 102, "You are now in a private room.", ui.FONTS.get(8), ui.TEXT_DIM)
            ui.draw_center(draw, W / 2, 115, "Press Enter to finish.", ui.FONTS.get(8), ui.TEXT_DIM)
            draw_footer(draw, [("↵", "Done", "primary")])
            return
        if self.app.client.pair_code:
            code = self.app.client.pair_code
            grouped = " ".join(code[i : i + 3] for i in range(0, len(code), 3))
            font = ui.FONTS.get(28, True)
            ui.draw_center(draw, W / 2, 30, "Show this code", ui.FONTS.get(9), ui.TEXT_DIM)
            width = ui.tracked_width(grouped, font, 1.5)
            ui.draw_tracked(draw, ((W - width) / 2, 44), grouped, font, ui.ACCENT, 1.5)
            ui.horizontal_rule(draw, 40, 84, W - 80, ui.SURFACE_3)
            y = 92
            for line in ui.wrap(
                "Open the pairing screen on the other device and type it there.",
                ui.FONTS.get(8),
                W - 60,
            )[:2]:
                ui.draw_center(draw, W / 2, y, line, ui.FONTS.get(8), ui.TEXT_DIM)
                y += 11
            ui.draw_center(draw, W / 2, 122, "Waiting for the other device…", ui.FONTS.get(8), ui.TEXT_FAINT)
            ui.spinner(draw, W / 2, 142, 5, time.monotonic())
            draw_footer(draw, [("E", "Enter their code instead")], right=("Esc", "Cancel"))
            return
        if state == "waiting":
            ui.draw_center(draw, W / 2, 70, "Requesting code…", ui.FONTS.get(11, True), ui.TEXT)
            ui.spinner(draw, W / 2, 92, 7, time.monotonic())
            draw_footer(draw, [], right=("Esc", "Cancel"))
            return
        if state == "error":
            ui.draw_center(draw, W / 2, 34, self.app.pair_state.get("message", "Pairing failed"), ui.FONTS.get(9), ui.RED)

        rows = [
            ("Create a pairing code", "Show a 6-digit code on this screen"),
            ("Enter a code", "Join a device that shows a code"),
            ("Back", ""),
        ]
        for i, (label, sub) in enumerate(rows):
            y = 46 + i * 30
            selected = i == self.sel
            if selected:
                ui.rounded(draw, (8, y - 3, W - 8, y + 25), 6, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
            ui.draw_text(draw, (18, y), label, ui.FONTS.get(10, True), ui.TEXT)
            if sub:
                ui.draw_text(draw, (18, y + 11), sub, ui.FONTS.get(7), ui.TEXT_DIM)
        ui.draw_text(
            draw,
            (W / 2, 138),
            "Both devices must be online and nearby.",
            ui.FONTS.get(7),
            ui.TEXT_FAINT,
            anchor="mm",
        )
        draw_footer(
            draw,
            [("↵", "Select", "primary")],
            right=("Esc", "Back"),
        )


class PinScreen(Screen):
    def __init__(self, app: "App") -> None:
        super().__init__(app)
        self.code = ""

    def on_key(self, ev: KeyEvent) -> None:
        if self.app.pair_state.get("status") == "joined":
            if ev.name in ("enter", "esc"):
                self.app.pop()
            return
        if ev.name == "esc":
            self.app.pop()
        elif ev.name == "backspace":
            self.code = self.code[:-1]
        elif ev.name == "enter":
            if len(self.code) != 6:
                self.app.toast("Enter all 6 digits", "error")
            else:
                self.app.client.pair_join(self.code)
                self.app.toast("Checking code…", "info")
        elif ev.char and ev.char.isdigit() and len(self.code) < 6:
            self.code += ev.char

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, "Enter code", "From the other device", back=True)
        if self.app.pair_state.get("status") == "joined":
            ui.draw_center(draw, W / 2, 70, "Paired!", ui.FONTS.get(16, True), ui.GREEN)
            ui.draw_center(draw, W / 2, 96, "Enter to finish", ui.FONTS.get(9), ui.TEXT_DIM)
            draw_footer(draw, [("↵", "Done", "primary")])
            return
        box_w = 34
        gap = 6
        total = 6 * box_w + 5 * gap
        x = (W - total) / 2
        for i in range(6):
            fill = ui.SURFACE_2 if i < len(self.code) else ui.SURFACE
            ui.rounded(draw, (x, 52, x + box_w, 88), 6, fill=fill, outline=ui.ACCENT_DARK if i == len(self.code) else ui.BORDER)
            if i < len(self.code):
                ui.draw_center(draw, x + box_w / 2, 58, self.code[i], ui.FONTS.get(20, True), ui.TEXT)
            x += box_w + gap
        if self.app.pair_state.get("status") == "error":
            ui.draw_center(draw, W / 2, 104, self.app.pair_state.get("message", "Invalid code"), ui.FONTS.get(8), ui.RED)
        else:
            ui.draw_center(draw, W / 2, 104, "Type the 6 digits shown on the other device.", ui.FONTS.get(8), ui.TEXT_DIM)
        draw_footer(
            draw,
            [("0–9", "type"), ("Bksp", "erase"), ("↵", "Pair", "primary")],
            right=("Esc", "Back"),
        )


# ---------------------------------------------------------------------------
# Public room
# ---------------------------------------------------------------------------


class RoomsScreen(Screen):
    def on_key(self, ev: KeyEvent) -> None:
        if self.app.client.room_id:
            if ev.name in ("enter", "space"):
                self.app.client.leave_room()
            elif ev.name == "esc":
                self.app.pop()
            return
        if ev.name in ("up", "down"):
            move_selection(self, 3, 3, -1 if ev.name == "up" else 1)
        elif ev.name in ("enter", "space"):
            if self.sel == 0:
                self.app.client.create_room()
                self.app.toast("Creating room…", "info")
            elif self.sel == 1:
                self.app.push(
                    EditScreen(
                        self.app,
                        "Room code",
                        "",
                        lambda v: self.app.client.join_room(v),
                        max_len=32,
                        hint="five-letter code",
                    )
                )
            else:
                self.app.pop()
        elif ev.name == "esc":
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, "Public room", "Across networks", back=True)
        if self.app.client.room_id:
            ui.draw_center(draw, W / 2, 38, "Room code", ui.FONTS.get(9), ui.TEXT_DIM)
            ui.draw_center(draw, W / 2, 52, self.app.client.room_id.upper(), ui.FONTS.get(28, True), ui.ACCENT)
            ui.draw_center(draw, W / 2, 94, "Share this code to meet outside your network.", ui.FONTS.get(8), ui.TEXT_DIM)
            ui.draw_center(draw, W / 2, 112, "Anyone on it can send you files.", ui.FONTS.get(8), ui.TEXT_FAINT)
            draw_footer(draw, [("↵", "Leave room", "primary")], right=("Esc", "Back"))
            return
        if self.app.room_state.get("status") == "invalid":
            ui.draw_center(draw, W / 2, 30, "Room not found", ui.FONTS.get(9), ui.RED)
        rows = [
            ("Create a room", "Get a fresh 5-letter code"),
            ("Join a room", "Type a code from another device"),
            ("Back", ""),
        ]
        for i, (label, sub) in enumerate(rows):
            y = 44 + i * 30
            selected = i == self.sel
            if selected:
                ui.rounded(draw, (8, y - 3, W - 8, y + 25), 6, fill=ui.SURFACE_2, outline=ui.ACCENT_DARK)
            ui.draw_text(draw, (18, y), label, ui.FONTS.get(10, True), ui.TEXT)
            if sub:
                ui.draw_text(draw, (18, y + 11), sub, ui.FONTS.get(7), ui.TEXT_DIM)
        ui.draw_text(
            draw,
            (W / 2, 138),
            "Nearby devices are always visible automatically.",
            ui.FONTS.get(7),
            ui.TEXT_FAINT,
            anchor="mm",
        )
        draw_footer(
            draw,
            [("↵", "Select", "primary")],
            right=("Esc", "Back"),
        )


# ---------------------------------------------------------------------------
# Help / About
# ---------------------------------------------------------------------------


class HelpScreen(Screen):
    LINES = [
        ("Move", "F X Z C — the arrows on the caps, no Fn"),
        ("Menu", "M or Tab — every action, with its key"),
        ("Home", "Enter opens a device · S files · T message"),
        ("Go to", "P pair · R room · V transfers · A log"),
        ("Files", "Space picks · S sends · U up · H home"),
        ("Messages", "Ctrl+C copies · Ctrl+V pastes"),
        ("Settings", "O opens it · the server lives there"),
        ("Anywhere", "Esc back · Ctrl+Q quit · F12 screenshot"),
    ]

    def on_key(self, ev: KeyEvent) -> None:
        if ev.name in ("esc", "enter", "space"):
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, "Keyboard shortcuts", "Nothing here is mandatory", back=True)
        y = BODY_TOP + 1
        for label, text in self.LINES:
            ui.draw_text(draw, (10, y), label, ui.FONTS.get(8, True), ui.ACCENT)
            ui.draw_text(draw, (68, y), ui.fit(text, ui.FONTS.get(8), W - 78), ui.FONTS.get(8), ui.TEXT)
            y += 15
        draw_footer(draw, [], right=("Esc", "Back"))


class AboutScreen(Screen):
    def on_key(self, ev: KeyEvent) -> None:
        if ev.name in ("esc", "enter"):
            self.app.pop()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, "About CardDrop", f"v{__version__}", back=True)
        y = BODY_TOP + 2
        lines = [
            ("PairDrop server", self.app.config.server),
            ("Device name", self.app.config.display_name),
            ("Peer ID", self.app.client.peer_id or "not connected"),
            ("Paired devices", str(len(self.app.config.room_secrets))),
            ("Downloads", str(self.app.config.downloads).replace(str(Path.home()), "~")),
        ]
        for label, value in lines:
            ui.draw_text(draw, (10, y), label, ui.FONTS.get(7), ui.TEXT_DIM)
            ui.draw_text(draw, (10, y + 9), ui.fit(value, ui.FONTS.get(8), W - 20), ui.FONTS.get(8), ui.TEXT)
            y += 22
        draw_footer(draw, [], right=("Esc", "Back"))


# ---------------------------------------------------------------------------
# Text editing / confirmation
# ---------------------------------------------------------------------------


class EditScreen(Screen):
    takes_text = True
    def __init__(
        self,
        app: "App",
        title: str,
        value: str,
        on_save: Callable[[str], None],
        *,
        max_len: int = 80,
        numeric: bool = False,
        hint: str = "",
    ) -> None:
        super().__init__(app)
        self.title = title
        self.text = value
        self.cursor = len(value)
        self.on_save = on_save
        self.max_len = max_len
        self.numeric = numeric
        self.hint = hint

    def on_key(self, ev: KeyEvent) -> None:
        if ev.ctrl and (ev.char or "").lower() == "v":
            self.app.paste_into(self, self._insert)
        elif ev.name == "esc":
            self.app.pop()
        elif ev.name == "enter":
            value = self.text.strip()
            if not value:
                self.app.toast("Cannot be empty", "error")
                return
            self.app.pop()
            self.on_save(value)
        elif ev.name == "backspace":
            if self.cursor > 0:
                self.text = self.text[: self.cursor - 1] + self.text[self.cursor :]
                self.cursor -= 1
        elif ev.name == "delete":
            self.text = self.text[: self.cursor] + self.text[self.cursor + 1 :]
        elif ev.name == "left":
            self.cursor = max(0, self.cursor - 1)
        elif ev.name == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
        elif ev.name == "home":
            self.cursor = 0
        elif ev.name == "end":
            self.cursor = len(self.text)
        elif ev.char and not ev.ctrl:
            self._insert(ev.char)

    def _insert(self, text: str) -> None:
        """One line only: this is a single field, however much was copied."""
        text = text.split("\n")[0]
        if self.numeric:
            text = "".join(ch for ch in text if ch.isdigit())
        room = self.max_len - len(self.text)
        if room <= 0 or not text:
            return
        text = text[:room]
        self.text = self.text[: self.cursor] + text + self.text[self.cursor :]
        self.cursor += len(text)

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw_header(self.app, img, draw, self.title, self.hint, back=True)
        ui.rounded(draw, (8, 54, W - 8, 86), 6, fill=ui.SURFACE, outline=ui.ACCENT_DARK)
        font = ui.FONTS.get(11)
        # Keep the caret visible by scrolling the visible window.
        text = self.text
        cursor = self.cursor
        width = W - 34
        while ui.measure(text[:cursor], font) > width and cursor > 0:
            text = text[1:]
            cursor -= 1
        visible = text
        # Drop characters past the right edge.
        while visible and ui.measure(visible, font) > width:
            visible = visible[:-1]
        ui.draw_text(draw, (16, 62), visible or ("Type…" if not self.text else ""), font, ui.TEXT if self.text else ui.TEXT_FAINT)
        cx = 16 + ui.measure(visible[:cursor], font)
        draw.rectangle((cx, 61, cx + 1, 76), fill=ui.ACCENT)
        if self.numeric and self.text:
            ui.draw_text(draw, (W - 16, 44), f"{len(self.text)}/6", ui.FONTS.get(8), ui.TEXT_DIM, anchor="ra")
        draw_footer(
            draw,
            [("↵", "Save", "primary"), ("^V", "Paste")],
            right=("Esc", "Cancel"),
        )


class ConfirmModal(Screen):
    def __init__(self, app: "App", title: str, message: str, on_confirm: Callable[[], None]) -> None:
        super().__init__(app)
        self.title = title
        self.message = message
        self.on_confirm = on_confirm

    def on_key(self, ev: KeyEvent) -> None:
        ch = (ev.char or "").lower()
        if ev.name == "enter" or ch == "y":
            self.on_confirm()
        elif ev.name == "esc" or ch == "n":
            self.app.close_modal()

    def draw(self, img: Image.Image, draw: ImageDraw.ImageDraw) -> None:
        draw.rectangle((0, 0, W, H), fill=(8, 11, 15))
        panel(draw, (14, 42, W - 14, 132))
        ui.draw_text(draw, (24, 50), ui.fit(self.title, ui.FONTS.get(11, True), W - 48), ui.FONTS.get(11, True), ui.TEXT)
        y = 69
        for line in ui.wrap(self.message, ui.FONTS.get(8), W - 48)[:3]:
            ui.draw_text(draw, (24, y), line, ui.FONTS.get(8), ui.TEXT_DIM)
            y += 11
        ui.horizontal_rule(draw, 24, 104, W - 48)
        ui.draw_text(draw, (26, 112), "Enter / Y  Yes", ui.FONTS.get(9, True), ui.GREEN)
        ui.draw_text(draw, (W - 26, 112), "N / Esc  No", ui.FONTS.get(9, True), ui.RED, anchor="ra")

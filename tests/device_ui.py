"""On-device UI smoke test.

Run on the CardputerZero with the gh0st shell stopped (the shell grabs the
keyboard and framebuffer).  It drives the real App object with synthetic key
events, talks to a second PairDrop client in the same process, writes to the
real framebuffer, and saves screenshots.

    systemctl --user stop gh0st.service
    python3 tests/device_ui.py
    systemctl --user start gh0st.service
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from carddrop.app import App
from carddrop.config import Config
from carddrop.input import InputReader, KeyEvent
from carddrop.screens import (
    MenuScreen,
    PairScreen,
    PeerMenuScreen,
    RoomsScreen,
    SettingsScreen,
)
from carddrop.util import human_size

SHOTS = Path.home() / "carddrop-shots"


def key(name: str, char: str | None = None, shift: bool = False) -> KeyEvent:
    return KeyEvent(code=0, name=name, char=char, shift=shift)


def type_text(app: App, text: str) -> None:
    for ch in text:
        app.handle_key(key(ch, ch))


async def wait_for(predicate, timeout: float, what: str):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise TimeoutError(f"timed out waiting for {what}")


def find_peer(client, name: str):
    for peer in client.peers.values():
        if peer.info.display_name == name:
            return peer
    return None


async def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    cfg = Config.load()
    cfg.server = os.environ.get("CARDROP_SERVER", cfg.server)
    cfg.download_dir = str(Path.home() / "Downloads" / "CardDrop")
    cfg.downloads.mkdir(parents=True, exist_ok=True)
    cfg.auto_accept_paired = False

    print("server:", cfg.server)
    print("framebuffer test…")
    app = App(cfg, no_input=True)
    assert app.display is not None
    print("display", app.display.device, app.display.width, app.display.height, "bpp", app.display._bpp)

    # Verify the keyboard device opens while gh0st is stopped.
    errors: list[str] = []
    reader = InputReader(lambda ev: None, on_error=errors.append)
    reader.start()
    await asyncio.sleep(0.3)
    reader.stop()
    print("keyboard", reader.path, "errors", errors)

    # A second client in the same process gives us a peer on the same network.
    local_cfg = Config(
        server=cfg.server,
        display_name="Desk Test",
        download_dir=str(Path.home() / "Downloads" / "CardDropTest"),
        auto_accept_paired=True,
    )
    local_cfg.downloads.mkdir(parents=True, exist_ok=True)
    events: list[tuple[str, dict]] = []

    def local_event(name: str, **data) -> None:
        events.append((name, data))
        if name in ("toast", "text"):
            print("local:", name, data.get("text", ""))

    from carddrop.pairdrop import PairDropClient

    local = PairDropClient(local_cfg, local_event)

    await app.client.start()
    await local.start()
    try:
        await wait_for(lambda: app.client.status == "online", 30, "app online")
        await wait_for(lambda: local.status == "online", 30, "local online")
        await wait_for(lambda: find_peer(local, cfg.display_name), 30, "local sees app")
        peer = await wait_for(lambda: find_peer(app.client, "Desk Test"), 30, "app sees local")
        await wait_for(lambda: peer.info.connected, 45, "app connected")
        await wait_for(
            lambda: (find_peer(local, cfg.display_name) or None) and find_peer(local, cfg.display_name).info.connected,
            45,
            "local connected",
        )
        print("peers connected")

        # Home screen on the actual framebuffer.
        app.set_screen(app.screen)  # refresh
        app.sel = 0
        peers = app.peers()
        app.screen.sel = next(i for i, p in enumerate(peers) if p.info.id == peer.info.id)
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "home.png")
        import mmap

        raw = Path("/dev/fb0").read_bytes()
        assert raw[: 320 * 2 * 170] == app.display.pack(app.display.last_image), "framebuffer mismatch"
        print("framebuffer bytes match")

        # The menu, which is how every action is reachable without knowing a key.
        app.handle_key(key("m", "m"))
        await asyncio.sleep(0.1)
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "menu.png")
        assert isinstance(app.modal, MenuScreen)
        app.handle_key(key("esc"))
        assert app.modal is None

        # Peer menu
        app.handle_key(key("enter"))
        await asyncio.sleep(0.1)
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "peer-menu.png")
        assert isinstance(app.modal, PeerMenuScreen)

        # Text screen and send.  The sheet opens on Send files now, so reach the
        # message action by its own key rather than by position.
        app.handle_key(key("t", "t"))
        await asyncio.sleep(0.1)
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "text.png")
        type_text(app, "hello from the Cardputer")
        app.handle_key(key("enter"))
        await wait_for(
            lambda: any(e[0] == "text" and e[1].get("text") == "hello from the Cardputer" for e in events),
            15,
            "local received text",
        )
        print("text sent from UI")

        # Receive a text from the local peer.
        local.send_text_to(app.client.peer_id, "hi from the desk")
        await wait_for(
            lambda: any("hi from the desk" in item.text for item in app.activities),
            15,
            "app received text",
        )

        # Receive a file: local peer sends, the UI prompt is accepted with Enter.
        for old in cfg.downloads.glob("device-test*"):
            old.unlink(missing_ok=True)
        payload = os.urandom(750_000)
        src = local_cfg.downloads / "device-test.bin"
        src.write_bytes(payload)
        send_task = asyncio.create_task(local.send_files_to(app.client.peer_id, [src]))
        await wait_for(lambda: app.modal is not None, 30, "incoming prompt")
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "incoming.png")
        app.handle_key(key("enter"))
        await send_task
        await wait_for(
            lambda: app.client.transfers.get(peer.info.id)
            and app.client.transfers[peer.info.id].status == "done",
            60,
            "file received",
        )
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "transfers.png")
        received = list(cfg.downloads.glob("device-test*.bin"))
        assert received, "file not saved"
        assert hashlib.sha256(received[0].read_bytes()).digest() == hashlib.sha256(payload).digest()
        print("file received and verified", human_size(len(payload)))

        # Let transient toasts expire so the pairing screenshots are clean.
        await asyncio.sleep(3.8)

        # Pairing through the UI screen.
        app.set_screen(PairScreen(app))
        app.client.pair_initiate()
        code = await wait_for(lambda: app.client.pair_code, 15, "pair code")
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "pair-code.png")
        local.pair_join(code)
        await wait_for(lambda: len(cfg.room_secrets) >= 1, 20, "paired")
        await wait_for(lambda: peer.info.paired, 20, "secret room")
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "paired.png")
        print("paired, code", code)

        # Public room screen.
        await asyncio.sleep(1.0)
        app.set_screen(RoomsScreen(app))
        app.client.create_room()
        room = await wait_for(lambda: app.client.room_id, 15, "room")
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "room.png")
        local.join_room(room)
        await wait_for(
            lambda: peer.info.rooms.get("public-id") == room,
            20,
            "local joined room",
        )
        print("public room", room)

        # Settings + activity screenshots
        app.set_screen(SettingsScreen(app))
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "settings.png")
        app.show_activity()
        app.render()
        app.display.screenshot(app.display.last_image, SHOTS / "activity.png")

        print("DEVICE UI CHECKS PASSED")
        print("screenshots:", SHOTS)
        return 0
    finally:
        await app.client.stop()
        await local.stop()
        if app.display:
            app.display.close()


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print("DEVICE UI FAILED:", exc)
        raise SystemExit(1)

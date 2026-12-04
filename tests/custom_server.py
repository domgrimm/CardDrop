"""Verify defining a custom PairDrop server through the Settings UI.

Usage:
    python3 tests/custom_server.py http://10.2.132.54:3010
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from carddrop.app import App
from carddrop.config import Config, normalize_server
from carddrop.input import KeyEvent
from carddrop.pairdrop import PairDropClient
from carddrop.screens import EditScreen, SettingsScreen

DEFAULT_SERVER = "https://pairdrop.net"


def key(name: str, char: str | None = None, shift: bool = False) -> KeyEvent:
    return KeyEvent(code=0, name=name, char=char, shift=shift)


async def wait_for(predicate, timeout: float, what: str):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise TimeoutError(f"timed out waiting for {what}")


def find_peer(client, peer_id: str):
    for peer in client.peers.values():
        if peer.info.id == peer_id:
            return peer
    return None


async def main(server: str) -> int:
    target = normalize_server(server)
    tmp = Path(tempfile.mkdtemp(prefix="carddrop-custom-server-"))
    cfg = Config(
        server=DEFAULT_SERVER,
        display_name="Custom Server App",
        download_dir=str(tmp / "downloads"),
        path=tmp / "config.json",
    )
    app = App(cfg, simulate=True, no_input=True)
    peer = None
    await app.client.start()
    try:
        await wait_for(lambda: app.client.status == "online", 30, "app online on default server")
        print("online on default server:", app.config.server)

        app.push(SettingsScreen(app))
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        # Find the row by its label so reordering Settings cannot break this.
        settings.sel = next(
            i for i, row in enumerate(settings._rows()) if row[1] == "PairDrop server"
        )
        app.handle_key(key("enter"))
        editor = app.screen
        assert isinstance(editor, EditScreen), "server row did not open the editor"

        for _ in range(len(editor.text)):
            app.handle_key(key("backspace"))
        for ch in server:
            app.handle_key(key(ch, ch))
        app.handle_key(key("enter"))

        assert app.config.server == target, (app.config.server, target)
        saved = json.loads((tmp / "config.json").read_text())
        assert saved["server"] == target, saved
        print("settings saved custom server:", target)

        # The old session must end and the run loop must connect to the new URL.
        await wait_for(lambda: app.client.status != "online", 8, "old server disconnected")
        await wait_for(lambda: app.client.status == "online", 30, "reconnected to custom server")
        assert app.client.config.server == target
        print("reconnected to custom server")

        events: list[tuple[str, dict]] = []

        def peer_event(name: str, **data) -> None:
            events.append((name, data))

        peer_cfg = Config(
            server=target,
            display_name="Custom Server Peer",
            download_dir=str(tmp / "peer"),
            path=tmp / "peer.json",
        )
        peer = PairDropClient(peer_cfg, peer_event)
        await peer.start()
        await wait_for(lambda: peer.status == "online", 25, "peer online")
        other = await wait_for(
            lambda: find_peer(app.client, peer.peer_id), 25, "app sees peer"
        )
        await wait_for(lambda: other.info.connected, 30, "WebRTC connected")
        print("connected through", server)

        app.client.send_text_to(peer.peer_id, "custom server works")
        await wait_for(
            lambda: any(
                name == "text" and data.get("text") == "custom server works"
                for name, data in events
            ),
            15,
            "text received through custom server",
        )
        print("CUSTOM SERVER CHECK PASSED")
        return 0
    finally:
        await app.client.stop()
        if peer is not None:
            await peer.stop()


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:3010"
    try:
        raise SystemExit(asyncio.run(main(target)))
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print("CUSTOM SERVER CHECK FAILED:", exc)
        raise SystemExit(1)

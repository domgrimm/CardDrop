"""Render every CardDrop screen to docs/screenshots for visual review."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from carddrop.app import App
from carddrop.config import Config
from carddrop.pairdrop import FileMeta, Transfer
from carddrop.screens import (
    AboutScreen,
    ActivityScreen,
    EditScreen,
    FileBrowserScreen,
    HelpScreen,
    HomeScreen,
    IncomingRequestModal,
    MenuScreen,
    PairScreen,
    PeerMenuScreen,
    PinScreen,
    RoomsScreen,
    SettingsScreen,
    TextScreen,
    TransfersScreen,
    TextViewerScreen,
)


def fake_peer(client, name, device, *, connected=True, paired=False, peer_id=None):
    info = SimpleNamespace(
        id=peer_id or name.lower().replace(" ", "-"),
        display_name=name,
        device_name=device,
        peer_os="",
        browser="",
        rtc_supported=True,
        rooms={"secret": "s" * 64} if paired else {"ip": "10.0.0.1"},
        connected=connected,
        connecting=not connected,
        failed=False,
        initial=name[0].upper(),
        paired=paired,
    )
    peer = SimpleNamespace(info=info, is_caller=True)
    client.peers[info.id] = peer
    return peer


def main() -> None:
    out = ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    cfg = Config(
        server="https://pairdrop.net",
        display_name="Cardputer",
        download_dir=str(ROOT / "docs" / "downloads"),
        room_secrets=["x" * 256],
        auto_accept_paired=True,
    )
    app = App(cfg, simulate=True, no_input=True)
    app.client.status = "online"
    app.client.status_message = "Online"
    app.client.peer_id = "8f14e45f-ceea-467f-a8d7-1d2c3b4a5e6f"

    alice = fake_peer(app.client, "Blue Fox", "Mac · Safari", connected=True, paired=True)
    bob = fake_peer(app.client, "Green Otter", "Android · Chrome", connected=True)
    cara = fake_peer(app.client, "Purple Raven", "Linux · Firefox", connected=False)
    app.client.peers = {p.info.id: p for p in (alice, bob, cara)}

    now = time.monotonic()
    send = Transfer(
        peer_id=bob.info.id,
        peer_name=bob.info.display_name,
        direction="send",
        files=[FileMeta("holiday-photo.jpg", 3_400_000, "image/jpeg")],
        total=3_400_000,
        status="sending",
        done=1_700_000,
        current_index=0,
        current_name="holiday-photo.jpg",
        current_done=1_700_000,
        current_size=3_400_000,
        started_at=now - 20,
    )
    recv = Transfer(
        peer_id=alice.info.id,
        peer_name=alice.info.display_name,
        direction="receive",
        files=[FileMeta("notes.txt", 12_000), FileMeta("archive.zip", 8_000_000)],
        total=8_012_000,
        status="receiving",
        done=2_000_000,
        current_index=0,
        current_name="notes.txt",
        current_done=12_000,
        current_size=12_000,
        started_at=now - 8,
    )
    app.client.transfers = {send.peer_id: send, recv.peer_id: recv}

    app.activities = []
    app.add_activity("text", "https://pairdrop.net/#abcde", peer="Blue Fox", read=False)
    app.add_activity("file", "Received holiday-photo.jpg", peer="Green Otter", path=Path("/home/dom/Downloads/CardDrop/holiday-photo.jpg"))
    app.add_activity("sent", "Sent 2 files to Blue Fox", detail="4.2 MB")
    app.add_activity("info", "Connected to PairDrop", "pairdrop.net")
    app.unread = 1

    shots = {}

    # Home
    app.set_screen(HomeScreen(app))
    shots["home.png"] = app.render_to(out / "home.png")

    # Peer actions
    app.set_screen(HomeScreen(app))
    app.set_modal(PeerMenuScreen(app, alice))
    shots["peer-menu.png"] = app.render_to(out / "peer-menu.png")
    app.modal = None

    # Menu
    app.set_screen(HomeScreen(app))
    app.set_modal(MenuScreen(app))
    shots["menu.png"] = app.render_to(out / "menu.png")
    app.modal = None

    # First run: nothing on the network yet, so offer a code to scan
    saved_peers = app.client.peers
    app.client.peers = {}
    app.set_screen(HomeScreen(app))
    shots["welcome.png"] = app.render_to(out / "welcome.png")
    app.client.peers = saved_peers

    # Text compose
    app.set_screen(TextScreen(app, alice))
    app.screen.text = "Meet me at the café at 6? https://maps.example/abc"
    app.screen.cursor = len(app.screen.text)
    shots["text.png"] = app.render_to(out / "text.png")

    # File browser
    app.set_screen(FileBrowserScreen(app, bob, ROOT))
    app.screen.sel = 2
    shots["files.png"] = app.render_to(out / "files.png")

    # Incoming request
    app.set_screen(HomeScreen(app))
    app.set_modal(IncomingRequestModal(app, recv))
    shots["incoming.png"] = app.render_to(out / "incoming.png")
    app.modal = None

    # Transfers
    app.set_screen(TransfersScreen(app))
    shots["transfers.png"] = app.render_to(out / "transfers.png")

    # Activity
    app.set_screen(ActivityScreen(app))
    shots["activity.png"] = app.render_to(out / "activity.png")

    # Settings
    app.set_screen(SettingsScreen(app))
    shots["settings.png"] = app.render_to(out / "settings.png")

    # Pair menu + code
    app.client.pair_code = None
    app.pair_state = {}
    app.set_screen(PairScreen(app))
    shots["pair.png"] = app.render_to(out / "pair.png")
    app.client.pair_code = "482913"
    app.client.pending_pair_secret = "x" * 256
    shots["pair-code.png"] = app.render_to(out / "pair-code.png")

    # PIN entry
    app.client.pair_code = None
    app.client.pending_pair_secret = None
    app.pair_state = {"status": "error", "message": "Invalid or expired code"}
    app.set_screen(PinScreen(app))
    app.screen.code = "4829"
    shots["pin.png"] = app.render_to(out / "pin.png")

    # Public room
    app.client.room_id = "kf7qz"
    app.set_screen(RoomsScreen(app))
    shots["room.png"] = app.render_to(out / "room.png")

    # Help / about / message viewer
    app.set_screen(HelpScreen(app))
    shots["help.png"] = app.render_to(out / "help.png")
    app.set_screen(AboutScreen(app))
    shots["about.png"] = app.render_to(out / "about.png")
    app.set_screen(TextViewerScreen(app, "Message", "Blue Fox", "Here is a longer message that wraps across several lines so the scrolling text viewer can be checked at the device resolution."))
    shots["message.png"] = app.render_to(out / "message.png")

    # Edit screen
    app.set_screen(EditScreen(app, "Display name", "Cardputer", lambda v: None, max_len=32))
    shots["edit.png"] = app.render_to(out / "edit.png")

    print("\n".join(str(p) for p in sorted(out.glob("*.png"))))


if __name__ == "__main__":
    main()

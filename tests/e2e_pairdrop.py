"""End-to-end PairDrop test: two native clients, real server.

Run with:
    /tmp/opencode/carddrop-venv/bin/python tests/e2e_pairdrop.py

This is a script (not pytest) so it can be run against the device as well.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from carddrop.config import Config
from carddrop.pairdrop import PairDropClient, PeerConnection

SERVER = os.environ.get("PAIRDROP_SERVER", "https://pairdrop.net")


class Harness:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []
        self.clients: dict[str, PairDropClient] = {}
        self.downloads = Path(tempfile.mkdtemp(prefix="carddrop-e2e-"))

    def handler(self, label: str):
        def handle(event: str, **data) -> None:
            self.events.append((label, event, data))
            if event == "request":
                transfer = data.get("transfer")
                if transfer is not None:
                    client = self.clients[label]
                    client.respond_to_request(transfer.peer_id, True)
            if event in ("pair", "room", "status", "toast"):
                text = data.get("text") or data.get("status") or ""
                print(f"[{label}] {event}: {text}")
        return handle

    def make(self, label: str, name: str) -> PairDropClient:
        cfg = Config(
            server=SERVER,
            display_name=name,
            download_dir=str(self.downloads / label),
            auto_accept_paired=True,
            path=self.downloads / label / "config.json",
        )
        cfg.downloads.mkdir(parents=True, exist_ok=True)
        client = PairDropClient(cfg, self.handler(label))
        self.clients[label] = client
        return client

    def find(self, kind: str, label: str):
        for who, k, data in reversed(self.events):
            if who == label and k == kind:
                return data
        return None


async def wait_for(predicate, timeout: float, what: str):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.15)
    raise TimeoutError(f"timed out waiting for {what}")


def peer_of(client: PairDropClient, other_id: str) -> PeerConnection | None:
    for peer in client.peers.values():
        if peer.info.id == other_id:
            return peer
    return None


async def main() -> int:
    harness = Harness()
    a = harness.make("A", "CardDrop Alpha")
    b = harness.make("B", "CardDrop Beta")
    print("server:", SERVER)
    await a.start()
    await b.start()
    try:
        await wait_for(lambda: a.status == "online", 25, "A online")
        await wait_for(lambda: b.status == "online", 25, "B online")
        print("A peer id", a.peer_id)
        print("B peer id", b.peer_id)

        await wait_for(lambda: peer_of(a, b.peer_id), 25, "A sees B")
        await wait_for(lambda: peer_of(b, a.peer_id), 25, "B sees A")
        pa = peer_of(a, b.peer_id)
        pb = peer_of(b, a.peer_id)
        await wait_for(lambda: pa and pa.info.connected, 30, "A connected to B")
        await wait_for(lambda: pb and pb.info.connected, 30, "B connected to A")
        print("WebRTC connected")

        # Text from A to B
        a.send_text_to(b.peer_id, "hello from alpha ✨")
        await wait_for(
            lambda: harness.find("text", "B") and harness.find("text", "B")["text"] == "hello from alpha ✨",
            10,
            "text received",
        )
        print("text ok")

        # A -> B multi-file transfer (includes an empty file and >1 partition)
        src = harness.downloads / "source.bin"
        payload = os.urandom(2_500_000)
        src.write_bytes(payload)
        empty = harness.downloads / "empty.txt"
        empty.write_bytes(b"")
        extra = harness.downloads / "extra.txt"
        extra.write_text("third file\n")
        await a.send_files_to(b.peer_id, [src, empty, extra])
        await wait_for(
            lambda: any(
                t.direction == "receive" and t.status == "done" and t.peer_id == a.peer_id
                for t in b.transfers.values()
            ),
            60,
            "B received files",
        )
        received = sorted(Path(b.config.download_dir).glob("source*.bin"))
        assert received, "received file not found"
        got = received[0].read_bytes()
        assert hashlib.sha256(got).digest() == hashlib.sha256(payload).digest()
        assert (Path(b.config.download_dir) / "empty.txt").read_bytes() == b""
        assert (Path(b.config.download_dir) / "extra.txt").read_text() == "third file\n"
        print("A->B multi-file ok", len(got), "bytes + empty + text")

        # B -> A file transfer (A auto accepts because of harness handler)
        print(
            "before reverse:",
            "A->B", pa.info.connected, "B->A", pb.info.connected,
            "A pc", getattr(pa.pc, "connectionState", None),
            "B pc", getattr(pb.pc, "connectionState", None),
            "A ch", getattr(pa.channel, "readyState", None),
            "B ch", getattr(pb.channel, "readyState", None),
        )
        src2 = harness.downloads / "reverse.txt"
        src2.write_text("reverse direction\n" * 1000)
        await b.send_files_to(a.peer_id, [src2])
        await wait_for(
            lambda: any(
                t.direction == "receive" and t.status == "done" and t.peer_id == b.peer_id
                for t in a.transfers.values()
            ),
            60,
            "A received file",
        )
        print("B->A file ok")

        # Pairing: A shows a code, B enters it. This also moves them into a
        # secret room and enables B's auto-accept (configured above).
        a.pair_initiate()
        code = await wait_for(lambda: a.pair_code, 10, "pairing code")
        print("pairing code", code)
        b.pair_join(code)
        await wait_for(lambda: len(a.config.room_secrets) >= 1, 15, "A paired")
        await wait_for(lambda: len(b.config.room_secrets) >= 1, 15, "B paired")
        await wait_for(lambda: pa.info.paired and pb.info.paired, 15, "secret room visible")
        print("pairing ok, secret length", len(a.config.room_secrets[0]))

        # Auto-accept on B for a paired sender.
        src3 = harness.downloads / "paired.txt"
        src3.write_text("paired transfer\n")
        b.config.auto_accept_paired = True
        await a.send_files_to(b.peer_id, [src3])
        await wait_for(
            lambda: any(
                t.direction == "receive" and t.status == "done" and t.peer_id == a.peer_id
                for t in b.transfers.values()
            ),
            30,
            "paired auto-accept",
        )
        print("auto-accept ok")

        # Public room: create on A, join on B.
        a.create_room()
        room = await wait_for(lambda: a.room_id, 10, "public room id")
        print("public room", room, "members", pa.info.rooms)
        b.join_room(room)
        await wait_for(
            lambda: pb.info.rooms.get("public-id") == room and b.room_id == room,
            15,
            "B in public room",
        )
        print("public room ok")

        print("ALL E2E CHECKS PASSED")
        return 0
    finally:
        await a.stop()
        await b.stop()


if __name__ == "__main__":
    import logging

    logging.basicConfig(
        level=logging.INFO if os.environ.get("CARDROP_E2E_DEBUG") else logging.WARNING,
        format="%(relativeCreated)6.0f %(levelname)s %(message)s",
    )
    try:
        raise SystemExit(asyncio.run(main()))
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print("E2E FAILED:", exc)
        raise SystemExit(1)

"""PairDrop protocol client: signaling, WebRTC data channels, transfers.

The wire protocol follows PairDrop's browser client (schlagmichdoch/PairDrop)
so this device can talk to pairdrop.net and self-hosted instances.
"""

from __future__ import annotations

import asyncio
import base64
import errno
import io
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import urlopen

from PIL import Image

import websockets
from aiortc import (
    RTCConfiguration,
    RTCIceCandidate,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)
from aiortc.sdp import candidate_from_sdp, candidate_to_sdp

from .config import Config
from .util import (
    basename,
    ensure_dir,
    file_mime,
    plain_label,
    sanitize_filename,
    unique_path,
)

log = logging.getLogger("carddrop")

CHUNK_SIZE = 64000
PARTITION_SIZE = 1_000_000
REQUEST_TIMEOUT = 180.0
ROOM_PRIORITY = ("secret", "ip", "public-id")


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


@dataclass
class PeerInfo:
    id: str
    display_name: str = "Unknown device"
    device_name: str = ""
    peer_os: str = ""
    browser: str = ""
    rtc_supported: bool = True
    rooms: dict[str, str] = field(default_factory=dict)
    connected: bool = False
    connecting: bool = False
    failed: bool = False
    name_from_channel: bool = False
    last_seen: float = field(default_factory=time.time)

    @property
    def paired(self) -> bool:
        return "secret" in self.rooms

    @property
    def initial(self) -> str:
        for ch in self.display_name.strip():
            if ch.isalnum():
                return ch.upper()
        return "?"

    def update_from(self, data: dict) -> None:
        def clean(value: object) -> str:
            text = plain_label(str(value or "")).strip()
            return "" if text.lower() in ("undefined", "null", "none", "unknown device") else text

        name = data.get("name") or {}
        if isinstance(name, dict):
            if not self.name_from_channel:
                self.display_name = clean(name.get("displayName")) or self.display_name
            self.device_name = clean(name.get("deviceName")) or self.device_name
            self.peer_os = clean(name.get("os")) or self.peer_os
            self.browser = clean(name.get("browser")) or self.browser
        elif isinstance(name, str):
            self.display_name = clean(name) or self.display_name
        if "rtcSupported" in data:
            self.rtc_supported = bool(data.get("rtcSupported"))
        self.last_seen = time.time()


@dataclass
class FileMeta:
    name: str
    size: int
    mime: str = "application/octet-stream"
    path: Optional[Path] = None


@dataclass
class Transfer:
    peer_id: str
    peer_name: str
    direction: str  # "send" or "receive"
    files: list[FileMeta]
    total: int
    status: str = "requesting"
    done: int = 0
    current_index: int = -1
    current_name: str = ""
    current_done: int = 0
    current_size: int = 0
    error: str = ""
    started_at: float = field(default_factory=time.monotonic)
    finished_at: Optional[float] = None
    response_event: asyncio.Event = field(default_factory=asyncio.Event)
    partition_event: asyncio.Event = field(default_factory=asyncio.Event)
    file_event: asyncio.Event = field(default_factory=asyncio.Event)
    accepted: bool = False
    received_paths: list[Path] = field(default_factory=list)
    thumbnail_data_url: str = ""

    @property
    def progress(self) -> float:
        return min(1.0, self.done / self.total) if self.total > 0 else 0.0

    @property
    def active(self) -> bool:
        return self.status in ("requesting", "waiting", "sending", "receiving")

    def speed(self) -> float:
        elapsed = max(0.001, (self.finished_at or time.monotonic()) - self.started_at)
        if self.direction == "send" and self.status == "requesting":
            return 0.0
        return self.done / elapsed

    def eta(self) -> float:
        speed = self.speed()
        if speed <= 0 or self.total <= self.done:
            return 0.0
        return (self.total - self.done) / speed


# ---------------------------------------------------------------------------
# RTC peer
# ---------------------------------------------------------------------------


class PeerConnection:
    def __init__(
        self,
        client: "PairDropClient",
        info: PeerInfo,
        is_caller: bool,
        room_type: str,
        room_id: str,
    ) -> None:
        self.client = client
        self.info = info
        self.is_caller = is_caller
        self.info.rooms[room_type] = room_id
        self.pc: Optional[RTCPeerConnection] = None
        self.channel: Any = None
        self._started = False
        self._closed = False
        self._pending_ice: list[dict] = []
        self._remote_set = False
        self._retry_task: Optional[asyncio.Task] = None
        self._send_task: Optional[asyncio.Task] = None
        self.outgoing: Optional[Transfer] = None
        self.incoming: Optional[Transfer] = None
        self._in_header = False
        self._in_file = None
        self._in_path: Optional[Path] = None
        self._in_part: Optional[Path] = None
        self._in_bytes = 0
        self._last_progress_sent = 0.0
        self._last_progress_value = -1.0

    # ------------------------------------------------------------- lifecycle

    def start_caller(self) -> None:
        if self._started or self._closed:
            return
        self._started = True
        self.info.connecting = True
        asyncio.create_task(self._make_offer())

    def _room(self) -> tuple[Optional[str], Optional[str]]:
        for room_type in ROOM_PRIORITY:
            if room_type in self.info.rooms:
                return room_type, self.info.rooms[room_type]
        return None, None

    def _new_pc(self) -> RTCPeerConnection:
        cfg = self.client.rtc_config()
        pc = RTCPeerConnection(cfg)
        pc.on("icecandidate", self._on_ice)
        pc.on("connectionstatechange", self._on_connection_state)
        pc.on("datachannel", self._on_datachannel)
        self.pc = pc
        self._remote_set = False
        self._pending_ice.clear()
        return pc

    async def _make_offer(self) -> None:
        if self._closed:
            return
        try:
            pc = self._new_pc()
            channel = pc.createDataChannel("data-channel", ordered=True)
            self._bind_channel(channel)
            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)
            local = pc.localDescription
            self._send_signal({"sdp": {"type": local.type, "sdp": local.sdp}})
        except Exception as exc:  # noqa: BLE001
            log.warning("offer with %s failed: %s", self.info.id, exc)
            self._fail(str(exc))
            self._schedule_retry()

    def _on_datachannel(self, channel) -> None:
        if self._closed:
            return
        self._bind_channel(channel)

    def _bind_channel(self, channel) -> None:
        self.channel = channel
        channel.on("open", self._on_open)
        channel.on("message", self._on_message)
        channel.on("close", self._on_close)
        # aiortc marks the callee's channel open before firing "datachannel",
        # so the "open" listener above never sees it. Handle that case now.
        if getattr(channel, "readyState", "") == "open":
            self._on_open()

    def _on_open(self) -> None:
        if self.info.connected:
            return
        self.info.connected = True
        self.info.connecting = False
        self.info.failed = False
        self.info.last_seen = time.time()
        log.info("channel open with %s (caller=%s)", self.info.display_name, self.is_caller)
        self._send_json({"type": "display-name-changed", "displayName": self.client.config.display_name})
        self.client.on_event("dirty")

    def _on_close(self) -> None:
        self.info.connected = False
        self._update_transfers_on_close()
        self.client.on_event("dirty")
        if not self._closed and self.is_caller:
            self._schedule_retry()

    def _on_connection_state(self) -> None:
        state = self.pc.connectionState if self.pc else "closed"
        log.info("connection state %s: %s", self.info.display_name, state)
        if state in ("failed", "disconnected", "closed"):
            self.info.connected = False
            self.info.connecting = False
            if state == "failed":
                self.info.failed = True
            self.client.on_event("dirty")
            if self._closed:
                return
            if state in ("failed", "closed"):
                self._close_pc()
            if self.is_caller:
                self._schedule_retry()

    def _schedule_retry(self) -> None:
        if self._closed or self._retry_task or not self.is_caller:
            return
        if self.info.connected or self.info.id not in self.client.peers:
            return
        self._retry_task = asyncio.create_task(self._retry_loop())

    async def _retry_loop(self) -> None:
        try:
            while not self._closed and self.info.id in self.client.peers:
                await asyncio.sleep(8.0)
                if self.info.connected and self.channel and self.channel.readyState == "open":
                    return
                if self._closed:
                    return
                if self.pc is not None and self.pc.connectionState in ("new", "connecting"):
                    # Still negotiating; give it another interval.
                    continue
                log.info("retrying connection to %s", self.info.display_name)
                self._close_pc()
                await self._make_offer()
                if self.info.connected:
                    return
        finally:
            self._retry_task = None

    def _close_pc(self) -> None:
        if self.pc is not None:
            try:
                asyncio.create_task(self.pc.close())
            except Exception:
                pass
            self.pc = None
        self.channel = None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._retry_task:
            self._retry_task.cancel()
            self._retry_task = None
        if self._send_task:
            self._send_task.cancel()
            self._send_task = None
        self._update_transfers_on_close()
        self.info.connected = False
        self._close_pc()

    def _fail(self, message: str) -> None:
        self.info.connecting = False
        self.info.failed = True
        self.client.on_event("dirty")

    # --------------------------------------------------------------- signals

    def _send_signal(self, payload: dict) -> None:
        room_type, room_id = self._room()
        message = {"type": "signal", "to": self.info.id}
        if room_type and room_id:
            message["roomType"] = room_type
            message["roomId"] = room_id
        message.update(payload)
        self.client.send(message)

    def _on_ice(self, candidate: Optional[RTCIceCandidate]) -> None:
        if candidate is None:
            return
        try:
            sdp = candidate_to_sdp(candidate)
        except Exception:
            return
        self._send_signal(
            {
                "ice": {
                    "candidate": sdp,
                    "sdpMid": candidate.sdpMid or "0",
                    "sdpMLineIndex": candidate.sdpMLineIndex or 0,
                }
            }
        )

    @staticmethod
    def _fingerprint(sdp_text: str) -> str:
        for line in sdp_text.splitlines():
            if line.startswith("a=fingerprint:"):
                return line
        return ""

    async def handle_signal(self, message: dict) -> None:
        if self._closed:
            return
        if "sdp" in message and message["sdp"]:
            sdp = message["sdp"]
            log.info("SDP %s from %s (caller=%s)", sdp.get("type"), self.info.display_name, self.is_caller)
            try:
                if sdp.get("type") == "offer" and self.pc is not None:
                    closed = self.pc.signalingState == "closed" or self.pc.connectionState in ("closed", "failed")
                    fresh = False
                    if self.pc.remoteDescription is not None:
                        old_fp = self._fingerprint(self.pc.remoteDescription.sdp)
                        new_fp = self._fingerprint(str(sdp.get("sdp") or ""))
                        fresh = bool(old_fp and new_fp and old_fp != new_fp)
                    if closed or fresh:
                        # The other side built a new peer connection (its
                        # retry); this offer is not a renegotiation.
                        self._close_pc()
                if self.pc is None:
                    self._new_pc()
                await self.pc.setRemoteDescription(
                    RTCSessionDescription(sdp=sdp.get("sdp", ""), type=sdp.get("type", "offer"))
                )
                if sdp.get("type") == "offer":
                    answer = await self.pc.createAnswer()
                    await self.pc.setLocalDescription(answer)
                    local = self.pc.localDescription
                    self._send_signal({"sdp": {"type": local.type, "sdp": local.sdp}})
                self.info.connecting = True
                self._remote_set = True
                for ice in self._pending_ice:
                    await self._add_ice(ice)
                self._pending_ice.clear()
                self.client.on_event("dirty")
            except Exception as exc:  # noqa: BLE001
                log.warning("SDP with %s failed: %s", self.info.id, exc)
                self._fail(str(exc))
        elif "ice" in message and message["ice"]:
            log.debug("ICE from %s (buffered=%s)", self.info.display_name, bool(self.pc is None or not self._remote_set))
            if self.pc is None or not self._remote_set:
                self._pending_ice.append(message["ice"])
            else:
                await self._add_ice(message["ice"])

    async def _add_ice(self, ice: dict) -> None:
        raw = ice.get("candidate") or ""
        if not raw:
            return
        try:
            candidate = candidate_from_sdp(raw)
            candidate.sdpMid = ice.get("sdpMid") or "0"
            candidate.sdpMLineIndex = ice.get("sdpMLineIndex") or 0
            assert self.pc is not None
            await self.pc.addIceCandidate(candidate)
        except Exception as exc:  # noqa: BLE001
            log.debug("bad ICE candidate from %s: %s", self.info.id, exc)

    # --------------------------------------------------------------- sending

    def _send_json(self, obj: dict) -> None:
        if not self.channel or getattr(self.channel, "readyState", "") != "open":
            raise ConnectionError("data channel is not open")
        self.channel.send(json.dumps(obj))

    async def _send_bytes(self, data: bytes) -> None:
        if not self.channel or getattr(self.channel, "readyState", "") != "open":
            raise ConnectionError("data channel is not open")
        self.channel.send(data)
        await asyncio.sleep(0)

    def send_text(self, text: str) -> None:
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        self._send_json({"type": "text", "text": payload})
        self.client.on_event("text_sent", peer=self.info)

    def send_display_name(self) -> None:
        if self.channel and getattr(self.channel, "readyState", "") == "open":
            self._send_json(
                {"type": "display-name-changed", "displayName": self.client.config.display_name}
            )

    async def request_files(self, paths: list[Path]) -> None:
        if self.outgoing and self.outgoing.active:
            self.client.on_event("toast", text="A transfer to this device is already running", kind="error")
            return
        files: list[FileMeta] = []
        for path in paths:
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if path.is_file():
                files.append(FileMeta(basename(path), size, file_mime(path), path))
        if not files:
            self.client.on_event("toast", text="No readable files selected", kind="error")
            return
        total = sum(f.size for f in files)
        transfer = Transfer(
            peer_id=self.info.id,
            peer_name=self.info.display_name,
            direction="send",
            files=files,
            total=total,
            status="requesting",
        )
        self.outgoing = transfer
        self.client.transfers[self.info.id] = transfer
        self.client.on_event("transfer", transfer=transfer)
        self.client.on_event("dirty")
        header = [{"name": f.name, "mime": f.mime, "size": f.size} for f in files]
        thumbnail = ""
        if files[0].mime.startswith("image/") and files[0].path is not None:
            thumbnail = self._thumbnail(files[0].path)
        try:
            self._send_json(
                {
                    "type": "request",
                    "header": header,
                    "totalSize": total,
                    "imagesOnly": all(f.mime.startswith("image/") for f in files),
                    "thumbnailDataUrl": thumbnail,
                }
            )
        except Exception as exc:  # noqa: BLE001
            self._finish(transfer, "failed", str(exc))
            return
        try:
            await asyncio.wait_for(transfer.response_event.wait(), REQUEST_TIMEOUT)
        except asyncio.TimeoutError:
            self._finish(transfer, "failed", "The other device did not answer")
            return
        if not transfer.accepted:
            self._finish(transfer, "declined", "Declined by the other device")
            return
        transfer.status = "sending"
        transfer.started_at = time.monotonic()
        self.client.on_event("transfer", transfer=transfer)
        self._send_task = asyncio.create_task(self._send_all(transfer))

    @staticmethod
    def _thumbnail(path: Path) -> str:
        try:
            with Image.open(path) as image:
                image.thumbnail((320, 320))
                if image.mode not in ("RGB", "L"):
                    image = image.convert("RGB")
                buffer = io.BytesIO()
                image.save(buffer, "JPEG", quality=80)
            data = buffer.getvalue()
            if len(data) > 45_000:  # keep the request inside one SCTP message
                return ""
            return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
        except Exception:
            return ""

    async def _send_all(self, transfer: Transfer) -> None:
        try:
            for index, meta in enumerate(transfer.files):
                assert meta.path is not None
                transfer.current_index = index
                transfer.current_name = meta.name
                transfer.current_done = 0
                transfer.current_size = meta.size
                self.client.on_event("dirty")
                self._send_json({"type": "header", "size": meta.size, "name": meta.name, "mime": meta.mime})
                partition_bytes = 0
                with open(meta.path, "rb") as handle:
                    while True:
                        chunk = handle.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        await self._send_bytes(chunk)
                        n = len(chunk)
                        transfer.done += n
                        transfer.current_done += n
                        partition_bytes += n
                        self.client.transfers_maybe_dirty(transfer)
                        if transfer.done >= transfer.total:
                            break
                        if partition_bytes >= PARTITION_SIZE:
                            log.info("send partition at %s", transfer.done)
                            self._send_json({"type": "partition", "offset": transfer.done})
                            partition_bytes = 0
                            transfer.partition_event.clear()
                            try:
                                await asyncio.wait_for(transfer.partition_event.wait(), 60)
                                log.info("partition acked at %s", transfer.done)
                            except asyncio.TimeoutError:
                                raise RuntimeError("Transfer stalled")
                # The receiver acknowledges each complete file.
                log.info("waiting for file ack %s", meta.name)
                transfer.file_event.clear()
                try:
                    await asyncio.wait_for(transfer.file_event.wait(), 120)
                    log.info("file acked %s", meta.name)
                except asyncio.TimeoutError:
                    raise RuntimeError("The other device did not confirm the file")
                transfer.current_index = -1
                transfer.current_name = ""
                self.client.on_event("dirty")
            self._finish(transfer, "done", "")
            self.client.on_event("toast", text=f"Sent to {transfer.peer_name}", kind="success")
        except asyncio.CancelledError:
            self._finish(transfer, "cancelled", "Cancelled")
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("send to %s failed: %s", transfer.peer_name, exc)
            self._finish(transfer, "failed", str(exc))

    def _finish(self, transfer: Transfer, status: str, error: str) -> None:
        if transfer.status in ("done", "failed", "declined", "cancelled"):
            return
        transfer.status = status
        transfer.error = error
        transfer.finished_at = time.monotonic()
        if self.outgoing is transfer:
            self.outgoing = None
        if self.incoming is transfer and status != "done":
            self._close_in_file(remove=True)
            self.incoming = None
        if status == "declined":
            self.client.on_event("toast", text=error or "Transfer declined", kind="error")
        self.client.on_event("transfer", transfer=transfer)
        self.client.on_event("dirty")

    def _update_transfers_on_close(self) -> None:
        for transfer in (self.outgoing, self.incoming):
            if transfer and transfer.active:
                self._finish(transfer, "failed", "Device disconnected")

    # ------------------------------------------------------------- receiving

    def _on_message(self, message: Any) -> None:
        if isinstance(message, bytes):
            self._on_chunk(message)
            return
        try:
            data = json.loads(message)
        except (ValueError, TypeError):
            return
        self._on_json(data)

    def _on_json(self, data: dict) -> None:
        kind = data.get("type")
        if kind == "request":
            self._on_request(data)
        elif kind == "header":
            self._on_header(data)
        elif kind == "partition":
            log.info("recv partition offset=%s incoming=%s", data.get("offset"), self.incoming.status if self.incoming else None)
            if self.incoming and self.incoming.status == "receiving":
                try:
                    self._send_json({"type": "partition-received", "offset": data.get("offset", 0)})
                except Exception:
                    pass
        elif kind == "partition-received":
            if self.outgoing:
                self.outgoing.partition_event.set()
        elif kind == "progress":
            if self.outgoing:
                try:
                    self.outgoing.done = max(self.outgoing.done, int(float(data.get("progress", 0)) * self.outgoing.total))
                except (ValueError, TypeError):
                    pass
                self.client.on_event("dirty")
        elif kind == "files-transfer-response":
            if self.outgoing:
                self.outgoing.accepted = bool(data.get("accepted"))
                self.outgoing.response_event.set()
                if not self.outgoing.accepted:
                    reason = data.get("reason") or "Declined by the other device"
                    self._finish(self.outgoing, "declined", reason)
        elif kind == "file-transfer-complete":
            if self.outgoing:
                self.outgoing.file_event.set()
        elif kind == "message-transfer-complete":
            self.client.on_event("dirty")
        elif kind == "text":
            self._on_text(data)
        elif kind == "display-name-changed":
            name = plain_label(str(data.get("displayName") or "")).strip()
            if name:
                self.info.display_name = name[:64]
                self.info.name_from_channel = True
                self.client.on_event("peer_name", peer=self.info)
                self.client.on_event("dirty")

    def _on_request(self, data: dict) -> None:
        if self.incoming and self.incoming.active:
            try:
                self._send_json({"type": "files-transfer-response", "accepted": False})
            except Exception:
                pass
            return
        header = data.get("header")
        if not isinstance(header, list) or not header:
            return
        files: list[FileMeta] = []
        for item in header[:200]:
            if not isinstance(item, dict):
                continue
            try:
                size = int(item.get("size", 0))
            except (TypeError, ValueError):
                continue
            if size < 0:
                continue
            files.append(
                FileMeta(
                    sanitize_filename(str(item.get("name") or "download")),
                    size,
                    plain_label(str(item.get("mime") or "application/octet-stream")),
                )
            )
        if not files:
            return
        total = sum(f.size for f in files)
        directory = self.client.config.downloads
        if not ensure_dir(directory):
            self._decline_request("Cannot write to the download folder")
            return
        try:
            free = shutil.disk_usage(directory).free
            if total > max(0, free - 16 * 1024 * 1024):
                self._decline_request("Not enough free space on the device")
                return
        except OSError:
            pass
        thumbnail = data.get("thumbnailDataUrl")
        transfer = Transfer(
            peer_id=self.info.id,
            peer_name=self.info.display_name,
            direction="receive",
            files=files,
            total=total,
            status="waiting",
            thumbnail_data_url=thumbnail if isinstance(thumbnail, str) and len(thumbnail) <= 300_000 else "",
        )
        self.incoming = transfer
        self.client.transfers[self.info.id] = transfer

        auto = self.client.config.auto_accept_paired and self.info.paired
        if auto:
            self.client.on_event(
                "toast",
                text=f"Auto-accepting from {self.info.display_name}",
                kind="info",
            )
            self.respond(transfer, True)
        else:
            self.client.on_event("request", transfer=transfer)
            asyncio.create_task(self._expire_request(transfer))
        self.client.on_event("dirty")

    async def _expire_request(self, transfer: Transfer) -> None:
        await asyncio.sleep(180)
        if transfer.status == "waiting":
            self.respond(transfer, False)
            self.client.on_event("toast", text="Transfer request expired", kind="error")

    def _decline_request(self, reason: str) -> None:
        try:
            self._send_json(
                {"type": "files-transfer-response", "accepted": False, "reason": reason}
            )
        except Exception:
            pass
        self.client.on_event("toast", text=reason, kind="error")

    def respond(self, transfer: Transfer, accepted: bool) -> None:
        if transfer is not self.incoming or transfer.status != "waiting":
            return
        try:
            self._send_json({"type": "files-transfer-response", "accepted": accepted})
        except Exception as exc:  # noqa: BLE001
            self._finish(transfer, "failed", str(exc))
            return
        if not accepted:
            self._finish(transfer, "declined", "Declined")
            return
        transfer.status = "receiving"
        transfer.started_at = time.monotonic()
        self.client.on_event("transfer", transfer=transfer)
        self.client.on_event("dirty")

    def _on_header(self, data: dict) -> None:
        transfer = self.incoming
        if not transfer or transfer.status != "receiving":
            return
        index = transfer.current_index + 1
        if index >= len(transfer.files):
            return
        meta = transfer.files[index]
        try:
            expected_size = int(data.get("size", meta.size))
        except (TypeError, ValueError):
            expected_size = meta.size
        if expected_size != meta.size:
            # Do not trust a changed size mid-transfer.
            self._finish(transfer, "failed", "File size did not match the request")
            return
        directory = self.client.config.downloads
        if not ensure_dir(directory):
            self._finish(transfer, "failed", "Cannot write to the download folder")
            return
        opened = self._open_incoming(directory, meta.name)
        if opened is None:
            self._finish(transfer, "failed", "Cannot save the incoming file")
            return
        final, part, handle = opened
        self._in_file = handle
        self._in_path = final
        self._in_part = part
        self._in_bytes = 0
        transfer.current_index = index
        transfer.current_name = meta.name
        transfer.current_done = 0
        transfer.current_size = expected_size
        log.info("recv header %s size=%s", meta.name, expected_size)
        self._last_progress_value = -1.0
        self.client.on_event("dirty")
        if expected_size == 0:
            self._complete_file(transfer)

    @staticmethod
    def _open_incoming(directory: Path, name: str):
        """Atomically reserve a .part file so two peers cannot collide."""
        base = sanitize_filename(name)
        stem, suffix = Path(base).stem, Path(base).suffix
        for index in range(1000):
            final = directory / (base if index == 0 else f"{stem} ({index}){suffix}")
            part = final.with_name(final.name + ".part")
            try:
                fd = os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except OSError as exc:
                if exc.errno in (errno.EEXIST, errno.EISDIR):
                    continue
                return None
            if final.exists():  # created by someone else; try the next name
                os.close(fd)
                try:
                    part.unlink()
                except OSError:
                    pass
                continue
            try:
                return final, part, os.fdopen(fd, "wb")
            except OSError:
                os.close(fd)
                return None
        return None

    def _on_chunk(self, chunk: bytes) -> None:
        transfer = self.incoming
        if not transfer or transfer.status != "receiving" or self._in_file is None:
            return
        try:
            self._in_file.write(chunk)
        except OSError as exc:
            self._finish(transfer, "failed", f"Write failed: {exc}")
            self._close_in_file(remove=True)
            return
        n = len(chunk)
        self._in_bytes += n
        transfer.done += n
        transfer.current_done += n
        meta = transfer.files[transfer.current_index]
        progress = transfer.done / transfer.total if transfer.total else 0
        now = time.monotonic()
        if progress - self._last_progress_value >= 0.005 or now - self._last_progress_sent >= 0.5:
            self._last_progress_value = progress
            self._last_progress_sent = now
            try:
                self._send_json({"type": "progress", "progress": progress})
            except Exception:
                pass
        self.client.transfers_maybe_dirty(transfer)
        if self._in_bytes >= meta.size:
            self._complete_file(transfer)

    def _complete_file(self, transfer: Transfer) -> None:
        meta = transfer.files[transfer.current_index]
        part = self._in_part
        final = self._in_path
        self._close_in_file(remove=False)
        if part is not None and final is not None:
            try:
                size = part.stat().st_size
            except OSError:
                size = 0
            if size != meta.size:
                try:
                    part.unlink()
                except OSError:
                    pass
                self._finish(transfer, "failed", "Received file had the wrong size")
                return
            try:
                part.replace(final)
            except OSError as exc:
                self._finish(transfer, "failed", f"Cannot save file: {exc}")
                return
            transfer.received_paths.append(final)
            log.info("recv file complete %s", final.name)
            self.client.on_event("file_received", path=final, peer=self.info)
        try:
            self._send_json({"type": "file-transfer-complete"})
        except Exception:
            pass
        # Reset per-file state; the next header starts the next file.
        self._in_file = None
        self._in_path = None
        self._in_part = None
        if transfer.current_index + 1 >= len(transfer.files):
            transfer.done = transfer.total
            self._finish(transfer, "done", "")
            self.client.on_event(
                "toast",
                text=f"Received {len(transfer.files)} file(s) from {transfer.peer_name}",
                kind="success",
            )
        else:
            self.client.on_event("dirty")

    def _close_in_file(self, remove: bool) -> None:
        if self._in_file is not None:
            try:
                self._in_file.close()
            except OSError:
                pass
            self._in_file = None
        if remove and self._in_part is not None:
            try:
                self._in_part.unlink()
            except OSError:
                pass
            self._in_part = None
            self._in_path = None

    def _on_text(self, data: dict) -> None:
        raw = data.get("text") or ""
        try:
            text = base64.b64decode(str(raw)).decode("utf-8", "replace")
        except Exception:
            return
        self.client.on_event("text", peer=self.info, text=text)
        try:
            self._send_json({"type": "message-transfer-complete"})
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Signaling client
# ---------------------------------------------------------------------------


class PairDropClient:
    def __init__(self, config: Config, on_event: Callable[..., None]) -> None:
        self.config = config
        self.on_event = on_event
        self.peers: dict[str, PeerConnection] = {}
        self.transfers: dict[str, Transfer] = {}
        self.pending_pair_secret: Optional[str] = None
        self.pair_code: Optional[str] = None
        self.room_id: Optional[str] = None
        self._ignored: set[str] = set()
        self.status = "offline"
        self.status_message = ""
        self.peer_id = ""
        self.server_display_name = ""
        self.ws = None
        self._stop = asyncio.Event()
        self._task: Optional[asyncio.Task] = None
        self._rtc_servers: list[dict] = [{"urls": "stun:stun.l.google.com:19302"}]
        self._ws_fallback = False
        self._joined = False
        self._session_active = False
        self._outbox: asyncio.Queue[str] = asyncio.Queue()
        self._writer_task: Optional[asyncio.Task] = None
        self._signal_tasks: set[asyncio.Task] = set()
        self._last_transfer_bump: dict[str, float] = {}

    # ------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        for task in list(self._signal_tasks):
            task.cancel()
        self._signal_tasks.clear()
        await self._close_peers()
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass

    async def reconnect(self) -> None:
        """Restart the signaling loop so a new server URL takes effect now."""
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
        await self._close_peers()
        if self._stop.is_set():
            return
        self._set_status("connecting", "Connecting…")
        self._task = asyncio.create_task(self._run())

    def rtc_config(self) -> RTCConfiguration:
        servers = []
        for item in self._rtc_servers:
            try:
                urls = item.get("urls")
                if not urls:
                    continue
                servers.append(
                    RTCIceServer(
                        urls=urls,
                        username=item.get("username"),
                        credential=item.get("credential"),
                    )
                )
            except Exception:
                continue
        if not servers:
            servers = [RTCIceServer(urls="stun:stun.l.google.com:19302")]
        return RTCConfiguration(iceServers=servers)

    async def _run(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            try:
                await self._session()
                backoff = 2.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.info("signaling disconnected: %s", exc)
            if self._stop.is_set():
                break
            self._set_status("offline", "Reconnecting…")
            await self._close_peers()
            try:
                await asyncio.wait_for(self._stop.wait(), backoff)
                break
            except asyncio.TimeoutError:
                backoff = min(30.0, backoff * 1.6)

    async def _session(self) -> None:
        server = self.config.server
        cfg = await self._fetch_config(server)
        signaling = cfg.get("signalingServer") if isinstance(cfg, dict) else None
        url = self._ws_url(server, signaling)
        log.info("connecting to %s", url)
        self._set_status("connecting", "Connecting…")
        self._joined = False
        async with websockets.connect(
            url,
            open_timeout=12,
            close_timeout=3,
            ping_interval=None,
            max_size=None,
        ) as ws:
            self.ws = ws
            self._session_active = True
            self._outbox = asyncio.Queue()
            self._writer_task = asyncio.create_task(self._writer(ws))
            try:
                async for raw in ws:
                    try:
                        message = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    await self._handle(message)
            finally:
                self._session_active = False
                self.ws = None
                if self._writer_task:
                    self._writer_task.cancel()
                    self._writer_task = None
            raise ConnectionError("signaling server closed the connection")

    async def _writer(self, ws) -> None:
        while True:
            message = await self._outbox.get()
            try:
                await ws.send(message)
            except Exception:
                return

    async def _fetch_config(self, server: str) -> dict:
        def work() -> dict:
            try:
                with urlopen(server.rstrip("/") + "/config", timeout=6) as response:
                    return json.loads(response.read().decode("utf-8"))
            except Exception:
                return {}

        return await asyncio.to_thread(work)

    @staticmethod
    def _ws_url(server: str, signaling: Optional[str] = None) -> str:
        parts = urlsplit(server)
        scheme = "wss" if parts.scheme == "https" else "ws"
        if signaling:
            path = signaling.strip()
            if path.startswith(("ws://", "wss://")):
                base = urlsplit(path)
                scheme = base.scheme
                netloc = base.netloc
                prefix = base.path
            else:
                netloc = path.split("/", 1)[0]
                prefix = "/" + path.split("/", 1)[1] if "/" in path else ""
            url = urlunsplit((scheme, netloc, prefix.rstrip("/") + "/server", "", ""))
        else:
            url = urlunsplit(
                (scheme, parts.netloc, parts.path.rstrip("/") + "/server", "", "")
            )
        return url + "?" + urlencode([("webrtc_supported", "true")])

    def _set_status(self, status: str, message: str = "") -> None:
        self.status = status
        self.status_message = message
        self.on_event("dirty")
        self.on_event("status", status=status, message=message)

    async def _close_peers(self) -> None:
        for task in list(self._signal_tasks):
            task.cancel()
        self._signal_tasks.clear()
        for peer in list(self.peers.values()):
            peer.close()
        self.peers.clear()
        for transfer in self.transfers.values():
            if transfer.active:
                transfer.status = "failed"
                transfer.error = "Disconnected"
                transfer.finished_at = time.monotonic()
        self.transfers.clear()
        self.room_id = None
        self.pair_code = None
        self.pending_pair_secret = None
        self._ignored.clear()
        self.on_event("dirty")

    # ------------------------------------------------------------- receiving

    async def _handle(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "ping":
            self.send({"type": "pong"})
        elif kind == "ws-config":
            conf = message.get("wsConfig") or {}
            servers = conf.get("rtcConfig", {}).get("iceServers")
            if isinstance(servers, list) and servers:
                self._rtc_servers = servers
            self._ws_fallback = bool(conf.get("wsFallback"))
        elif kind == "display-name":
            self.peer_id = str(message.get("peerId") or "")
            self.server_display_name = plain_label(str(message.get("displayName") or ""))
            self._set_status("online", "Online")
            if not self._joined:
                self._joined = True
                self.send({"type": "join-ip-room"})
                if self.config.room_secrets:
                    self.send({"type": "room-secrets", "roomSecrets": self.config.room_secrets})
        elif kind == "peers":
            room_type = message.get("roomType") or "ip"
            room_id = message.get("roomId") or ""
            if room_type == "public-id" and room_id:
                self.room_id = room_id
            peers = message.get("peers") or []
            log.info("peers in %s: %d", room_type, len(peers))
            for info in peers:
                self._add_peer(info, room_type, room_id, caller=True)
            self.on_event("dirty")
        elif kind == "peer-joined":
            info = message.get("peer") or {}
            room_type = message.get("roomType") or "ip"
            room_id = message.get("roomId") or ""
            if room_type == "public-id" and room_id:
                self.room_id = room_id
            log.info("peer joined %s", room_type)
            self._add_peer(info, room_type, room_id, caller=False)
        elif kind == "peer-left":
            self._peer_left(message)
        elif kind == "signal":
            # Keep the signaling receive loop free to answer keepalive pings.
            task = asyncio.create_task(self._signal(message))
            self._signal_tasks.add(task)
            task.add_done_callback(self._signal_done)
        elif kind == "pair-device-initiated":
            self.pending_pair_secret = str(message.get("roomSecret") or "")
            self.pair_code = str(message.get("pairKey") or "")
            self.on_event("pair", status="initiated", code=self.pair_code)
            self.on_event("dirty")
        elif kind == "pair-device-joined":
            secret = str(message.get("roomSecret") or "")
            if secret:
                self.config.add_secret(secret)
                self.pending_pair_secret = None
                self.pair_code = None
                self.send({"type": "room-secrets", "roomSecrets": [secret]})
                peer_id = message.get("peerId")
                peer = self.peers.get(str(peer_id))
                name = peer.info.display_name if peer else "the other device"
                self.on_event("pair", status="joined", peer_name=name)
            self.on_event("dirty")
        elif kind == "pair-device-join-key-invalid":
            self.on_event("pair", status="error", message="Invalid or expired code")
            self.on_event("dirty")
        elif kind == "pair-device-canceled":
            self._discard_pending_pair()
            self.on_event("pair", status="canceled")
            self.on_event("dirty")
        elif kind == "join-key-rate-limit":
            self.on_event("pair", status="error", message="Too many attempts — wait a moment")
            self.on_event("dirty")
        elif kind == "public-room-created":
            self.room_id = str(message.get("roomId") or "")
            self.on_event("room", status="created", room_id=self.room_id)
            self.on_event("dirty")
        elif kind == "public-room-id-invalid":
            self.room_id = None
            self.on_event("room", status="invalid", room_id=str(message.get("publicRoomId") or ""))
            self.on_event("dirty")
        elif kind == "public-room-left":
            self.room_id = None
            self.on_event("room", status="left")
            self.on_event("dirty")
        elif kind == "secret-room-deleted":
            secret = str(message.get("roomSecret") or "")
            self.config.remove_secret(secret)
            self._drop_room("secret", secret)
            self.on_event("dirty")
        elif kind == "room-secret-regenerated":
            old = str(message.get("oldRoomSecret") or "")
            new = str(message.get("newRoomSecret") or "")
            if old and new:
                self.config.remove_secret(old)
                self.config.add_secret(new)
                self.send({"type": "room-secrets", "roomSecrets": [new]})
            self.on_event("dirty")
        else:
            log.debug("ignored server message: %s", kind)

    def _add_peer(self, info: dict, room_type: str, room_id: str, caller: bool) -> None:
        peer_id = str(info.get("id") or "")
        if not peer_id or peer_id in self._ignored:
            return
        existing = self.peers.get(peer_id)
        if existing:
            existing.info.rooms[room_type] = room_id
            existing.info.update_from(info)
            if not existing.info.connected and existing.is_caller:
                existing._schedule_retry()
            self.on_event("dirty")
            return
        peer_info = PeerInfo(id=peer_id)
        peer_info.update_from(info)
        peer_info.rooms[room_type] = room_id
        if not peer_info.rtc_supported and not self._ws_fallback:
            peer_info.connecting = False
            peer_info.failed = True
            self.peers[peer_id] = PeerConnection(self, peer_info, caller, room_type, room_id)
            self.on_event(
                "toast",
                text="That device does not support WebRTC transfers",
                kind="error",
            )
            self.on_event("dirty")
            return
        peer = PeerConnection(self, peer_info, caller, room_type, room_id)
        self.peers[peer_id] = peer
        if caller:
            peer.start_caller()
        else:
            peer.info.connecting = True
        self.on_event("dirty")

    def _signal_done(self, task: asyncio.Task) -> None:
        self._signal_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            log.warning("signal handling failed: %s", exc)

    async def _signal(self, message: dict) -> None:
        if not self._session_active:
            return
        sender = message.get("sender") or {}
        peer_id = str(sender.get("id") or "")
        if not peer_id or peer_id in self._ignored:
            return
        peer = self.peers.get(peer_id)
        if peer is None:
            info = {"id": peer_id, "rtcSupported": sender.get("rtcSupported", True)}
            self._add_peer(
                info,
                str(message.get("roomType") or "ip"),
                str(message.get("roomId") or ""),
                caller=False,
            )
            peer = self.peers.get(peer_id)
        if peer:
            room_type = str(message.get("roomType") or "")
            room_id = str(message.get("roomId") or "")
            if room_type and room_id:
                peer.info.rooms[room_type] = room_id
            await peer.handle_signal(message)

    def _peer_left(self, message: dict) -> None:
        peer_id = str(message.get("peerId") or "")
        room_type = str(message.get("roomType") or "")
        room_id = str(message.get("roomId") or "")
        peer = self.peers.get(peer_id)
        if not peer:
            self._ignored.discard(peer_id)
            return
        if room_type:
            current = peer.info.rooms.get(room_type)
            if current is None or not room_id or current == room_id:
                peer.info.rooms.pop(room_type, None)
        if message.get("disconnect") or not peer.info.rooms:
            peer.close()
            self.peers.pop(peer_id, None)
            transfer = self.transfers.get(peer_id)
            if transfer and transfer.active:
                transfer.status = "failed"
                transfer.error = "Device left"
                transfer.finished_at = time.monotonic()
            self.on_event("dirty")
        else:
            self.on_event("dirty")

    def _drop_room(self, room_type: str, room_id: str) -> None:
        for peer in list(self.peers.values()):
            if peer.info.rooms.get(room_type) == room_id:
                peer.info.rooms.pop(room_type, None)
                if not peer.info.rooms:
                    peer.close()
                    self.peers.pop(peer.id, None)

    # ---------------------------------------------------------------- public

    def send(self, message: dict) -> None:
        if self.ws is None:
            return
        try:
            self._outbox.put_nowait(json.dumps(message))
        except Exception:
            pass

    def transfers_maybe_dirty(self, transfer: Transfer) -> None:
        now = time.monotonic()
        last = self._last_transfer_bump.get(transfer.peer_id, 0.0)
        if now - last >= 0.12 or transfer.done >= transfer.total:
            self._last_transfer_bump[transfer.peer_id] = now
            self.on_event("dirty")

    def set_display_name(self, name: str) -> None:
        name = plain_label(name).strip()[:64]
        if not name:
            return
        self.config.display_name = name
        self.config.save()
        for peer in self.peers.values():
            try:
                peer.send_display_name()
            except Exception:
                pass
        self.on_event("dirty")

    def _online(self) -> bool:
        return self.ws is not None and self.status == "online"

    def pair_initiate(self) -> None:
        if not self._online():
            self.on_event("toast", text="Not connected to the PairDrop server", kind="error")
            self.on_event("pair", status="error", message="Not connected")
            return
        self.send({"type": "pair-device-initiate"})

    def pair_join(self, code: str) -> None:
        code = "".join(ch for ch in code if ch.isdigit())
        if len(code) != 6:
            self.on_event("pair", status="error", message="Enter the 6-digit code")
            return
        if not self._online():
            self.on_event("toast", text="Not connected to the PairDrop server", kind="error")
            return
        self.send({"type": "pair-device-join", "pairKey": code})

    def pair_cancel(self) -> None:
        self.send({"type": "pair-device-cancel"})
        self._discard_pending_pair()
        self.on_event("pair", status="canceled")

    def _discard_pending_pair(self) -> None:
        secret = self.pending_pair_secret
        self.pending_pair_secret = None
        self.pair_code = None
        if secret:
            self.send({"type": "room-secrets-deleted", "roomSecrets": [secret]})

    def create_room(self) -> None:
        if not self._online():
            self.on_event("toast", text="Not connected to the PairDrop server", kind="error")
            return
        self.send({"type": "create-public-room"})

    def join_room(self, room_id: str) -> None:
        room_id = "".join(ch for ch in room_id.strip().lower() if ch.isalnum() or ch in "-_")[:32]
        if not room_id:
            self.on_event("room", status="invalid", room_id="")
            return
        if not self._online():
            self.on_event("toast", text="Not connected to the PairDrop server", kind="error")
            return
        # The server does not acknowledge a successful join (it only sends an
        # error for a missing room), so show it optimistically.
        self.room_id = room_id
        self.on_event("room", status="joining", room_id=room_id)
        self.send({"type": "join-public-room", "publicRoomId": room_id, "createIfInvalid": False})

    def leave_room(self) -> None:
        self.send({"type": "leave-public-room"})
        self.room_id = None
        self.on_event("dirty")

    def forget_peer(self, peer_id: str) -> bool:
        """Drop just this device's pairing secret, keeping every other one."""
        peer = self.peers.get(peer_id)
        if peer is None:
            return False
        secret = peer.info.rooms.get("secret")
        if not secret:
            return False
        self.config.remove_secret(secret)
        self.send({"type": "room-secrets-deleted", "roomSecrets": [secret]})
        peer.info.rooms.pop("secret", None)
        if not peer.info.rooms:
            peer.close()
            self.peers.pop(peer_id, None)
        self.on_event("dirty")
        return True

    def forget_all_secrets(self) -> None:
        old = self.config.clear_secrets()
        if old:
            self.send({"type": "room-secrets-deleted", "roomSecrets": old})
        for peer in list(self.peers.values()):
            if "secret" in peer.info.rooms:
                peer.info.rooms.pop("secret", None)
                if not peer.info.rooms:
                    peer.close()
                    self.peers.pop(peer.id, None)
        self.on_event("dirty")

    # -------------------------------------------------------------- transfers

    def peer(self, peer_id: str) -> Optional[PeerConnection]:
        return self.peers.get(peer_id)

    def disconnect_peer(self, peer_id: str) -> None:
        peer = self.peers.pop(peer_id, None)
        if peer:
            self._ignored.add(peer_id)
            peer.close()
        self.on_event("dirty")

    def send_text_to(self, peer_id: str, text: str) -> bool:
        peer = self.peers.get(peer_id)
        if not peer or not peer.info.connected:
            self.on_event("toast", text="Device is not connected yet", kind="error")
            return False
        try:
            peer.send_text(text)
            return True
        except Exception as exc:  # noqa: BLE001
            self.on_event("toast", text=f"Could not send: {exc}", kind="error")
            return False

    async def send_files_to(self, peer_id: str, paths: list[Path]) -> None:
        peer = self.peers.get(peer_id)
        if not peer or not peer.info.connected:
            self.on_event("toast", text="Device is not connected yet", kind="error")
            return
        await peer.request_files(paths)

    def respond_to_request(self, peer_id: str, accepted: bool) -> None:
        peer = self.peers.get(peer_id)
        if peer and peer.incoming:
            peer.respond(peer.incoming, accepted)

    def active_transfers(self) -> list[Transfer]:
        return [t for t in self.transfers.values() if t.active]

    def all_transfers(self) -> list[Transfer]:
        return sorted(
            self.transfers.values(),
            key=lambda t: t.started_at,
            reverse=True,
        )

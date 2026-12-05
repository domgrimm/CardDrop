"""Persistent configuration and paired-device secrets."""

from __future__ import annotations

import ipaddress
import json
import os
import socket
from dataclasses import dataclass, field
from pathlib import Path


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def normalize_server(server: str) -> str:
    server = (server or "").strip().rstrip("/")
    if server.lower().startswith(("http://", "https://")):
        return server

    hostpart = server.split("/", 1)[0]
    if hostpart.startswith("["):
        host = hostpart[1 : hostpart.find("]")].lower()
    else:
        host = hostpart.split(":", 1)[0].lower()
    local = host in ("localhost", "127.0.0.1", "::1") or host.endswith(
        (".local", ".lan", ".home", ".internal")
    )
    if not local:
        try:
            local = ipaddress.ip_address(host).is_private
        except ValueError:
            local = False
    return ("http://" if local else "https://") + server


@dataclass
class Config:
    server: str = "https://pairdrop.net"
    display_name: str = ""
    download_dir: str = str(Path.home() / "Downloads" / "CardDrop")
    auto_accept_paired: bool = False
    show_thumbnails: bool = True
    room_secrets: list[str] = field(default_factory=list)

    path: Path = field(default_factory=lambda: _config_home() / "carddrop" / "config.json")

    def __post_init__(self) -> None:
        if not self.display_name:
            host = socket.gethostname().split(".")[0]
            friendly = "Cardputer" if host.lower().startswith(("zero", "card")) else host
            self.display_name = friendly or "Cardputer"
        self.display_name = str(self.display_name)[:64]
        self.server = normalize_server(str(self.server or "https://pairdrop.net"))
        if not isinstance(self.room_secrets, list):
            self.room_secrets = []
        self.room_secrets = [
            s for s in self.room_secrets if isinstance(s, str) and 64 <= len(s) <= 256
        ][:100]

    @property
    def downloads(self) -> Path:
        return Path(self.download_dir).expanduser()

    @classmethod
    def load(cls) -> "Config":
        path = _config_home() / "carddrop" / "config.json"
        data: dict = {}
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            pass
        if not isinstance(data, dict):
            data = {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "path"}
        cfg = cls(path=path, **known)
        cfg.downloads.mkdir(parents=True, exist_ok=True)
        return cfg

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "server": self.server,
            "display_name": self.display_name,
            "download_dir": self.download_dir,
            "auto_accept_paired": self.auto_accept_paired,
            "show_thumbnails": self.show_thumbnails,
            "room_secrets": self.room_secrets,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", "utf-8")
        try:
            tmp.chmod(0o600)  # room secrets live here
        except OSError:
            pass
        tmp.replace(self.path)

    def add_secret(self, secret: str) -> bool:
        if not secret or secret in self.room_secrets:
            return False
        self.room_secrets.append(secret)
        self.save()
        return True

    def remove_secret(self, secret: str) -> bool:
        if secret not in self.room_secrets:
            return False
        self.room_secrets.remove(secret)
        self.save()
        return True

    def clear_secrets(self) -> list[str]:
        old = list(self.room_secrets)
        self.room_secrets.clear()
        self.save()
        return old

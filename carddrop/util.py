"""Small helpers shared by the UI and the networking layer."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path


def human_size(n: int | float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_speed(bps: float) -> str:
    return human_size(bps) + "/s"


def human_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def short_time(ts: float | None = None) -> str:
    return time.strftime("%H:%M", time.localtime(ts or time.time()))


def unique_path(directory: Path, name: str) -> Path:
    """Return a path that does not exist yet, keeping the extension."""
    name = sanitize_filename(name)
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for i in range(1, 10000):
        candidate = directory / f"{stem} ({i}){suffix}"
        if not candidate.exists():
            return candidate
    return directory / f"{stem}-{int(time.time())}{suffix}"


def sanitize_filename(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[\x00-\x1f]", "", name)
    if name in ("", ".", ".."):
        return "download"
    return name[:180]


def plain_label(text: str) -> str:
    """Strip control characters so a remote peer cannot corrupt our display."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return text.replace("\r", " ").replace("\n", " ")


def ensure_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def peer_initial(name: str) -> str:
    for ch in name.strip():
        if ch.isalnum():
            return ch.upper()
    return "?"


def device_kind(device_name: str, peer_os: str = "", browser: str = "") -> str:
    s = (device_name + " " + peer_os + " " + browser).lower()
    if "android" in s:
        return "phone"
    if "ios" in s or "iphone" in s or "ipad" in s:
        return "phone"
    if "mac" in s or "windows" in s or "linux" in s:
        if "mobile" in s:
            return "phone"
        return "computer"
    return "device"


def file_mime(path: Path) -> str:
    import mimetypes

    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def is_image(path: Path) -> bool:
    return file_mime(path).split("/")[0] == "image"


def basename(path: Path) -> str:
    return path.name or str(path)

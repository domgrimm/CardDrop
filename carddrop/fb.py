"""Linux framebuffer output for the CardputerZero's 320x170 RGB565 panel."""

from __future__ import annotations

import mmap
import os
import struct
from pathlib import Path
from typing import Optional

from PIL import Image

try:  # optional accelerator; the pure-Python path is deliberately small
    import numpy as _np
except Exception:  # pragma: no cover - numpy is optional
    _np = None


SYS_GRAPHICS = Path("/sys/class/graphics")


def _read(path: Path, default: str = "") -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return default


class Display:
    """Writes PIL RGB images to a Linux framebuffer.

    Also usable as a pure in-memory display (``device=None``) for screenshots
    and tests.  The panel is 16 bits per pixel, RGB565, little-endian.
    """

    def __init__(
        self,
        device: Optional[str] = "/dev/fb0",
        width: int = 320,
        height: int = 170,
        simulate: bool = False,
    ) -> None:
        self.width = width
        self.height = height
        self.device = device
        self.simulated = simulate or not device
        self.last_image: Optional[Image.Image] = None
        self._fd: Optional[int] = None
        self._mm: Optional[mmap.mmap] = None
        self._stride = width * 2
        self._bpp = 16
        self._color_cache: dict[tuple[int, int, int], bytes] = {}

        if not self.simulated:
            self._open(device or "/dev/fb0")

    # ------------------------------------------------------------------ setup

    def _open(self, device: str) -> None:
        name = Path(device).name
        virtual = _read(SYS_GRAPHICS / name / "virtual_size", "")
        if "," in virtual:
            try:
                w, h = (int(v) for v in virtual.split(",", 1))
                self.width, self.height = w, h
            except ValueError:
                pass
        bpp = _read(SYS_GRAPHICS / name / "bits_per_pixel", "")
        if bpp.isdigit():
            self._bpp = int(bpp)
        stride = _read(SYS_GRAPHICS / name / "stride", "")
        if stride.isdigit():
            self._stride = int(stride)
        else:
            self._stride = self.width * (self._bpp // 8)

        try:
            self._fd = os.open(device, os.O_RDWR)
            size = max(self._stride * self.height, 1)
            self._mm = mmap.mmap(self._fd, size, mmap.MAP_SHARED, mmap.PROT_WRITE)
        except OSError:
            # No permission / no framebuffer: keep running so the app can be
            # developed and screenshot-tested off-device.
            self.simulated = True
            self._fd = None
            self._mm = None

    def close(self) -> None:
        if self._mm is not None:
            try:
                self._mm.close()
            except Exception:
                pass
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._mm = None
        self._fd = None

    # ----------------------------------------------------------------- output

    def show(self, image: Image.Image) -> None:
        if image.size != (self.width, self.height):
            image = image.resize((self.width, self.height), Image.Resampling.BILINEAR)
        if image.mode != "RGB":
            image = image.convert("RGB")
        self.last_image = image
        if self._mm is None:
            return
        raw = self.pack(image)
        if self._stride == self.width * 2:
            self._mm[0 : len(raw)] = raw
        else:
            row = self.width * 2
            for y in range(self.height):
                start = y * self._stride
                self._mm[start : start + row] = raw[y * row : (y + 1) * row]

    def screenshot(self, image: Image.Image, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(path)

    # ---------------------------------------------------------------- packing

    def pack(self, image: Image.Image) -> bytes:
        if self._bpp == 32:
            return image.convert("RGBA").tobytes()
        if _np is not None:
            arr = _np.asarray(image, dtype=_np.uint16)
            value = (
                ((arr[:, :, 0] & 0xF8) << 8)
                | ((arr[:, :, 1] & 0xFC) << 3)
                | (arr[:, :, 2] >> 3)
            )
            return value.astype("<u2").tobytes()

        # Pure-Python path with a per-colour byte cache.  Text antialiasing
        # creates a few hundred colours; caching keeps this around 20 ms/frame.
        cache = self._color_cache
        width, height = image.size
        out = bytearray(width * height * 2)
        pixels = image.load()
        pos = 0
        for y in range(height):
            for x in range(width):
                rgb = pixels[x, y]
                packed = cache.get(rgb)
                if packed is None:
                    r, g, b = rgb
                    packed = struct.pack("<H", ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3))
                    cache[rgb] = packed
                out[pos : pos + 2] = packed
                pos += 2
        if len(cache) > 20000:
            cache.clear()
        return bytes(out)


def find_panel() -> str:
    """Prefer the ST7789V panel framebuffer, as the app contract requires."""
    for key in ("APPLAUNCH_LINUX_FBDEV_DEVICE", "LV_LINUX_FBDEV_DEVICE"):
        value = os.environ.get(key, "").strip()
        if value and Path(value).exists():
            return value
    for entry in sorted(SYS_GRAPHICS.glob("fb*")):
        name = _read(entry / "name", "")
        if "st7789" in name.lower() or "panel" in name.lower():
            return f"/dev/{entry.name}"
    if Path("/dev/fb_lcd").exists():
        return "/dev/fb_lcd"
    return "/dev/fb0"

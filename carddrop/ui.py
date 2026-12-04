"""Theme, fonts and small drawing primitives for the 320x170 screen."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont


# ---------------------------------------------------------------- palette

BG = (10, 14, 19)
SURFACE = (20, 27, 36)
SURFACE_2 = (29, 39, 51)
SURFACE_3 = (38, 50, 63)
BORDER = (47, 59, 73)
TEXT = (236, 242, 248)
# TEXT_DIM and TEXT_FAINT used to be (148,163,179) and (98,112,128), which sit
# at 4.0:1 and 3.1:1 on BG.  The faint one is what every key hint was drawn in.
TEXT_DIM = (168, 182, 197)
TEXT_FAINT = (125, 139, 155)
TEXT_CHIP = (198, 211, 224)
ACCENT = (56, 189, 248)
ACCENT_DARK = (46, 127, 160)
ACCENT_INK = (6, 32, 46)
ACCENT_TINT = (16, 36, 46)
GREEN = (52, 211, 153)
GREEN_DARK = (6, 78, 59)
GREEN_INK = (5, 38, 27)
GREEN_TINT = (16, 28, 25)
RED = (248, 113, 113)
RED_DARK = (127, 29, 29)
RED_SOFT = (252, 165, 165)
AMBER = (251, 191, 36)
PURPLE = (196, 181, 253)
PURPLE_BG = (42, 33, 66)
SLOT = (59, 72, 87)
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)


# ---------------------------------------------------------------- fonts

_ASSET_DIR = Path(__file__).resolve().parent / "assets"
_FONT_PATHS = [
    (
        str(_ASSET_DIR / "DejaVuSans.ttf"),
        str(_ASSET_DIR / "DejaVuSans-Bold.ttf"),
    ),
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    (
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ),
    (
        "/usr/share/fonts/opentype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
    ),
]


class Fonts:
    def __init__(self) -> None:
        self.regular_path, self.bold_path = self._find()
        self._cache: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}

    @staticmethod
    def _find() -> tuple[str, str]:
        for regular, bold in _FONT_PATHS:
            if Path(regular).exists():
                return regular, bold if Path(bold).exists() else regular
        # Last resort: Pillow's built-in bitmap font is tiny but never fails.
        return "", ""

    def get(self, size: int, bold: bool = False) -> ImageFont.ImageFont:
        key = (size, bold)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        path = self.bold_path if bold else self.regular_path
        if path:
            font: ImageFont.ImageFont = ImageFont.truetype(path, size)
        else:
            font = ImageFont.load_default()
        self._cache[key] = font  # type: ignore[assignment]
        return font


FONTS = Fonts()


# ---------------------------------------------------------------- text

def measure(text: str, font: ImageFont.ImageFont) -> float:
    try:
        return font.getlength(text)  # type: ignore[attr-defined]
    except AttributeError:
        return font.getbbox(text)[2]  # type: ignore[attr-defined]


def fit(text: str, font: ImageFont.ImageFont, width: float) -> str:
    """Ellipsize ``text`` so it fits in ``width`` pixels."""
    text = text.replace("\n", " ")
    if width <= 0:
        return ""
    if measure(text, font) <= width:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid] + ell, font) <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ell if lo else ell


def fit_tail(text: str, font: ImageFont.ImageFont, width: float) -> str:
    """Ellipsize from the left, so the end of a path survives."""
    text = text.replace("\n", " ")
    if width <= 0:
        return ""
    if measure(text, font) <= width:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(ell + text[-mid:], font) <= width:
            lo = mid
        else:
            hi = mid - 1
    return ell + text[-lo:] if lo else ell


def wrap(text: str, font: ImageFont.ImageFont, width: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for word in paragraph.split(" "):
            trial = word if not current else current + " " + word
            if measure(trial, font) <= width:
                current = trial
                continue
            if current:
                lines.append(current)
            # A single word longer than the line: hard-break it.
            while measure(word, font) > width and len(word) > 1:
                cut = len(word)
                while cut > 1 and measure(word[:cut], font) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        if current:
            lines.append(current)
    return lines


def draw_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.ImageFont,
    fill=TEXT,
    anchor: str = "la",
) -> None:
    draw.text(xy, text, font=font, fill=fill, anchor=anchor)


def draw_center(
    draw: ImageDraw.ImageDraw,
    cx: float,
    y: float,
    text: str,
    font: ImageFont.ImageFont,
    fill=TEXT,
) -> None:
    draw.text((cx, y), text, font=font, fill=fill, anchor="ma")


# ---------------------------------------------------------------- shapes

def rounded(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    radius: float,
    fill=None,
    outline=None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def pill(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: ImageFont.ImageFont,
    fg=TEXT,
    bg=SURFACE_3,
    pad: float = 4,
    height: float = 13,
) -> float:
    w = measure(text, font) + pad * 2
    rounded(draw, (x, y, x + w, y + height), height / 2, fill=bg)
    draw.text((x + pad, y + height / 2), text, font=font, fill=fg, anchor="lm")
    return x + w


def progress(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    h: float,
    fraction: float,
    color=ACCENT,
    track=SURFACE_3,
) -> None:
    fraction = max(0.0, min(1.0, fraction))
    rounded(draw, (x, y, x + w, y + h), h / 2, fill=track)
    if fraction > 0:
        end = x + max(h, w * fraction)
        rounded(draw, (x, y, min(end, x + w), y + h), h / 2, fill=color)


def spinner(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    phase: float,
    color=ACCENT,
    width: int = 2,
) -> None:
    start = (phase * 360) % 360
    draw.arc(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        start=start,
        end=start + 100,
        fill=color,
        width=width,
    )


def peer_avatar(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    size: float,
    initial: str,
    color=ACCENT,
    font: Optional[ImageFont.ImageFont] = None,
) -> None:
    rounded(draw, (x, y, x + size, y + size), size * 0.32, fill=color)
    font = font or FONTS.get(int(size * 0.55), bold=True)
    draw.text(
        (x + size / 2, y + size / 2 + 1), initial, font=font, fill=BG, anchor="mm"
    )


def chevron(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    direction: str,
    size: float = 4,
    color=TEXT_DIM,
    width: int = 2,
) -> None:
    if direction == "right":
        pts = [(x, y - size), (x + size, y), (x, y + size)]
    elif direction == "left":
        pts = [(x, y - size), (x - size, y), (x, y + size)]
    elif direction == "down":
        pts = [(x - size, y), (x, y + size), (x + size, y)]
    else:
        pts = [(x - size, y), (x, y - size), (x + size, y)]
    draw.line(pts, fill=color, width=width, joint="curve")


def folder_icon(draw: ImageDraw.ImageDraw, x: float, y: float, color=AMBER) -> None:
    draw.rectangle((x, y + 2, x + 11, y + 9), fill=color)
    draw.rectangle((x + 1, y, x + 5, y + 3), fill=color)


def file_icon(draw: ImageDraw.ImageDraw, x: float, y: float, color=TEXT_DIM) -> None:
    draw.rectangle((x + 1, y, x + 9, y + 10), fill=color)
    draw.polygon([(x + 6, y), (x + 9, y + 3), (x + 6, y + 3)], fill=BG)


def arrow_up_down(draw: ImageDraw.ImageDraw, x: float, y: float, color=TEXT_DIM) -> None:
    draw.polygon([(x, y + 2), (x - 3, y + 5), (x + 3, y + 5)], fill=color)
    draw.polygon([(x, y + 10), (x - 3, y + 7), (x + 3, y + 7)], fill=color)


def logo(draw: ImageDraw.ImageDraw, x: float, y: float, scale: float = 1.0) -> None:
    """A small two-device + transfer-arrow mark."""
    w = 14 * scale
    h = 10 * scale
    rounded(draw, (x, y, x + w * 0.58, y + h * 0.7), 2, fill=ACCENT)
    rounded(
        draw,
        (x + w * 0.42, y + h * 0.3, x + w, y + h),
        2,
        fill=PURPLE,
    )
    ax = x + w * 0.5
    ay = y + h * 0.5
    draw.line((ax, ay - 2, ax, ay + 2), fill=BG, width=1)


def status_dot(
    draw: ImageDraw.ImageDraw, x: float, y: float, status: str, pulse: float = 0.0
) -> None:
    color = {
        "online": GREEN,
        "connecting": AMBER,
        "offline": RED,
        "error": RED,
    }.get(status, TEXT_FAINT)
    r = 2.5
    draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
    if status == "connecting":
        alpha = 0.35 + 0.35 * (1 + math.sin(pulse * 4)) / 2
        rr = r + 3
        c = tuple(int(a + (b - a) * alpha) for a, b in zip(BG, color))
        draw.ellipse((x - rr, y - rr, x + rr, y + rr), outline=c, width=1)


def horizontal_rule(draw: ImageDraw.ImageDraw, x: float, y: float, w: float, color=BORDER) -> None:
    draw.line((x, y, x + w, y), fill=color, width=1)


# ---------------------------------------------------------------- key hints

# A hint is (key, label) or (key, label, tone); tone is "normal", "primary" or
# "danger".  The keycap carries the colour, the label stays readable.

CHIP_H = 12
CHIP_GAP = 7


def _hint(item) -> tuple[str, str, str]:
    if len(item) == 3:
        return item[0], item[1], item[2]
    return item[0], item[1], "normal"


def _hint_fonts(tone: str):
    return FONTS.get(8, True), FONTS.get(8, tone != "normal")


def hint_width(key: str, label: str = "", tone: str = "normal") -> float:
    cap_font, label_font = _hint_fonts(tone)
    width = measure(key, cap_font) + 7
    if label:
        width += 3 + measure(label, label_font)
    return width


def key_chip(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    key: str,
    label: str = "",
    *,
    tone: str = "normal",
    height: float = CHIP_H,
) -> float:
    """Draw one keycap and its label.  Returns the x just past the label."""
    cap_font, label_font = _hint_fonts(tone)
    if tone == "primary":
        cap_bg, cap_fg, label_fg = ACCENT, ACCENT_INK, TEXT
    elif tone == "danger":
        cap_bg, cap_fg, label_fg = RED, (42, 10, 10), TEXT
    else:
        cap_bg, cap_fg, label_fg = SURFACE_3, TEXT_CHIP, TEXT_DIM
    w = measure(key, cap_font) + 7
    rounded(draw, (x, y, x + w, y + height), 3, fill=cap_bg)
    draw.text((x + w / 2, y + height / 2), key, font=cap_font, fill=cap_fg, anchor="mm")
    x += w
    if label:
        x += 3
        draw.text((x, y + height / 2), label, font=label_font, fill=label_fg, anchor="lm")
        x += measure(label, label_font)
    return x


def key_bar(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    width: float,
    items: Sequence,
    *,
    right=None,
    height: float = CHIP_H,
    gap: float = CHIP_GAP,
) -> None:
    """Lay out key hints left to right, with one optional pinned to the right.

    Hints that do not fit are dropped from the end rather than clipped, so the
    bar never shows half a word.
    """
    items = [_hint(i) for i in list(items)]
    right_hint = _hint(right) if right else None
    budget = width
    if right_hint:
        budget -= hint_width(*right_hint) + gap
    while items:
        used = sum(hint_width(*i) for i in items) + gap * (len(items) - 1)
        if used <= budget:
            break
        items.pop()
    cursor = x
    for item in items:
        cursor = key_chip(draw, cursor, y, item[0], item[1], tone=item[2], height=height) + gap
    if right_hint:
        w = hint_width(*right_hint)
        key_chip(draw, x + width - w, y, right_hint[0], right_hint[1], tone=right_hint[2], height=height)


# ---------------------------------------------------------------- small parts


def draw_tracked(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.ImageFont,
    fill=TEXT,
    spacing: float = 0.6,
) -> float:
    """Draw text with extra letter spacing.  Returns the width drawn."""
    x, y = xy
    start = x
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += measure(ch, font) + spacing
    return x - start


def tracked_width(text: str, font: ImageFont.ImageFont, spacing: float = 0.6) -> float:
    return sum(measure(ch, font) + spacing for ch in text)


def section_label(draw: ImageDraw.ImageDraw, x: float, y: float, text: str) -> None:
    draw_tracked(draw, (x, y), text.upper(), FONTS.get(7, True), TEXT_FAINT, 0.9)


def checkbox(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    checked: bool,
    size: float = 9,
    color=ACCENT,
) -> None:
    if checked:
        rounded(draw, (x, y, x + size, y + size), 2, fill=color)
        mid = x + size * 0.42
        draw.line(
            [(x + 2, y + size * 0.52), (mid, y + size - 2.5), (x + size - 1.5, y + 2)],
            fill=ACCENT_INK,
            width=1,
            joint="curve",
        )
    else:
        rounded(draw, (x, y, x + size, y + size), 2, outline=SLOT, width=1)


def toggle(draw: ImageDraw.ImageDraw, x: float, y: float, on: bool, w: float = 18, h: float = 10) -> None:
    rounded(draw, (x, y, x + w, y + h), h / 2, fill=GREEN if on else SURFACE_3)
    r = h - 4
    kx = x + w - r - 2 if on else x + 2
    draw.ellipse((kx, y + 2, kx + r, y + 2 + r), fill=GREEN_INK if on else TEXT_FAINT)


def status_chip_width(label: str) -> float:
    return measure(label, FONTS.get(8)) + 20


def status_chip(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    status: str,
    label: str,
    *,
    height: float = 12,
    bg=SURFACE_2,
) -> float:
    font = FONTS.get(8)
    w = status_chip_width(label)
    rounded(draw, (x, y, x + w, y + height), 3, fill=bg)
    color = {
        "online": GREEN,
        "connecting": AMBER,
        "offline": RED,
        "error": RED,
    }.get(status, TEXT_FAINT)
    cy = y + height / 2
    draw.ellipse((x + 5, cy - 2.5, x + 10, cy + 2.5), fill=color)
    draw.text((x + 14, cy), label, font=font, fill=TEXT_CHIP, anchor="lm")
    return w


def tag(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    *,
    fg=PURPLE,
    bg=PURPLE_BG,
    height: float = 11,
) -> float:
    font = FONTS.get(7)
    w = measure(text, font) + 8
    rounded(draw, (x, y, x + w, y + height), 3, fill=bg)
    draw.text((x + 4, y + height / 2), text, font=font, fill=fg, anchor="lm")
    return w


def draw_qr(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    matrix: Sequence[Sequence[bool]],
    module: int = 3,
    quiet: int = 2,
    fg=BLACK,
    bg=WHITE,
) -> int:
    """Blit a QR matrix.  Returns the side length in pixels, quiet zone included."""
    n = len(matrix)
    side = (n + quiet * 2) * module
    draw.rectangle((x, y, x + side - 1, y + side - 1), fill=bg)
    ox = x + quiet * module
    oy = y + quiet * module
    for r, row in enumerate(matrix):
        ry = oy + r * module
        start = None
        for c in range(n + 1):
            on = c < n and row[c]
            if on and start is None:
                start = c
            elif not on and start is not None:
                draw.rectangle(
                    (ox + start * module, ry, ox + c * module - 1, ry + module - 1),
                    fill=fg,
                )
                start = None
    return side

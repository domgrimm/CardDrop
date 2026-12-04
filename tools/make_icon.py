"""Generate the CardDrop launcher icon (256x256 PNG)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "share" / "images" / "carddrop.png"


def main() -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Background
    d.rounded_rectangle((8, 8, 248, 248), radius=56, fill=(10, 14, 19, 255))
    d.rounded_rectangle((8, 8, 248, 248), radius=56, outline=(48, 62, 78, 255), width=3)

    # Two overlapping cards: this device (cyan) and the other device (purple)
    d.rounded_rectangle((46, 62, 154, 196), radius=26, fill=(56, 189, 248, 255))
    d.rounded_rectangle((102, 44, 210, 178), radius=26, fill=(167, 139, 250, 255))
    d.rounded_rectangle((102, 44, 210, 178), radius=26, outline=(10, 14, 19, 255), width=6)
    d.rounded_rectangle((46, 62, 154, 196), radius=26, outline=(10, 14, 19, 255), width=6)

    # White transfer arrows in the middle
    d.line((78, 118, 178, 118), fill=(255, 255, 255, 255), width=10)
    d.polygon([(178, 118), (158, 104), (158, 132)], fill=(255, 255, 255, 255))
    d.line((178, 142, 78, 142), fill=(255, 255, 255, 255), width=10)
    d.polygon([(78, 142), (98, 128), (98, 156)], fill=(255, 255, 255, 255))

    # Small drop accent
    d.ellipse((188, 194, 216, 222), fill=(52, 211, 153, 255))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT)
    img.resize((100, 100), Image.Resampling.LANCZOS).save(OUT.with_name("carddrop-100.png"))
    print(OUT)


if __name__ == "__main__":
    main()

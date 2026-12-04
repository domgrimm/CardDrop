"""Small self-checks for the parts that are easy to break.

Run: python3 tests/test_core.py
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from carddrop import input as keys
from carddrop import qr
from carddrop import ui
from carddrop.config import Config, normalize_server
from carddrop.fb import Display
from carddrop.pairdrop import FileMeta, PairDropClient, Transfer
from carddrop.util import human_size, sanitize_filename, unique_path


def test_key_translation() -> None:
    assert keys.translate(keys.KEY_A, False, False) == "a"
    assert keys.translate(keys.KEY_A, True, False) == "A"
    assert keys.translate(keys.KEY_A, False, True) == "A"
    assert keys.translate(keys.KEY_A, True, True) == "a"
    assert keys.translate(keys.KEY_1, True, False) == "!"
    assert keys.translate(keys.KEY_0, True, False) == ")"
    assert keys.translate(keys.KEY_SEMICOLON, True, False) == ":"
    assert keys.translate(keys.KEY_LEFTBRACE, True, False) == "{"
    assert keys.translate(keys.KEY_SPACE, False, False) == " "
    assert keys.translate(keys.KEY_ENTER, False, False) is None
    assert keys.translate(183, False, False) == "!"


def test_sizes() -> None:
    assert human_size(0) == "0 B"
    assert human_size(1023) == "1023 B"
    assert human_size(1024) == "1.0 KB"
    assert human_size(2_500_000) == "2.4 MB"


def test_filenames() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..") == "download"
    assert sanitize_filename("a\x00b.txt") == "ab.txt"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "photo.jpg").write_bytes(b"x")
        assert unique_path(root, "photo.jpg").name == "photo (1).jpg"
        (root / "photo (1).jpg").write_bytes(b"x")
        assert unique_path(root, "photo.jpg").name == "photo (2).jpg"


def test_config() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config(
            server="pairdrop.net/",
            display_name="x" * 100,
            room_secrets=["a" * 256, "short", 3],
            path=Path(tmp) / "config.json",
        )
        assert cfg.server == "https://pairdrop.net"
        assert len(cfg.display_name) == 64
        assert cfg.room_secrets == ["a" * 256]
        cfg.add_secret("b" * 64)
        assert len(cfg.room_secrets) == 2
        assert not cfg.add_secret("b" * 64)
        assert cfg.remove_secret("b" * 64)
        assert not cfg.remove_secret("nope")
        assert (Path(tmp) / "config.json").exists()


def test_server_normalization() -> None:
    assert normalize_server("pairdrop.net/") == "https://pairdrop.net"
    assert normalize_server("drop.example.com/pairdrop") == "https://drop.example.com/pairdrop"
    assert normalize_server("192.168.1.10:3000") == "http://192.168.1.10:3000"
    assert normalize_server("10.0.0.5") == "http://10.0.0.5"
    assert normalize_server("localhost:3000") == "http://localhost:3000"
    assert normalize_server("pairdrop.local:8080") == "http://pairdrop.local:8080"
    assert normalize_server("[fe80::1]:3000") == "http://[fe80::1]:3000"
    assert normalize_server("http://192.168.1.10:3000/") == "http://192.168.1.10:3000"
    assert normalize_server("https://drop.example.com/pairdrop/") == "https://drop.example.com/pairdrop"


def test_ws_urls() -> None:
    assert (
        PairDropClient._ws_url("https://pairdrop.net")
        == "wss://pairdrop.net/server?webrtc_supported=true"
    )
    assert (
        PairDropClient._ws_url("http://localhost:3000")
        == "ws://localhost:3000/server?webrtc_supported=true"
    )
    assert (
        PairDropClient._ws_url("http://192.168.1.10:3000/pairdrop")
        == "ws://192.168.1.10:3000/pairdrop/server?webrtc_supported=true"
    )
    assert (
        PairDropClient._ws_url("https://example.com/pairdrop/")
        == "wss://example.com/pairdrop/server?webrtc_supported=true"
    )
    assert (
        PairDropClient._ws_url("https://example.com", "signal.example.com")
        == "wss://signal.example.com/server?webrtc_supported=true"
    )
    assert (
        PairDropClient._ws_url("https://example.com", "signal.example.com/pd")
        == "wss://signal.example.com/pd/server?webrtc_supported=true"
    )


def test_framebuffer_pack() -> None:
    display = Display(device=None)
    img = Image.new("RGB", (4, 1))
    img.putpixel((0, 0), (255, 0, 0))
    img.putpixel((1, 0), (0, 255, 0))
    img.putpixel((2, 0), (0, 0, 255))
    img.putpixel((3, 0), (255, 255, 255))
    raw = display.pack(img)
    # little-endian RGB565
    assert raw == bytes([0x00, 0xF8, 0xE0, 0x07, 0x1F, 0x00, 0xFF, 0xFF])


def test_text_helpers() -> None:
    font = ui.FONTS.get(10)
    assert ui.fit("hello", font, 10_000) == "hello"
    clipped = ui.fit("hello world", font, 30)
    assert clipped.endswith("…")
    assert ui.measure(clipped, font) <= 30
    lines = ui.wrap("one two three four five", font, 40)
    assert len(lines) > 1
    assert all(ui.measure(line, font) <= 40 for line in lines)
    assert ui.wrap("a\n\nb", font, 1000) == ["a", "", "b"]


def test_transfer_math() -> None:
    t = Transfer(
        peer_id="p",
        peer_name="Peer",
        direction="send",
        files=[FileMeta("a", 100)],
        total=100,
        status="sending",
        done=25,
    )
    assert t.progress == 0.25
    assert t.active
    t.status = "done"
    assert not t.active
    assert t.progress == 0.25


def test_qr_code() -> None:
    # Structure: finder patterns in three corners, timing rows, the dark module.
    m = qr.encode("https://pairdrop.net")
    assert m is not None
    size = len(m)
    assert size == 25 and all(len(row) == size for row in m)
    for ox, oy in ((0, 0), (size - 7, 0), (0, size - 7)):
        for dy in range(7):
            for dx in range(7):
                ring = max(abs(dx - 3), abs(dy - 3))
                assert m[oy + dy][ox + dx] == (ring != 2)
    assert all(m[6][i] == (i % 2 == 0) for i in range(8, size - 8))
    assert all(m[i][6] == (i % 2 == 0) for i in range(8, size - 8))
    assert m[size - 8][8] is True

    # Golden fingerprint, checked against the `qrcode` package when written.
    bits = "".join("1" if v else "0" for row in m for v in row)
    assert hashlib.sha256(bits.encode()).hexdigest() == (
        "a9cf394f2ffdb4da5545ca6d922722e2d889bd9f4e6c6bd544d84e970645e60a"
    )

    # Every version we claim to support round-trips, and past that we say no.
    for n in (1, 17, 32, 53, 78, 106, 134):
        assert qr.encode("u" * n) is not None, n
    assert qr.encode("u" * (qr.MAX_BYTES + 1)) is None


def test_key_bar_drops_what_does_not_fit() -> None:
    img = Image.new("RGB", (320, 170))
    draw = ImageDraw.Draw(img)
    hints = [("A", "First"), ("B", "Second"), ("C", "Third"), ("D", "Fourth")]
    # Nothing raises and nothing is clipped: a narrow bar simply shows fewer.
    ui.key_bar(draw, 6, 155, 60, hints, right=("Esc", "Back"))
    ui.key_bar(draw, 6, 155, 308, hints, right=("Esc", "Back"))
    assert ui.hint_width("A", "First") > ui.hint_width("A")


def test_fit_tail_keeps_the_end() -> None:
    font = ui.FONTS.get(8)
    path = "/home/dom/Downloads/CardDrop"
    assert ui.fit_tail(path, font, 400) == path
    clipped = ui.fit_tail(path, font, 60)
    assert clipped.startswith("…") and clipped.endswith("CardDrop")
    assert ui.measure(clipped, font) <= 60
    # The right-trimming version still keeps the start.
    assert ui.fit(path, font, 60).endswith("…")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("ok", test.__name__)
    print(f"{len(tests)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

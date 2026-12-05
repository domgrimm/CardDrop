"""Small self-checks for the parts that are easy to break.

Run: python3 tests/test_core.py
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from carddrop import input as keys
from carddrop.input import KeyEvent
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


def test_incoming_thumbnail_is_decoded_safely() -> None:
    import base64
    import io

    from carddrop.screens import IncomingRequestModal

    buffer = io.BytesIO()
    Image.new("RGB", (100, 50), (200, 30, 40)).save(buffer, "PNG")
    url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    thumb = IncomingRequestModal._thumbnail(url)
    assert thumb is not None and thumb.width <= 52 and thumb.height <= 52
    assert IncomingRequestModal._thumbnail("https://example.com/x.png") is None
    assert IncomingRequestModal._thumbnail("data:image/png;base64,not base64!") is None
    assert IncomingRequestModal._thumbnail("data:image/png;base64," + "A" * 300_001) is None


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


def test_keyboard_device_follows_the_launcher() -> None:
    """Gh0st names the node it wants us on; in a sandbox it is not the hardware."""
    from carddrop import input as keyboard

    saved = {k: os.environ.get(k) for k in
             ("CARDROP_INPUT", "APPLAUNCH_LINUX_KEYBOARD_DEVICE", "LV_LINUX_KEYBOARD_DEVICE")}
    try:
        for key in saved:
            os.environ.pop(key, None)
        os.environ["LV_LINUX_KEYBOARD_DEVICE"] = "/dev/input/event7"
        assert keyboard.find_keyboard() == "/dev/input/event7"
        os.environ["APPLAUNCH_LINUX_KEYBOARD_DEVICE"] = "/dev/input/event8"
        assert keyboard.find_keyboard() == "/dev/input/event8"
        os.environ["CARDROP_INPUT"] = "/dev/input/event9"
        assert keyboard.find_keyboard() == "/dev/input/event9"
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_gh0st_notice_is_written_atomically() -> None:
    from carddrop import gh0st

    saved = os.environ.get("XDG_STATE_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.environ["XDG_STATE_HOME"] = tmp
            gh0st.write_notice("req uest", "Blue Fox\nwants to send 2 files", body="x" * 200, count=2)
            directory = Path(tmp) / "gh0st" / "notify"
            # Tag is safe, one notice per app, and no hidden temp file is left.
            assert [p.name for p in directory.iterdir()] == ["carddrop.req-uest"]
            lines = (directory / "carddrop.req-uest").read_text().splitlines()
            assert "title=Blue Fox wants to send 2 files" in lines
            assert any(line.startswith("body=") and line.endswith("…") for line in lines)
            assert "tone=warning" in lines and "open=carddrop" in lines and "count=2" in lines
            assert any(line.startswith("time=") for line in lines)
            gh0st.remove_notice("req uest")
            gh0st.remove_notice("req uest")
            assert not list(directory.iterdir())
        finally:
            if saved is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = saved


def test_background_request_posts_and_resume_clears_a_notice() -> None:
    from carddrop.app import App

    saved = os.environ.get("XDG_STATE_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.environ["XDG_STATE_HOME"] = tmp
            app = App(Config(), headless=True, no_input=True)
            app.paused = True
            app.on_event(
                "request",
                transfer=Transfer(
                    peer_id="p1",
                    peer_name="Blue Fox",
                    direction="receive",
                    files=[FileMeta("photo.jpg", 1000, "image/jpeg")],
                    total=1000,
                    status="waiting",
                ),
            )
            app.on_event(
                "request",
                transfer=Transfer(
                    peer_id="p2",
                    peer_name="Green Otter",
                    direction="receive",
                    files=[FileMeta("notes.txt", 10)],
                    total=10,
                    status="waiting",
                ),
            )
            note = Path(tmp) / "gh0st" / "notify" / "carddrop.request"
            text = note.read_text()
            assert "title=2 devices want to send files" in text
            assert "count=2" in text
            app._on_shell_resume()
            assert not note.exists()
        finally:
            if saved is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = saved


def test_background_text_posts_a_notice_and_resume_opens_activity() -> None:
    from types import SimpleNamespace

    from carddrop.app import App
    from carddrop.screens import ActivityScreen

    saved = os.environ.get("XDG_STATE_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.environ["XDG_STATE_HOME"] = tmp
            app = App(Config(), headless=True, no_input=True)
            app.paused = True
            app.on_event(
                "text",
                peer=SimpleNamespace(display_name="Blue Fox"),
                text="Meet me at six",
            )
            note = Path(tmp) / "gh0st" / "notify" / "carddrop.text"
            text = note.read_text()
            assert "title=Blue Fox: Meet me at six" in text
            assert "body=Open CardDrop to read" in text
            assert "tone=info" in text and "count=1" in text
            assert app.unread == 1
            app._on_shell_resume()
            assert isinstance(app.screen, ActivityScreen)
            assert app.unread == 0
            assert not note.exists()
        finally:
            if saved is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = saved


def test_shell_link_speaks_the_gh0st_protocol() -> None:
    import socket

    from carddrop import gh0st

    assert gh0st.connect_shell(lambda: None, lambda: None, env={}) is None

    shell, ours = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    events = []
    pressed = []
    link = gh0st.connect_shell(
        lambda: events.append("pause"),
        lambda: events.append("resume"),
        lambda code, value: pressed.append((code, value)),
        env={"GH0ST_SHELL_FD": str(ours.detach())},
    )
    assert link is not None
    # Hello goes out as the link opens, and asks for keys: the shell is often
    # the one holding the keyboard.
    assert shell.recv(64) == b"hello\t5\tkeys"

    shell.send(b"hello\t5\tbar\tkeys")
    link.on_readable()
    assert "keys" in link.offers

    shell.send(b"key\t31\t1")
    link.on_readable()
    assert pressed == [(31, 1)]

    shell.send(b"pause")
    link.on_readable()
    assert events == ["pause"] and link.paused
    # The shell waits 100 ms for this before freezing the process group.
    assert shell.recv(64) == b"paused"

    shell.send(b"resume")
    link.on_readable()
    assert events == ["pause", "resume"] and not link.paused

    link.toast("Sent 2 files\nto Blue Fox")
    assert shell.recv(128) == b"toast\tSent 2 files to Blue Fox"

    # An unknown verb is ignored rather than fatal.
    shell.send(b"pointer\ttap\t10\t20")
    link.on_readable()
    assert events == ["pause", "resume"]

    link.close()
    shell.close()


def test_shell_keys_decode_like_the_device() -> None:
    """A code forwarded by the shell has to become the same event as one read
    straight from the keyboard, modifiers included."""
    from carddrop.input import KeyDecoder

    decoder = KeyDecoder()
    assert decoder.feed(keys.KEY_LEFTSHIFT, 1) is None      # modifiers are state
    event = decoder.feed(31, 1)                             # 's'
    assert event is not None and event.char == "S" and event.shift
    assert decoder.feed(31, 0) is None                      # a release is not an event
    decoder.feed(keys.KEY_LEFTSHIFT, 0)
    assert decoder.feed(31, 1).char == "s"
    assert decoder.feed(31, 2).repeat is True


CARDPUTER_KEYMAP = """
# -- Row 4 ------------------------------
keycode 26 = exclam            # 0xb7 -> !

# -- Row 0 ------------------------------
keycode 27 = at                # 0xb8 -> @
keycode 53 = parenleft         # 0xbf -> (
keycode 71 = minus             # 0xc4 -> -
keycode 80 = colon             # 0xd2 -> :
keycode 86 = backslash         # 0xc6 -> \\
keycode 91 = period            # 0xe8 -> .
keycode 92 = slash             # 0xc5 -> /
"""


def test_symbols_come_from_the_launcher_keymap() -> None:
    """The 46-key keyboard sends its own codes for symbols.

    A US layout reads keycode 92 as nothing and 53 as "/", where this board
    means "/" and "(" — which is why a URL could not be typed.
    """
    mapping = keys.parse_keymap(CARDPUTER_KEYMAP)
    assert mapping[92] == "/" and mapping[91] == "." and mapping[80] == ":"
    assert mapping[26] == "!" and mapping[86] == "\\"

    # The map wins over the built-in layout wherever the two disagree.
    assert keys.translate(53, False, False) == "/"
    assert keys.translate(53, False, False, mapping) == "("
    assert keys.translate(92, False, False) is None
    assert keys.translate(92, False, False, mapping) == "/"
    assert keys._key_name(92, mapping) == "/"

    # Letters and navigation are ordinary, and the map leaves them alone.
    assert keys.translate(31, False, False, mapping) == "s"
    assert keys._key_name(keys.KEY_ESC, mapping) == "esc"

    decoder = keys.KeyDecoder(mapping)
    typed = "".join(
        decoder.feed(code, 1).char
        for code in (35, 20, 20, 25, 80, 92, 92, 30)   # h t t p : / / a
    )
    assert typed == "http://a"


def test_only_one_key_source_is_heard() -> None:
    """Both sources are opened; the first to speak is the only one listened to.

    On the device the shell holds the keyboard and forwards presses, so our
    own open on it reads nothing.  Where it does read, the shell is not
    sending, and either way the keys must not arrive twice.
    """
    from carddrop.app import App
    from carddrop.config import Config
    from carddrop.input import KeyEvent

    app = App(Config(), headless=True, no_input=True)
    shell_key = KeyEvent(code=31, name="s", char="s")
    device_key = KeyEvent(code=33, name="f", char="f")

    app._accept_key("shell", shell_key)
    assert app.key_source == "shell"
    app._accept_key("keyboard", device_key)   # ignored: the shell got there first
    app._accept_key("shell", shell_key)

    queued = []
    while not app.key_queue.empty():
        queued.append(app.key_queue.get_nowait())
    assert [e.char for e in queued] == ["s", "s"]


def test_letters_stand_in_for_the_arrows() -> None:
    """F X Z C carry the arrow legends, so they move outside a text field."""
    from carddrop.app import App
    from carddrop.config import Config
    from carddrop.screens import EditScreen, SettingsScreen

    app = App(Config(), headless=True, no_input=True)
    settings = SettingsScreen(app)
    editing = EditScreen(app, "Display name", "Cardputer", lambda v: None)

    def through(screen, char, **kw):
        return app._as_navigation(KeyEvent(code=0, name=char, char=char, **kw), screen)

    assert through(settings, "f").name == "up"
    assert through(settings, "x").name == "down"
    assert through(settings, "z").name == "left"
    assert through(settings, "c").name == "right"
    assert through(settings, "F").name == "up"
    # A letter that moves must not also arrive as a letter.
    assert through(settings, "f").char is None
    # Anything else is left alone, a chord is left alone, and a text field
    # keeps every letter it is given.
    assert through(settings, "s").name == "s"
    assert through(settings, "c", ctrl=True).name == "c"
    assert through(editing, "f").name == "f" and through(editing, "f").char == "f"


def test_no_shortcut_sits_on_a_navigation_letter() -> None:
    """Anything bound to F, X, Z or C outside a text field is unreachable."""
    from carddrop.app import App
    from carddrop.config import Config
    from carddrop.screens import MenuScreen

    app = App(Config(), headless=True, no_input=True)
    taken = set(App.NAV_LETTERS)

    menu_keys = [item[0].lower() for item in MenuScreen(app).items()]
    assert not taken.intersection(menu_keys), menu_keys
    assert len(set(menu_keys)) == len(menu_keys), "two tiles on one key"

    # The screens dispatch on a lowercased char; none of the four may appear.
    source = (ROOT / "carddrop" / "screens.py").read_text()
    for letter in sorted(taken):
        assert f'ch == "{letter}"' not in source, letter


def test_clipboard_builds_a_set_call() -> None:
    from carddrop import clipboard

    argv = clipboard._dbus_send(b"hi")
    assert argv[0] == "dbus-send"
    # Without this it exits 0 whatever the service answers, so a refused copy
    # would be reported as a copied one.
    assert "--print-reply" in argv
    assert "/org/gh0st/Clipboard" in argv
    assert "org.gh0st.Clipboard.Set" in argv
    assert argv[-1] == "array:byte:104,105"
    assert f"string:{clipboard.MIME}" in argv

    argv = clipboard._busctl(b"hi")
    assert argv[:2] == ["busctl", "--user"] and argv[-3:] == ["2", "104", "105"]

    assert clipboard.copy("") == (False, "Nothing to copy")
    too_long = "x" * (clipboard.MAX_BYTES + 1)
    assert clipboard.copy(too_long) == (False, "Too long for the clipboard")

    # The one refusal worth explaining: the shell gives the clipboard to
    # whatever is on the panel.
    # Both tools phrase the same refusal differently.
    assert "in front" in clipboard._explain(
        "Error org.freedesktop.DBus.Error.AccessDenied: only the app in front may"
    )
    assert "in front" in clipboard._explain("Call failed: Access denied")
    assert "No clipboard" in clipboard._explain(
        "Error org.freedesktop.DBus.Error.ServiceUnknown: name was not provided"
    )


def test_clipboard_reads_either_tool() -> None:
    from carddrop import clipboard

    assert clipboard.parse_bytes("busctl", '{"type":"ay","data":[[104,105]]}') == b"hi"
    assert clipboard.parse_bytes(
        "dbus-send", "method return time=1 ...\n  array of bytes [\n   104 105\n  ]\n"
    ) == b"hi"
    assert clipboard.parse_bytes("busctl", "") is None
    assert clipboard.parse_bytes("busctl", "not json") is None
    assert clipboard.parse_bytes("dbus-send", "no array here") is None


def test_ctrl_v_pastes_instead_of_typing_v() -> None:
    """Ctrl+V still carries char "v", so it must be taken before insertion."""
    from carddrop.app import App
    from carddrop.config import Config
    from carddrop.screens import EditScreen

    app = App(Config(), headless=True, no_input=True)
    pasted = []
    app.paste_into = lambda screen, insert: pasted.append(insert)

    field = EditScreen(app, "PairDrop server", "", lambda v: None)
    app.screen = field
    app.handle_key(KeyEvent(code=47, name="v", char="v", ctrl=True))
    assert pasted and field.text == ""

    app.handle_key(KeyEvent(code=47, name="v", char="v"))
    assert field.text == "v"

    # What arrives is one line, trimmed to the field, digits only where the
    # field is.
    field.text, field.cursor = "", 0
    field._insert("https://pairdrop.net\nand more")
    assert field.text == "https://pairdrop.net"

    code = EditScreen(app, "Room code", "", lambda v: None, max_len=5, numeric=True)
    code._insert("12ab34567")
    assert code.text == "12345"


def test_pixel_font_covers_what_the_ui_draws() -> None:
    """Every character any screen prints must have a glyph of its own."""
    from carddrop import font

    assert len(font.ASCII) == 95
    assert font.text_width("", 1) == 0
    assert font.text_width("abc", 1) == 17   # 3 cells of 6, less the trailing air
    assert font.text_width("abc", 2) == 34
    assert font.glyph("A") != font.FALLBACK and font.glyph("~") != font.FALLBACK

    source = (ROOT / "carddrop" / "screens.py").read_text()
    printable = {ch for ch in source if ord(ch) > 0x7E}
    missing = sorted(ch for ch in printable if font.glyph(ch) is font.FALLBACK)
    assert not missing, f"no glyph for {missing}"

    # An accented letter reads as its base rather than as an empty box.
    assert font.glyph("é") == font.glyph("e")
    assert font.glyph("漢") is font.FALLBACK


def test_text_is_drawn_where_the_anchor_says() -> None:
    img = Image.new("RGB", (64, 32), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    width = ui.measure("Hi", ui.BODY)

    ui.draw_text(draw, (0, 0), "Hi", ui.BODY, (255, 255, 255))
    left = img.crop((0, 0, width, 7)).getbbox()
    assert left is not None

    img2 = Image.new("RGB", (64, 32), (0, 0, 0))
    draw2 = ImageDraw.Draw(img2)
    ui.draw_text(draw2, (64, 0), "Hi", ui.BODY, (255, 255, 255), anchor="ra")
    box = img2.getbbox()
    assert box is not None and box[2] <= 64 and box[0] >= 64 - width

    # Scaling is whole-number, so a 2x line is exactly twice as wide and tall.
    assert ui.measure("Hi", ui.FONTS.get(16)) == width * 2
    assert ui.FONTS.get(16).height == ui.BODY.height * 2


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("ok", test.__name__)
    print(f"{len(tests)} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

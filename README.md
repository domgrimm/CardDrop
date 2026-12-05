# CardDrop

A native [PairDrop](https://pairdrop.net) client for the **M5Stack CardputerZero**
running Linux / Gh0st OS. No browser, no Electron: it draws straight to the
320×170 framebuffer with Pillow and takes the Cardputer's 46-key keyboard as it
comes.

PairDrop is a browser-based AirDrop alternative. CardDrop speaks the same
WebSocket signaling and WebRTC data channels, so the Cardputer exchanges files
and text with phones, tablets and computers on
[pairdrop.net](https://pairdrop.net) or any self-hosted instance.

|  |  |
| :--: | :--: |
| ![Home screen](docs/screenshots/home.png) | ![Menu](docs/screenshots/menu.png) |
| Who is nearby, and what Enter will do | Every action, each printing its key |
| ![Incoming request](docs/screenshots/incoming.png) | ![Transfers](docs/screenshots/transfers.png) |
| What is coming, where it lands, what is free | Progress, rate, and time left |
| ![First run](docs/screenshots/welcome.png) | ![Pairing code](docs/screenshots/pair-code.png) |
| A QR code, for a device with no browser | A 6-digit code, paired for good |

<details>
<summary>More screens</summary>

|  |  |
| :--: | :--: |
| ![File browser](docs/screenshots/files.png) | ![Settings](docs/screenshots/settings.png) |
| ![Compose a message](docs/screenshots/text.png) | ![Activity](docs/screenshots/activity.png) |
| ![Device actions](docs/screenshots/peer-menu.png) | ![Keyboard shortcuts](docs/screenshots/help.png) |

</details>

On the hardware, captured from the panel itself:

![Real device](docs/device/home.png)

## Features

- **A QR code on first run** — point a phone at it and PairDrop opens on the
  same server, which matters on a device with no browser of its own
- **One menu, every action** (`M`), each printing its own keyboard shortcut
- **Nearby devices** automatically (PairDrop's IP room), with live join/leave
- **Pairs** with a 6-digit code; the secret room survives restarts and enables
  optional auto-accept
- **Public rooms** with a 5-letter code for transfers across networks
- **Files** — multi-select browser, incoming accept/decline prompt, progress,
  speed, ETA, unique filenames, partial-file cleanup, disk-space guard
- **Text messages** with a compose screen and an activity log, `Ctrl+C` to put
  a received message on the clipboard every app on the device shares, and
  `Ctrl+V` to paste into a message or a settings field
- **Display names**, custom server, download folder, auto-accept and image
  previews in Settings
- **Reconnect** with backoff and responsive signaling keepalive
- **TURN/STUN** support from the server's `rtc-config`
- **Image thumbnails** on outgoing requests for PairDrop's browser preview,
  and the same preview on incoming image requests
- **Built for the keyboard it has.** `F` `X` `Z` `C` move the selection without
  the Fn chord the arrows need, symbols come from the launcher's own keymap,
  and the key bar names the action rather than the key — "Send to Blue Fox",
  not "Enter"
- **Drawn to be read.** Every glyph is a 5×7 bitmap on whole pixels, the same
  face OpenCard uses on this panel, instead of a TrueType outline the LCD
  smears
- **A good citizen on Gh0st OS.** It speaks the shell link, so the shell
  forwards key presses while it holds the keyboard. It runs behind other apps,
  keeps the connection alive and posts a notification when a transfer request
  or message arrives, and it lets go of the keyboard and panel the moment it is
  sent to the back

## Requirements

- An M5Stack CardputerZero running Debian / Gh0st OS (aarch64), or any Linux
  machine with an fbdev panel and an evdev keyboard
- Python 3.11 or newer
- Three wheels: `websockets`, `pillow`, `aiortc`

## Install on the CardputerZero

### Install the release package (recommended)

Download `carddrop_<version>_arm64.deb` from the
[latest release](https://github.com/domgrimm/CardDrop/releases/latest), then
install it:

```sh
cd ~/Downloads
sudo apt install ./carddrop_*_arm64.deb
```

`apt` installs the Python dependencies and the package adds the launcher entry,
so there is no pip step. CardDrop then appears in the launcher. If it does not
show up at once:

```sh
systemctl --user restart gh0st.service
```

### Install from source

Clone it on the device, or build on a laptop and copy the tree across:

```sh
git clone https://github.com/domgrimm/CardDrop.git
cd CardDrop
```

Install the three dependencies as the desktop user:

```sh
python3 -m pip install --user --break-system-packages websockets pillow aiortc
```

If `pip` is missing, bootstrap it first:

```sh
curl -fsSL https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py
python3 /tmp/get-pip.py --user --break-system-packages
```

Then install the launcher entry, which needs sudo once:

```sh
sudo ./install.sh
```

That puts the package under `/usr/share/APPLaunch/share/carddrop`, the wrapper
in `/usr/share/APPLaunch/bin/carddrop`, the icon in
`/usr/share/APPLaunch/share/images` and the desktop entry in
`/usr/share/APPLaunch/applications`. Restart `gh0st.service` if the launcher
does not pick it up.

### Build a package

`tools/make_deb.sh` builds an arm64 `.deb` into `dist/`. It needs `dpkg-deb`,
so run it on the device, or on any Debian machine:

```sh
sh tools/make_deb.sh
sudo apt install ./dist/carddrop_1.3.0_arm64.deb
```

The package declares `python3-websockets`, `python3-pil` and `python3-aiortc`.
`apt` installs those automatically when the Debian repositories are available.
If they are not, use the source install above and pip.

### Running it straight from the tree

```sh
./bin/carddrop
./bin/carddrop --server http://192.168.1.10:3000
```

Every run writes `~/.cache/carddrop/last-run.log`, which is the only way to see
what happened when the launcher started it and there was no terminal to watch.

## Controls

| Screen | Keys |
| --- | --- |
| Moving | `F` `X` `Z` `C` — the arrows printed on those caps, without Fn |
| Home | `Enter` device actions · `S` send files · `T` message · `M` or `Tab` menu · `Esc` quit |
| Menu | `F` `X` `Z` `C` choose · `Enter` run · or press the letter beside an action |
| Device actions | `S` send files · `T` message · `U` forget pairing · `D` disconnect · `Esc` close |
| Message | type · `Ctrl+V` paste · `Enter` send · `Shift+Enter` new line · `Esc` cancel |
| Files | `Space` pick · `Enter` open · `S` send · `U` up · `H` home · `D` Downloads · `.` hidden · `Esc` back |
| Incoming files | `Enter`/`Y` accept · `N`/`Esc` decline |
| Transfers | `Enter` details · `K` stop · `Esc` back |
| Activity | `Enter` open · `Ctrl+C` copy to the clipboard · `Esc` back |
| Settings | `O` from home · `Enter` change · `Esc` back |
| Pairing | show a code, or `E` to type the other device's 6 digits |
| Anywhere | `?` help · `Ctrl+Q` quit · `F12` save a screenshot to `~` |

Nothing has to be memorised: **`M` opens a menu** that lists every action with
the key that reaches it, so the letters are an accelerator you pick up rather
than a prerequisite. From home, `S`, `T`, `P`, `R`, `V` (transfers), `A`
(activity), `O` (settings) and `?` all work directly.

### Why those four letters

The Cardputer prints `↑` `↓` `←` `→` on `F`, `X`, `Z` and `C`, and reaching
them means holding Fn. The board has no arrow keys of its own — the driver
offers 46 scancodes and not one of them is an arrow — so outside a text field
those four letters move the selection on their own. That is what costs the
letters elsewhere: sending files is `S`, settings is `O`, stopping a transfer
is `K`, and copying is `Ctrl+C`.

Symbols are Fn chords too, and each sends a keycode of its own: `/` is 92 where
a PC keyboard sends 53, and 53 on this board is `(`. CardDrop reads them from
the map the launcher names in `APPLAUNCH_LINUX_KEYBOARD_MAP`, falling back to
`/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map`. All 32, `!` through
`~`, come from that file; the built-in US layout is only there for a machine
with no map to read.

## Configuration

`~/.config/carddrop/config.json`:

```json
{
  "server": "https://pairdrop.net",
  "display_name": "Cardputer",
  "download_dir": "/home/dom/Downloads/CardDrop",
  "auto_accept_paired": false,
  "show_thumbnails": true,
  "room_secrets": ["..."]
}
```

`room_secrets` are 256-character pairing secrets; treat them like credentials.
Received files go to `download_dir`, created on demand. Transfer requests from
unpaired devices always ask first; turn on auto-accept only for paired devices
you trust. `show_thumbnails` toggles the preview on incoming image requests.

### Gh0st OS background and notifications

CardDrop's desktop entry asks Gh0st to let it run in the background
(`X-Gh0st-Background=true`). Behind another app it stops drawing and releases
the keyboard, but the PairDrop connection stays up. A file request or text
message posts a notice under `~/.local/state/gh0st/notify`:

- the notice opens CardDrop, and a text notice lands on the Activity screen;
- paired-device auto-accept continues downloading in the background;
- notices clear when the app is opened or the request or message is handled.

Gh0st's **Settings → Apps** can turn background running off for CardDrop; the
app is then frozen when another app comes forward, so nothing arrives until it
is opened again.

### Custom / self-hosted PairDrop

Any PairDrop instance works, including one behind a reverse-proxy path:

1. Open **Settings → PairDrop server**.
2. Enter the base URL, for example:
   - `http://192.168.1.10:3000`
   - `https://drop.example.com/pairdrop`
   - `http://pairdrop.local:8080`
3. Press **Enter**. CardDrop saves the URL, closes the old signaling socket and
   reconnects to the new server immediately.

A bare private address such as `192.168.1.10:3000`, `pairdrop.local:8080` or
`localhost:3000` defaults to **HTTP**; public hostnames default to **HTTPS**.
Prefix `http://` or `https://` to override. Self-signed TLS certificates need
their CA in the system trust store, or use HTTP on a trusted LAN; CardDrop uses
Python's normal certificate verification.

CardDrop fetches `<server>/config` to honour an instance that delegates
signaling to `signalingServer`, and reads the server's `ws-config` for its
STUN/TURN configuration. HTTP, HTTPS, non-standard ports and path prefixes
(`/pairdrop/server`) are all handled.

## How it works

```
carddrop/
├── fb.py        Linux framebuffer (RGB565) + optional numpy fast path
├── input.py     evdev keyboard, the launcher's keymap, key repeat
├── font.py      the 5x7 pixel face, in a 6x8 cell
├── qr.py        a QR encoder: byte mode, level L, versions 1-6
├── gh0st.py     the Gh0st shell link (hello, pause/resume, keys) and notices
├── clipboard.py the shared clipboard, over session D-Bus
├── ui.py        theme, text, drawing helpers
├── screens.py   home, menu, peer sheet, text, file browser, prompts,
│                transfers, activity, settings, pairing, rooms, help
├── pairdrop.py  signaling, WebRTC data channels, transfers, pairing, rooms
├── config.py    persisted settings and pair secrets
└── app.py       asyncio event loop, screen stack, toasts, activity log
```

The networking layer mirrors PairDrop's browser client:

1. connect to `<server>/server?webrtc_supported=true`
2. answer server pings, join the IP room, send saved room secrets
3. on `peers`/`peer-joined`, negotiate an aiortc data channel through the
   server's `signal` relay
4. exchange JSON requests/headers/text and 64 KB binary chunks, pausing every
   1 MB for a `partition-received` acknowledgement
5. data channels are DTLS-encrypted end to end; the server only sees signaling

Three dependencies, no build step, nothing generated: the font, the QR encoder
and the D-Bus calls are all plain Python in the tree.

## Tests

```sh
python3 tests/test_core.py       # config, keymap, QR, RGB565, text, shell link, notices
python3 tests/e2e_pairdrop.py    # two clients: WebRTC, multi-file, text, pairing, rooms
python3 tests/custom_server.py http://127.0.0.1:3010   # Settings → live reconnect
python3 tools/render_demo.py     # every screen, to docs/screenshots/
```

The E2E test sends a 2.5 MB file (two partitions), an empty file and a small
file in one request, then reverses direction, pairs both clients, checks
auto-accept, and creates and joins a public room against the real public
server.

On the device, with the shell stopped so it releases the framebuffer and
keyboard:

```sh
systemctl --user stop gh0st.service
python3 tests/device_ui.py
systemctl --user start gh0st.service
```

That renders to the real panel, checks the framebuffer bytes, drives the UI
with synthetic keys, receives a file, pairs, and creates a public room.
Screenshots land in `~/carddrop-shots/`.

## Limitations

- PairDrop's optional WebSocket fallback (for browsers without WebRTC) is not
  implemented; the client always uses WebRTC.
- No full image viewer. An incoming image request shows a thumbnail; received
  images stay files on disk, and the activity log opens long text in a
  scrollable viewer. `Ctrl+C` copies text to the shared clipboard.
- The pixel font covers ASCII and about two dozen symbols. A message in a
  script it has no glyph for shows boxes; accented Latin falls back to the base
  letter, so "café" draws as "cafe".
- The QR code on the home screen encodes the server URL only, up to 134 bytes;
  a longer URL falls back to printing the address.
- The clipboard needs `dbus-send` or `busctl`, and Gh0st lets only the app in
  front use it.
- No Windows/macOS native build; this targets Linux fbdev/evdev.

## License

MIT. The pixel font is the one [OpenCard](https://github.com/domgrimm/OpenCard)
draws on this panel, kept here as bitmaps in `carddrop/font.py`. PairDrop
itself is MIT-licensed; this is an independent client.

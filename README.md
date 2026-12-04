# CardDrop

A native [PairDrop](https://pairdrop.net) client for the **M5Stack CardputerZero**
running Linux / Gh0st OS. No browser, no Electron — it draws straight to the
320×170 framebuffer and reads the Cardputer keyboard directly.

PairDrop is a browser-based AirDrop alternative. CardDrop speaks the same
WebSocket signaling + WebRTC protocol, so the Cardputer can exchange files and
text with phones, tablets and computers on [pairdrop.net](https://pairdrop.net)
or any self-hosted PairDrop instance.

![Home screen](docs/screenshots/home.png)

![Menu](docs/screenshots/menu.png)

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
- **Text messages** with a compose screen, an activity log, `C` to put a
  received message on the clipboard every app on the device shares, and
  `Ctrl+V` to paste from it into a message or a settings field
- **Display names**, custom server, download folder and auto-accept in Settings
- **Reconnect** with backoff and responsive signaling keepalive
- **TURN/STUN** support from the server's `rtc-config`
- **Image thumbnails** in outgoing requests for compatibility with PairDrop's
  browser preview
- Keyboard-only UI designed for 320×170, drawn in the same 5×7 pixel font
  OpenCard uses on this panel, with a key bar that names the action rather than
  the key ("Send to Blue Fox", not "Enter")
- Speaks the Gh0st shell link: the shell keeps the keyboard grabbed and
  forwards each press over the link, and the app lets go of what it holds when
  it is sent to the back

## Install on the CardputerZero

### Option A: the arm64 package

```sh
sudo apt install ./dist/carddrop_1.1.0_arm64.deb
```

The package installs the app under `/usr/share/APPLaunch`, adds the launcher
entry and icon, and pulls the Debian dependencies (`python3-websockets`,
`python3-pil`, `python3-aiortc`).

### Option B: from the source tree

The app is pure Python and needs three wheels. Install them as the desktop user
(`dom` on the Gh0st image):

```sh
python3 -m pip install --user --break-system-packages websockets pillow aiortc
```

If `pip` is missing, bootstrap it first:

```sh
curl -fsSL https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py
python3 /tmp/get-pip.py --user --break-system-packages
```

Then install the launcher entry (needs sudo once):

```sh
sudo ./install.sh
```

Both installers put the package under `/usr/share/APPLaunch/share/carddrop`,
the wrapper in `/usr/share/APPLaunch/bin/carddrop`, the icon in
`/usr/share/APPLaunch/share/images`, and the desktop entry in
`/usr/share/APPLaunch/applications`. Restart the shell if the entry does not
appear immediately:

```sh
systemctl --user restart gh0st.service
```

You can also run it straight from the source tree:

```sh
./bin/carddrop
```

![Real device](docs/device/home.png)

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
| Anywhere | `Ctrl+Q` quit · `F12` save a screenshot to `~` |

Nothing has to be memorised: **`M` opens a menu** that lists every action with
the key that reaches it, so the letters are an accelerator you pick up rather
than a prerequisite. From home, `S`, `T`, `P`, `R`, `V` (transfers), `A`
(activity), `O` (settings) and `?` all still work directly.

`F`, `X`, `Z` and `C` are the four keys the Cardputer prints `↑` `↓` `←` `→`
on. The board has no arrow keys of its own — they are Fn chords, and so is
every symbol — so outside a text field those letters move the selection
without the chord. That is why sending files is `S` and settings is `O`.

Symbols come from the keyboard map the launcher names in
`APPLAUNCH_LINUX_KEYBOARD_MAP`, falling back to
`/usr/share/keymaps/tca8418_keypad_m5stack_keymap.map`. The 46-key board has no
symbol row, so each Fn chord sends a keycode of its own — `/` is 92 where a PC
keyboard sends 53 — and reading them as a US layout types the wrong character.
All 32, `!` through `~`, come from that file; the built-in US layout is only the
fallback when there is no map to read.

## Configuration

`~/.config/carddrop/config.json`:

```json
{
  "server": "https://pairdrop.net",
  "display_name": "Cardputer",
  "download_dir": "/home/dom/Downloads/CardDrop",
  "auto_accept_paired": false,
  "room_secrets": ["..."]
}
```

`room_secrets` are 256-character pairing secrets; treat them like credentials.
Received files go to `download_dir` (created on demand). Transfer requests from
unpaired devices always ask first; enable auto-accept only for paired devices
you trust.

### Custom / self-hosted PairDrop

Any PairDrop instance works, including one behind a reverse-proxy path:

1. Open **Settings → PairDrop server**.
2. Enter the base URL, for example:
   - `http://192.168.1.10:3000`
   - `https://drop.example.com/pairdrop`
   - `http://pairdrop.local:8080`
3. Press **Enter**. CardDrop saves the URL, closes the old signaling socket and
   reconnects to the new server immediately.

The same value can be used for one run without saving:

```sh
./bin/carddrop --server http://192.168.1.10:3000
```

A bare private address such as `192.168.1.10:3000`, `pairdrop.local:8080` or
`localhost:3000` defaults to **HTTP**; public hostnames default to **HTTPS**.
Prefix `http://` or `https://` to override. Self-signed TLS certificates need
their CA installed in the system trust store (or use HTTP on a trusted LAN);
CardDrop uses Python's normal certificate verification.

CardDrop fetches `<server>/config` to honour an instance that delegates
signaling to `signalingServer`, and reads the server's `ws-config` for its
STUN/TURN configuration. HTTP, HTTPS, non-standard ports and path prefixes
(`/pairdrop/server`) are handled.

This is covered by `tests/custom_server.py`, which starts on the default
server, changes the URL through the real Settings screen, waits for the live
reconnect, then connects a second client and exchanges text through the new
server:

```sh
python3 tests/custom_server.py 192.168.1.10:3000
python3 tests/custom_server.py https://drop.example.com/pairdrop
```

## How it works

```
carddrop/
├── fb.py        Linux framebuffer (RGB565) + optional numpy fast path
├── input.py     evdev keyboard, the launcher's keymap, key repeat
├── font.py      the 5x7 pixel face, in a 6x8 cell
├── gh0st.py     the Gh0st shell link (pause/resume, keys)
├── clipboard.py the shared clipboard, over session D-Bus
├── ui.py        theme, text, drawing helpers
├── screens.py   home, peer sheet, text, file browser, prompts, transfers,
│                activity, settings, pairing, rooms, help
├── pairdrop.py  signaling, WebRTC data channels, transfers, pairing, rooms
├── config.py    persisted settings and pair secrets
└── app.py       asyncio event loop, screen stack, toasts, activity log
```

The networking layer mirrors PairDrop's browser client:

1. connect to `<server>/server?webrtc_supported=true`
2. answer server pings, join the IP room, send saved room secrets
3. on `peers`/`peer-joined`, negotiate an aiortc data channel through the
   server's `signal` relay
4. exchange JSON requests/headers/text and 64 KB binary chunks; pause every
   1 MB for a `partition-received` acknowledgement
5. data channels are DTLS-encrypted end to end; the server only sees signaling

A second Python process can be used as a peer for testing; `tests/e2e_pairdrop.py`
does exactly that against the public server.

## Tests

```sh
python3 tests/test_core.py       # config, keymap, RGB565, text helpers
python3 tests/e2e_pairdrop.py    # two clients: WebRTC, multi-file, text, pairing, rooms
python3 tests/custom_server.py http://127.0.0.1:3010   # Settings → live reconnect
```

The E2E test sends a 2.5 MB file (two partitions), an empty file and a small
file in one request, then reverses direction, pairs both clients, checks
auto-accept, and creates/joins a public room against the real public server.

On the device (stop the shell first so it releases the framebuffer/keyboard):

```sh
systemctl --user stop gh0st.service
python3 tests/device_ui.py
systemctl --user start gh0st.service
```

The device test renders to the real panel, checks the framebuffer bytes, drives
the UI with synthetic keys, receives a file, pairs, and creates a public room.
Screenshots land in `~/carddrop-shots/`.

## Limitations

- PairDrop's optional WebSocket fallback (for browsers without WebRTC) is not
  implemented; the client always uses WebRTC.
- No received-image preview. The activity log opens long text in a scrollable
  viewer, and `C` copies it to the device's shared clipboard.
- The QR code on the home screen encodes the server URL only, up to 134 bytes;
  a longer URL falls back to printing the address.
- No Windows/macOS native build; this targets Linux fbdev/evdev.

## License

MIT. The pixel font is the one OpenCard draws on this panel, kept here as
bitmaps in `carddrop/font.py`. PairDrop itself is MIT-licensed; this is
an independent client.

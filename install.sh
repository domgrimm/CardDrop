#!/bin/sh
# Install CardDrop into the CardputerZero APPLaunch layout.
# Run from the project root: sudo ./install.sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PREFIX=${PREFIX:-/usr/share/APPLaunch}

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run with sudo: sudo $0" >&2
    exit 1
fi

echo "Installing CardDrop to $PREFIX"
install -d "$PREFIX/applications" "$PREFIX/bin" "$PREFIX/share/carddrop" "$PREFIX/share/images"
rm -rf "$PREFIX/share/carddrop/carddrop"
cp -a "$ROOT/carddrop" "$PREFIX/share/carddrop/carddrop"
install -m 755 "$ROOT/bin/carddrop" "$PREFIX/bin/carddrop"
sed "s|^Exec=.*|Exec=$PREFIX/bin/carddrop|" "$ROOT/packaging/carddrop.desktop" \
    > "$PREFIX/applications/carddrop.desktop"
chmod 644 "$PREFIX/applications/carddrop.desktop"
install -m 644 "$ROOT/share/images/carddrop.png" "$PREFIX/share/images/carddrop.png"

# Bytecode from the development tree is not needed on the device.
find "$PREFIX/share/carddrop" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true

if [ -n "${SUDO_USER:-}" ]; then
    USER_ID=$(id -u "$SUDO_USER")
    if command -v systemctl >/dev/null 2>&1 && [ -S "/run/user/$USER_ID/bus" ]; then
        sudo -u "$SUDO_USER" XDG_RUNTIME_DIR="/run/user/$USER_ID" \
            systemctl --user try-restart gh0st.service >/dev/null 2>&1 || true
    fi
    echo "Dependencies (run as $SUDO_USER if not already installed):"
    echo "  python3 -m pip install --user --break-system-packages websockets pillow aiortc"
fi

echo "Done. Look for CardDrop in the app launcher."

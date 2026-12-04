#!/bin/sh
# Build an arm64 .deb for the CardputerZero APPLaunch layout.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/carddrop/__init__.py")
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

PKG="$STAGE/carddrop"
install -d "$PKG/DEBIAN" \
    "$PKG/usr/share/APPLaunch/applications" \
    "$PKG/usr/share/APPLaunch/bin" \
    "$PKG/usr/share/APPLaunch/share/carddrop" \
    "$PKG/usr/share/APPLaunch/share/images"

cat > "$PKG/DEBIAN/control" <<EOF
Package: carddrop
Version: $VERSION
Architecture: arm64
Maintainer: CardDrop contributors
Section: APPLaunch
Priority: optional
Depends: python3 (>= 3.11), python3-websockets, python3-pil, python3-aiortc
Homepage: https://pairdrop.net
Description: Native PairDrop client for the CardputerZero
 File and text transfers over PairDrop/WebRTC, drawn directly to the
 320x170 panel with keyboard-only navigation.
EOF

cp -a "$ROOT/carddrop" "$PKG/usr/share/APPLaunch/share/carddrop/carddrop"
find "$PKG/usr/share/APPLaunch/share/carddrop" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
install -m 755 "$ROOT/bin/carddrop" "$PKG/usr/share/APPLaunch/bin/carddrop"
sed "s|^Exec=.*|Exec=/usr/share/APPLaunch/bin/carddrop|" \
    "$ROOT/packaging/carddrop.desktop" \
    > "$PKG/usr/share/APPLaunch/applications/carddrop.desktop"
chmod 644 "$PKG/usr/share/APPLaunch/applications/carddrop.desktop"
install -m 644 "$ROOT/share/images/carddrop.png" "$PKG/usr/share/APPLaunch/share/images/carddrop.png"

cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ -n "${SUDO_USER:-}" ] && command -v systemctl >/dev/null 2>&1; then
    UID_USER=$(id -u "$SUDO_USER")
    if [ -S "/run/user/$UID_USER/bus" ]; then
        sudo -u "$SUDO_USER" XDG_RUNTIME_DIR="/run/user/$UID_USER" \
            systemctl --user try-restart gh0st.service >/dev/null 2>&1 || true
    fi
fi
exit 0
EOF
chmod 755 "$PKG/DEBIAN/postinst"

OUT="$ROOT/dist/carddrop_${VERSION}_arm64.deb"
mkdir -p "$ROOT/dist"
dpkg-deb --root-owner-group --build "$PKG" "$OUT" >/dev/null
echo "$OUT"

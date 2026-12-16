#!/bin/bash
# Builds dist/mouseshare-<version>-linux-amd64.deb (Ubuntu, Debian, Mint, ...).
# Needs: python3 with venv and tkinter (sudo apt install python3-venv python3-tk),
# xclip for the clipboard tests, and an X display for the tests (xvfb-run works).
set -euo pipefail
cd "$(dirname "$0")"

PYTHON=${PYTHON:-python3}
VENV=build/venv-linux
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' app.py)
echo "==> mouseshare $VERSION bouwen"

"$PYTHON" -c "import tkinter" || { echo "Deze Python heeft geen Tk. Installeer: sudo apt install python3-tk"; exit 1; }
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip pyinstaller
"$VENV/bin/python" -m pip install -q -r requirements.txt

echo "==> Tests"
"$VENV/bin/python" selftest.py

echo "==> App bouwen"
rm -rf dist/mouseshare
"$VENV/bin/pyinstaller" --noconfirm --clean --windowed \
  --name mouseshare \
  --add-data "$PWD/assets/icon.png:assets" \
  --hidden-import pystray._xorg \
  --collect-submodules Xlib \
  --collect-data sv_ttk \
  --exclude-module plat_mac --exclude-module plat_win \
  --workpath build/pyinstaller --specpath build --distpath dist \
  app.py

echo "==> Controle: start de gebouwde app"
LOG="${XDG_CONFIG_HOME:-$HOME/.config}/mouseshare/mouseshare.log"
rm -f "$LOG"
dist/mouseshare/mouseshare --smoke-test --screenshot "$PWD/dist/screenshot-linux.png" || true
grep -q "smoke test ok" "$LOG" || { echo "De gebouwde app start niet goed:"; cat "$LOG"; exit 1; }

echo "==> Pakket maken"
PKG=build/deb
rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt" "$PKG/usr/bin" "$PKG/usr/share/applications" \
         "$PKG/usr/share/icons/hicolor/256x256/apps"
cp -a dist/mouseshare "$PKG/opt/mouseshare"
ln -s /opt/mouseshare/mouseshare "$PKG/usr/bin/mouseshare"
cp assets/icon.png "$PKG/usr/share/icons/hicolor/256x256/apps/mouseshare.png"
cat > "$PKG/usr/share/applications/mouseshare.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=mouseshare
Comment=One mouse and keyboard for all your computers
Comment[nl]=Eén muis en toetsenbord voor al je computers
Exec=mouseshare
Icon=mouseshare
Categories=Utility;Network;
StartupNotify=false
EOF
SIZE=$(du -sk "$PKG" | cut -f1)
cat > "$PKG/DEBIAN/control" <<EOF
Package: mouseshare
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Depends: xclip
Recommends: x11-xserver-utils
Installed-Size: $SIZE
Maintainer: mouseshare <noreply@users.noreply.github.com>
Homepage: https://github.com/sven-relies/mouseshare
Description: One mouse and keyboard for all your computers
 Share one mouse and keyboard between Mac, Windows and Linux computers on
 your network, with copy and paste of text, images and files. Works in X11
 sessions.
EOF
dpkg-deb --build --root-owner-group "$PKG" "dist/mouseshare-$VERSION-linux-amd64.deb"
echo "==> Klaar: dist/mouseshare-$VERSION-linux-amd64.deb"

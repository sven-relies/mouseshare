#!/bin/bash
# Builds dist/mouseshare.app and dist/mouseshare-<version>-mac.dmg
# Needs a Python 3 with Tk, e.g. Homebrew: brew install python@3.13 python-tk@3.13
set -euo pipefail
cd "$(dirname "$0")"

VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' app.py)
PYTHON=${PYTHON:-$(command -v python3.13 || command -v python3)}
VENV=build/venv-mac

echo "==> mouseshare $VERSION bouwen met $PYTHON"
"$PYTHON" -c "import tkinter" || { echo "Deze Python heeft geen Tk. Installeer: brew install python-tk@3.13"; exit 1; }
[ -x "$VENV/bin/python" ] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r requirements.txt pyinstaller

echo "==> Tests"
"$VENV/bin/python" selftest.py

echo "==> App bouwen"
rm -rf dist/mouseshare.app dist/mouseshare build/pyinstaller
"$VENV/bin/pyinstaller" --noconfirm --clean --windowed \
    --name mouseshare \
    --icon "$PWD/assets/icon.icns" \
    --add-data "$PWD/assets/menubar.png:assets" \
    --add-data "$PWD/assets/icon.png:assets" \
    --osx-bundle-identifier local.mouseshare \
    --exclude-module plat_win \
    --workpath build/pyinstaller --specpath build \
    --distpath dist \
    app.py

PLIST=dist/mouseshare.app/Contents/Info.plist
plutil -replace NSAppleEventsUsageDescription -string \
  "mouseshare zet bestanden die je vanaf je andere computer sleept in het Finder-venster waarin je werkt." "$PLIST"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$PLIST"
plutil -replace CFBundleVersion -string "$VERSION" "$PLIST"
plutil -replace LSMinimumSystemVersion -string "11.0" "$PLIST"
plutil -replace NSLocalNetworkUsageDescription -string \
  "mouseshare verbindt via je thuisnetwerk met je andere computer en zoekt die automatisch." "$PLIST"
# macOS ties the permissions (Accessibility / Input Monitoring) to the signature.
# With a fixed certificate (SIGN_IDENTITY, set by the GitHub workflow) they
# survive updates. Without one: ad-hoc signature, grant them again after a rebuild.
if [ -n "${SIGN_IDENTITY:-}" ]; then
  codesign --force --deep --sign "$SIGN_IDENTITY" ${SIGN_KEYCHAIN:+--keychain "$SIGN_KEYCHAIN"} dist/mouseshare.app
else
  codesign --force --deep --sign - dist/mouseshare.app
fi
codesign -dr - dist/mouseshare.app 2>&1 | tail -1

echo "==> Controle: start de gebouwde app"
MOUSESHARE_DATA_DIR="$(mktemp -d)" dist/mouseshare.app/Contents/MacOS/mouseshare --smoke-test

echo "==> DMG maken"
STAGE=build/dmg
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R dist/mouseshare.app "$STAGE/"
ln -s /Applications "$STAGE/Programma's"
# Apple Silicon keeps the old name (older versions update from it); Intel gets its own.
if [ "$(uname -m)" = "x86_64" ]; then SUFFIX="mac-intel"; else SUFFIX="mac"; fi
DMG="dist/mouseshare-$VERSION-$SUFFIX.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "mouseshare $VERSION" -srcfolder "$STAGE" -format UDZO "$DMG"
rm -rf dist/mouseshare  # PyInstaller's intermediate folder

echo "==> Klaar: $DMG"

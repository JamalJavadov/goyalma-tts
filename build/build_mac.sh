#!/bin/zsh
# Builds dist/GoyAlma-TTS-<version>-macOS.dmg (Apple Silicon). Ad-hoc signed (no Apple Developer ID).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION=$(python3 -c "import json;print(json.load(open('$ROOT/app/manifest.json'))['version'])")
BUILD=$(date +%Y%m%d%H%M)
PYTGZ="$ROOT/vendor/cpython-3.12.16+20261211-aarch64-apple-darwin-install_only.tar.gz"
STAGE="$ROOT/build/stage-mac"
APP="$STAGE/GöyAlma TTS.app"
rm -rf "$STAGE"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swift "$ROOT/build/make_art.swift" "$ROOT/build/art" >/dev/null
tiffutil -cathidpicheck "$ROOT/build/art/dmg-background.png" "$ROOT/build/art/dmg-background@2x.png" -out "$ROOT/build/art/dmg-background.tiff" >/dev/null
iconutil -c icns "$ROOT/build/art/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"

swiftc -O -target arm64-apple-macos12.3 -o "$APP/Contents/MacOS/GoyAlmaTTS" "$ROOT/mac/GoyAlmaTTS.swift"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD/" "$ROOT/mac/Info.plist" > "$APP/Contents/Info.plist"

# bundled Python (stdlib only; the voice engine's libraries are installed on first launch)
tar xzf "$PYTGZ" -C "$APP/Contents/Resources"
P="$APP/Contents/Resources/python"
rm -rf "$P/include" "$P/share" "$P/lib/python3.12/test" "$P/lib/python3.12/idlelib" "$P/lib/python3.12/tkinter" \
       "$P/lib/python3.12/turtledemo" "$P/lib/tcl"* "$P/lib/tk"* "$P/lib/itcl"* "$P/lib/thread"* \
       "$P/lib/python3.12/lib-dynload/_tkinter"*
find "$P" -name "__pycache__" -type d -prune -exec rm -rf {} +

mkdir -p "$APP/Contents/Resources/app"
rsync -a --exclude "__pycache__" --exclude "*.pyc" --exclude ".DS_Store" "$ROOT/app/" "$APP/Contents/Resources/app/"
"$P/bin/python3" -I -m compileall -q "$P/lib/python3.12" "$APP/Contents/Resources/app" >/dev/null || true

# ad-hoc signatures: every Mach-O first, then the bundle
find "$APP/Contents/Resources/python" -type f \( -perm -u+x -o -name "*.so" -o -name "*.dylib" \) -print0 |
  while IFS= read -r -d '' f; do
    if file -b "$f" | grep -q "Mach-O"; then codesign --force --sign - --timestamp=none "$f" 2>/dev/null; fi
  done
codesign --force --sign - --timestamp=none "$APP"
codesign --verify --strict "$APP"

mkdir -p "$ROOT/dist"
DMG="$ROOT/dist/GoyAlma-TTS-$VERSION-macOS.dmg"
rm -f "$DMG"
"$ROOT/.build-venv/bin/dmgbuild" -s "$ROOT/build/dmg_settings.py" -D app="$APP" -D bg="$ROOT/build/art/dmg-background.tiff" \
    -D icon="$APP/Contents/Resources/AppIcon.icns" "GöyAlma TTS" "$DMG"
hdiutil verify "$DMG" >/dev/null
echo "$DMG"
